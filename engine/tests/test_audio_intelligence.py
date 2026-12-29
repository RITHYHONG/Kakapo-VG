"""Offline deterministic tests for M6 Audio Intelligence."""

from __future__ import annotations

import math
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from alembic import command
from kakapo_vg_engine.api.app import EngineRuntime
from kakapo_vg_engine.audio.extractor import extract_normalized_mono_wav, probe_audio_file
from kakapo_vg_engine.audio.fingerprint import (
    ALGO_CHROMA_SUBFP_V1,
    ALGO_CHROMAPRINT_FPCALC,
    fingerprint_normalized_wav,
    resolve_fpcalc_binary,
)
from kakapo_vg_engine.audio.matcher import IndexedAudioCandidate, match_audio_against_candidates
from kakapo_vg_engine.db.engine import _ALEMBIC_DIR, create_sqlite_engine, run_migrations
from kakapo_vg_engine.db.models import IndexVersion, ReferenceCollection, Video
from kakapo_vg_engine.media.ffmpeg import resolve_ffmpeg_binary

_NOTE_FREQS: dict[str, float] = {
    "C3": 130.81,
    "D3": 146.83,
    "Eb3": 155.56,
    "E3": 164.81,
    "F3": 174.61,
    "F#3": 185.00,
    "G3": 196.00,
    "Ab3": 207.65,
    "A3": 220.00,
    "Bb3": 233.08,
    "B3": 246.94,
    "C4": 261.63,
    "C#4": 277.18,
    "D4": 293.66,
    "Eb4": 311.13,
    "E4": 329.63,
    "F4": 349.23,
    "F#4": 369.99,
    "G4": 392.00,
    "Ab4": 415.30,
    "A4": 440.00,
    "Bb4": 466.16,
    "B4": 493.88,
    "C5": 523.25,
    "D5": 587.33,
    "E5": 659.25,
}

# Rich 8-second (16 x 0.5s) multi-harmonic chord progression A
_MELODY_A: list[tuple[str, str, str]] = [
    ("C4", "E4", "G4"),
    ("G3", "B3", "D4"),
    ("A3", "C4", "E4"),
    ("F3", "A3", "C4"),
    ("D4", "F#4", "A4"),
    ("E3", "Ab3", "B3"),
    ("C4", "G4", "C5"),
    ("Bb3", "D4", "F4"),
    ("F3", "C4", "F4"),
    ("G3", "D4", "G4"),
    ("A3", "E4", "A4"),
    ("D4", "A4", "D5"),
    ("C4", "E4", "B4"),
    ("G3", "B3", "E4"),
    ("F3", "A3", "D4"),
    ("C4", "E4", "G4"),
]

# Unrelated 8-second chord progression B (distinct harmony & contour)
_MELODY_B: list[tuple[str, str, str]] = [
    ("F#3", "Bb3", "C#4"),
    ("Eb4", "G4", "Bb4"),
    ("Ab3", "C4", "Eb4"),
    ("C#4", "F4", "Ab4"),
    ("B3", "Eb4", "F#4"),
    ("E4", "Ab4", "B4"),
    ("F#3", "C#4", "F#4"),
    ("Bb3", "F4", "Bb4"),
    ("Eb3", "Bb3", "Eb4"),
    ("Ab3", "Eb4", "Ab4"),
    ("C#4", "Ab4", "C#4"),
    ("F#3", "Bb3", "Eb4"),
    ("B3", "F#4", "B4"),
    ("E4", "B4", "E5"),
    ("Ab3", "C4", "F4"),
    ("Eb4", "G4", "C5"),
]


def _synth_chords(
    chords: list[tuple[str, str, str]],
    *,
    step_sec: float = 0.5,
    sample_rate: int = 44100,
) -> np.ndarray:
    chunks: list[np.ndarray] = []
    n_step = int(round(step_sec * sample_rate))
    t = np.arange(n_step, dtype=np.float64) / float(sample_rate)
    # Gentle attack/decay envelope per chord so temporal filters see distinct structure
    env = np.minimum(1.0, t / 0.03) * np.exp(-1.1 * t)
    for n1, n2, n3 in chords:
        f1, f2, f3 = _NOTE_FREQS[n1], _NOTE_FREQS[n2], _NOTE_FREQS[n3]
        sig = (
            0.40 * np.sin(2.0 * math.pi * f1 * t)
            + 0.16 * np.sin(2.0 * math.pi * (2.0 * f1) * t)
            + 0.30 * np.sin(2.0 * math.pi * f2 * t)
            + 0.12 * np.sin(2.0 * math.pi * (2.0 * f2) * t)
            + 0.25 * np.sin(2.0 * math.pi * f3 * t)
            + 0.08 * np.sin(2.0 * math.pi * (3.0 * f3) * t)
        ) * env
        chunks.append(sig)
    waveform = np.concatenate(chunks)
    peak = float(np.max(np.abs(waveform))) or 1.0
    return (waveform / peak * 0.85 * 32767.0).astype("<i2")


def _write_wav(path: Path, samples_i16: np.ndarray, sample_rate: int = 44100) -> Path:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples_i16.tobytes())
    return path


def _transcode_lossy_m4a(src_wav: Path, dst_m4a: Path) -> Path:
    ffmpeg = resolve_ffmpeg_binary()
    proc = subprocess.run(  # noqa: S603
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src_wav),
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            str(dst_m4a),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"FFmpeg AAC transcode failed: {proc.stderr}"
    return dst_m4a


def _mux_video_with_audio(dst_mp4: Path, audio_wav: Path | None, duration_sec: float) -> Path:
    ffmpeg = resolve_ffmpeg_binary()
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=#203040:s=320x180:r=15:d={duration_sec:.2f}",
    ]
    if audio_wav is not None:
        cmd.extend(["-i", str(audio_wav), "-c:a", "aac", "-b:a", "128k", "-shortest"])
    else:
        cmd.append("-an")
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", str(dst_mp4)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    assert proc.returncode == 0, f"FFmpeg mux failed: {proc.stderr}"
    return dst_mp4


def _wait_for_job(
    client: TestClient, headers: dict[str, str], job_id: str, timeout_sec: float = 30.0
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        job = resp.json()["data"]
        if job["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return dict(job)
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_sec}s")


def test_alembic_upgrade_from_0001_to_0002_preserves_existing_data(tmp_path: Path) -> None:
    db_path = tmp_path / "upgrade_test.db"
    alembic_cfg = AlembicConfig()
    alembic_cfg.set_main_option("script_location", str(_ALEMBIC_DIR))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    # Start at M1-M5 schema revision 0001_initial_schema
    command.upgrade(alembic_cfg, "0001_initial_schema")
    eng = create_sqlite_engine(db_path)
    try:
        from sqlalchemy.orm import Session

        with Session(eng) as session:
            session.add(
                Video(
                    id="vid-pre-upgrade",
                    role="reference",
                    display_name="Pre-Upgrade Clip",
                    original_filename="pre.mp4",
                    source_path=str(tmp_path / "pre.mp4"),
                    file_size_bytes=1024,
                    sha256_checksum="a" * 64,
                    import_status="imported",
                    indexing_status="not_indexed",
                    created_at="2026-12-28T00:00:00Z",
                    updated_at="2026-12-28T00:00:00Z",
                )
            )
            session.add(
                ReferenceCollection(
                    id="col-pre-upgrade",
                    name="Legacy Collection",
                    description="Existing M5 collection",
                    created_at="2026-12-28T00:00:00Z",
                    updated_at="2026-12-28T00:00:00Z",
                )
            )
            session.commit()
    finally:
        eng.dispose()

    # Upgrade cleanly to head (0002_collection_audio_assets)
    rev = run_migrations(db_path)
    assert rev == "0002_collection_audio_assets"

    eng2 = create_sqlite_engine(db_path)
    try:
        tables = set(inspect(eng2).get_table_names())
        assert "collection_audio_assets" in tables
        from sqlalchemy.orm import Session

        with Session(eng2) as session:
            assert session.get(Video, "vid-pre-upgrade") is not None
            assert session.get(ReferenceCollection, "col-pre-upgrade") is not None
    finally:
        eng2.dispose()


def _assert_matching_suite(tmp_path: Path, *, force_algorithm: str) -> None:
    """Shared acoustic accuracy verification for both Chromaprint fpcalc and PCM fallback."""
    mel_a = _synth_chords(_MELODY_A)  # 8.0 s
    mel_b = _synth_chords(_MELODY_B)  # 8.0 s
    mel_b_6s = mel_b[: 6 * 44100]
    mel_b_4s = mel_b[: 4 * 44100]
    composite = np.concatenate([mel_b_6s, mel_a, mel_b_4s])  # 18.0 s (Melody A at 6.0..14.0s)
    silence = np.zeros(6 * 44100, dtype="<i2")

    ref_a_wav = _write_wav(tmp_path / f"ref_a_{force_algorithm}.wav", mel_a)
    ref_b_wav = _write_wav(tmp_path / f"ref_b_{force_algorithm}.wav", mel_b)
    silence_wav = _write_wav(tmp_path / f"silence_{force_algorithm}.wav", silence)
    comp_wav = _write_wav(tmp_path / f"comp_{force_algorithm}.wav", composite)
    ref_a_m4a = _transcode_lossy_m4a(ref_a_wav, tmp_path / f"ref_a_{force_algorithm}.m4a")

    def _fp(src: Path, tag: str) -> tuple[float, bytes, int]:
        norm_wav = tmp_path / f"norm_{force_algorithm}_{tag}.wav"
        dur = extract_normalized_mono_wav(
            src,
            norm_wav,
            stderr_log_path=tmp_path / f"ff_{force_algorithm}_{tag}.log",
        )
        res = fingerprint_normalized_wav(norm_wav, force_algorithm=force_algorithm)
        norm_wav.unlink(missing_ok=True)
        assert res.algorithm == force_algorithm
        assert res.subfingerprint_count > 10
        return dur, res.raw_fingerprint_blob, res.subfingerprint_count

    dur_a, blob_a, _ = _fp(ref_a_wav, "a")
    dur_b, blob_b, _ = _fp(ref_b_wav, "b")
    dur_sil, blob_sil, _ = _fp(silence_wav, "sil")
    dur_comp, blob_comp, _ = _fp(comp_wav, "comp")
    dur_m4a, blob_m4a, _ = _fp(ref_a_m4a, "m4a")

    candidates = [
        IndexedAudioCandidate(
            audio_asset_id="ref-a",
            video_id=None,
            display_name="Melody A Reference",
            source_kind="standalone",
            algorithm=force_algorithm,
            duration_seconds=dur_a,
            sha256_checksum="sha-ref-a",
            raw_fingerprint_blob=blob_a,
        ),
        IndexedAudioCandidate(
            audio_asset_id="ref-b",
            video_id=None,
            display_name="Melody B Reference",
            source_kind="standalone",
            algorithm=force_algorithm,
            duration_seconds=dur_b,
            sha256_checksum="sha-ref-b",
            raw_fingerprint_blob=blob_b,
        ),
        IndexedAudioCandidate(
            audio_asset_id="ref-sil",
            video_id=None,
            display_name="Silent Track",
            source_kind="standalone",
            algorithm=force_algorithm,
            duration_seconds=dur_sil,
            sha256_checksum="sha-ref-sil",
            raw_fingerprint_blob=blob_sil,
        ),
    ]

    # 1. Exact copy of Melody A matches Melody A cleanly and rejects Melody B & silence
    exact_out = match_audio_against_candidates(
        query_algorithm=force_algorithm,
        query_duration_seconds=dur_a,
        query_sha256="sha-query-exact",
        query_raw_blob=blob_a,
        candidates=candidates,
    )
    assert exact_out.references_searched == 3
    assert len(exact_out.matches) == 1
    assert exact_out.matches[0].reference_audio_asset_id == "ref-a"
    assert exact_out.matches[0].match_classification == "exact_recording_match"
    assert exact_out.matches[0].best_similarity >= 0.95

    # 2. Lossy AAC 96k re-encoded copy of Melody A still matches Melody A cleanly
    m4a_out = match_audio_against_candidates(
        query_algorithm=force_algorithm,
        query_duration_seconds=dur_m4a,
        query_sha256="sha-query-m4a",
        query_raw_blob=blob_m4a,
        candidates=candidates,
    )
    assert len(m4a_out.matches) >= 1
    assert m4a_out.matches[0].reference_audio_asset_id == "ref-a"
    assert m4a_out.matches[0].best_similarity >= 0.80

    # 3. Embedded 8s Melody A at [6.0..14.0] inside 18s composite track aligns timestamps accurately
    emb_out = match_audio_against_candidates(
        query_algorithm=force_algorithm,
        query_duration_seconds=dur_comp,
        query_sha256="sha-query-comp",
        query_raw_blob=blob_comp,
        candidates=[candidates[0], candidates[2]],  # Compare against Melody A & Silence
    )
    assert len(emb_out.matches) == 1
    m_a = emb_out.matches[0]
    assert m_a.reference_audio_asset_id == "ref-a"
    assert len(m_a.segments) >= 1
    seg = max(m_a.segments, key=lambda s: s.matched_duration_sec)
    assert 5.0 <= seg.query_start_sec <= 7.0
    assert 13.0 <= seg.query_end_sec <= 15.0
    assert seg.ref_start_sec <= 1.2
    assert seg.matched_duration_sec >= 6.0

    # 4. Pure silence produces ZERO false matches against music OR other silence
    sil_out = match_audio_against_candidates(
        query_algorithm=force_algorithm,
        query_duration_seconds=dur_sil,
        query_sha256="sha-query-sil",
        query_raw_blob=blob_sil,
        candidates=candidates,
    )
    assert sil_out.matches == []


def test_chroma_subfp_v1_exact_embedded_reencoded_and_negative_controls(tmp_path: Path) -> None:
    _assert_matching_suite(tmp_path, force_algorithm=ALGO_CHROMA_SUBFP_V1)


@pytest.mark.skipif(
    resolve_fpcalc_binary() is None,
    reason="Chromaprint fpcalc binary not installed on PATH",
)
def test_fpcalc_chromaprint_v2_exact_embedded_reencoded_and_negative_controls(
    tmp_path: Path,
) -> None:
    _assert_matching_suite(tmp_path, force_algorithm=ALGO_CHROMAPRINT_FPCALC)


def test_algorithm_isolation_blocks_cross_algorithm_matching() -> None:
    sample_blob = np.arange(100, 160, dtype="<u4").tobytes()
    candidates = [
        IndexedAudioCandidate(
            audio_asset_id="ref-fallback",
            video_id=None,
            display_name="Fallback Ref",
            source_kind="standalone",
            algorithm=ALGO_CHROMA_SUBFP_V1,
            duration_seconds=8.0,
            sha256_checksum="same-sha",
            raw_fingerprint_blob=sample_blob,
        )
    ]
    out = match_audio_against_candidates(
        query_algorithm=ALGO_CHROMAPRINT_FPCALC,
        query_duration_seconds=8.0,
        query_sha256="same-sha",
        query_raw_blob=sample_blob,
        candidates=candidates,
    )
    assert out.references_searched == 0
    assert out.skipped_incompatible_algorithm_count == 1
    assert out.matches == []


def test_standalone_audio_import_collections_ephemeral_cleanup_and_delete(
    api_client: TestClient,
    auth_headers: dict[str, str],
    engine_runtime: EngineRuntime,
    tmp_path: Path,
) -> None:
    ref_wav = _write_wav(tmp_path / "licensed_bed.wav", _synth_chords(_MELODY_A))
    fake_mp3 = tmp_path / "not_really_audio.mp3"
    fake_mp3.write_text("definitely not audio bytes", encoding="utf-8")

    # Reject disguised non-audio file via FFprobe validation
    bad_resp = api_client.post(
        "/v1/audio/import",
        headers=auth_headers,
        json={"source_path": str(fake_mp3)},
    )
    assert bad_resp.status_code == 422
    assert bad_resp.json()["ok"] is False

    # Create a Reference Collection
    col_resp = api_client.post(
        "/v1/collections",
        headers=auth_headers,
        json={"name": "Licensed Soundtracks", "description": "Music cues"},
    )
    assert col_resp.status_code == 200
    col_id = col_resp.json()["data"]["id"]

    # Import standalone reference audio directly into the collection
    imp_resp = api_client.post(
        "/v1/audio/import",
        headers=auth_headers,
        json={
            "source_path": str(ref_wav),
            "display_name": "Licensed Bed Cue",
            "collection_id": col_id,
        },
    )
    assert imp_resp.status_code == 200
    imp_data = imp_resp.json()["data"]
    audio_id = imp_data["audio"]["id"]
    assert imp_data["audio"]["source_kind"] == "standalone"
    assert imp_data["audio"]["subfingerprint_count"] > 10
    assert [c["id"] for c in imp_data["audio"]["collections"]] == [col_id]
    assert imp_data["job"]["status"] == "COMPLETED"

    # Verify zero leftover temp WAV files remain under temp_dir
    leftover_wavs = list(engine_runtime.config.temp_dir.rglob("*.wav"))
    assert leftover_wavs == []

    # Verify audio_subfingerprint index_version was recorded
    with engine_runtime.session_factory() as session:
        idx_row = session.scalar(
            select(IndexVersion).where(IndexVersion.index_type == "audio_subfingerprint")
        )
        assert idx_row is not None
        assert idx_row.entry_count == imp_data["audio"]["subfingerprint_count"]

    # List audio assets filtered by collection
    list_resp = api_client.get(
        f"/v1/audio?collection_id={col_id}&source_kind=standalone",
        headers=auth_headers,
    )
    assert list_resp.status_code == 200
    list_data = list_resp.json()["data"]
    assert list_data["total"] == 1
    assert list_data["items"][0]["id"] == audio_id

    # Collection summary reports audio_count == 1
    cols_resp = api_client.get("/v1/collections", headers=auth_headers)
    assert cols_resp.status_code == 200
    col_item = next(c for c in cols_resp.json()["data"]["items"] if c["id"] == col_id)
    assert col_item["audio_count"] == 1

    # Remove collection membership, then re-add via collection audio route
    rm_col = api_client.delete(
        f"/v1/collections/{col_id}/audio/{audio_id}", headers=auth_headers
    )
    assert rm_col.status_code == 200
    assert rm_col.json()["data"]["member"] is False

    add_col = api_client.post(
        f"/v1/collections/{col_id}/audio",
        headers=auth_headers,
        json={"audio_asset_id": audio_id},
    )
    assert add_col.status_code == 200
    assert add_col.json()["data"]["member"] is True

    # Deleting standalone audio preserves source file on disk
    del_resp = api_client.delete(f"/v1/audio/{audio_id}", headers=auth_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["data"]["source_file_preserved"] is True
    assert ref_wav.is_file()


def test_end_to_end_video_auto_audio_analysis_and_library_search(
    api_client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    mel_a = _synth_chords(_MELODY_A)  # 8.0 s
    mel_b = _synth_chords(_MELODY_B)  # 8.0 s
    composite = np.concatenate([mel_b[: 6 * 44100], mel_a, mel_b[: 4 * 44100]])  # 18.0 s

    ref_a_wav = _write_wav(tmp_path / "track_a.wav", mel_a)
    ref_b_wav = _write_wav(tmp_path / "track_b.wav", mel_b)
    comp_wav = _write_wav(tmp_path / "draft_audio.wav", composite)

    ref_b_mp4 = _mux_video_with_audio(tmp_path / "ref_video_b.mp4", ref_b_wav, 8.0)
    draft_mp4 = _mux_video_with_audio(tmp_path / "draft_video.mp4", comp_wav, 18.0)
    silent_mp4 = _mux_video_with_audio(tmp_path / "silent_video.mp4", None, 4.0)

    # Probe helper sanity check on valid WAV
    probed = probe_audio_file(ref_a_wav)
    assert probed.audio_codec.startswith("pcm_")
    assert probed.duration_seconds is not None and probed.duration_seconds >= 7.5

    # 1. Import standalone Track A reference
    r_audio = api_client.post(
        "/v1/audio/import",
        headers=auth_headers,
        json={"source_path": str(ref_a_wav), "display_name": "Track A Master"},
    )
    assert r_audio.status_code == 200
    track_a_id = r_audio.json()["data"]["audio"]["id"]

    # 2. Import reference video B, draft video (with embedded Track A at 6..14s), and silent video
    r_ref_v = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(ref_b_mp4), "role": "reference", "display_name": "Ref Video B"},
    )
    assert r_ref_v.status_code == 200
    ref_v_id = r_ref_v.json()["data"]["video"]["id"]

    r_draft = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(draft_mp4), "role": "query", "display_name": "Draft Edit"},
    )
    assert r_draft.status_code == 200
    draft_id = r_draft.json()["data"]["video"]["id"]

    r_silent = api_client.post(
        "/v1/videos/import",
        headers=auth_headers,
        json={"source_path": str(silent_mp4), "role": "query", "display_name": "Silent Clip"},
    )
    assert r_silent.status_code == 200
    silent_id = r_silent.json()["data"]["video"]["id"]

    # 3. Extract frames on all 3 videos — auto-audio stage runs on audio clips & skips silent clip
    for vid_id in (ref_v_id, draft_id, silent_id):
        job_resp = api_client.post(
            f"/v1/videos/{vid_id}/extract-frames",
            headers=auth_headers,
            json={"extraction_mode": "fixed", "interval_seconds": 4.0},
        )
        assert job_resp.status_code == 200
        finished = _wait_for_job(api_client, auth_headers, job_resp.json()["data"]["id"])
        assert finished["status"] == "COMPLETED"

    draft_detail = api_client.get(f"/v1/videos/{draft_id}", headers=auth_headers).json()["data"]
    assert draft_detail["audio_fingerprint_count"] > 10
    assert draft_detail["audio_asset_id"] is not None

    silent_detail = api_client.get(f"/v1/videos/{silent_id}", headers=auth_headers).json()["data"]
    assert silent_detail["audio_fingerprint_count"] == 0

    # Video-linked audio asset cannot be deleted directly via /v1/audio/{id}
    del_linked = api_client.delete(
        f"/v1/audio/{draft_detail['audio_asset_id']}", headers=auth_headers
    )
    assert del_linked.status_code == 409
    assert del_linked.json()["error"]["code"] == "AUDIO_LINKED_TO_VIDEO"

    # Manual analyze-audio on silent video returns 422 NO_AUDIO_STREAM
    silent_audio_req = api_client.post(
        f"/v1/videos/{silent_id}/analyze-audio",
        headers=auth_headers,
        json={"force": True},
    )
    assert silent_audio_req.status_code == 422
    assert silent_audio_req.json()["error"]["code"] == "NO_AUDIO_STREAM"

    # Manual refresh audio on draft video succeeds
    manual_job_resp = api_client.post(
        f"/v1/videos/{draft_id}/analyze-audio",
        headers=auth_headers,
        json={"force": True},
    )
    assert manual_job_resp.status_code == 200
    manual_done = _wait_for_job(api_client, auth_headers, manual_job_resp.json()["data"]["id"])
    assert manual_done["status"] == "COMPLETED"

    # 4. Search draft video audio against reference audio library (Track A standalone + Ref Video B)
    search_resp = api_client.post(
        f"/v1/videos/{draft_id}/search-audio",
        headers=auth_headers,
        json={"min_segment_seconds": 2.0},
    )
    assert search_resp.status_code == 200
    search_data = search_resp.json()["data"]
    assert search_data["references_searched"] == 2
    assert search_data["standalone_references_searched"] == 1
    assert search_data["video_references_searched"] == 1
    assert search_data["skipped_incompatible_algorithm_count"] == 0

    # Track A Master must match at [~6.0..~14.0]
    track_a_match = next(
        (m for m in search_data["matches"] if m["reference_audio_asset_id"] == track_a_id),
        None,
    )
    assert track_a_match is not None
    assert len(track_a_match["segments"]) >= 1
    best_seg = max(track_a_match["segments"], key=lambda s: s["matched_duration_sec"])
    assert 5.0 <= best_seg["query_start_sec"] <= 7.0
    assert 13.0 <= best_seg["query_end_sec"] <= 15.0
    assert best_seg["matched_duration_sec"] >= 5.5
    assert best_seg["mean_bit_similarity"] >= 0.78
    assert any("not verify music licensing" in note for note in search_data["limitations"])
