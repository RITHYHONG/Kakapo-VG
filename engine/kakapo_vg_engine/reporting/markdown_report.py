"""Deterministic Markdown investigation report renderer for Kakapo VG (M8)."""

from __future__ import annotations

from kakapo_vg_engine import __version__
from kakapo_vg_engine.contracts.schemas import (
    PersistedMatchDTO,
    SourceCandidateDTO,
    VideoRecordDTO,
)
from kakapo_vg_engine.reporting.risk import RiskAssessmentResult


def _esc_cell(value: str | None) -> str:
    if not value:
        return "—"
    cleaned = " ".join(value.replace("|", "\\|").splitlines()).strip()
    return cleaned or "—"


def _fmt_tc(seconds: float) -> str:
    total = max(0.0, float(seconds))
    mins = int(total // 60)
    rem = total - (mins * 60)
    return f"{mins:02d}:{rem:04.1f}"


def render_investigation_markdown(
    *,
    report_id: str,
    created_at: str,
    video: VideoRecordDTO,
    assessment: RiskAssessmentResult,
    matches: list[PersistedMatchDTO],
    source_candidates: list[SourceCandidateDTO] | None = None,
) -> str:
    """Render an explainable, archivable Markdown investigation report."""
    meta = video.metadata
    res_str = f"{meta.width}x{meta.height}" if (meta and meta.width and meta.height) else "Unknown"
    dur_str = f"{meta.duration_seconds:.2f}s" if (meta and meta.duration_seconds) else "Unknown"
    fps_str = f"{meta.fps:.2f} fps" if (meta and meta.fps) else "Unknown"
    v_codec = meta.video_codec if (meta and meta.video_codec) else "Unknown"
    a_codec = (
        meta.audio_codec
        if (meta and meta.has_audio and meta.audio_codec)
        else ("None" if (meta and not meta.has_audio) else "Unknown")
    )

    lines: list[str] = [
        f"# Kakapo VG Investigation Report — {_esc_cell(video.display_name)}",
        "",
        f"- **Report ID:** `{report_id}`",
        f"- **Generated (UTC):** `{created_at}`",
        f"- **Engine / Policy:** `kakapo-vg-engine {__version__}` / `{assessment.policy_version}`",
        f"- **Overall Risk Category:** **{assessment.overall_risk.value}**",
        f"- **Scan Scope:** `{assessment.scan_scope}`",
        (
            f"- **References Searched:** `{assessment.references_searched_count}` "
            f"({assessment.references_searched_video} videos, "
            f"{assessment.references_searched_audio} audio)"
        ),
        f"- **Audio Checked:** `{'Yes' if assessment.audio_checked else 'No'}`",
        (
            f"- **User Licensing Attestation:** "
            f"`{'Yes (self-reported)' if assessment.licensing_verified else 'No (unverified)'}`"
        ),
    ]
    if assessment.licensing_note:
        lines.append(f"- **Licensing Note:** {_esc_cell(assessment.licensing_note)}")

    lines.extend(
        [
            "",
            "## 1. Inspected Media Summary",
            "",
            "| Field | Value |",
            "|---|---|",
            f"| Display Name | {_esc_cell(video.display_name)} |",
            f"| Original Filename | `{_esc_cell(video.original_filename)}` |",
            f"| SHA-256 Checksum | `{video.sha256_checksum}` |",
            f"| Duration | {dur_str} |",
            f"| Resolution / FPS | {res_str} @ {fps_str} |",
            f"| Codecs (Video / Audio) | `{v_codec}` / `{a_codec}` |",
            (
                f"| Extracted Keyframes / Scenes | "
                f"{video.extracted_frame_count} / {video.scene_count} |"
            ),
            (
                f"| Visual AI Model | "
                f"`{video.embedded_model_key}` ({video.embedding_count} vectors)"
                if video.embedded_model_key
                else "| Visual AI Model | Not embedded (perceptual & spatial layer used)"
            ),
            (
                f"| Audio Engine | `{video.audio_algorithm}` "
                f"({video.audio_fingerprint_count} sub-fingerprints)"
                if video.audio_algorithm
                else "| Audio Engine | Not fingerprinted"
            ),
            "",
            "## 2. Assessment Rationale & Signal Breakdown",
            "",
        ]
    )

    for bullet in assessment.rationale_bullets:
        lines.append(f"- {bullet}")

    lines.extend(
        [
            "",
            "| Signal Category | Evidence Rows |",
            "|---|---:|",
            f"| Exact File (`exact_file`) | {assessment.signal_counts.get('exact_file', 0)} |",
            f"| Exact Frame (`exact_frame`) | {assessment.signal_counts.get('exact_frame', 0)} |",
            (
                f"| Perceptual & Spatial (`perceptual_frame`) | "
                f"{assessment.signal_counts.get('perceptual_frame', 0)} |"
            ),
            (
                f"| AI Visual Embeddings (`ai_visual`) | "
                f"{assessment.signal_counts.get('ai_visual', 0)} |"
            ),
            (
                f"| Temporal Sequence (`temporal_sequence`) | "
                f"{assessment.signal_counts.get('temporal_sequence', 0)} |"
            ),
            (
                f"| Audio Fingerprint (`audio_fingerprint`) | "
                f"{assessment.signal_counts.get('audio_fingerprint', 0)} |"
            ),
            "",
            f"- **Matched References:** `{assessment.matched_reference_count}`",
            f"- **Aligned Segments:** `{assessment.matched_segment_count}`",
            (
                f"- **Combined Matched Duration:** `{assessment.total_matched_duration_sec:.2f}s` "
                f"(`{assessment.coverage_ratio * 100:.1f}%` of draft duration)"
            ),
            "",
            "## 3. Matched References & Aligned Segments",
            "",
        ]
    )

    if not matches:
        lines.append(
            "_No aligned visual or audio segments were recorded against the searched local "
            "references._"
        )
        lines.append("")
    else:
        for idx, match in enumerate(matches, start=1):
            ref_name = (
                match.reference_video_name
                or match.reference_audio_name
                or "Local Reference"
            )
            ref_kind = "Reference Video" if match.reference_video_id else "Standalone Audio"
            vis_str = (
                f"{match.visual_similarity_score:.3f}"
                if match.visual_similarity_score is not None
                else "—"
            )
            aud_str = (
                f"{match.audio_similarity_score:.3f}"
                if match.audio_similarity_score is not None
                else "—"
            )
            lines.extend(
                [
                    f"### 3.{idx} {_esc_cell(ref_name)} ({ref_kind})",
                    "",
                    f"- **Match Risk Tier:** `{match.risk_category.value}`",
                    (
                        f"- **Matched Duration / Coverage:** `{match.matched_duration_sec:.2f}s` "
                        f"(`{match.coverage_ratio * 100:.1f}%`)"
                    ),
                    f"- **Visual Score / Audio Score:** `{vis_str}` / `{aud_str}`",
                    f"- **Summary:** {_esc_cell(match.summary)}",
                ]
            )
            if match.review_notes and match.review_notes.strip():
                lines.append(f"- **Manual Review Notes:** {_esc_cell(match.review_notes)}")
            lines.append("")

            if match.segments:
                header_row = (
                    "| Draft Range | Ref Range | Duration | Modality "
                    "| Frames | Confidence | Indicators |"
                )
                lines.extend(
                    [
                        header_row,
                        "|---|---|---:|---|---:|---:|---|",
                    ]
                )
                for seg in match.segments:
                    ind_str = (
                        ", ".join(seg.transformation_indicators)
                        if seg.transformation_indicators
                        else "none"
                    )
                    lines.append(
                        f"| `{_fmt_tc(seg.query_start_sec)}–{_fmt_tc(seg.query_end_sec)}` "
                        f"| `{_fmt_tc(seg.ref_start_sec)}–{_fmt_tc(seg.ref_end_sec)}` "
                        f"| {seg.matched_duration_sec:.1f}s "
                        f"| {seg.modality} "
                        f"| {seg.supporting_frame_count} "
                        f"| {seg.confidence_score * 100:.1f}% "
                        f"| {_esc_cell(ind_str)} |"
                    )
                lines.append("")
                lines.append("#### Supporting Evidence")
                lines.append("")
                for seg in match.segments:
                    for ev in seg.evidence:
                        lines.append(
                            f"- **[{ev.evidence_category}]** `{ev.detection_method}` "
                            f"(`{ev.metric_name}={ev.metric_value:.3f}`, "
                            f"algo `{ev.algorithm_version}`): {_esc_cell(ev.explanation)}"
                        )
                lines.append("")

    candidates = list(source_candidates or [])
    show_sources = bool(candidates) or assessment.scan_scope == "local_and_online"
    limitations_section_num = 5 if show_sources else 4

    if show_sources:
        lines.extend(
            [
                "## 4. External Source Candidates (Optional Online Discovery)",
                "",
            ]
        )
        if not candidates:
            lines.append(
                "_Explicit online discovery was run for this video, with no external source "
                "candidates saved._"
            )
            lines.append("")
        else:
            lines.extend(
                [
                    "| Provider | Status | Title | Channel / Author | Published | URL |",
                    "|---|---|---|---|---|---|",
                ]
            )
            for cand in candidates:
                lines.append(
                    f"| `{_esc_cell(cand.provider)}` "
                    f"| `{cand.verification_status.value}` "
                    f"| {_esc_cell(cand.title)} "
                    f"| {_esc_cell(cand.channel_or_author)} "
                    f"| {_esc_cell(cand.published_at)} "
                    f"| `{_esc_cell(cand.source_url)}` |"
                )
            lines.append("")
            noted = [c for c in candidates if c.evidence_notes and c.evidence_notes.strip()]
            if noted:
                lines.append("### External Source Reviewer Notes")
                lines.append("")
                for cand in noted:
                    label = _esc_cell(cand.title or cand.source_url)
                    lines.append(
                        f"- **{label}** (`{cand.verification_status.value}`): "
                        f"{_esc_cell(cand.evidence_notes)}"
                    )
                lines.append("")

    lines.extend(
        [
            f"## {limitations_section_num}. Scope, Limitations & Non-Legal Notice",
            "",
        ]
    )
    for lim in assessment.limitations:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)
