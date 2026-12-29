"""Temporal visual sequence alignment: RANSAC slope/offset voting & monotonic chain grouping."""

from __future__ import annotations

import statistics
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from kakapo_vg_engine.matching.transforms import (
    AugmentationConfig,
    FrameSpatialData,
    verify_spatial_pair,
)
from kakapo_vg_engine.vision.perceptual import decode_hsv_histogram_blob, pairwise_hamming_matrix
from kakapo_vg_engine.vision.similarity import FrameVisualInput

TEMPORAL_ALGORITHM_VERSION = "temporal-ransac-dtw-v1"

# Speed-change search bounds (supports 0.75x slow-motion through 1.5x fast-forward)
_MIN_SPEED_FACTOR = 0.65
_MAX_SPEED_FACTOR = 1.55
_MIN_LOCAL_STEP_RATIO = 0.50
_MAX_LOCAL_STEP_RATIO = 1.85

# Conservative correspondence & segment acceptance thresholds
_CLIP_MIN_COSINE = 0.82
_PHASH_MIN_SIM = 0.8125  # Hamming <= 12 / 64
_DHASH_MIN_SIM = 0.78125  # Hamming <= 14 / 64
_ZNCC_MIN_SIM = 0.78
_ZNCC_STRONG_SIM = 0.84
_MAX_SEGMENTS_PER_PAIR = 12


@dataclass(frozen=True)
class FrameCorrespondence:
    query_frame_id: str
    query_idx: int
    query_time_sec: float
    ref_frame_id: str
    ref_idx: int
    ref_time_sec: float
    score: float
    exact_frame: bool
    phash_similarity: float | None
    dhash_similarity: float | None
    color_hist_similarity: float | None
    clip_cosine: float | None
    zncc_similarity: float | None
    mirrored: bool
    cropped: bool
    border_trimmed: bool
    crop_scale: float = 1.0


@dataclass(frozen=True)
class AlignedVisualSegment:
    query_start_sec: float
    query_end_sec: float
    ref_start_sec: float
    ref_end_sec: float
    matched_duration_sec: float
    supporting_frame_count: int
    confidence_score: float
    estimated_speed_factor: float
    mean_alignment_residual_sec: float
    mean_phash_similarity: float | None
    mean_clip_cosine: float | None
    mean_zncc_similarity: float | None
    mean_color_hist_similarity: float | None
    transformation_indicators: list[str]
    correspondences: list[FrameCorrespondence]


@dataclass(frozen=True)
class TemporalAlignmentResult:
    segments: list[AlignedVisualSegment]
    total_correspondences: int
    best_visual_confidence: float | None
    total_matched_duration_sec: float


def _median_step(times: list[float]) -> float:
    if len(times) < 2:
        return 2.0
    diffs = [b - a for a, b in zip(times[:-1], times[1:], strict=True) if (b - a) > 0.05]
    if not diffs:
        return 2.0
    return float(statistics.median(diffs))


def _build_hist_matrix(
    frames: list[FrameVisualInput],
) -> tuple[NDArray[np.float32], NDArray[np.bool_]]:
    valid = np.zeros(len(frames), dtype=np.bool_)
    rows: list[NDArray[np.float32]] = []
    for idx, frame in enumerate(frames):
        vec = decode_hsv_histogram_blob(frame.color_hist_blob)
        if vec is not None:
            valid[idx] = True
            rows.append(vec)
        else:
            rows.append(np.zeros(128, dtype=np.float32))
    if not rows:
        return np.zeros((0, 128), dtype=np.float32), valid
    return np.stack(rows, axis=0), valid


def _fit_line_least_squares(
    pairs: list[FrameCorrespondence],
) -> tuple[float, float, float]:
    """Fit t_ref = slope * t_query + intercept and return (slope, intercept, mean_abs_residual)."""
    if len(pairs) < 2:
        p = pairs[0]
        return 1.0, p.ref_time_sec - p.query_time_sec, 0.0
    qs = np.array([p.query_time_sec for p in pairs], dtype=np.float64)
    rs = np.array([p.ref_time_sec for p in pairs], dtype=np.float64)
    q_span = float(qs[-1] - qs[0])
    if q_span < 0.25:
        offset = float(np.median(rs - qs))
        resid = float(np.mean(np.abs(rs - (qs + offset))))
        return 1.0, offset, resid

    q_mean = float(np.mean(qs))
    r_mean = float(np.mean(rs))
    denom = float(np.sum((qs - q_mean) ** 2))
    if denom <= 1e-9:
        slope = 1.0
    else:
        raw_slope = float(np.sum((qs - q_mean) * (rs - r_mean)) / denom)
        slope = max(_MIN_SPEED_FACTOR, min(_MAX_SPEED_FACTOR, raw_slope))
    intercept = r_mean - slope * q_mean
    residuals = np.abs(rs - (slope * qs + intercept))
    return float(slope), float(intercept), float(np.mean(residuals))


def _monotonic_dp_chain(
    candidates: list[FrameCorrespondence],
    *,
    max_q_gap: float,
    max_r_gap: float,
) -> list[list[FrameCorrespondence]]:
    """Extract highest-scoring strictly forward monotonic chain and split on large gaps."""
    if not candidates:
        return []
    ordered = sorted(candidates, key=lambda c: (c.query_time_sec, c.ref_time_sec, -c.score))
    n = len(ordered)
    dp = [c.score for c in ordered]
    parent = [-1] * n

    for i in range(n):
        ci = ordered[i]
        for j in range(i):
            cj = ordered[j]
            dq = ci.query_time_sec - cj.query_time_sec
            dr = ci.ref_time_sec - cj.ref_time_sec
            if dq <= 0.05 or dq > max_q_gap:
                continue
            if dr < -0.15 or dr > max_r_gap:
                continue
            if dq >= 0.6:
                ratio = max(0.0, dr) / dq
                if ratio < _MIN_LOCAL_STEP_RATIO or ratio > _MAX_LOCAL_STEP_RATIO:
                    continue
            cand_val = dp[j] + ci.score
            if cand_val > dp[i]:
                dp[i] = cand_val
                parent[i] = j

    best_end = int(np.argmax(dp))
    chain: list[FrameCorrespondence] = []
    cur = best_end
    while cur >= 0:
        chain.append(ordered[cur])
        cur = parent[cur]
    chain.reverse()

    # Split chain if any residual internal jump exceeds gap limits
    groups: list[list[FrameCorrespondence]] = []
    current_group: list[FrameCorrespondence] = [chain[0]]
    for item in chain[1:]:
        prev = current_group[-1]
        if (item.query_time_sec - prev.query_time_sec) > max_q_gap or (
            item.ref_time_sec - prev.ref_time_sec
        ) > max_r_gap:
            groups.append(current_group)
            current_group = [item]
        else:
            current_group.append(item)
    groups.append(current_group)
    return groups


def _union_duration(intervals: list[tuple[float, float]]) -> float:
    if not intervals:
        return 0.0
    ordered = sorted(intervals)
    total = 0.0
    cur_s, cur_e = ordered[0]
    for s, e in ordered[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += max(0.0, cur_e - cur_s)
            cur_s, cur_e = s, e
    total += max(0.0, cur_e - cur_s)
    return round(total, 2)


def build_visual_correspondences(
    *,
    query_frames: list[FrameVisualInput],
    ref_frames: list[FrameVisualInput],
    config: AugmentationConfig,
    query_spatial: dict[str, FrameSpatialData] | None = None,
    ref_spatial: dict[str, FrameSpatialData] | None = None,
    query_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
    query_mirror_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
    ref_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
    top_k_per_query_frame: int = 3,
) -> list[FrameCorrespondence]:
    """Compute top-K sparse frame correspondences across exact, AI, perceptual & ZNCC signals."""
    m = len(query_frames)
    n = len(ref_frames)
    if m == 0 or n == 0:
        return []

    q_spatial = query_spatial or {}
    r_spatial = ref_spatial or {}

    # 1. Exact frame SHA-256 lookup
    ref_by_sha: dict[str, list[int]] = {}
    for j, rf in enumerate(ref_frames):
        ref_by_sha.setdefault(rf.sha256_checksum, []).append(j)

    # 2. Vectorized pHash / dHash (original, border-trimmed, and mirrored query variants)
    ref_phash = [f.phash_hex or "" for f in ref_frames]
    ref_dhash = [f.dhash_hex or "" for f in ref_frames]
    ref_has_hash = all(bool(h) for h in ref_phash) and all(bool(h) for h in ref_dhash)

    q_phash_orig: list[str] = []
    q_dhash_orig: list[str] = []
    q_phash_mirror: list[str] = []
    q_dhash_mirror: list[str] = []
    q_border_trimmed: list[bool] = []
    q_has_hash = True
    q_has_mirror_hash = config.enable_mirror

    for qf in query_frames:
        sp = q_spatial.get(qf.frame_id)
        trimmed = bool(sp.border_trimmed) if sp is not None else False
        q_border_trimmed.append(trimmed)
        ph = (sp.trimmed_phash_hex if (sp and sp.trimmed_phash_hex) else qf.phash_hex) or ""
        dh = (sp.trimmed_dhash_hex if (sp and sp.trimmed_dhash_hex) else qf.dhash_hex) or ""
        if not ph or not dh:
            q_has_hash = False
        q_phash_orig.append(ph)
        q_dhash_orig.append(dh)

        mph = (sp.mirrored_phash_hex if sp else None) or ""
        mdh = (sp.mirrored_dhash_hex if sp else None) or ""
        if not mph or not mdh:
            q_has_mirror_hash = False
        q_phash_mirror.append(mph)
        q_dhash_mirror.append(mdh)

    phash_orig_sim: NDArray[np.float32] | None = None
    dhash_orig_sim: NDArray[np.float32] | None = None
    phash_mirror_sim: NDArray[np.float32] | None = None
    dhash_mirror_sim: NDArray[np.float32] | None = None

    if ref_has_hash and q_has_hash:
        phash_orig_sim = 1.0 - (
            pairwise_hamming_matrix(q_phash_orig, ref_phash).astype(np.float32) / 64.0
        )
        dhash_orig_sim = 1.0 - (
            pairwise_hamming_matrix(q_dhash_orig, ref_dhash).astype(np.float32) / 64.0
        )
        if q_has_mirror_hash:
            phash_mirror_sim = 1.0 - (
                pairwise_hamming_matrix(q_phash_mirror, ref_phash).astype(np.float32) / 64.0
            )
            dhash_mirror_sim = 1.0 - (
                pairwise_hamming_matrix(q_dhash_mirror, ref_dhash).astype(np.float32) / 64.0
            )

    # 3. Vectorized HSV histogram cosine similarity
    q_hist, q_hist_valid = _build_hist_matrix(query_frames)
    r_hist, r_hist_valid = _build_hist_matrix(ref_frames)
    hist_sim = np.clip(q_hist @ r_hist.T, 0.0, 1.0)
    hist_valid = q_hist_valid[:, None] & r_hist_valid[None, :]

    # 4. Vectorized ONNX CLIP / SigLIP embeddings (original + optional mirrored query)
    clip_orig_mat: NDArray[np.float32] | None = None
    clip_mirror_mat: NDArray[np.float32] | None = None
    q_emb_idx: dict[str, int] = {}
    q_m_emb_idx: dict[str, int] = {}
    r_emb_idx: dict[str, int] = {}

    if (
        query_embeddings is not None
        and ref_embeddings is not None
        and query_embeddings[1].size > 0
        and ref_embeddings[1].size > 0
        and query_embeddings[1].shape[1] == ref_embeddings[1].shape[1]
    ):
        q_emb_idx = {fid: idx for idx, fid in enumerate(query_embeddings[0])}
        r_emb_idx = {fid: idx for idx, fid in enumerate(ref_embeddings[0])}
        clip_orig_mat = np.clip(query_embeddings[1] @ ref_embeddings[1].T, -1.0, 1.0).astype(
            np.float32
        )
        if (
            config.enable_mirror
            and query_mirror_embeddings is not None
            and query_mirror_embeddings[1].size > 0
            and query_mirror_embeddings[1].shape[1] == ref_embeddings[1].shape[1]
        ):
            q_m_emb_idx = {fid: idx for idx, fid in enumerate(query_mirror_embeddings[0])}
            clip_mirror_mat = np.clip(
                query_mirror_embeddings[1] @ ref_embeddings[1].T, -1.0, 1.0
            ).astype(np.float32)

    # 5. Fast BLAS spatial pre-filter matrix (16x9 full + center-crop) for large videos
    spatial_prefilter: NDArray[np.float32] | None = None
    if q_spatial and r_spatial and (m * n) > 1600:
        q_full_vecs = np.stack(
            [
                q_spatial[f.frame_id].flat_norm_vec
                if f.frame_id in q_spatial
                else np.zeros(144, dtype=np.float32)
                for f in query_frames
            ],
            axis=0,
        )
        r_full_vecs = np.stack(
            [
                r_spatial[f.frame_id].flat_norm_vec
                if f.frame_id in r_spatial
                else np.zeros(144, dtype=np.float32)
                for f in ref_frames
            ],
            axis=0,
        )
        r_center_vecs = np.stack(
            [
                r_spatial[f.frame_id].flat_center_vec
                if f.frame_id in r_spatial
                else np.zeros(144, dtype=np.float32)
                for f in ref_frames
            ],
            axis=0,
        )
        spatial_prefilter = np.maximum(q_full_vecs @ r_full_vecs.T, q_full_vecs @ r_center_vecs.T)

    correspondences: list[FrameCorrespondence] = []

    for i, qf in enumerate(query_frames):
        sp_q = q_spatial.get(qf.frame_id)
        candidate_j_set: set[int] = set()

        # Always check exact frame SHA-256 hits
        for exact_j in ref_by_sha.get(qf.sha256_checksum, []):
            candidate_j_set.add(exact_j)

        # Add top candidates from CLIP embeddings (original & mirrored)
        if clip_orig_mat is not None and qf.frame_id in q_emb_idx:
            qi = q_emb_idx[qf.frame_id]
            row = clip_orig_mat[qi]
            top_embs = np.argsort(row)[::-1][: max(6, top_k_per_query_frame * 2)]
            for ti in top_embs.tolist():
                if float(row[ti]) >= 0.72:
                    # Map ref embedding index back to ref_frames index
                    fid = ref_embeddings[0][ti] if ref_embeddings is not None else ""
                    for j_idx, rf in enumerate(ref_frames):
                        if rf.frame_id == fid:
                            candidate_j_set.add(j_idx)
                            break

        if clip_mirror_mat is not None and qf.frame_id in q_m_emb_idx:
            qi = q_m_emb_idx[qf.frame_id]
            row = clip_mirror_mat[qi]
            top_embs = np.argsort(row)[::-1][:6]
            for ti in top_embs.tolist():
                if float(row[ti]) >= 0.72:
                    fid = ref_embeddings[0][ti] if ref_embeddings is not None else ""
                    for j_idx, rf in enumerate(ref_frames):
                        if rf.frame_id == fid:
                            candidate_j_set.add(j_idx)
                            break

        # Add top candidates from perceptual hashes (original & mirrored)
        if phash_orig_sim is not None and dhash_orig_sim is not None:
            comb = 0.55 * phash_orig_sim[i] + 0.45 * dhash_orig_sim[i]
            top_p = np.argsort(comb)[::-1][: max(6, top_k_per_query_frame * 2)]
            for j_idx in top_p.tolist():
                if (
                    float(phash_orig_sim[i, j_idx]) >= 0.72
                    or float(dhash_orig_sim[i, j_idx]) >= 0.72
                ):
                    candidate_j_set.add(int(j_idx))

        if phash_mirror_sim is not None and dhash_mirror_sim is not None:
            comb_m = 0.55 * phash_mirror_sim[i] + 0.45 * dhash_mirror_sim[i]
            top_m = np.argsort(comb_m)[::-1][:6]
            for j_idx in top_m.tolist():
                if (
                    float(phash_mirror_sim[i, j_idx]) >= 0.72
                    or float(dhash_mirror_sim[i, j_idx]) >= 0.72
                ):
                    candidate_j_set.add(int(j_idx))

        # Add spatial crop/ZNCC probes so heavily cropped/graded/subtitled clips enter alignment
        if sp_q is not None and r_spatial and (config.enable_crop or config.enable_mirror):
            if (m * n) <= 1600:
                candidate_j_set.update(range(n))
            elif spatial_prefilter is not None:
                top_sp = np.argsort(spatial_prefilter[i])[::-1][:12]
                candidate_j_set.update(int(j_idx) for j_idx in top_sp.tolist())

        frame_matches: list[FrameCorrespondence] = []
        for j in sorted(candidate_j_set):
            rf = ref_frames[j]
            is_exact = qf.sha256_checksum == rf.sha256_checksum

            p_orig = float(phash_orig_sim[i, j]) if phash_orig_sim is not None else None
            d_orig = float(dhash_orig_sim[i, j]) if dhash_orig_sim is not None else None
            p_mir = float(phash_mirror_sim[i, j]) if phash_mirror_sim is not None else None
            d_mir = float(dhash_mirror_sim[i, j]) if dhash_mirror_sim is not None else None
            h_val = float(hist_sim[i, j]) if bool(hist_valid[i, j]) else None

            clip_orig: float | None = None
            if clip_orig_mat is not None and qf.frame_id in q_emb_idx and rf.frame_id in r_emb_idx:
                clip_orig = float(clip_orig_mat[q_emb_idx[qf.frame_id], r_emb_idx[rf.frame_id]])

            clip_mir: float | None = None
            if (
                clip_mirror_mat is not None
                and qf.frame_id in q_m_emb_idx
                and rf.frame_id in r_emb_idx
            ):
                clip_mir = float(clip_mirror_mat[q_m_emb_idx[qf.frame_id], r_emb_idx[rf.frame_id]])

            # Determine orientation from hash + CLIP signals first
            mirrored = False
            best_phash = p_orig
            best_dhash = d_orig
            best_clip = clip_orig

            if (
                config.enable_mirror
                and p_mir is not None
                and p_orig is not None
                and p_mir >= _PHASH_MIN_SIM
                and p_mir >= p_orig + 0.09
            ):
                mirrored = True
                best_phash = p_mir
                best_dhash = d_mir

            if (
                config.enable_mirror
                and clip_mir is not None
                and clip_orig is not None
                and clip_mir >= _CLIP_MIN_COSINE
                and clip_mir >= clip_orig + 0.05
            ):
                mirrored = True
                best_clip = clip_mir

            # Verify spatial ZNCC + mirror + multi-scale crop when compact thumbnails are available
            zncc_val: float | None = None
            cropped = False
            crop_scale = 1.0
            sp_r = r_spatial.get(rf.frame_id)
            if not is_exact and sp_q is not None and sp_r is not None:
                sp_metrics = verify_spatial_pair(
                    sp_q,
                    sp_r,
                    allow_mirror=config.enable_mirror,
                    allow_crop=config.enable_crop,
                )
                zncc_val = sp_metrics.best_zncc
                if sp_metrics.is_mirrored:
                    mirrored = True
                    if p_mir is not None and (best_phash is None or p_mir > best_phash):
                        best_phash = p_mir
                    if d_mir is not None and (best_dhash is None or d_mir > best_dhash):
                        best_dhash = d_mir
                if sp_metrics.is_cropped:
                    cropped = True
                    crop_scale = sp_metrics.best_crop_scale

            # Conservative gating: require genuine multi-signal or high-confidence structural lock
            passes_exact = is_exact
            passes_clip = best_clip is not None and best_clip >= _CLIP_MIN_COSINE
            passes_hash = (
                best_phash is not None
                and best_phash >= _PHASH_MIN_SIM
                and (
                    (best_dhash is not None and best_dhash >= _DHASH_MIN_SIM)
                    or (zncc_val is not None and zncc_val >= 0.65)
                )
            )
            passes_zncc = zncc_val is not None and zncc_val >= _ZNCC_MIN_SIM

            if not (passes_exact or passes_clip or passes_hash or passes_zncc):
                continue

            # Guard: if spatial ZNCC exists and is very low (< 0.35) without strong CLIP/exact,
            # reject coincidental hash collisions on flat/dissimilar frames.
            if (
                not passes_exact
                and not (best_clip is not None and best_clip >= 0.88)
                and zncc_val is not None
                and zncc_val < 0.35
            ):
                continue

            score_components: list[float] = []
            if passes_exact:
                score_components.append(1.0)
            if best_clip is not None and best_clip >= _CLIP_MIN_COSINE:
                score_components.append(best_clip)
            if best_phash is not None and best_phash >= _PHASH_MIN_SIM:
                d_part = best_dhash if best_dhash is not None else best_phash
                score_components.append(0.55 * best_phash + 0.45 * d_part)
            if zncc_val is not None and zncc_val >= _ZNCC_MIN_SIM:
                score_components.append(zncc_val)

            combined_score = min(1.0, max(score_components) if score_components else 0.0)
            frame_matches.append(
                FrameCorrespondence(
                    query_frame_id=qf.frame_id,
                    query_idx=i,
                    query_time_sec=qf.timestamp_sec,
                    ref_frame_id=rf.frame_id,
                    ref_idx=j,
                    ref_time_sec=rf.timestamp_sec,
                    score=round(combined_score, 4),
                    exact_frame=is_exact,
                    phash_similarity=round(best_phash, 4) if best_phash is not None else None,
                    dhash_similarity=round(best_dhash, 4) if best_dhash is not None else None,
                    color_hist_similarity=round(h_val, 4) if h_val is not None else None,
                    clip_cosine=round(best_clip, 4) if best_clip is not None else None,
                    zncc_similarity=round(zncc_val, 4) if zncc_val is not None else None,
                    mirrored=mirrored,
                    cropped=cropped,
                    border_trimmed=q_border_trimmed[i],
                    crop_scale=crop_scale,
                )
            )

        if frame_matches:
            frame_matches.sort(key=lambda c: (-c.score, abs(c.query_time_sec - c.ref_time_sec)))
            correspondences.extend(frame_matches[:top_k_per_query_frame])

    return correspondences


def align_video_pair_temporally(
    *,
    query_frames: list[FrameVisualInput],
    ref_frames: list[FrameVisualInput],
    query_duration_sec: float,
    ref_duration_sec: float,
    query_resolution: tuple[int, int] | None = None,
    ref_resolution: tuple[int, int] | None = None,
    exact_file_match: bool = False,
    config: AugmentationConfig,
    query_spatial: dict[str, FrameSpatialData] | None = None,
    ref_spatial: dict[str, FrameSpatialData] | None = None,
    query_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
    query_mirror_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
    ref_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
) -> TemporalAlignmentResult:
    """Align sparse frame correspondences into contiguous timestamped visual segments."""
    correspondences = build_visual_correspondences(
        query_frames=query_frames,
        ref_frames=ref_frames,
        config=config,
        query_spatial=query_spatial,
        ref_spatial=ref_spatial,
        query_embeddings=query_embeddings,
        query_mirror_embeddings=query_mirror_embeddings,
        ref_embeddings=ref_embeddings,
    )

    if not correspondences:
        return TemporalAlignmentResult(
            segments=[],
            total_correspondences=0,
            best_visual_confidence=None,
            total_matched_duration_sec=0.0,
        )

    q_step = _median_step([f.timestamp_sec for f in query_frames])
    r_step = _median_step([f.timestamp_sec for f in ref_frames])
    inlier_tol = max(1.35, 0.95 * max(q_step, r_step))
    max_q_gap = max(6.5, 2.8 * q_step)
    max_r_gap = max(8.0, 3.2 * r_step)

    q_dur = max(query_duration_sec, query_frames[-1].timestamp_sec if query_frames else 0.0)
    r_dur = max(ref_duration_sec, ref_frames[-1].timestamp_sec if ref_frames else 0.0)
    min_seg_dur = 1.5 if min(q_dur, r_dur) >= 2.5 else max(0.5, 0.5 * min(q_dur, r_dur))

    remaining = list(correspondences)
    segments: list[AlignedVisualSegment] = []

    for _ in range(_MAX_SEGMENTS_PER_PAIR):
        if len(remaining) < 2:
            break

        # Build bounded set of (slope, intercept) hypotheses
        rem_sorted = sorted(remaining, key=lambda c: (c.query_time_sec, c.ref_time_sec))
        hypotheses: list[tuple[float, float, float]] = []  # (slope, intercept, prior_bonus)

        seen_offsets: set[int] = set()
        for c in rem_sorted:
            off_bin = int(round((c.ref_time_sec - c.query_time_sec) * 2.0))
            if off_bin not in seen_offsets:
                seen_offsets.add(off_bin)
                hypotheses.append((1.0, c.ref_time_sec - c.query_time_sec, 0.08))

        n_rem = len(rem_sorted)
        for idx_a in range(n_rem):
            pa = rem_sorted[idx_a]
            end_b = min(n_rem, idx_a + 24)
            for idx_b in range(idx_a + 1, end_b):
                pb = rem_sorted[idx_b]
                dq = pb.query_time_sec - pa.query_time_sec
                if dq < 0.6 or dq > 90.0:
                    continue
                dr = pb.ref_time_sec - pa.ref_time_sec
                if dr <= 0.0:
                    continue
                slope = dr / dq
                if _MIN_SPEED_FACTOR <= slope <= _MAX_SPEED_FACTOR:
                    intercept = pa.ref_time_sec - slope * pa.query_time_sec
                    hypotheses.append((slope, intercept, 0.0))

        best_score = -1.0
        best_inliers: list[FrameCorrespondence] = []

        for slope, intercept, prior_bonus in hypotheses:
            # Pick at most one best-scoring inlier per query_idx to avoid inflating count
            by_q: dict[int, FrameCorrespondence] = {}
            for c in rem_sorted:
                pred_r = slope * c.query_time_sec + intercept
                if abs(c.ref_time_sec - pred_r) <= inlier_tol:
                    prev = by_q.get(c.query_idx)
                    if prev is None or c.score > prev.score:
                        by_q[c.query_idx] = c
            if len(by_q) < 2:
                continue
            total_s = sum(item.score for item in by_q.values()) + prior_bonus
            if total_s > best_score:
                best_score = total_s
                best_inliers = list(by_q.values())

        if len(best_inliers) < 2:
            break

        chains = _monotonic_dp_chain(best_inliers, max_q_gap=max_q_gap, max_r_gap=max_r_gap)
        extracted_any = False
        used_q_indices: set[int] = set()

        for chain in chains:
            if len(chain) < 2:
                continue
            slope, _intercept, mean_resid = _fit_line_least_squares(chain)

            q_pad = min(1.5, 0.5 * q_step)
            r_pad = min(1.5, 0.5 * r_step)
            q_s = round(max(0.0, chain[0].query_time_sec - q_pad), 2)
            q_e = round(min(q_dur, chain[-1].query_time_sec + q_pad), 2)
            r_s = round(max(0.0, chain[0].ref_time_sec - r_pad), 2)
            r_e = round(min(r_dur, chain[-1].ref_time_sec + r_pad), 2)
            matched_dur = round(max(0.0, q_e - q_s), 2)

            if matched_dur < min_seg_dur and not exact_file_match:
                continue

            mean_score = float(np.mean([c.score for c in chain]))
            phash_vals = [c.phash_similarity for c in chain if c.phash_similarity is not None]
            clip_vals = [c.clip_cosine for c in chain if c.clip_cosine is not None]
            zncc_vals = [c.zncc_similarity for c in chain if c.zncc_similarity is not None]
            hist_vals = [
                c.color_hist_similarity for c in chain if c.color_hist_similarity is not None
            ]

            mean_phash = round(float(np.mean(phash_vals)), 4) if phash_vals else None
            mean_clip = round(float(np.mean(clip_vals)), 4) if clip_vals else None
            mean_zncc = round(float(np.mean(zncc_vals)), 4) if zncc_vals else None
            mean_hist = round(float(np.mean(hist_vals)), 4) if hist_vals else None

            indicators: list[str] = []
            if exact_file_match:
                indicators.append("exact_file")
            if any(c.exact_frame for c in chain):
                indicators.append("exact_frame")
            if sum(1 for c in chain if c.mirrored) >= max(1, (len(chain) + 1) // 2):
                indicators.append("mirrored")
            if sum(1 for c in chain if c.cropped) >= max(1, int(round(len(chain) * 0.4))):
                indicators.append("cropped")
            if sum(1 for c in chain if c.border_trimmed) >= max(1, (len(chain) + 1) // 2):
                indicators.append("border_trimmed")
            if (
                mean_hist is not None
                and mean_hist <= 0.68
                and mean_score >= 0.80
                and not exact_file_match
                and "border_trimmed" not in indicators
            ):
                indicators.append("color_modified")
            if (
                len(chain) >= 3
                and (chain[-1].query_time_sec - chain[0].query_time_sec) >= 1.5
                and abs(slope - 1.0) >= 0.08
            ):
                indicators.append("speed_change")
            if (
                query_resolution is not None
                and ref_resolution is not None
                and query_resolution != ref_resolution
                and "cropped" not in indicators
            ):
                indicators.append("resized")

            # Penalize confidence slightly if temporal residual is noisy; reward multi-frame chains
            temporal_factor = max(0.82, 1.0 - min(0.18, mean_resid / max(2.0, inlier_tol * 4.0)))
            confidence = round(min(1.0, mean_score * temporal_factor), 4)

            segments.append(
                AlignedVisualSegment(
                    query_start_sec=q_s,
                    query_end_sec=q_e,
                    ref_start_sec=r_s,
                    ref_end_sec=r_e,
                    matched_duration_sec=matched_dur,
                    supporting_frame_count=len(chain),
                    confidence_score=confidence,
                    estimated_speed_factor=round(slope, 3),
                    mean_alignment_residual_sec=round(mean_resid, 3),
                    mean_phash_similarity=mean_phash,
                    mean_clip_cosine=mean_clip,
                    mean_zncc_similarity=mean_zncc,
                    mean_color_hist_similarity=mean_hist,
                    transformation_indicators=indicators,
                    correspondences=chain,
                )
            )
            used_q_indices.update(c.query_idx for c in chain)
            extracted_any = True

        if not extracted_any:
            break
        remaining = [c for c in remaining if c.query_idx not in used_q_indices]

    segments.sort(key=lambda s: (s.query_start_sec, -s.confidence_score))
    total_dur = _union_duration([(s.query_start_sec, s.query_end_sec) for s in segments])
    best_conf = max((s.confidence_score for s in segments), default=None)

    return TemporalAlignmentResult(
        segments=segments,
        total_correspondences=len(correspondences),
        best_visual_confidence=best_conf,
        total_matched_duration_sec=total_dur,
    )
