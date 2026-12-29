"""Offline inverted sub-fingerprint index & aligned audio segment matcher."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from kakapo_vg_engine.audio.fingerprint import (
    PATCH_SPAN_SECONDS,
    SUBFP_STEP_SECONDS,
    decode_raw_fingerprint_blob,
)

# Window length (~1.49 s) for smoothed sliding-window bit-similarity verification
_VERIFY_WINDOW_STEPS = 12
_BRIDGE_MAX_GAP_STEPS = 4
_MIN_BASE_SIMILARITY = 0.72
_SHORT_SEGMENT_MIN_SIMILARITY = 0.78
_PROBABLE_REUSE_SIMILARITY = 0.78
_EXACT_RECORDING_SIMILARITY = 0.88
_MAX_PEAKS_PER_REFERENCE = 6
_PEAK_SEPARATION_STEPS = 10


@dataclass(frozen=True)
class IndexedAudioCandidate:
    audio_asset_id: str
    video_id: str | None
    display_name: str
    source_kind: str  # "standalone" | "video"
    algorithm: str
    duration_seconds: float
    sha256_checksum: str
    raw_fingerprint_blob: bytes


@dataclass(frozen=True)
class AlignedAudioSegment:
    query_start_sec: float
    query_end_sec: float
    ref_start_sec: float
    ref_end_sec: float
    matched_duration_sec: float
    subfingerprint_count: int
    mean_bit_similarity: float
    bit_error_rate: float
    peak_bit_similarity: float
    classification: str  # exact_recording_match | probable_audio_reuse | partial_acoustic_overlap


@dataclass(frozen=True)
class AudioReferenceMatch:
    reference_audio_asset_id: str
    reference_video_id: str | None
    reference_display_name: str
    reference_source_kind: str
    algorithm: str
    exact_sha256_match: bool
    best_similarity: float
    total_matched_duration_sec: float
    query_coverage_ratio: float
    match_classification: str
    segments: list[AlignedAudioSegment]


@dataclass(frozen=True)
class AudioSearchOutcome:
    references_searched: int
    standalone_references_searched: int
    video_references_searched: int
    skipped_incompatible_algorithm_count: int
    matches: list[AudioReferenceMatch]


def _pack_even_bits_16(arr: NDArray[np.uint32]) -> NDArray[np.uint32]:
    """Extract the 16 even bit positions (0, 2, ..., 30) of each uint32 into bits 0..15."""
    x = arr & np.uint32(0x55555555)
    x = (x | (x >> np.uint32(1))) & np.uint32(0x33333333)
    x = (x | (x >> np.uint32(2))) & np.uint32(0x0F0F0F0F)
    x = (x | (x >> np.uint32(4))) & np.uint32(0x00FF00FF)
    x = (x | (x >> np.uint32(8))) & np.uint32(0x0000FFFF)
    return x


def _valid_subfp_mask(arr: NDArray[np.uint32]) -> NDArray[np.bool_]:
    """Exclude silent (0), saturated (0xFFFFFFFF), and near-constant bit patterns from indexing."""
    if arr.size == 0:
        return np.empty(0, dtype=bool)
    pop = np.bitwise_count(arr)
    mask: NDArray[np.bool_] = np.asarray(
        (arr != np.uint32(0)) & (arr != np.uint32(0xFFFFFFFF)) & (pop >= 3) & (pop <= 29),
        dtype=bool,
    )
    return mask


def _extract_band_keys(
    arr: NDArray[np.uint32],
) -> tuple[NDArray[np.uint32], NDArray[np.uint32], NDArray[np.uint32]]:
    """Produce three 16-bit band projections for resilient multi-index hashing."""
    hi16 = (arr >> np.uint32(16)) & np.uint32(0xFFFF)
    lo16 = arr & np.uint32(0xFFFF)
    even16 = _pack_even_bits_16(arr)
    return hi16, lo16, even16


def _classify_similarity(mean_sim: float) -> str:
    if mean_sim >= _EXACT_RECORDING_SIMILARITY:
        return "exact_recording_match"
    if mean_sim >= _PROBABLE_REUSE_SIMILARITY:
        return "probable_audio_reuse"
    return "partial_acoustic_overlap"


def _select_candidate_offsets(
    raw_votes: dict[int, int],
    *,
    include_zero: bool = False,
) -> list[int]:
    """Select up to _MAX_PEAKS_PER_REFERENCE distinct peak offset deltas with ±1 smoothing."""
    if not raw_votes:
        return [0] if include_zero else []

    smoothed: dict[int, int] = {}
    for delta, count in raw_votes.items():
        smoothed[delta] = count + raw_votes.get(delta - 1, 0) + raw_votes.get(delta + 1, 0)

    ranked = sorted(smoothed.items(), key=lambda kv: (-kv[1], abs(kv[0])))
    chosen: list[int] = []
    for delta, score in ranked:
        if score < 3:
            break
        if all(abs(delta - existing) >= _PEAK_SEPARATION_STEPS for existing in chosen):
            chosen.append(delta)
            if len(chosen) >= _MAX_PEAKS_PER_REFERENCE:
                break

    if include_zero and all(abs(delta) > 2 for delta in chosen):
        chosen.insert(0, 0)

    return chosen


def _refine_offset(
    q_subfps: NDArray[np.uint32],
    r_subfps: NDArray[np.uint32],
    delta: int,
) -> int:
    """Test delta-1, delta, delta+1 and return the offset with strongest active bit similarity."""
    best_delta = delta
    best_score = -1.0
    q_len = int(q_subfps.size)
    r_len = int(r_subfps.size)

    for cand in (delta - 1, delta, delta + 1):
        q_start = max(0, cand)
        r_start = max(0, -cand)
        overlap = min(q_len - q_start, r_len - r_start)
        if overlap < 8:
            continue
        q_sl = q_subfps[q_start : q_start + overlap]
        r_sl = r_subfps[r_start : r_start + overlap]
        active = (q_sl != np.uint32(0)) & (r_sl != np.uint32(0))
        if not np.any(active):
            continue
        sims = 1.0 - (np.bitwise_count(q_sl[active] ^ r_sl[active]).astype(np.float32) / 32.0)
        # Score by count of strong frames (>= 0.72) plus mean similarity to favor tight lock
        strong_score = float(np.sum(sims[sims >= _MIN_BASE_SIMILARITY]))
        if strong_score > best_score:
            best_score = strong_score
            best_delta = cand

    return best_delta


def _extract_segments_for_offset(
    q_subfps: NDArray[np.uint32],
    r_subfps: NDArray[np.uint32],
    *,
    delta: int,
    query_duration: float,
    ref_duration: float,
    min_segment_seconds: float,
) -> list[AlignedAudioSegment]:
    """Compute aligned contiguous audio segments at a refined offset delta."""
    q_len = int(q_subfps.size)
    r_len = int(r_subfps.size)
    q_start = max(0, delta)
    r_start = max(0, -delta)
    overlap = min(q_len - q_start, r_len - r_start)
    if overlap < 6:
        return []

    q_sl = q_subfps[q_start : q_start + overlap]
    r_sl = r_subfps[r_start : r_start + overlap]
    active = (q_sl != np.uint32(0)) & (r_sl != np.uint32(0))
    if int(np.sum(active)) < 6:
        return []

    raw_sims = 1.0 - (np.bitwise_count(q_sl ^ r_sl).astype(np.float32) / 32.0)
    sims = np.where(active, raw_sims, 0.0)

    win = min(_VERIFY_WINDOW_STEPS, overlap)
    csum = np.concatenate(([0.0], np.cumsum(sims, dtype=np.float64)))
    win_means = (csum[win:] - csum[:-win]) / float(win)
    win_active_csum = np.concatenate(([0], np.cumsum(active.astype(np.int32))))
    win_active = win_active_csum[win:] - win_active_csum[:-win]

    # Mark positions covered by passing sliding windows
    passing_mask = np.zeros(overlap, dtype=bool)
    min_win_active = max(4, int(0.75 * win))
    for w_idx in range(win_means.size):
        if win_active[w_idx] >= min_win_active and win_means[w_idx] >= _MIN_BASE_SIMILARITY:
            passing_mask[w_idx : w_idx + win] = True

    if not np.any(passing_mask):
        return []

    # Bridge tiny internal dips (<= _BRIDGE_MAX_GAP_STEPS)
    true_indices = np.flatnonzero(passing_mask)
    runs: list[tuple[int, int]] = []
    run_start = int(true_indices[0])
    run_end = int(true_indices[0]) + 1
    for idx in true_indices[1:]:
        idx_i = int(idx)
        if idx_i - run_end <= _BRIDGE_MAX_GAP_STEPS:
            run_end = idx_i + 1
        else:
            runs.append((run_start, run_end))
            run_start = idx_i
            run_end = idx_i + 1
    runs.append((run_start, run_end))

    effective_min_sec = (
        min(min_segment_seconds, max(1.2, ref_duration * 0.65))
        if ref_duration < 3.0
        else min_segment_seconds
    )

    segments: list[AlignedAudioSegment] = []
    for seg_s, seg_e in runs:
        # Trim noisy/silent leading and trailing steps at segment boundaries
        while seg_s < seg_e and (not active[seg_s] or sims[seg_s] < 0.62):
            seg_s += 1
        while seg_e > seg_s and (not active[seg_e - 1] or sims[seg_e - 1] < 0.62):
            seg_e -= 1

        seg_steps = seg_e - seg_s
        if seg_steps < 4:
            continue

        seg_active = active[seg_s:seg_e]
        active_count = int(np.sum(seg_active))
        if active_count < max(4, int(0.75 * seg_steps)):
            continue

        # Require genuine acoustic entropy (>= 3 distinct non-zero hashes) to reject drones/silence
        unique_q = int(np.unique(q_sl[seg_s:seg_e][seg_active]).size)
        if unique_q < 3:
            continue

        seg_sims = sims[seg_s:seg_e][seg_active]
        mean_sim = float(np.mean(seg_sims))
        peak_sim = float(np.max(seg_sims))

        q_abs_s = q_start + seg_s
        q_abs_e = q_start + seg_e
        r_abs_s = r_start + seg_s
        r_abs_e = r_start + seg_e

        q_t0 = round(q_abs_s * SUBFP_STEP_SECONDS, 2)
        q_t1 = round(
            min(query_duration, max(q_t0, (q_abs_e - 1) * SUBFP_STEP_SECONDS + PATCH_SPAN_SECONDS)),
            2,
        )
        r_t0 = round(r_abs_s * SUBFP_STEP_SECONDS, 2)
        r_t1 = round(
            min(ref_duration, max(r_t0, (r_abs_e - 1) * SUBFP_STEP_SECONDS + PATCH_SPAN_SECONDS)),
            2,
        )
        matched_dur = round(min(q_t1 - q_t0, r_t1 - r_t0), 2)

        if matched_dur < effective_min_sec:
            continue
        required_sim = (
            _SHORT_SEGMENT_MIN_SIMILARITY if matched_dur < 3.0 else _MIN_BASE_SIMILARITY
        )
        if mean_sim < required_sim:
            continue

        segments.append(
            AlignedAudioSegment(
                query_start_sec=q_t0,
                query_end_sec=q_t1,
                ref_start_sec=r_t0,
                ref_end_sec=r_t1,
                matched_duration_sec=matched_dur,
                subfingerprint_count=active_count,
                mean_bit_similarity=round(mean_sim, 4),
                bit_error_rate=round(max(0.0, 1.0 - mean_sim), 4),
                peak_bit_similarity=round(peak_sim, 4),
                classification=_classify_similarity(mean_sim),
            )
        )

    return segments


def _deduplicate_segments(segments: list[AlignedAudioSegment]) -> list[AlignedAudioSegment]:
    """Remove duplicate segments covering largely overlapping query & reference windows."""
    if len(segments) <= 1:
        return segments
    ordered = sorted(
        segments,
        key=lambda s: (-s.matched_duration_sec, -s.mean_bit_similarity, s.query_start_sec),
    )
    kept: list[AlignedAudioSegment] = []
    for cand in ordered:
        duplicate = False
        for existing in kept:
            q_inter = max(
                0.0,
                min(cand.query_end_sec, existing.query_end_sec)
                - max(cand.query_start_sec, existing.query_start_sec),
            )
            r_inter = max(
                0.0,
                min(cand.ref_end_sec, existing.ref_end_sec)
                - max(cand.ref_start_sec, existing.ref_start_sec),
            )
            if (
                q_inter >= 0.6 * max(0.1, cand.matched_duration_sec)
                and r_inter >= 0.6 * max(0.1, cand.matched_duration_sec)
            ):
                duplicate = True
                break
        if not duplicate:
            kept.append(cand)
    kept.sort(key=lambda s: (s.query_start_sec, s.ref_start_sec))
    return kept


def _union_query_duration(segments: list[AlignedAudioSegment]) -> float:
    """Compute union coverage duration on the query timeline without double-counting overlaps."""
    if not segments:
        return 0.0
    intervals = sorted((s.query_start_sec, s.query_end_sec) for s in segments)
    total = 0.0
    cur_s, cur_e = intervals[0]
    for s, e in intervals[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += max(0.0, cur_e - cur_s)
            cur_s, cur_e = s, e
    total += max(0.0, cur_e - cur_s)
    return round(total, 2)


def match_audio_against_candidates(
    *,
    query_algorithm: str,
    query_duration_seconds: float,
    query_sha256: str,
    query_raw_blob: bytes,
    candidates: list[IndexedAudioCandidate],
    min_segment_seconds: float = 2.0,
    max_results: int = 20,
) -> AudioSearchOutcome:
    """Search a query audio fingerprint against compatible reference audio fingerprints offline."""
    q_subfps = decode_raw_fingerprint_blob(query_raw_blob)
    compatible: list[tuple[IndexedAudioCandidate, NDArray[np.uint32]]] = []
    skipped_incompatible = 0
    standalone_searched = 0
    video_searched = 0

    for cand in candidates:
        if cand.algorithm != query_algorithm:
            skipped_incompatible += 1
            continue
        r_subfps = decode_raw_fingerprint_blob(cand.raw_fingerprint_blob)
        if r_subfps.size == 0:
            continue
        compatible.append((cand, r_subfps))
        if cand.source_kind == "standalone":
            standalone_searched += 1
        else:
            video_searched += 1

    if q_subfps.size == 0 or not compatible:
        return AudioSearchOutcome(
            references_searched=len(compatible),
            standalone_references_searched=standalone_searched,
            video_references_searched=video_searched,
            skipped_incompatible_algorithm_count=skipped_incompatible,
            matches=[],
        )

    # Build 3-band 16-bit inverted index across compatible candidate references
    # Key: (band_id << 16) | band_value -> list[(cand_idx, ref_step_idx)]
    inverted: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for cand_idx, (_cand, r_subfps) in enumerate(compatible):
        valid_mask = _valid_subfp_mask(r_subfps)
        valid_positions = np.flatnonzero(valid_mask)
        if valid_positions.size == 0:
            continue
        valid_vals = r_subfps[valid_positions]
        hi16, lo16, even16 = _extract_band_keys(valid_vals)
        max_per_key = max(12, int(0.15 * valid_positions.size))

        for band_id, band_arr in ((0, hi16), (1, lo16), (2, even16)):
            band_prefix = band_id << 16
            counts: dict[int, int] = defaultdict(int)
            for pos_i, val_u32 in zip(valid_positions.tolist(), band_arr.tolist(), strict=True):
                key = band_prefix | int(val_u32)
                if counts[key] < max_per_key:
                    inverted[key].append((cand_idx, int(pos_i)))
                    counts[key] += 1

    # Query inverted index and accumulate per-candidate offset-delta votes
    q_valid_mask = _valid_subfp_mask(q_subfps)
    q_valid_positions = np.flatnonzero(q_valid_mask)
    votes_by_cand: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))

    if q_valid_positions.size > 0:
        q_valid_vals = q_subfps[q_valid_positions]
        q_hi16, q_lo16, q_even16 = _extract_band_keys(q_valid_vals)
        for band_id, band_arr in ((0, q_hi16), (1, q_lo16), (2, q_even16)):
            band_prefix = band_id << 16
            for q_pos, val_u32 in zip(q_valid_positions.tolist(), band_arr.tolist(), strict=True):
                postings = inverted.get(band_prefix | int(val_u32))
                if not postings:
                    continue
                q_pos_i = int(q_pos)
                for cand_idx, r_pos_i in postings:
                    votes_by_cand[cand_idx][q_pos_i - r_pos_i] += 1

    # Verify top peak offsets via vectorized Hamming sliding-window alignment
    matches: list[AudioReferenceMatch] = []
    for cand_idx, (cand, r_subfps) in enumerate(compatible):
        exact_sha = bool(query_sha256 and cand.sha256_checksum == query_sha256)
        raw_votes = votes_by_cand.get(cand_idx, {})
        candidate_offsets = _select_candidate_offsets(raw_votes, include_zero=exact_sha)
        if not candidate_offsets:
            continue

        all_segments: list[AlignedAudioSegment] = []
        seen_refined: set[int] = set()
        for delta in candidate_offsets:
            refined = _refine_offset(q_subfps, r_subfps, delta)
            if refined in seen_refined:
                continue
            seen_refined.add(refined)
            all_segments.extend(
                _extract_segments_for_offset(
                    q_subfps,
                    r_subfps,
                    delta=refined,
                    query_duration=query_duration_seconds,
                    ref_duration=cand.duration_seconds,
                    min_segment_seconds=min_segment_seconds,
                )
            )

        deduped = _deduplicate_segments(all_segments)
        if not deduped:
            continue

        best_sim = max(s.mean_bit_similarity for s in deduped)
        total_matched = _union_query_duration(deduped)
        coverage = (
            min(1.0, round(total_matched / query_duration_seconds, 4))
            if query_duration_seconds > 0.0
            else 0.0
        )

        matches.append(
            AudioReferenceMatch(
                reference_audio_asset_id=cand.audio_asset_id,
                reference_video_id=cand.video_id,
                reference_display_name=cand.display_name,
                reference_source_kind=cand.source_kind,
                algorithm=cand.algorithm,
                exact_sha256_match=exact_sha,
                best_similarity=round(best_sim, 4),
                total_matched_duration_sec=total_matched,
                query_coverage_ratio=coverage,
                match_classification=_classify_similarity(best_sim),
                segments=deduped,
            )
        )

    matches.sort(
        key=lambda m: (
            -int(m.exact_sha256_match),
            -m.total_matched_duration_sec,
            -m.best_similarity,
            m.reference_display_name.lower(),
        )
    )

    return AudioSearchOutcome(
        references_searched=len(compatible),
        standalone_references_searched=standalone_searched,
        video_references_searched=video_searched,
        skipped_incompatible_algorithm_count=skipped_incompatible,
        matches=matches[:max_results],
    )
