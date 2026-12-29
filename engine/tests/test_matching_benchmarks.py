"""Deterministic offline M7 ground-truth transformation benchmark suite.

Synthesizes an asymmetric, multi-scene 18-second reference video + harmonic soundtrack locally via
FFmpeg/OpenCV and evaluates Kakapo VG's temporal alignment & audio matching across 14 ground-truth
cases (11 visual transformations, 1 audio-only reuse, and 2 negative controls).
"""

from __future__ import annotations

import math
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pytest

from kakapo_vg_engine.audio.extractor import extract_normalized_mono_wav
from kakapo_vg_engine.audio.fingerprint import active_audio_algorithm, fingerprint_normalized_wav
from kakapo_vg_engine.audio.matcher import IndexedAudioCandidate, match_audio_against_candidates
from kakapo_vg_engine.contracts.schemas import ExtractionMode, ProcessingProfile
from kakapo_vg_engine.matching.temporal import align_video_pair_temporally
from kakapo_vg_engine.matching.transforms import (
    AugmentationConfig,
    extract_frame_spatial_features,
)
from kakapo_vg_engine.media.ffmpeg import extract_video_frames, resolve_ffmpeg_binary
from kakapo_vg_engine.media.hashing import compute_file_sha256
from kakapo_vg_engine.vision.perceptual import compute_frame_fingerprint
from kakapo_vg_engine.vision.similarity import FrameVisualInput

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

# 18-second (36 x 0.5s) harmonic progression for the reference video
_REF_CHORDS: list[tuple[str, str, str]] = [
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
    ("E3", "B3", "E4"),
    ("A3", "C4", "G4"),
] * 2

# Unrelated harmonic progression for negative controls and non-matching intros
_UNRELATED_CHORDS: list[tuple[str, str, str]] = [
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
] * 2


def _synth_wav(
    path: Path,
    chords: list[tuple[str, str, str]],
    *,
    duration_sec: float,
    step_sec: float = 0.5,
    sample_rate: int = 44100,
) -> Path:
    n_steps = max(1, int(math.ceil(duration_sec / step_sec)))
    n_step = int(round(step_sec * sample_rate))
    t = np.arange(n_step, dtype=np.float64) / float(sample_rate)
    env = np.minimum(1.0, t / 0.03) * np.exp(-1.05 * t)
    chunks: list[np.ndarray] = []
    for idx in range(n_steps):
        n1, n2, n3 = chords[idx % len(chords)]
        f1, f2, f3 = _NOTE_FREQS[n1], _NOTE_FREQS[n2], _NOTE_FREQS[n3]
        sig = (
            0.40 * np.sin(2.0 * math.pi * f1 * t)
            + 0.15 * np.sin(2.0 * math.pi * (2.0 * f1) * t)
            + 0.30 * np.sin(2.0 * math.pi * f2 * t)
            + 0.12 * np.sin(2.0 * math.pi * (2.0 * f2) * t)
            + 0.25 * np.sin(2.0 * math.pi * f3 * t)
            + 0.08 * np.sin(2.0 * math.pi * (3.0 * f3) * t)
        ) * env
        chunks.append(sig)
    waveform = np.concatenate(chunks)[: int(round(duration_sec * sample_rate))]
    peak = float(np.max(np.abs(waveform))) or 1.0
    pcm = (waveform / peak * 0.85 * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def _render_scene_frame(
    frame_idx: int,
    fps: int,
    width: int,
    height: int,
    *,
    variant: str,
) -> np.ndarray:
    """Render deterministic, strongly asymmetric, rich multi-scene visual frames."""
    t_sec = frame_idx / float(fps)
    img = np.zeros((height, width, 3), dtype=np.uint8)

    if variant == "reference":
        # 6 distinct 3-second scenes with unique asymmetric composition & strong center landmarks
        scene_idx = int(t_sec // 3.0) % 6
        local_t = t_sec % 3.0
        palettes = [
            ((35, 55, 140), (220, 175, 45), (50, 195, 130)),
            ((120, 45, 55), (240, 225, 160), (45, 135, 225)),
            ((40, 110, 65), (215, 95, 60), (245, 240, 200)),
            ((95, 55, 130), (65, 220, 205), (240, 155, 55)),
            ((45, 75, 105), (235, 85, 125), (175, 230, 80)),
            ((115, 90, 40), (75, 155, 245), (235, 235, 235)),
        ]
        bg, fg1, fg2 = palettes[scene_idx]

        # Asymmetric directional gradient background (distinct left vs right for mirror detection)
        xs = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
        ys = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
        grad = 0.55 + 0.45 * (xs if scene_idx % 2 == 0 else (1.0 - xs))
        grad_y = 0.65 + 0.35 * (ys if scene_idx < 3 else (1.0 - ys))
        for ch in range(3):
            img[:, :, ch] = np.clip(bg[ch] * grad * grad_y, 0, 255).astype(np.uint8)

        # High-contrast asymmetric geometric landmarks concentrated in center 75% (crop-resilient!)
        shift = int(local_t * 28.0)
        cx1 = int(width * (0.28 + 0.05 * scene_idx)) + (shift if scene_idx % 2 == 0 else -shift)
        cy1 = int(height * (0.34 + 0.04 * (scene_idx % 3)))
        cv2.circle(img, (cx1 % (width - 80) + 40, cy1), 54, fg1, -1)
        cv2.circle(img, (cx1 % (width - 80) + 40, cy1), 24, (20, 20, 25), -1)

        # Diagonal asymmetric bar & polygon
        rx = int(width * (0.56 - 0.05 * (scene_idx % 4)))
        ry = int(height * 0.24) + int(local_t * 18.0)
        cv2.rectangle(img, (rx, ry), (rx + 110, ry + 78), fg2, -1)
        cv2.rectangle(img, (rx + 16, ry + 14), (rx + 56, ry + 64), bg, -1)

        # Distinct tilted triangle in lower-left/mid-left
        tri = np.array(
            [
                [int(width * 0.22) + shift // 2, int(height * 0.72)],
                [int(width * 0.42) + shift // 2, int(height * 0.46)],
                [int(width * 0.48), int(height * 0.76)],
            ],
            dtype=np.int32,
        )
        cv2.fillConvexPoly(img, tri, fg1 if scene_idx % 2 == 1 else fg2)

        # Structured stripes on left edge only (makes horizontal flip visually unmistakable)
        for k in range(5):
            y_bar = 45 + k * 54 + (scene_idx * 7)
            cv2.line(img, (95, y_bar), (235, y_bar + 26), (245, 245, 245), 6)

        # Large bold scene glyph in center-right
        cv2.putText(
            img,
            f"S{scene_idx + 1}-{int(t_sec):02d}",
            (int(width * 0.44), int(height * 0.56)),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.45,
            (250, 250, 250),
            4,
            cv2.LINE_AA,
        )
        return img

    if variant == "same_palette_different":
        # Exact same palette as reference scene 0/1, but totally different concentric/grid geometry
        bg = (35, 55, 140)
        fg1 = (220, 175, 45)
        fg2 = (50, 195, 130)
        img[:, :] = bg
        # Fine checkerboard + concentric rings moving vertically (structurally orthogonal to ref)
        step = 32
        off = int((t_sec * 40.0) % step)
        for y in range(0, height, step):
            for x in range(0, width, step):
                if ((x // step) + (y // step)) % 2 == 0:
                    cv2.rectangle(
                        img, (x, (y + off) % height), (x + 14, (y + off + 14) % height), fg1, -1
                    )
        cv2.ellipse(
            img,
            (width // 2, height // 2),
            (210, 42),
            int(t_sec * 25.0),
            0,
            360,
            fg2,
            10,
        )
        return img

    # Completely unrelated monochrome/teal wavy radar pattern (used for unrelated intro & neg2)
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    wave1 = np.sin(xs * 0.045 + t_sec * 2.7) * np.cos(ys * 0.055 - t_sec * 1.9)
    wave2 = np.sin((xs + ys) * 0.03 - t_sec * 3.1)
    img[:, :, 0] = np.clip(110 + 95 * wave1, 0, 255).astype(np.uint8)
    img[:, :, 1] = np.clip(90 + 95 * wave2, 0, 255).astype(np.uint8)
    img[:, :, 2] = np.clip(60 + 70 * (wave1 * wave2), 0, 255).astype(np.uint8)
    cv2.line(
        img,
        (0, int((t_sec * 55) % height)),
        (width, height - int((t_sec * 55) % height)),
        (255, 255, 255),
        8,
    )
    return img


def _encode_synthetic_video(
    out_mp4: Path,
    *,
    duration_sec: float,
    width: int = 640,
    height: int = 360,
    fps: int = 24,
    variant: str = "reference",
    wav_path: Path | None = None,
) -> Path:
    ffmpeg = resolve_ffmpeg_binary()
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
    ]
    if wav_path is not None:
        cmd.extend(["-i", str(wav_path)])
    cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
    if wav_path is not None:
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(out_mp4))

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)  # noqa: S603
    assert proc.stdin is not None
    total_frames = int(round(duration_sec * fps))
    for i in range(total_frames):
        frame = _render_scene_frame(i, fps, width, height, variant=variant)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    stderr_bytes = proc.stderr.read() if proc.stderr else b""
    rc = proc.wait(timeout=30.0)
    assert rc == 0, f"FFmpeg raw encode failed: {stderr_bytes.decode('utf-8', 'ignore')}"
    return out_mp4


def _run_ffmpeg(args: list[str]) -> None:
    ffmpeg = resolve_ffmpeg_binary()
    proc = subprocess.run(  # noqa: S603
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30.0,
    )
    assert proc.returncode == 0, f"FFmpeg command failed: {proc.stderr}"


def _extract_visual_inputs(
    video_path: Path,
    work_dir: Path,
    *,
    video_id: str,
    interval_sec: float = 0.75,
    config: AugmentationConfig,
) -> tuple[list[FrameVisualInput], dict[str, object]]:
    safe_vid = f"bench_{video_id}_0001"
    artifacts_dir = work_dir / "artifacts"
    temp_dir = work_dir / f"tmp_{safe_vid}"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    temp_dir.mkdir(parents=True, exist_ok=True)
    result = extract_video_frames(
        source_path=video_path,
        video_id=safe_vid,
        artifacts_dir=artifacts_dir,
        temp_dir=temp_dir,
        extraction_mode=ExtractionMode.FIXED,
        profile=ProcessingProfile.BALANCED,
        interval_seconds=interval_sec,
    )
    inputs: list[FrameVisualInput] = []
    paths: list[tuple[str, Path]] = []
    for item in result.frames:
        fid = f"{video_id}_f{item.frame_index:04d}"
        frame_path = artifacts_dir / item.relative_path
        fp = compute_frame_fingerprint(fid, frame_path)
        inputs.append(
            FrameVisualInput(
                frame_id=fid,
                frame_index=item.frame_index,
                timestamp_sec=item.timestamp_sec,
                sha256_checksum=item.sha256_checksum,
                phash_hex=fp.phash_hex,
                dhash_hex=fp.dhash_hex,
                color_hist_blob=fp.color_hist_blob,
            )
        )
        paths.append((fid, frame_path))
    spatial = extract_frame_spatial_features(
        paths,
        allow_border_trim=config.enable_border_trim,
        allow_mirror=config.enable_mirror,
    )
    return inputs, dict(spatial)


def _interval_iou(
    pred_s: float, pred_e: float, gt_s: float, gt_e: float
) -> float:
    inter = max(0.0, min(pred_e, gt_e) - max(pred_s, gt_s))
    union = max(pred_e, gt_e) - min(pred_s, gt_s)
    if union <= 1e-6:
        return 0.0
    return inter / union


@dataclass(frozen=True)
class BenchmarkRow:
    case_name: str
    expected_positive: bool
    detected_positive: bool
    query_iou: float
    ref_iou: float
    indicators: list[str]
    speed_factor: float | None


@pytest.fixture(scope="module")
def benchmark_dataset(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("kakapo_m7_benchmarks")

    # Reference video: 18s rich asymmetric multi-scene video + harmonic audio
    ref_wav = _synth_wav(root / "ref.wav", _REF_CHORDS, duration_sec=18.0)
    ref_mp4 = _encode_synthetic_video(
        root / "ref_master.mp4", duration_sec=18.0, variant="reference", wav_path=ref_wav
    )

    # 2.0s unrelated intro clip (video only) to shift query timestamps relative to reference
    intro_mp4 = _encode_synthetic_video(
        root / "intro_2s.mp4", duration_sec=2.0, variant="unrelated", wav_path=None
    )

    def _build_shifted_transform(
        name: str,
        vf_expr: str,
        *,
        src_start: float = 3.0,
        src_dur: float = 12.0,
        out_fps: int = 24,
        out_size: tuple[int, int] = (640, 360),
    ) -> Path:
        excerpt = root / f"{name}_excerpt.mp4"
        _run_ffmpeg(
            [
                "-ss",
                str(src_start),
                "-t",
                str(src_dur),
                "-i",
                str(ref_mp4),
                "-vf",
                vf_expr,
                "-r",
                str(out_fps),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(excerpt),
            ]
        )
        # Scale intro to match output size/fps and concat [intro (2s) + transformed excerpt]
        intro_norm = root / f"{name}_intro.mp4"
        _run_ffmpeg(
            [
                "-i",
                str(intro_mp4),
                "-vf",
                f"scale={out_size[0]}:{out_size[1]},fps={out_fps}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(intro_norm),
            ]
        )
        out_path = root / f"{name}.mp4"
        _run_ffmpeg(
            [
                "-i",
                str(intro_norm),
                "-i",
                str(excerpt),
                "-filter_complex",
                "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                "-map",
                "[v]",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(out_path),
            ]
        )
        return out_path

    # 1. Exact copy
    exact_copy = root / "case_01_identical.mp4"
    exact_copy.write_bytes(ref_mp4.read_bytes())

    # 2. Resized 640x360 -> 320x180
    resized = _build_shifted_transform(
        "case_02_resized", "scale=320:180", out_size=(320, 180)
    )

    # 3. 20% center crop
    crop_center = _build_shifted_transform(
        "case_03_crop_center",
        "crop=iw*0.80:ih*0.80:(iw-iw*0.80)/2:(ih-ih*0.80)/2,scale=640:360",
    )

    # 4. 20% off-center crop
    crop_offcenter = _build_shifted_transform(
        "case_04_crop_offcenter",
        "crop=iw*0.80:ih*0.80:iw*0.16:ih*0.14,scale=640:360",
    )

    # 5. Horizontal mirror
    mirrored = _build_shifted_transform("case_05_mirrored", "hflip")

    # 6. Black letterbox + pillarbox borders
    letterbox = _build_shifted_transform(
        "case_06_letterbox", "scale=480:270,pad=640:360:80:45:black"
    )

    # 7. Brightness + contrast + hue + saturation color grading
    color_mod = _build_shifted_transform(
        "case_07_color_graded",
        "eq=brightness=0.14:contrast=1.28:saturation=1.45,hue=h=32",
    )

    # 8. Subtitle bar + opaque corner watermark
    sub_wm = _build_shifted_transform(
        "case_08_subtitles_watermark",
        (
            "drawbox=x=30:y=ih-68:w=iw-60:h=52:color=black@0.88:t=fill,"
            "drawbox=x=95:y=ih-54:w=420:h=22:color=yellow@0.95:t=fill,"
            "drawbox=x=iw-118:y=14:w=100:h=34:color=white@0.88:t=fill"
        ),
    )

    # 9. Slower speed 0.8x (10s ref[3..13] -> 12.5s query[2.0..14.5])
    speed_slow = _build_shifted_transform(
        "case_09_speed_08x",
        "setpts=PTS/0.8",
        src_start=3.0,
        src_dur=10.0,
    )

    # 10. Faster speed 1.25x (12s ref[3..15] -> 9.6s query[2.0..11.6])
    speed_fast = _build_shifted_transform(
        "case_10_speed_125x",
        "setpts=PTS/1.25",
        src_start=3.0,
        src_dur=12.0,
    )

    # 11. Different frame rate (24 fps -> 12 fps)
    diff_fps = _build_shifted_transform(
        "case_11_fps_12",
        "fps=12",
        out_fps=12,
    )

    # 12. Audio-only reuse (completely unrelated visuals + ref_audio[3..13] at query[2..12])
    unrel_2s_wav = _synth_wav(root / "unrel_2s.wav", _UNRELATED_CHORDS, duration_sec=2.0)
    ref_audio_10s = root / "ref_audio_3_13.wav"
    _run_ffmpeg(
        [
            "-ss",
            "3.0",
            "-t",
            "10.0",
            "-i",
            str(ref_wav),
            "-c:a",
            "pcm_s16le",
            str(ref_audio_10s),
        ]
    )
    mixed_audio_wav = root / "audio_only_query.wav"
    _run_ffmpeg(
        [
            "-i",
            str(unrel_2s_wav),
            "-i",
            str(ref_audio_10s),
            "-filter_complex",
            "[0:a][1:a]concat=n=2:v=0:a=1[a]",
            "-map",
            "[a]",
            "-c:a",
            "pcm_s16le",
            str(mixed_audio_wav),
        ]
    )
    audio_only_mp4 = _encode_synthetic_video(
        root / "case_12_audio_only.mp4",
        duration_sec=12.0,
        variant="unrelated",
        wav_path=mixed_audio_wav,
    )

    # 13. Negative control 1: same color palette, completely different geometry + different audio
    neg_wav1 = _synth_wav(root / "neg1.wav", _UNRELATED_CHORDS, duration_sec=12.0)
    neg_same_palette = _encode_synthetic_video(
        root / "case_13_neg_same_palette.mp4",
        duration_sec=12.0,
        variant="same_palette_different",
        wav_path=neg_wav1,
    )

    # 14. Negative control 2: completely unrelated video + audio
    neg_wav2 = _synth_wav(root / "neg2.wav", _UNRELATED_CHORDS[4:], duration_sec=12.0)
    neg_unrelated = _encode_synthetic_video(
        root / "case_14_neg_unrelated.mp4",
        duration_sec=12.0,
        variant="unrelated",
        wav_path=neg_wav2,
    )

    return {
        "root": root,
        "reference": ref_mp4,
        "identical": exact_copy,
        "resized": resized,
        "crop_center": crop_center,
        "crop_offcenter": crop_offcenter,
        "mirrored": mirrored,
        "letterbox": letterbox,
        "color_graded": color_mod,
        "subtitles_watermark": sub_wm,
        "speed_08x": speed_slow,
        "speed_125x": speed_fast,
        "fps_12": diff_fps,
        "audio_only": audio_only_mp4,
        "neg_same_palette": neg_same_palette,
        "neg_unrelated": neg_unrelated,
    }


def test_ground_truth_transformation_benchmarks(
    benchmark_dataset: dict[str, Path], tmp_path: Path
) -> None:
    """Measure precision, recall, FPR, FNR, transform tags & temporal IoU across 14 cases."""
    balanced_cfg = AugmentationConfig.for_profile(ProcessingProfile.BALANCED)
    ref_cfg = AugmentationConfig(enable_border_trim=False, enable_mirror=False, enable_crop=False)

    ref_inputs, ref_spatial = _extract_visual_inputs(
        benchmark_dataset["reference"],
        tmp_path,
        video_id="ref",
        interval_sec=0.75,
        config=ref_cfg,
    )

    # Ground-truth visual benchmark cases:
    # (case_key, query_res, gt_q_range, gt_r_range, required_indicator, speed_bounds)
    visual_cases: list[
        tuple[
            str,
            tuple[int, int],
            tuple[float, float] | None,
            tuple[float, float] | None,
            str | None,
            tuple[float, float] | None,
        ]
    ] = [
        ("identical", (640, 360), (0.0, 18.0), (0.0, 18.0), "exact_file", None),
        ("resized", (320, 180), (2.0, 14.0), (3.0, 15.0), "resized", None),
        ("crop_center", (640, 360), (2.0, 14.0), (3.0, 15.0), "cropped", None),
        ("crop_offcenter", (640, 360), (2.0, 14.0), (3.0, 15.0), "cropped", None),
        ("mirrored", (640, 360), (2.0, 14.0), (3.0, 15.0), "mirrored", None),
        ("letterbox", (640, 360), (2.0, 14.0), (3.0, 15.0), "border_trimmed", None),
        ("color_graded", (640, 360), (2.0, 14.0), (3.0, 15.0), "color_modified", None),
        ("subtitles_watermark", (640, 360), (2.0, 14.0), (3.0, 15.0), None, None),
        ("speed_08x", (640, 360), (2.0, 14.5), (3.0, 13.0), "speed_change", (0.65, 0.90)),
        ("speed_125x", (640, 360), (2.0, 11.6), (3.0, 15.0), "speed_change", (1.12, 1.40)),
        ("fps_12", (640, 360), (2.0, 14.0), (3.0, 15.0), None, None),
        ("audio_only", (640, 360), None, None, None, None),
        ("neg_same_palette", (640, 360), None, None, None, None),
        ("neg_unrelated", (640, 360), None, None, None, None),
    ]

    rows: list[BenchmarkRow] = []

    for case_key, q_res, gt_q, gt_r, req_indicator, speed_bounds in visual_cases:
        q_path = benchmark_dataset[case_key]
        q_inputs, q_spatial = _extract_visual_inputs(
            q_path,
            tmp_path,
            video_id=case_key,
            interval_sec=0.75,
            config=balanced_cfg,
        )
        exact_file = case_key == "identical"
        q_dur = 18.0 if exact_file else 14.5
        res = align_video_pair_temporally(
            query_frames=q_inputs,
            ref_frames=ref_inputs,
            query_duration_sec=q_dur,
            ref_duration_sec=18.0,
            query_resolution=q_res,
            ref_resolution=(640, 360),
            exact_file_match=exact_file,
            config=balanced_cfg,
            query_spatial=q_spatial,  # type: ignore[arg-type]
            ref_spatial=ref_spatial,  # type: ignore[arg-type]
        )

        expected_pos = gt_q is not None
        detected_pos = len(res.segments) > 0

        if expected_pos:
            assert detected_pos, f"False negative on visual benchmark case '{case_key}'"
            assert gt_q is not None and gt_r is not None
            best_seg = max(res.segments, key=lambda s: s.matched_duration_sec)
            q_iou = _interval_iou(best_seg.query_start_sec, best_seg.query_end_sec, *gt_q)
            r_iou = _interval_iou(best_seg.ref_start_sec, best_seg.ref_end_sec, *gt_r)
            assert q_iou >= 0.65, (
                f"Low query temporal IoU on '{case_key}': {q_iou:.3f} "
                f"(pred {best_seg.query_start_sec}-{best_seg.query_end_sec} vs gt {gt_q})"
            )
            assert r_iou >= 0.65, (
                f"Low ref temporal IoU on '{case_key}': {r_iou:.3f} "
                f"(pred {best_seg.ref_start_sec}-{best_seg.ref_end_sec} vs gt {gt_r})"
            )
            if req_indicator is not None:
                assert req_indicator in best_seg.transformation_indicators, (
                    f"Missing expected indicator '{req_indicator}' on '{case_key}': "
                    f"got {best_seg.transformation_indicators}"
                )
            if speed_bounds is not None:
                lo, hi = speed_bounds
                assert lo <= best_seg.estimated_speed_factor <= hi, (
                    f"Speed factor out of range on '{case_key}': {best_seg.estimated_speed_factor}"
                )
            rows.append(
                BenchmarkRow(
                    case_name=case_key,
                    expected_positive=True,
                    detected_positive=True,
                    query_iou=round(q_iou, 3),
                    ref_iou=round(r_iou, 3),
                    indicators=list(best_seg.transformation_indicators),
                    speed_factor=best_seg.estimated_speed_factor,
                )
            )
        else:
            assert not detected_pos, (
                f"False positive visual segment on negative/audio-only case '{case_key}': "
                f"{res.segments}"
            )
            rows.append(
                BenchmarkRow(
                    case_name=case_key,
                    expected_positive=False,
                    detected_positive=False,
                    query_iou=1.0,
                    ref_iou=1.0,
                    indicators=[],
                    speed_factor=None,
                )
            )

    # Audio-only benchmark verification + negative audio controls
    active_algo, fpcalc_bin = active_audio_algorithm()
    ref_norm_wav = tmp_path / "ref_norm.wav"
    extract_normalized_mono_wav(
        source_path=benchmark_dataset["reference"],
        output_wav_path=ref_norm_wav,
        stderr_log_path=tmp_path / "ref_norm.stderr.log",
    )
    ref_fp = fingerprint_normalized_wav(ref_norm_wav, fpcalc_bin=fpcalc_bin)
    ref_candidate = IndexedAudioCandidate(
        audio_asset_id="aud-ref",
        video_id="vid-ref",
        display_name="Ref Master",
        source_kind="video",
        sha256_checksum=compute_file_sha256(ref_norm_wav),
        algorithm=ref_fp.algorithm,
        duration_seconds=ref_fp.duration_seconds,
        raw_fingerprint_blob=ref_fp.raw_fingerprint_blob,
    )
    assert ref_fp.algorithm == active_algo

    # Case 12: Audio-only reuse MUST detect aligned audio segment [2..12] <-> [3..13]
    ao_norm_wav = tmp_path / "ao_norm.wav"
    extract_normalized_mono_wav(
        source_path=benchmark_dataset["audio_only"],
        output_wav_path=ao_norm_wav,
        stderr_log_path=tmp_path / "ao_norm.stderr.log",
    )
    ao_fp = fingerprint_normalized_wav(ao_norm_wav, fpcalc_bin=fpcalc_bin)
    ao_out = match_audio_against_candidates(
        query_algorithm=ao_fp.algorithm,
        query_duration_seconds=ao_fp.duration_seconds,
        query_sha256=compute_file_sha256(ao_norm_wav),
        query_raw_blob=ao_fp.raw_fingerprint_blob,
        candidates=[ref_candidate],
        min_segment_seconds=2.0,
    )
    assert len(ao_out.matches) == 1, "Audio-only reuse failed to match reference soundtrack"
    ao_seg = ao_out.matches[0].segments[0]
    ao_q_iou = _interval_iou(ao_seg.query_start_sec, ao_seg.query_end_sec, 2.0, 12.0)
    ao_r_iou = _interval_iou(ao_seg.ref_start_sec, ao_seg.ref_end_sec, 3.0, 13.0)
    assert ao_q_iou >= 0.65, f"Audio-only query IoU too low: {ao_q_iou:.3f}"
    assert ao_r_iou >= 0.65, f"Audio-only ref IoU too low: {ao_r_iou:.3f}"

    # Negative controls MUST produce 0 audio matches too
    for neg_key in ("neg_same_palette", "neg_unrelated"):
        neg_norm_wav = tmp_path / f"{neg_key}_norm.wav"
        extract_normalized_mono_wav(
            source_path=benchmark_dataset[neg_key],
            output_wav_path=neg_norm_wav,
            stderr_log_path=tmp_path / f"{neg_key}_norm.stderr.log",
        )
        neg_fp = fingerprint_normalized_wav(neg_norm_wav, fpcalc_bin=fpcalc_bin)
        neg_out = match_audio_against_candidates(
            query_algorithm=neg_fp.algorithm,
            query_duration_seconds=neg_fp.duration_seconds,
            query_sha256=compute_file_sha256(neg_norm_wav),
            query_raw_blob=neg_fp.raw_fingerprint_blob,
            candidates=[ref_candidate],
            min_segment_seconds=2.0,
        )
        assert len(neg_out.matches) == 0, f"False positive audio match on '{neg_key}'"

    # Compute overall confusion matrix & accuracy metrics
    tp = sum(1 for r in rows if r.expected_positive and r.detected_positive)
    fp = sum(1 for r in rows if not r.expected_positive and r.detected_positive)
    tn = sum(1 for r in rows if not r.expected_positive and not r.detected_positive)
    fn = sum(1 for r in rows if r.expected_positive and not r.detected_positive)
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    fpr = fp / max(1, fp + tn)
    fnr = fn / max(1, fn + tp)

    assert precision == 1.0
    assert recall == 1.0
    assert fpr == 0.0
    assert fnr == 0.0

    print("\n--- M7 Ground-Truth Transformation Benchmark Summary ---")
    for r in rows:
        print(
            f"{r.case_name:22s} | exp={str(r.expected_positive):5s} "
            f"| det={str(r.detected_positive):5s} "
            f"| q_iou={r.query_iou:.3f} | r_iou={r.ref_iou:.3f} "
            f"| spd={r.speed_factor if r.speed_factor is not None else '-':>5} "
            f"| tags={r.indicators}"
        )
    print(
        f"audio_only (audio)     | exp=True  | det=True  "
        f"| q_iou={ao_q_iou:.3f} | r_iou={ao_r_iou:.3f} | spd=-     | tags=['audio_match']"
    )
    print(
        f"Totals: TP={tp} FP={fp} TN={tn} FN={fn} "
        f"Precision={precision:.3f} Recall={recall:.3f} FPR={fpr:.3f} FNR={fnr:.3f}"
    )


def test_eco_profile_disables_heavy_query_augmentations_by_default() -> None:
    eco = AugmentationConfig.for_profile(ProcessingProfile.ECO)
    balanced = AugmentationConfig.for_profile(ProcessingProfile.BALANCED)
    perf = AugmentationConfig.for_profile(ProcessingProfile.PERFORMANCE)

    assert (
        eco.enable_border_trim,
        eco.enable_mirror,
        eco.enable_crop,
        eco.enable_crop_embedding,
    ) == (False, False, False, False)
    assert (
        balanced.enable_border_trim,
        balanced.enable_mirror,
        balanced.enable_crop,
        balanced.enable_crop_embedding,
    ) == (True, True, True, False)
    assert (
        perf.enable_border_trim,
        perf.enable_mirror,
        perf.enable_crop,
        perf.enable_crop_embedding,
    ) == (True, True, True, True)
