"""Offline perceptual frame fingerprinting: 64-bit DCT pHash, 64-bit dHash, and HSV histogram."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from kakapo_vg_engine.media.hashing import OperationCancelledError

PERCEPTUAL_ALGORITHM_VERSION = "perceptual-v1"
HSV_HIST_BINS: tuple[int, int, int] = (8, 4, 4)
HSV_HIST_DIM: int = HSV_HIST_BINS[0] * HSV_HIST_BINS[1] * HSV_HIST_BINS[2]  # 128 float32 = 512 B


@dataclass(frozen=True)
class ComputedFrameFingerprint:
    frame_id: str
    phash_hex: str
    dhash_hex: str
    color_hist_blob: bytes
    algorithm_version: str = PERCEPTUAL_ALGORITHM_VERSION


def _bits_to_hex64(bits: NDArray[np.bool_]) -> str:
    """Pack exactly 64 boolean bits (MSB first) into a 16-char lowercase hex string."""
    flat = bits.reshape(-1)
    if flat.size != 64:
        raise ValueError(f"Expected 64 bits for perceptual hash, got {flat.size}")
    value = 0
    for bit in flat:
        value = (value << 1) | int(bool(bit))
    return f"{value:016x}"


def compute_phash_hex(gray_image: NDArray[np.uint8]) -> str:
    """Compute a 64-bit 2D-DCT perceptual hash (pHash) from a grayscale image."""
    resized = cv2.resize(gray_image, (32, 32), interpolation=cv2.INTER_AREA)
    dct_matrix = cv2.dct(resized.astype(np.float32))
    low_freq = dct_matrix[:8, :8]
    ac_coeffs = low_freq.reshape(-1)[1:]  # exclude DC term [0, 0]
    median = float(np.median(ac_coeffs))
    bits = low_freq > median
    return _bits_to_hex64(bits)


def compute_dhash_hex(gray_image: NDArray[np.uint8]) -> str:
    """Compute a 64-bit horizontal difference hash (dHash) from a grayscale image."""
    resized = cv2.resize(gray_image, (9, 8), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    return _bits_to_hex64(diff)


def compute_hsv_histogram_blob(bgr_image: NDArray[np.uint8]) -> bytes:
    """Compute an L2-normalized 128-bin (8x4x4) 3D HSV color histogram as <f4 bytes."""
    hsv = cv2.cvtColor(bgr_image, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist(
        [hsv],
        [0, 1, 2],
        None,
        list(HSV_HIST_BINS),
        [0, 180, 0, 256, 0, 256],
    ).astype(np.float32)
    flat = hist.reshape(-1)
    norm = float(np.linalg.norm(flat))
    if norm > 1e-12:
        flat = flat / norm
    return np.ascontiguousarray(flat, dtype="<f4").tobytes()


def decode_hsv_histogram_blob(blob: bytes | None) -> NDArray[np.float32] | None:
    """Decode a stored <f4 HSV color histogram blob into a float32 vector."""
    if not blob or len(blob) != HSV_HIST_DIM * 4:
        return None
    vec = np.frombuffer(blob, dtype="<f4").astype(np.float32, copy=True)
    return vec


def compute_frame_fingerprint(frame_id: str, image_path: Path) -> ComputedFrameFingerprint:
    """Load an extracted frame image safely and compute pHash, dHash, and HSV histogram."""
    raw_bytes = np.fromfile(str(image_path), dtype=np.uint8)
    bgr = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        raise ValueError(f"Unable to decode frame image: {image_path.name}")
    bgr_u8 = np.asarray(bgr, dtype=np.uint8)
    gray_u8 = np.asarray(cv2.cvtColor(bgr_u8, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
    return ComputedFrameFingerprint(
        frame_id=frame_id,
        phash_hex=compute_phash_hex(gray_u8),
        dhash_hex=compute_dhash_hex(gray_u8),
        color_hist_blob=compute_hsv_histogram_blob(bgr_u8),
        algorithm_version=PERCEPTUAL_ALGORITHM_VERSION,
    )


def batch_compute_fingerprints(
    frame_entries: list[tuple[str, Path]],
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
) -> list[ComputedFrameFingerprint]:
    """Compute perceptual fingerprints sequentially across frames with cancellation support."""
    total = len(frame_entries)
    results: list[ComputedFrameFingerprint] = []
    for idx, (frame_id, image_path) in enumerate(frame_entries):
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Perceptual fingerprinting cancelled by user.")
        results.append(compute_frame_fingerprint(frame_id, image_path))
        if progress_callback is not None and total > 0:
            progress_callback(((idx + 1) / total) * 100.0)
    return results


def hamming_distance_hex(hex_a: str, hex_b: str) -> int:
    """Return exact Hamming bit distance (0..64) between two 64-bit hex hashes."""
    val_a = int(hex_a, 16)
    val_b = int(hex_b, 16)
    return (val_a ^ val_b).bit_count()


def phash_similarity(hex_a: str, hex_b: str) -> float:
    return max(0.0, 1.0 - (hamming_distance_hex(hex_a, hex_b) / 64.0))


def dhash_similarity(hex_a: str, hex_b: str) -> float:
    return max(0.0, 1.0 - (hamming_distance_hex(hex_a, hex_b) / 64.0))


def histogram_cosine_similarity(blob_a: bytes | None, blob_b: bytes | None) -> float | None:
    vec_a = decode_hsv_histogram_blob(blob_a)
    vec_b = decode_hsv_histogram_blob(blob_b)
    if vec_a is None or vec_b is None:
        return None
    score = float(np.dot(vec_a, vec_b))
    return max(0.0, min(1.0, score))


def pairwise_hamming_matrix(hashes_a: list[str], hashes_b: list[str]) -> NDArray[np.uint8]:
    """Vectorized (M, N) Hamming distance matrix for lists of 64-bit hex hashes."""
    m = len(hashes_a)
    n = len(hashes_b)
    if m == 0 or n == 0:
        return np.zeros((m, n), dtype=np.uint8)

    arr_a = np.array([int(h, 16) for h in hashes_a], dtype=np.uint64)
    arr_b = np.array([int(h, 16) for h in hashes_b], dtype=np.uint64)
    xor_mat = np.bitwise_xor(arr_a[:, None], arr_b[None, :])
    # View each uint64 as 8 uint8 bytes and unpack bits -> exact popcount without Python loops
    byte_view = xor_mat.view(np.uint8).reshape(m, n, 8)
    bit_counts = np.unpackbits(byte_view, axis=-1).sum(axis=-1, dtype=np.uint8)
    return bit_counts
