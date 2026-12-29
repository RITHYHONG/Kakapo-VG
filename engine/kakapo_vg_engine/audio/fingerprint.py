"""Dual-engine offline audio fingerprinting: Chromaprint (fpcalc) primary + PCM chroma fallback."""

from __future__ import annotations

import functools
import math
import shutil
import subprocess
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from kakapo_vg_engine.audio.extractor import (
    NORMALIZED_CHANNELS,
    NORMALIZED_SAMPLE_RATE,
    AudioProcessingError,
)
from kakapo_vg_engine.media.hashing import OperationCancelledError

AUDIO_SAMPLE_RATE = NORMALIZED_SAMPLE_RATE  # 11,025 Hz
AUDIO_CHANNELS = NORMALIZED_CHANNELS  # Mono
SUBFP_WINDOW_SAMPLES = 4096
SUBFP_STEP_SAMPLES = 1365
SUBFP_PATCH_FRAMES = 16
SUBFP_STEP_SECONDS = SUBFP_STEP_SAMPLES / float(AUDIO_SAMPLE_RATE)
PATCH_SPAN_SECONDS = (
    SUBFP_WINDOW_SAMPLES + (SUBFP_PATCH_FRAMES - 1) * SUBFP_STEP_SAMPLES
) / float(AUDIO_SAMPLE_RATE)

ALGO_CHROMAPRINT_FPCALC = "chromaprint_fpcalc_v2"
ALGO_CHROMA_SUBFP_V1 = "chroma_subfp_v1"

# Minimum number of PCM samples needed for one 16-frame classifier patch (~2.23 s at 11,025 Hz)
_MIN_SAMPLES_REQUIRED = SUBFP_WINDOW_SAMPLES + (SUBFP_PATCH_FRAMES - 1) * SUBFP_STEP_SAMPLES

# RMS threshold below which a 4096-sample frame is considered effectively silent
_SILENCE_RMS_THRESHOLD = 1.5e-3


@dataclass(frozen=True)
class ComputedAudioFingerprint:
    algorithm: str
    duration_seconds: float
    subfingerprint_count: int
    raw_fingerprint_blob: bytes
    encoded_fingerprint: str | None = None


def resolve_fpcalc_binary(fpcalc_bin: str | None = None) -> str | None:
    """Locate the Chromaprint fpcalc binary when available on the host system."""
    if fpcalc_bin:
        return fpcalc_bin if Path(fpcalc_bin).is_file() else shutil.which(fpcalc_bin)
    return shutil.which("fpcalc")


def active_audio_algorithm(fpcalc_bin: str | None = None) -> tuple[str, str | None]:
    """Return the active local audio fingerprinting algorithm and resolved fpcalc path."""
    resolved = resolve_fpcalc_binary(fpcalc_bin)
    if resolved:
        return ALGO_CHROMAPRINT_FPCALC, resolved
    return ALGO_CHROMA_SUBFP_V1, None


def decode_raw_fingerprint_blob(blob: bytes) -> NDArray[np.uint32]:
    """Decode packed little-endian uint32 sub-fingerprints from SQLite BLOB storage."""
    if not blob:
        return np.empty(0, dtype=np.uint32)
    if len(blob) % 4 != 0:
        raise AudioProcessingError(
            "CORRUPT_AUDIO_FINGERPRINT",
            "Persisted raw audio fingerprint blob length is not a multiple of 4 bytes.",
            retryable=False,
        )
    return np.frombuffer(blob, dtype="<u4").copy()


def _compute_silent_patch_mask(wav_path: Path, target_len: int) -> NDArray[np.bool_]:
    """Return a boolean mask marking sub-fingerprint steps dominated by silence."""
    if target_len <= 0:
        return np.empty(0, dtype=bool)
    try:
        with wave.open(str(wav_path), "rb") as wf:
            if (
                wf.getframerate() != AUDIO_SAMPLE_RATE
                or wf.getnchannels() != AUDIO_CHANNELS
                or wf.getsampwidth() != 2
            ):
                return np.zeros(target_len, dtype=bool)
            n_samples = wf.getnframes()
            raw_pcm = wf.readframes(n_samples)
    except (wave.Error, OSError):
        return np.zeros(target_len, dtype=bool)

    if n_samples < _MIN_SAMPLES_REQUIRED:
        return np.zeros(target_len, dtype=bool)

    samples = np.frombuffer(raw_pcm, dtype="<i2").astype(np.float32) / 32768.0
    total_frames = 1 + (n_samples - SUBFP_WINDOW_SAMPLES) // SUBFP_STEP_SAMPLES
    if total_frames < SUBFP_PATCH_FRAMES:
        return np.zeros(target_len, dtype=bool)

    silent_frames = np.zeros(total_frames, dtype=bool)
    chunk_size = 512
    for start in range(0, total_frames, chunk_size):
        end = min(total_frames, start + chunk_size)
        idx_base = (np.arange(start, end, dtype=np.int64) * SUBFP_STEP_SAMPLES)[:, None]
        offsets = np.arange(SUBFP_WINDOW_SAMPLES, dtype=np.int64)[None, :]
        windowed = samples[idx_base + offsets]
        rms = np.sqrt(np.mean(windowed * windowed, axis=1))
        silent_frames[start:end] = rms < _SILENCE_RMS_THRESHOLD

    silent_prefix = np.concatenate(([0], np.cumsum(silent_frames, dtype=np.int32)))
    silent_counts = silent_prefix[SUBFP_PATCH_FRAMES:] - silent_prefix[:-SUBFP_PATCH_FRAMES]
    patch_silent: NDArray[np.bool_] = np.asarray(silent_counts >= 12, dtype=bool)

    mask = np.zeros(target_len, dtype=bool)
    limit = min(target_len, int(patch_silent.size))
    mask[:limit] = patch_silent[:limit]
    return mask


def _parse_fpcalc_raw_output(stdout_str: str) -> tuple[float, list[int]]:
    """Parse universal fpcalc plain text output (DURATION=... / FINGERPRINT=a,b,c)."""
    duration_val = 0.0
    raw_ints: list[int] = []
    for raw_line in stdout_str.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("DURATION="):
            val_str = line.split("=", 1)[1].strip()
            try:
                duration_val = float(val_str)
            except ValueError:
                duration_val = 0.0
        elif line.startswith("FINGERPRINT="):
            fp_str = line.split("=", 1)[1].strip()
            if fp_str:
                for token in fp_str.split(","):
                    tok = token.strip()
                    if not tok:
                        continue
                    try:
                        raw_ints.append(int(tok) & 0xFFFFFFFF)
                    except ValueError as exc:
                        raise AudioProcessingError(
                            "FPCALC_INVALID_OUTPUT",
                            "Chromaprint fpcalc returned a non-integer raw sub-fingerprint.",
                            retryable=False,
                        ) from exc
    return duration_val, raw_ints


def _wav_duration_seconds(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate > 0 and frames > 0:
                return round(frames / float(rate), 3)
    except (wave.Error, OSError):
        pass
    return 0.0


def _fingerprint_with_fpcalc(
    wav_path: Path,
    *,
    fpcalc_path: str,
    cancel_check: Callable[[], bool] | None = None,
    timeout_sec: float = 300.0,
) -> ComputedAudioFingerprint:
    """Run Chromaprint fpcalc safely on our engine-controlled temp WAV path."""
    # Omit -json and -algorithm 2 (algorithm 2 is the universal default) so fpcalc v1.1..v1.6+ work
    cmd = [
        fpcalc_path,
        "-raw",
        "-length",
        "0",
        str(wav_path.resolve()),
    ]
    start_mono = time.monotonic()

    try:
        proc = subprocess.Popen(  # noqa: S603
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise AudioProcessingError(
            "FPCALC_EXECUTION_ERROR",
            "Failed to launch Chromaprint fpcalc locally.",
            retryable=True,
        ) from exc

    while proc.poll() is None:
        if cancel_check is not None and cancel_check():
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5.0)
            raise OperationCancelledError("Audio fingerprinting cancelled by user.")

        if time.monotonic() - start_mono > timeout_sec:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5.0)
            raise AudioProcessingError(
                "FPCALC_TIMEOUT",
                "Chromaprint fpcalc exceeded the local processing timeout.",
                retryable=True,
            )
        time.sleep(0.05)

    stdout_str, stderr_str = proc.communicate()
    if proc.returncode != 0:
        raise AudioProcessingError(
            "FPCALC_FAILED",
            "Chromaprint fpcalc could not generate a fingerprint for this audio track.",
            retryable=False,
            details={"exit_code": proc.returncode, "stderr_tail": (stderr_str or "")[-256:]},
        )

    parsed_dur, raw_list = _parse_fpcalc_raw_output(stdout_str or "")
    if not raw_list:
        raise AudioProcessingError(
            "AUDIO_TOO_SHORT",
            "Audio stream is too short (under ~2.5 seconds) to generate a Chromaprint fingerprint.",
            retryable=False,
        )

    subfps = np.asarray(raw_list, dtype="<u4")
    # Zero out patches dominated by silence so silent intros/tracks never collide on bias hashes
    silent_mask = _compute_silent_patch_mask(wav_path, int(subfps.size))
    if np.any(silent_mask):
        subfps[silent_mask] = np.uint32(0)

    duration_val = _wav_duration_seconds(wav_path) or parsed_dur
    if duration_val <= 0.0:
        duration_val = round(len(subfps) * SUBFP_STEP_SECONDS + PATCH_SPAN_SECONDS, 3)

    return ComputedAudioFingerprint(
        algorithm=ALGO_CHROMAPRINT_FPCALC,
        duration_seconds=round(duration_val, 3),
        subfingerprint_count=int(subfps.size),
        raw_fingerprint_blob=subfps.tobytes(),
        encoded_fingerprint=None,
    )


@functools.lru_cache(maxsize=1)
def _build_chroma_filterbank() -> NDArray[np.float32]:
    """Precompute a 2049x12 musical chroma filterbank mapping 28..3520 Hz onto 12 pitch classes."""
    n_bins = SUBFP_WINDOW_SAMPLES // 2 + 1
    freqs = np.fft.rfftfreq(SUBFP_WINDOW_SAMPLES, d=1.0 / float(AUDIO_SAMPLE_RATE))
    bank = np.zeros((n_bins, 12), dtype=np.float32)

    for idx, freq in enumerate(freqs):
        if freq < 28.0 or freq > 3520.0:
            continue
        midi = 12.0 * math.log2(float(freq) / 440.0) + 69.0
        chroma_pos = midi % 12.0
        lo = int(math.floor(chroma_pos)) % 12
        hi = (lo + 1) % 12
        frac = chroma_pos - math.floor(chroma_pos)
        bank[idx, lo] += float(1.0 - frac)
        bank[idx, hi] += float(frac)

    # Normalize each pitch class column so bass & treble bins contribute evenly
    col_sums = bank.sum(axis=0, keepdims=True)
    bank = np.divide(bank, np.maximum(col_sums, 1e-6))
    return bank


# 16 deterministic 2D time-frequency contrast filters over (16 time frames x 12 chroma bands).
# Each entry is (t_a_slice, c_a_indices, t_b_slice, c_b_indices).
_CHROMA_FILTERS: tuple[tuple[slice, tuple[int, ...], slice, tuple[int, ...]], ...] = (
    # Spectral pitch-class contrasts across full 16-frame window
    (slice(0, 16), (0, 1, 2), slice(0, 16), (3, 4, 5)),
    (slice(0, 16), (6, 7, 8), slice(0, 16), (9, 10, 11)),
    (slice(0, 16), (0, 1, 2, 3, 4, 5), slice(0, 16), (6, 7, 8, 9, 10, 11)),
    (slice(0, 16), (0, 2, 4, 6, 8, 10), slice(0, 16), (1, 3, 5, 7, 9, 11)),
    (slice(0, 16), (2, 3, 4, 5, 6, 7), slice(0, 16), (8, 9, 10, 11, 0, 1)),
    (slice(0, 16), (4, 5, 6, 7, 8, 9), slice(0, 16), (10, 11, 0, 1, 2, 3)),
    # Temporal energy transitions (first 8 frames vs last 8 frames) across 6 chroma pairs
    (slice(0, 8), (0, 1), slice(8, 16), (0, 1)),
    (slice(0, 8), (2, 3), slice(8, 16), (2, 3)),
    (slice(0, 8), (4, 5), slice(8, 16), (4, 5)),
    (slice(0, 8), (6, 7), slice(8, 16), (6, 7)),
    (slice(0, 8), (8, 9), slice(8, 16), (8, 9)),
    (slice(0, 8), (10, 11), slice(8, 16), (10, 11)),
    # Fine temporal & spectral checkerboard contrasts
    (slice(0, 4), (0, 1, 2, 3, 4, 5), slice(4, 8), (0, 1, 2, 3, 4, 5)),
    (slice(8, 12), (6, 7, 8, 9, 10, 11), slice(12, 16), (6, 7, 8, 9, 10, 11)),
    (slice(0, 8), (0, 3, 6, 9), slice(8, 16), (1, 4, 7, 10)),
    (slice(0, 8), (2, 5, 8, 11), slice(8, 16), (0, 3, 6, 9)),
)

# 2-bit Gray code quantization thresholds on normalized contrast in [-1, 1]
_GRAY_LOW_THRESHOLD = -0.10
_GRAY_HIGH_THRESHOLD = 0.10


def _fingerprint_with_chroma_subfp_v1(
    wav_path: Path,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> ComputedAudioFingerprint:
    """Compute pure-NumPy 32-bit chromagram sub-fingerprints from 11,025 Hz mono PCM WAV."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate()
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            n_samples = wf.getnframes()
            raw_pcm = wf.readframes(n_samples)
    except (wave.Error, OSError) as exc:
        raise AudioProcessingError(
            "INVALID_NORMALIZED_WAV",
            "Unable to read normalized mono PCM WAV for fingerprinting.",
            retryable=True,
        ) from exc

    if rate != AUDIO_SAMPLE_RATE or channels != AUDIO_CHANNELS or sample_width != 2:
        raise AudioProcessingError(
            "INVALID_NORMALIZED_WAV",
            "Fallback fingerprinter requires 11,025 Hz mono 16-bit PCM WAV.",
            retryable=False,
        )

    duration_seconds = round(n_samples / float(rate), 3)
    if n_samples < _MIN_SAMPLES_REQUIRED:
        raise AudioProcessingError(
            "AUDIO_TOO_SHORT",
            "Audio stream is too short (under ~2.3 seconds) to generate an acoustic fingerprint.",
            retryable=False,
        )

    samples = np.frombuffer(raw_pcm, dtype="<i2").astype(np.float32) / 32768.0
    total_frames = 1 + (n_samples - SUBFP_WINDOW_SAMPLES) // SUBFP_STEP_SAMPLES
    if total_frames < SUBFP_PATCH_FRAMES:
        raise AudioProcessingError(
            "AUDIO_TOO_SHORT",
            "Audio stream is too short to compute chromagram sub-fingerprints.",
            retryable=False,
        )

    hann = np.hanning(SUBFP_WINDOW_SAMPLES).astype(np.float32)
    filterbank = _build_chroma_filterbank()

    chroma_frames = np.zeros((total_frames, 12), dtype=np.float32)
    silent_frames = np.zeros(total_frames, dtype=bool)

    chunk_size = 512
    for start in range(0, total_frames, chunk_size):
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Audio fingerprinting cancelled by user.")

        end = min(total_frames, start + chunk_size)
        count = end - start
        idx_base = (np.arange(start, end, dtype=np.int64) * SUBFP_STEP_SAMPLES)[:, None]
        offsets = np.arange(SUBFP_WINDOW_SAMPLES, dtype=np.int64)[None, :]
        windowed = samples[idx_base + offsets]

        rms = np.sqrt(np.mean(windowed * windowed, axis=1))
        silent_frames[start:end] = rms < _SILENCE_RMS_THRESHOLD

        spectrum = np.fft.rfft(windowed * hann[None, :], axis=1)
        power = (spectrum.real * spectrum.real + spectrum.imag * spectrum.imag).astype(np.float32)
        chroma = power @ filterbank  # (count, 12)
        norms = np.linalg.norm(chroma, axis=1, keepdims=True)
        chroma = np.divide(chroma, np.maximum(norms, 1e-8))
        chroma_frames[start:end] = chroma
        if count == 0:
            break

    # 3-frame temporal smoothing to stabilize against lossy codec framing jitter
    if total_frames >= 3:
        smoothed = chroma_frames.copy()
        smoothed[1:-1] = (
            0.25 * chroma_frames[:-2] + 0.50 * chroma_frames[1:-1] + 0.25 * chroma_frames[2:]
        )
        chroma_frames = smoothed

    n_subfps = total_frames - SUBFP_PATCH_FRAMES + 1
    subfps = np.zeros(n_subfps, dtype="<u4")

    # Build sliding patches via strided view: (n_subfps, 16, 12)
    s0, s1 = chroma_frames.strides
    patches = np.lib.stride_tricks.as_strided(
        chroma_frames,
        shape=(n_subfps, SUBFP_PATCH_FRAMES, 12),
        strides=(s0, s0, s1),
    )

    for bit_pair_idx, (t_a, c_a, t_b, c_b) in enumerate(_CHROMA_FILTERS):
        energy_a = patches[:, t_a, :][:, :, c_a].mean(axis=(1, 2))
        energy_b = patches[:, t_b, :][:, :, c_b].mean(axis=(1, 2))
        contrast = (energy_a - energy_b) / (energy_a + energy_b + 1e-6)

        # 2-bit Gray code: 00 (< -t), 01 (-t..0), 11 (0..+t), 10 (>= +t)
        gray = np.zeros(n_subfps, dtype=np.uint32)
        gray[(contrast >= _GRAY_LOW_THRESHOLD) & (contrast < 0.0)] = 1
        gray[(contrast >= 0.0) & (contrast < _GRAY_HIGH_THRESHOLD)] = 3
        gray[contrast >= _GRAY_HIGH_THRESHOLD] = 2
        subfps |= gray << np.uint32(2 * bit_pair_idx)

    # Zero out patches dominated by silence so silent intros/gaps never match across clips
    silent_prefix = np.concatenate(([0], np.cumsum(silent_frames, dtype=np.int32)))
    silent_counts = silent_prefix[SUBFP_PATCH_FRAMES:] - silent_prefix[:-SUBFP_PATCH_FRAMES]
    subfps[silent_counts >= 12] = np.uint32(0)

    return ComputedAudioFingerprint(
        algorithm=ALGO_CHROMA_SUBFP_V1,
        duration_seconds=duration_seconds,
        subfingerprint_count=int(subfps.size),
        raw_fingerprint_blob=subfps.tobytes(),
        encoded_fingerprint=None,
    )


def _parse_fpcalc_encoded_output(stdout_str: str) -> tuple[float, str]:
    """Parse compressed fpcalc plain text output (DURATION=... / FINGERPRINT=<base64>)."""
    duration_val = 0.0
    encoded_fp = ""
    for raw_line in stdout_str.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("DURATION="):
            val_str = line.split("=", 1)[1].strip()
            try:
                duration_val = float(val_str)
            except ValueError:
                duration_val = 0.0
        elif line.startswith("FINGERPRINT="):
            encoded_fp = line.split("=", 1)[1].strip()
    return duration_val, encoded_fp


def compute_encoded_chromaprint_from_wav(
    wav_path: Path,
    *,
    fpcalc_bin: str | None = None,
    max_length_sec: int = 120,
    timeout_sec: float = 120.0,
) -> tuple[float, str]:
    """Compute a compressed Chromaprint string via fpcalc strictly on demand (for AcoustID v2)."""
    resolved = resolve_fpcalc_binary(fpcalc_bin)
    if not resolved:
        raise AudioProcessingError(
            "FPCALC_REQUIRED_FOR_ACOUSTID",
            "AcoustID lookup requires the local Chromaprint fpcalc binary. Offline audio "
            "matching continues using the built-in PCM chromagram fallback.",
            retryable=False,
        )

    bounded_len = max(10, min(600, int(max_length_sec)))
    cmd = [resolved, "-length", str(bounded_len), str(wav_path.resolve())]
    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioProcessingError(
            "FPCALC_TIMEOUT",
            "Chromaprint fpcalc timed out while generating compressed fingerprint.",
            retryable=True,
        ) from exc
    except OSError as exc:
        raise AudioProcessingError(
            "FPCALC_EXECUTION_ERROR",
            "Failed to launch Chromaprint fpcalc locally.",
            retryable=True,
        ) from exc

    if proc.returncode != 0:
        raise AudioProcessingError(
            "FPCALC_FAILED",
            "Chromaprint fpcalc could not generate a compressed fingerprint for this audio track.",
            retryable=False,
        )

    parsed_dur, encoded_fp = _parse_fpcalc_encoded_output(proc.stdout or "")
    if not encoded_fp:
        raise AudioProcessingError(
            "AUDIO_TOO_SHORT",
            "Audio stream is too short to generate a compressed Chromaprint fingerprint.",
            retryable=False,
        )

    duration_val = _wav_duration_seconds(wav_path) or parsed_dur
    return round(max(1.0, duration_val), 3), encoded_fp


def fingerprint_normalized_wav(
    wav_path: Path,
    *,
    fpcalc_bin: str | None = None,
    force_algorithm: str | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> ComputedAudioFingerprint:
    """Fingerprint a normalized 11,025 Hz mono WAV using fpcalc primary or PCM chroma fallback."""
    if force_algorithm == ALGO_CHROMA_SUBFP_V1:
        return _fingerprint_with_chroma_subfp_v1(wav_path, cancel_check=cancel_check)

    resolved_fpcalc = resolve_fpcalc_binary(fpcalc_bin)
    if force_algorithm == ALGO_CHROMAPRINT_FPCALC:
        if not resolved_fpcalc:
            raise AudioProcessingError(
                "FPCALC_NOT_FOUND",
                "Chromaprint fpcalc binary was explicitly requested but is not installed.",
                retryable=False,
            )
        return _fingerprint_with_fpcalc(
            wav_path, fpcalc_path=resolved_fpcalc, cancel_check=cancel_check
        )

    if resolved_fpcalc:
        return _fingerprint_with_fpcalc(
            wav_path, fpcalc_path=resolved_fpcalc, cancel_check=cancel_check
        )
    return _fingerprint_with_chroma_subfp_v1(wav_path, cancel_check=cancel_check)
