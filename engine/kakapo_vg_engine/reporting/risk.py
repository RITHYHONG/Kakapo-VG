"""Deterministic, explainable non-legal risk classification policy for Kakapo VG (M8)."""

from __future__ import annotations

from dataclasses import dataclass, field

from kakapo_vg_engine.contracts.schemas import (
    PersistedMatchDTO,
    RiskCategory,
    SourceCandidateDTO,
    SourceVerificationStatus,
    VideoRecordDTO,
)

RISK_POLICY_VERSION = "risk-policy-v1"

_PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "youtube_data_api": "YouTube Data API v3",
    "youtube_oembed": "YouTube public oEmbed",
    "vimeo_oembed": "Vimeo public oEmbed",
    "acoustid": "AcoustID v2",
    "manual_url": "Manual reference URL",
}


@dataclass(frozen=True)
class RiskAssessmentResult:
    """Transparent multi-signal assessment separating similarity from legal determinations."""

    overall_risk: RiskCategory
    policy_version: str
    scan_scope: str  # "local_only" | "local_and_online"
    references_searched_video: int
    references_searched_audio: int
    references_searched_count: int
    audio_checked: bool
    licensing_verified: bool
    licensing_note: str | None
    matched_reference_count: int
    matched_segment_count: int
    total_matched_duration_sec: float
    coverage_ratio: float
    signal_counts: dict[str, int] = field(default_factory=dict)
    observed_transformations: list[str] = field(default_factory=list)
    source_candidate_count: int = 0
    confirmed_source_count: int = 0
    online_providers_used: list[str] = field(default_factory=list)
    rationale_bullets: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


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


def assess_video_risk(
    *,
    video: VideoRecordDTO,
    matches: list[PersistedMatchDTO],
    references_searched_video: int,
    references_searched_audio: int,
    collection_name: str | None = None,
    audio_checked: bool = False,
    licensing_verified: bool = False,
    licensing_note: str | None = None,
    scan_scope: str = "local_only",
    source_candidates: list[SourceCandidateDTO] | None = None,
    online_providers_used: list[str] | None = None,
) -> RiskAssessmentResult:
    """Classify local copyright investigation risk using transparent, deterministic rules.

    Important boundaries:
    - Zero searched references or incomplete analysis yields REVIEW_REQUIRED (never a false LOW).
    - Algorithm similarity confidence is strictly separated from ownership and licensing.
    - Never claims a video is copyright-free or legally cleared.
    """
    all_segments = [seg for match in matches for seg in match.segments]
    all_evidence = [ev for seg in all_segments for ev in seg.evidence]

    signal_counts: dict[str, int] = {
        "exact_file": 0,
        "exact_frame": 0,
        "perceptual_frame": 0,
        "ai_visual": 0,
        "temporal_sequence": 0,
        "audio_fingerprint": 0,
    }
    for ev in all_evidence:
        if ev.evidence_category in signal_counts:
            signal_counts[ev.evidence_category] += 1

    observed_transforms = sorted(
        {ind for seg in all_segments for ind in seg.transformation_indicators}
    )

    intervals = [
        (seg.query_start_sec, seg.query_end_sec)
        for seg in all_segments
        if seg.query_end_sec > seg.query_start_sec
    ]
    total_matched_dur = _union_duration(intervals)
    video_dur = (
        float(video.metadata.duration_seconds)
        if (video.metadata and video.metadata.duration_seconds)
        else 0.0
    )
    coverage_ratio = min(1.0, round(total_matched_dur / video_dur, 4)) if video_dur > 0.0 else 0.0

    total_refs_searched = max(0, references_searched_video) + max(0, references_searched_audio)
    has_analysis_inputs = (video.extracted_frame_count > 0) or (video.audio_fingerprint_count > 0)

    has_exact_file = signal_counts["exact_file"] > 0
    has_multimodal = any(seg.modality == "multimodal" for seg in all_segments)
    has_strong_visual = any(
        seg.modality in {"visual", "multimodal"}
        and seg.matched_duration_sec >= 4.0
        and seg.supporting_frame_count >= 3
        and seg.confidence_score >= 0.85
        for seg in all_segments
    )
    has_strong_audio = any(
        seg.modality in {"audio", "multimodal"}
        and seg.matched_duration_sec >= 4.0
        and seg.confidence_score >= 0.88
        for seg in all_segments
    )
    has_moderate_match = any(
        seg.confidence_score >= 0.72 or seg.matched_duration_sec >= 2.0 for seg in all_segments
    )

    rationale: list[str] = []

    if has_exact_file or has_multimodal or has_strong_visual or has_strong_audio:
        overall_risk = RiskCategory.HIGH
        if has_exact_file:
            rationale.append(
                "Exact binary file duplicate detected via identical SHA-256 checksum against "
                "a local reference."
            )
        if has_multimodal:
            mm_count = sum(1 for s in all_segments if s.modality == "multimodal")
            rationale.append(
                f"Independent visual temporal and audio fingerprint signals converged across "
                f"{mm_count} multimodal {'segment' if mm_count == 1 else 'segments'}."
            )
        if has_strong_visual:
            rationale.append(
                "Sustained visual temporal sequence alignment (>= 4.0s, >= 3 supporting frames, "
                ">= 85% match confidence) detected."
            )
        if has_strong_audio:
            rationale.append(
                "Sustained high-confidence audio fingerprint alignment (>= 4.0s, >= 88% bit "
                "similarity) detected."
            )
    elif has_moderate_match:
        overall_risk = RiskCategory.MEDIUM
        rationale.append(
            f"Detected {len(all_segments)} potentially similar "
            f"{'segment' if len(all_segments) == 1 else 'segments'} totaling "
            f"{total_matched_dur:.1f}s ({coverage_ratio * 100:.1f}% of clip duration); "
            "manual side-by-side review is recommended."
        )
    elif len(all_segments) > 0:
        overall_risk = RiskCategory.REVIEW_REQUIRED
        rationale.append(
            "Short or lower-confidence overlapping segments were found and require manual "
            "inspection to confirm or dismiss."
        )
    elif total_refs_searched == 0:
        overall_risk = RiskCategory.REVIEW_REQUIRED
        rationale.append(
            "Zero local reference videos or audio tracks were available in the searched scope; "
            "risk cannot be assessed as LOW without reference coverage."
        )
    elif not has_analysis_inputs:
        overall_risk = RiskCategory.REVIEW_REQUIRED
        rationale.append(
            "Neither extracted keyframes nor audio fingerprints exist for this video yet; run "
            "keyframe extraction and audio analysis for full local coverage."
        )
    else:
        overall_risk = RiskCategory.LOW
        rationale.append(
            f"No significant visual temporal or audio fingerprint matches were detected across "
            f"{references_searched_video} local reference "
            f"{'video' if references_searched_video == 1 else 'videos'} and "
            f"{references_searched_audio} local audio "
            f"{'reference' if references_searched_audio == 1 else 'references'}."
        )

    if observed_transforms:
        rationale.append(
            "Observed transformation indicators: " + ", ".join(observed_transforms) + "."
        )

    if licensing_verified:
        clean_note = (licensing_note or "").strip()
        note_suffix = f" ({clean_note})" if clean_note else ""
        rationale.append(
            f"User manually marked licensing/ownership as verified for this review{note_suffix}. "
            "Kakapo VG does not independently validate licenses."
        )

    candidates = list(source_candidates or [])
    confirmed_sources = sum(
        1 for c in candidates if c.verification_status == SourceVerificationStatus.USER_CONFIRMED
    )
    providers_used = sorted(
        {p for p in (online_providers_used or []) if p}
        | {c.provider for c in candidates if c.provider}
    )

    if candidates:
        rationale.append(
            f"Recorded {len(candidates)} external source "
            f"{'candidate' if len(candidates) == 1 else 'candidates'} "
            f"({confirmed_sources} user-confirmed) via optional online discovery. External "
            "metadata is reported separately and does not automatically modify the local "
            "similarity risk category."
        )

    scope_desc = (
        f"collection '{collection_name}'"
        if collection_name
        else "the full local Reference Library"
    )
    if scan_scope == "local_and_online":
        provider_labels = [
            _PROVIDER_DISPLAY_NAMES.get(p, p) for p in providers_used
        ] or ["Optional online discovery"]
        scope_limitation = (
            f"Scan scope: local_and_online (explicit user-initiated public lookups: "
            f"{', '.join(provider_labels)}; {len(candidates)} external source "
            f"{'candidate' if len(candidates) == 1 else 'candidates'} recorded). "
            "Kakapo VG did NOT query YouTube Content ID, Meta Rights Manager, or TikTok "
            "internal copyright databases, and did not upload video files or frames."
        )
    else:
        scope_limitation = (
            "Scan scope: local_only. Kakapo VG did NOT query YouTube Content ID, Meta Rights "
            "Manager, TikTok internal copyright databases, or any external online service."
        )

    limitations: list[str] = [
        (
            f"Searched strictly offline against {references_searched_video} local reference "
            f"{'video' if references_searched_video == 1 else 'videos'} and "
            f"{references_searched_audio} local audio "
            f"{'reference' if references_searched_audio == 1 else 'references'} in {scope_desc}."
        ),
        scope_limitation,
        (
            f"Audio analysis status: {'checked' if audio_checked else 'not checked'} "
            + (
                f"(engine: {video.audio_algorithm})."
                if audio_checked and video.audio_algorithm
                else "(clip had no audio stream or audio fingerprinting was skipped)."
            )
        ),
        (
            "Licensing & ownership verification: "
            + (
                "user-attested (self-reported only — not independently verified by Kakapo VG)."
                if licensing_verified
                else "not verified (default). Algorithm similarity never establishes ownership, "
                "licensing, fair use, or legal infringement."
            )
        ),
        (
            "A LOW risk category indicates only that no significant matches were found in the "
            "searched local references — it never certifies that a video is copyright-free or "
            "safe from third-party claims."
        ),
    ]

    if video.embedding_count == 0 and video.extracted_frame_count > 0:
        limitations.append(
            "No active ONNX AI visual embeddings were present for this clip; visual matching "
            "relied on perceptual hashing and structural spatial correlation."
        )

    return RiskAssessmentResult(
        overall_risk=overall_risk,
        policy_version=RISK_POLICY_VERSION,
        scan_scope=scan_scope,
        references_searched_video=max(0, references_searched_video),
        references_searched_audio=max(0, references_searched_audio),
        references_searched_count=total_refs_searched,
        audio_checked=audio_checked,
        licensing_verified=licensing_verified,
        licensing_note=(licensing_note.strip() or None) if licensing_note else None,
        matched_reference_count=len(matches),
        matched_segment_count=len(all_segments),
        total_matched_duration_sec=total_matched_dur,
        coverage_ratio=coverage_ratio,
        signal_counts=signal_counts,
        observed_transformations=observed_transforms,
        source_candidate_count=len(candidates),
        confirmed_source_count=confirmed_sources,
        online_providers_used=providers_used,
        rationale_bullets=rationale,
        limitations=limitations,
    )
