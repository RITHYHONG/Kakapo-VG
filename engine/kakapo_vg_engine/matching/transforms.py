"""Query-time visual transformation robustness: border trimming, mirroring & multi-scale ZNCC."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from kakapo_vg_engine.contracts.schemas import ProcessingProfile
from kakapo_vg_engine.media.hashing import OperationCancelledError
from kakapo_vg_engine.vision.perceptual import compute_dhash_hex, compute_phash_hex

SPATIAL_THUMB_WIDTH = 64
SPATIAL_THUMB_HEIGHT = 36
_CROP_SCALES_Q_IN_R: tuple[float, ...] = (0.70, 0.78, 0.86)
_CROP_SCALES_R_IN_Q: tuple[float, ...] = (0.74, 0.84)
_MIN_TEXTURE_STD = 6.0


@dataclass(frozen=True)
class AugmentationConfig:
    """Profile-bounded query-time augmentation flags (reference index remains 1x size)."""

    enable_border_trim: bool
    enable_mirror: bool
    enable_crop: bool
    enable_crop_embedding: bool = False

    @classmethod
    def for_profile(
        cls,
        profile: ProcessingProfile,
        *,
        enable_mirror: bool | None = None,
        enable_crop: bool | None = None,
        enable_border_trim: bool | None = None,
    ) -> AugmentationConfig:
        if profile == ProcessingProfile.ECO:
            d_trim, d_mirror, d_crop, d_crop_emb = False, False, False, False
        elif profile == ProcessingProfile.PERFORMANCE:
            d_trim, d_mirror, d_crop, d_crop_emb = True, True, True, True
        else:
            d_trim, d_mirror, d_crop, d_crop_emb = True, True, True, False

        return cls(
            enable_border_trim=d_trim if enable_border_trim is None else bool(enable_border_trim),
            enable_mirror=d_mirror if enable_mirror is None else bool(enable_mirror),
            enable_crop=d_crop if enable_crop is None else bool(enable_crop),
            enable_crop_embedding=d_crop_emb
            and (d_crop if enable_crop is None else bool(enable_crop)),
        )


@dataclass(frozen=True)
class FrameSpatialData:
    """Lightweight in-memory spatial & augmented hash representation of a single keyframe."""

    frame_id: str
    gray64: NDArray[np.uint8]  # 36 x 64 uint8 grayscale (after optional border trim)
    gray64_mirrored: NDArray[np.uint8] | None
    border_trimmed: bool
    trimmed_phash_hex: str | None
    trimmed_dhash_hex: str | None
    mirrored_phash_hex: str | None
    mirrored_dhash_hex: str | None
    flat_norm_vec: NDArray[np.float32]  # Unit-normalized 16x9 zero-mean patch for fast BLAS filter
    flat_center_vec: NDArray[np.float32]  # Unit-normalized center 75% patch for crop pre-filter
    texture_std: float


@dataclass(frozen=True)
class SpatialPairMetrics:
    """Separated structural correlation & transformation signals for one candidate frame pair."""

    best_zncc: float
    full_zncc: float
    mirror_zncc: float
    crop_zncc: float
    is_mirrored: bool
    is_cropped: bool
    best_crop_scale: float


def _is_uniform_border_line(line: NDArray[np.uint8], ref_mean: float) -> bool:
    """Require genuine flat matte border line (tight std and constant luminance)."""
    if float(np.std(line)) > 4.5:
        return False
    mean_val = float(np.mean(line))
    return abs(mean_val - ref_mean) <= 4.5


def _scan_matte_bar_thickness(
    gray: NDArray[np.uint8], *, axis: int, from_end: bool, max_frac: float = 0.28
) -> tuple[int, float]:
    """Scan a uniform matte bar from one edge; returns (thickness_px, bar_mean)."""
    limit = int(gray.shape[axis] * max_frac)
    if limit < 4:
        return 0, 0.0

    def _slice_line(idx: int) -> NDArray[np.uint8]:
        return gray[idx, :] if axis == 0 else gray[:, idx]

    edge_idx = (gray.shape[axis] - 1) if from_end else 0
    edge_line = _slice_line(edge_idx)
    if float(np.std(edge_line)) > 4.5:
        return 0, 0.0
    ref_mean = float(np.mean(edge_line))
    # Restrict matte border luminance to classic dark letterbox or bright matte frames
    if not (ref_mean <= 24.0 or ref_mean >= 232.0):
        return 0, 0.0

    thickness = 0
    while thickness < limit:
        idx = (gray.shape[axis] - 1 - thickness) if from_end else thickness
        if not _is_uniform_border_line(_slice_line(idx), ref_mean):
            break
        thickness += 1

    if thickness < 4:
        return 0, ref_mean

    # Verify the entire candidate bar rectangle is genuinely flat AND has a content edge step
    if axis == 0:
        bar_rect = gray[gray.shape[0] - thickness :, :] if from_end else gray[:thickness, :]
        raw_inner = (gray.shape[0] - thickness - 2) if from_end else (thickness + 1)
        inner_idx = max(0, min(gray.shape[0] - 1, raw_inner))
        inner_line = gray[inner_idx, :]
    else:
        bar_rect = gray[:, gray.shape[1] - thickness :] if from_end else gray[:, :thickness]
        raw_inner = (gray.shape[1] - thickness - 2) if from_end else (thickness + 1)
        inner_idx = max(0, min(gray.shape[1] - 1, raw_inner))
        inner_line = gray[:, inner_idx]

    if float(np.std(bar_rect)) > 5.0:
        return 0, ref_mean
    # Ensure there is a real step from the matte bar into frame content
    if float(np.mean(np.abs(inner_line.astype(np.float32) - ref_mean))) < 8.0:
        return 0, ref_mean
    return thickness, ref_mean


def detect_and_trim_borders(bgr_image: NDArray[np.uint8]) -> tuple[NDArray[np.uint8], bool]:
    """Detect and strip symmetric matte letterbox/pillarbox bars without clipping real scenes."""
    if bgr_image.ndim != 3 or bgr_image.shape[0] < 32 or bgr_image.shape[1] < 32:
        return bgr_image, False

    gray = np.asarray(cv2.cvtColor(bgr_image, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
    h, w = gray.shape

    top_bar, top_mean = _scan_matte_bar_thickness(gray, axis=0, from_end=False)
    bot_bar, bot_mean = _scan_matte_bar_thickness(gray, axis=0, from_end=True)
    left_bar, left_mean = _scan_matte_bar_thickness(gray, axis=1, from_end=False)
    right_bar, right_mean = _scan_matte_bar_thickness(gray, axis=1, from_end=True)

    # Require opposing bars of similar luminance & balanced thickness to prevent clipping skies
    min_h_bar = max(4, int(round(h * 0.04)))
    has_letterbox = (
        top_bar >= min_h_bar
        and bot_bar >= min_h_bar
        and abs(top_mean - bot_mean) <= 12.0
        and abs(top_bar - bot_bar) <= max(8, int(round(h * 0.06)))
    )
    min_w_bar = max(4, int(round(w * 0.04)))
    has_pillarbox = (
        left_bar >= min_w_bar
        and right_bar >= min_w_bar
        and abs(left_mean - right_mean) <= 12.0
        and abs(left_bar - right_bar) <= max(8, int(round(w * 0.06)))
    )

    if not has_letterbox and not has_pillarbox:
        return bgr_image, False

    top = top_bar if has_letterbox else 0
    bottom = (h - bot_bar) if has_letterbox else h
    left = left_bar if has_pillarbox else 0
    right = (w - right_bar) if has_pillarbox else w

    kept_h_ratio = (bottom - top) / float(h)
    kept_w_ratio = (right - left) / float(w)
    if kept_h_ratio < 0.45 or kept_w_ratio < 0.45:
        return bgr_image, False

    trimmed = np.ascontiguousarray(bgr_image[top:bottom, left:right], dtype=np.uint8)
    trimmed_gray = np.asarray(cv2.cvtColor(trimmed, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
    if float(np.std(trimmed_gray)) < _MIN_TEXTURE_STD:
        return bgr_image, False
    return trimmed, True


def _zero_mean_unit_vec(gray: NDArray[np.uint8]) -> NDArray[np.float32]:
    small = cv2.resize(gray, (16, 9), interpolation=cv2.INTER_AREA).astype(np.float32).reshape(-1)
    small = small - float(np.mean(small))
    norm = float(np.linalg.norm(small))
    if norm > 1e-6:
        small = small / norm
    else:
        small.fill(0.0)
    return small


def extract_frame_spatial_features(
    frame_entries: list[tuple[str, Path]],
    *,
    allow_border_trim: bool,
    allow_mirror: bool,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, FrameSpatialData]:
    """Load extracted frame JPEGs safely and compute compact spatial + augmented descriptors."""
    results: dict[str, FrameSpatialData] = {}
    for frame_id, img_path in frame_entries:
        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Visual transformation extraction cancelled by user.")
        if not img_path.is_file():
            continue
        raw_bytes = np.fromfile(str(img_path), dtype=np.uint8)
        bgr = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR)
        if bgr is None or bgr.size == 0:
            continue
        bgr_u8 = np.asarray(bgr, dtype=np.uint8)

        was_trimmed = False
        working_bgr = bgr_u8
        if allow_border_trim:
            working_bgr, was_trimmed = detect_and_trim_borders(bgr_u8)

        gray_u8 = np.asarray(cv2.cvtColor(working_bgr, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
        gray64 = np.asarray(
            cv2.resize(
                gray_u8,
                (SPATIAL_THUMB_WIDTH, SPATIAL_THUMB_HEIGHT),
                interpolation=cv2.INTER_AREA,
            ),
            dtype=np.uint8,
        )
        texture_std = float(np.std(gray64))

        trimmed_phash = compute_phash_hex(gray_u8) if was_trimmed else None
        trimmed_dhash = compute_dhash_hex(gray_u8) if was_trimmed else None

        mirrored_gray64: NDArray[np.uint8] | None = None
        mirrored_phash: str | None = None
        mirrored_dhash: str | None = None
        if allow_mirror:
            flipped_u8 = np.asarray(cv2.flip(gray_u8, 1), dtype=np.uint8)
            mirrored_gray64 = np.asarray(cv2.flip(gray64, 1), dtype=np.uint8)
            mirrored_phash = compute_phash_hex(flipped_u8)
            mirrored_dhash = compute_dhash_hex(flipped_u8)

        # Center 75% patch for fast crop-tolerant BLAS pre-ranking
        gh, gw = gray_u8.shape
        cy0, cy1 = int(gh * 0.125), max(int(gh * 0.125) + 4, int(gh * 0.875))
        cx0, cx1 = int(gw * 0.125), max(int(gw * 0.125) + 4, int(gw * 0.875))
        center_gray = np.asarray(gray_u8[cy0:cy1, cx0:cx1], dtype=np.uint8)

        results[frame_id] = FrameSpatialData(
            frame_id=frame_id,
            gray64=gray64,
            gray64_mirrored=mirrored_gray64,
            border_trimmed=was_trimmed,
            trimmed_phash_hex=trimmed_phash,
            trimmed_dhash_hex=trimmed_dhash,
            mirrored_phash_hex=mirrored_phash,
            mirrored_dhash_hex=mirrored_dhash,
            flat_norm_vec=_zero_mean_unit_vec(gray64),
            flat_center_vec=_zero_mean_unit_vec(center_gray),
            texture_std=texture_std,
        )
    return results


def _zncc_same_size(img_a: NDArray[np.uint8], img_b: NDArray[np.uint8]) -> float:
    """Zero-mean normalized cross-correlation with middle-band subtitle/watermark resilience."""
    if float(np.std(img_a)) < _MIN_TEXTURE_STD or float(np.std(img_b)) < _MIN_TEXTURE_STD:
        return 0.0
    full_val = float(cv2.matchTemplate(img_b, img_a, cv2.TM_CCOEFF_NORMED)[0, 0])
    # Also inspect middle vertical band [10%..78%] to resist bottom subtitle strips & corner logos
    h = img_a.shape[0]
    y0 = max(0, int(round(h * 0.10)))
    y1 = min(h, int(round(h * 0.78)))
    mid_a = img_a[y0:y1, :]
    mid_b = img_b[y0:y1, :]
    mid_val = 0.0
    if float(np.std(mid_a)) >= _MIN_TEXTURE_STD and float(np.std(mid_b)) >= _MIN_TEXTURE_STD:
        mid_val = float(cv2.matchTemplate(mid_b, mid_a, cv2.TM_CCOEFF_NORMED)[0, 0])
    return max(0.0, min(1.0, max(full_val, 0.96 * mid_val)))


def _multiscale_crop_zncc(
    query_img: NDArray[np.uint8], ref_img: NDArray[np.uint8]
) -> tuple[float, float]:
    """Search query as a sub-crop inside ref (and ref inside query) via TM_CCOEFF_NORMED."""
    if float(np.std(query_img)) < _MIN_TEXTURE_STD or float(np.std(ref_img)) < _MIN_TEXTURE_STD:
        return 0.0, 1.0

    best_score = 0.0
    best_scale = 1.0
    h, w = ref_img.shape

    # Direction 1: query is a cropped region taken from reference (most common reuse case)
    for scale in _CROP_SCALES_Q_IN_R:
        tw = max(16, int(round(w * scale)))
        th = max(12, int(round(h * scale)))
        if tw >= w or th >= h:
            continue
        templ = cv2.resize(query_img, (tw, th), interpolation=cv2.INTER_AREA)
        if float(np.std(templ)) < _MIN_TEXTURE_STD:
            continue
        res = cv2.matchTemplate(ref_img, templ, cv2.TM_CCOEFF_NORMED)
        val = float(res.max())
        if val > best_score:
            best_score = val
            best_scale = scale

    # Direction 2: reference is a cropped subset appearing inside a wider query frame
    for scale in _CROP_SCALES_R_IN_Q:
        tw = max(16, int(round(w * scale)))
        th = max(12, int(round(h * scale)))
        if tw >= w or th >= h:
            continue
        templ = cv2.resize(ref_img, (tw, th), interpolation=cv2.INTER_AREA)
        if float(np.std(templ)) < _MIN_TEXTURE_STD:
            continue
        res = cv2.matchTemplate(query_img, templ, cv2.TM_CCOEFF_NORMED)
        val = float(res.max())
        if val > best_score:
            best_score = val
            best_scale = scale

    return max(0.0, min(1.0, best_score)), best_scale


def verify_spatial_pair(
    q_spatial: FrameSpatialData,
    r_spatial: FrameSpatialData,
    *,
    allow_mirror: bool,
    allow_crop: bool,
) -> SpatialPairMetrics:
    """Evaluate original, mirrored, and multi-scale cropped ZNCC between two keyframes."""
    if q_spatial.texture_std < _MIN_TEXTURE_STD or r_spatial.texture_std < _MIN_TEXTURE_STD:
        return SpatialPairMetrics(
            best_zncc=0.0,
            full_zncc=0.0,
            mirror_zncc=0.0,
            crop_zncc=0.0,
            is_mirrored=False,
            is_cropped=False,
            best_crop_scale=1.0,
        )

    full_zncc = _zncc_same_size(q_spatial.gray64, r_spatial.gray64)

    mirror_zncc = 0.0
    is_mirrored = False
    active_q_img = q_spatial.gray64
    best_non_crop = full_zncc

    if allow_mirror and q_spatial.gray64_mirrored is not None:
        mirror_zncc = _zncc_same_size(q_spatial.gray64_mirrored, r_spatial.gray64)
        if mirror_zncc >= 0.78 and mirror_zncc >= full_zncc + 0.10:
            is_mirrored = True
            active_q_img = q_spatial.gray64_mirrored
            best_non_crop = mirror_zncc

    crop_zncc = 0.0
    is_cropped = False
    best_scale = 1.0

    # Skip multi-scale crop search when full-frame already locks cleanly (>= 0.88)
    if allow_crop and best_non_crop < 0.88:
        crop_zncc, best_scale = _multiscale_crop_zncc(active_q_img, r_spatial.gray64)
        # Also test mirrored crop if non-mirrored didn't lock cleanly
        if allow_mirror and q_spatial.gray64_mirrored is not None and not is_mirrored:
            m_crop_zncc, m_scale = _multiscale_crop_zncc(
                q_spatial.gray64_mirrored, r_spatial.gray64
            )
            if m_crop_zncc >= 0.82 and m_crop_zncc >= max(crop_zncc, best_non_crop) + 0.08:
                crop_zncc = m_crop_zncc
                best_scale = m_scale
                is_mirrored = True

        if crop_zncc >= 0.82 and crop_zncc >= best_non_crop + 0.08:
            is_cropped = True

    best_zncc = max(best_non_crop, crop_zncc if is_cropped else 0.0)
    return SpatialPairMetrics(
        best_zncc=round(best_zncc, 4),
        full_zncc=round(full_zncc, 4),
        mirror_zncc=round(mirror_zncc, 4),
        crop_zncc=round(crop_zncc, 4),
        is_mirrored=is_mirrored,
        is_cropped=is_cropped,
        best_crop_scale=best_scale,
    )
