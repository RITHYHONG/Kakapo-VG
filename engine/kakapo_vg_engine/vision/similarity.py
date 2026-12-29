"""Multi-layer pairwise visual similarity separating exact, perceptual, and AI signals."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from kakapo_vg_engine.vision.perceptual import (
    PERCEPTUAL_ALGORITHM_VERSION,
    decode_hsv_histogram_blob,
    pairwise_hamming_matrix,
)

# Transparent, conservative candidate display thresholds (never legal determinations)
PHASH_CANDIDATE_MAX_HAMMING = 12  # >= 0.8125 similarity
DHASH_CANDIDATE_MAX_HAMMING = 12  # >= 0.8125 similarity
CLIP_CANDIDATE_MIN_COSINE = 0.78
STRONG_CLIP_COSINE = 0.88
STRONG_PERCEPTUAL_MAX_HAMMING = 8


@dataclass(frozen=True)
class FrameVisualInput:
    frame_id: str
    frame_index: int
    timestamp_sec: float
    sha256_checksum: str
    phash_hex: str | None
    dhash_hex: str | None
    color_hist_blob: bytes | None


@dataclass(frozen=True)
class FrameMatchPair:
    query_frame_id: str
    query_frame_index: int
    query_timestamp_sec: float
    target_frame_id: str
    target_frame_index: int
    target_timestamp_sec: float
    exact_frame_match: bool
    phash_hamming: int | None
    phash_similarity: float | None
    dhash_hamming: int | None
    dhash_similarity: float | None
    color_hist_similarity: float | None
    clip_cosine: float | None
    signals: list[str]


@dataclass(frozen=True)
class ComparisonSummary:
    exact_file_match: bool
    exact_frame_match_count: int
    notable_pair_count: int
    strong_visual_pair_count: int
    query_frame_count: int
    target_frame_count: int
    max_phash_similarity: float | None
    max_dhash_similarity: float | None
    max_color_hist_similarity: float | None
    max_clip_cosine: float | None


@dataclass(frozen=True)
class VideoComparisonResult:
    summary: ComparisonSummary
    pairs: list[FrameMatchPair]
    perceptual_algorithm_version: str
    embedding_layer_status: str  # used | unavailable_no_model | unavailable_missing_embeddings
    embedding_model_key: str | None
    embedding_model_version_tag: str | None
    embedding_model_format: str | None
    limitations: list[str]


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


def compare_video_frames(
    *,
    exact_file_match: bool,
    query_frames: list[FrameVisualInput],
    target_frames: list[FrameVisualInput],
    query_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
    target_embeddings: tuple[list[str], NDArray[np.float32]] | None = None,
    embedding_layer_status: str = "unavailable_no_model",
    embedding_model_key: str | None = None,
    embedding_model_version_tag: str | None = None,
    embedding_model_format: str | None = None,
    max_pairs: int = 24,
) -> VideoComparisonResult:
    """Compare two videos across exact frame, perceptual hash, HSV, and ONNX CLIP layers."""
    limitations: list[str] = [
        "Comparison evaluates only the two selected local videos against each other.",
        (
            "Frame-level visual similarity does not establish copyright ownership, "
            "licensing, or infringement."
        ),
        "Pairwise visual comparison inspects frame pairs only; use Temporal Matches & Evidence "
        "for multi-frame temporal sequence alignment and combined audio corroboration.",
    ]
    if embedding_layer_status == "unavailable_no_model":
        limitations.append(
            "AI visual embedding layer was not used because no local ONNX vision model "
            "is installed."
        )
    elif embedding_layer_status == "unavailable_missing_embeddings":
        limitations.append(
            "AI visual embedding layer was not used because one or both videos do not yet have "
            "embeddings generated for the same installed model version."
        )

    m = len(query_frames)
    n = len(target_frames)
    if m == 0 or n == 0:
        return VideoComparisonResult(
            summary=ComparisonSummary(
                exact_file_match=exact_file_match,
                exact_frame_match_count=0,
                notable_pair_count=0,
                strong_visual_pair_count=0,
                query_frame_count=m,
                target_frame_count=n,
                max_phash_similarity=None,
                max_dhash_similarity=None,
                max_color_hist_similarity=None,
                max_clip_cosine=None,
            ),
            pairs=[],
            perceptual_algorithm_version=PERCEPTUAL_ALGORITHM_VERSION,
            embedding_layer_status=embedding_layer_status,
            embedding_model_key=embedding_model_key,
            embedding_model_version_tag=embedding_model_version_tag,
            embedding_model_format=embedding_model_format,
            limitations=limitations,
        )

    # Layer 1: Exact frame SHA-256 matches
    target_sha_indices: dict[str, list[int]] = {}
    for j, tf in enumerate(target_frames):
        target_sha_indices.setdefault(tf.sha256_checksum, []).append(j)

    # Layer 2: Vectorized 64-bit pHash & dHash Hamming matrices
    all_have_phash = all(f.phash_hex for f in query_frames) and all(
        f.phash_hex for f in target_frames
    )
    all_have_dhash = all(f.dhash_hex for f in query_frames) and all(
        f.dhash_hex for f in target_frames
    )
    phash_mat: NDArray[np.uint8] | None = (
        pairwise_hamming_matrix(
            [f.phash_hex or "" for f in query_frames],
            [f.phash_hex or "" for f in target_frames],
        )
        if all_have_phash
        else None
    )
    dhash_mat: NDArray[np.uint8] | None = (
        pairwise_hamming_matrix(
            [f.dhash_hex or "" for f in query_frames],
            [f.dhash_hex or "" for f in target_frames],
        )
        if all_have_dhash
        else None
    )

    # Layer 3: Vectorized 128-bin HSV color histogram cosine similarity
    q_hist, q_hist_valid = _build_hist_matrix(query_frames)
    t_hist, t_hist_valid = _build_hist_matrix(target_frames)
    hist_sim_mat = np.clip(q_hist @ t_hist.T, 0.0, 1.0)
    hist_valid_mat = q_hist_valid[:, None] & t_hist_valid[None, :]

    # Layer 4: Vectorized ONNX CLIP / SigLIP embedding cosine similarity (when available for both)
    clip_mat: NDArray[np.float32] | None = None
    q_emb_idx: dict[str, int] = {}
    t_emb_idx: dict[str, int] = {}
    if (
        embedding_layer_status == "used"
        and query_embeddings is not None
        and target_embeddings is not None
        and query_embeddings[1].size > 0
        and target_embeddings[1].size > 0
    ):
        q_ids, q_vecs = query_embeddings
        t_ids, t_vecs = target_embeddings
        if q_vecs.shape[1] == t_vecs.shape[1]:
            q_emb_idx = {fid: idx for idx, fid in enumerate(q_ids)}
            t_emb_idx = {fid: idx for idx, fid in enumerate(t_ids)}
            raw_cos = q_vecs @ t_vecs.T
            clip_mat = np.clip(raw_cos, -1.0, 1.0).astype(np.float32)

    # Track global maxima across all valid pairs
    max_phash_sim: float | None = (
        round(float(1.0 - (int(phash_mat.min()) / 64.0)), 4) if phash_mat is not None else None
    )
    max_dhash_sim: float | None = (
        round(float(1.0 - (int(dhash_mat.min()) / 64.0)), 4) if dhash_mat is not None else None
    )
    max_hist_sim: float | None = (
        round(float(hist_sim_mat[hist_valid_mat].max()), 4) if bool(hist_valid_mat.any()) else None
    )
    max_clip_cos: float | None = (
        round(float(clip_mat.max()), 4) if clip_mat is not None and clip_mat.size > 0 else None
    )

    exact_frame_match_count = 0
    strong_visual_pair_count = 0
    candidate_pairs: list[tuple[float, FrameMatchPair]] = []

    for i, qf in enumerate(query_frames):
        exact_targets = target_sha_indices.get(qf.sha256_checksum)
        if exact_targets:
            best_j = exact_targets[0]
            exact_frame_match_count += 1
        elif clip_mat is not None and qf.frame_id in q_emb_idx:
            qi = q_emb_idx[qf.frame_id]
            # Pick target frame with highest CLIP cosine similarity
            best_j = -1
            best_cos = -2.0
            for j, tf in enumerate(target_frames):
                ti = t_emb_idx.get(tf.frame_id)
                if ti is None:
                    continue
                val = float(clip_mat[qi, ti])
                if val > best_cos:
                    best_cos = val
                    best_j = j
            if best_j < 0:
                best_j = 0
        elif phash_mat is not None:
            # Rank by perceptual hash similarity with HSV histogram tie-break
            p_sim = 1.0 - (phash_mat[i].astype(np.float32) / 64.0)
            d_sim = (
                1.0 - (dhash_mat[i].astype(np.float32) / 64.0)
                if dhash_mat is not None
                else p_sim
            )
            h_sim = np.where(hist_valid_mat[i], hist_sim_mat[i], 0.0)
            combined = 0.5 * p_sim + 0.35 * d_sim + 0.15 * h_sim
            best_j = int(np.argmax(combined))
        else:
            best_j = 0

        tf = target_frames[best_j]
        is_exact = qf.sha256_checksum == tf.sha256_checksum

        p_ham = int(phash_mat[i, best_j]) if phash_mat is not None else None
        p_sim_val = round(1.0 - (p_ham / 64.0), 4) if p_ham is not None else None

        d_ham = int(dhash_mat[i, best_j]) if dhash_mat is not None else None
        d_sim_val = round(1.0 - (d_ham / 64.0), 4) if d_ham is not None else None

        h_sim_val = (
            round(float(hist_sim_mat[i, best_j]), 4) if bool(hist_valid_mat[i, best_j]) else None
        )

        clip_val: float | None = None
        if clip_mat is not None:
            q_emb_pos = q_emb_idx.get(qf.frame_id)
            t_emb_pos = t_emb_idx.get(tf.frame_id)
            if q_emb_pos is not None and t_emb_pos is not None:
                clip_val = round(float(clip_mat[q_emb_pos, t_emb_pos]), 4)

        signals: list[str] = []
        if is_exact:
            signals.append("exact_frame")
        if clip_val is not None and clip_val >= CLIP_CANDIDATE_MIN_COSINE:
            signals.append("ai_visual")
        if (p_ham is not None and p_ham <= PHASH_CANDIDATE_MAX_HAMMING) or (
            d_ham is not None and d_ham <= DHASH_CANDIDATE_MAX_HAMMING
        ):
            signals.append("perceptual_hash")
        if h_sim_val is not None and h_sim_val >= 0.92 and signals:
            signals.append("color_histogram")

        if not signals:
            continue

        is_strong = (
            is_exact
            or (clip_val is not None and clip_val >= STRONG_CLIP_COSINE)
            or (
                p_ham is not None
                and p_ham <= STRONG_PERCEPTUAL_MAX_HAMMING
                and d_ham is not None
                and d_ham <= STRONG_PERCEPTUAL_MAX_HAMMING
            )
        )
        if is_strong:
            strong_visual_pair_count += 1

        rank_score = (
            2.0
            if is_exact
            else (
                clip_val
                if clip_val is not None
                else max(p_sim_val or 0.0, d_sim_val or 0.0)
            )
        )

        pair = FrameMatchPair(
            query_frame_id=qf.frame_id,
            query_frame_index=qf.frame_index,
            query_timestamp_sec=qf.timestamp_sec,
            target_frame_id=tf.frame_id,
            target_frame_index=tf.frame_index,
            target_timestamp_sec=tf.timestamp_sec,
            exact_frame_match=is_exact,
            phash_hamming=p_ham,
            phash_similarity=p_sim_val,
            dhash_hamming=d_ham,
            dhash_similarity=d_sim_val,
            color_hist_similarity=h_sim_val,
            clip_cosine=clip_val,
            signals=signals,
        )
        candidate_pairs.append((rank_score, pair))

    candidate_pairs.sort(key=lambda item: (-item[0], item[1].query_timestamp_sec))
    top_pairs = [pair for _, pair in candidate_pairs[:max_pairs]]

    summary = ComparisonSummary(
        exact_file_match=exact_file_match,
        exact_frame_match_count=exact_frame_match_count,
        notable_pair_count=len(candidate_pairs),
        strong_visual_pair_count=strong_visual_pair_count,
        query_frame_count=m,
        target_frame_count=n,
        max_phash_similarity=max_phash_sim,
        max_dhash_similarity=max_dhash_sim,
        max_color_hist_similarity=max_hist_sim,
        max_clip_cosine=max_clip_cos,
    )

    return VideoComparisonResult(
        summary=summary,
        pairs=top_pairs,
        perceptual_algorithm_version=PERCEPTUAL_ALGORITHM_VERSION,
        embedding_layer_status=embedding_layer_status,
        embedding_model_key=embedding_model_key,
        embedding_model_version_tag=embedding_model_version_tag,
        embedding_model_format=embedding_model_format,
        limitations=limitations,
    )
