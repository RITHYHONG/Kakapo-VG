"""Pure-Python offline ReportLab PDF report generator (BSD-3-Clause) for Kakapo VG (M8)."""

from __future__ import annotations

import contextlib
import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from PIL import Image as PilImage
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, StyleSheet1, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus import Image as RLImage

from kakapo_vg_engine import __version__
from kakapo_vg_engine.contracts.schemas import (
    PersistedMatchDTO,
    RiskCategory,
    SourceCandidateDTO,
    VideoRecordDTO,
)
from kakapo_vg_engine.media.hashing import compute_file_sha256
from kakapo_vg_engine.reporting.risk import RiskAssessmentResult
from kakapo_vg_engine.security.paths import (
    PathSecurityError,
    ensure_confined_artifact_dir,
    resolve_confined_artifact_path,
)

_MAX_EMBEDDED_THUMBNAIL_PAIRS = 6


@dataclass(frozen=True)
class GeneratedPdfInfo:
    relative_path: str
    absolute_path: Path
    size_bytes: int
    sha256_checksum: str


def _safe_text(value: str | None) -> str:
    if not value:
        return "—"
    return xml_escape(str(value)).replace("\n", "<br/>")


def _fmt_tc(seconds: float) -> str:
    total = max(0.0, float(seconds))
    mins = int(total // 60)
    rem = total - (mins * 60)
    return f"{mins:02d}:{rem:04.1f}"


def _risk_color(risk: RiskCategory) -> colors.Color:
    if risk == RiskCategory.HIGH:
        return colors.HexColor("#B91C1C")
    if risk == RiskCategory.MEDIUM:
        return colors.HexColor("#B45309")
    if risk == RiskCategory.REVIEW_REQUIRED:
        return colors.HexColor("#1D4ED8")
    return colors.HexColor("#15803D")


def _build_styles() -> StyleSheet1:
    base = getSampleStyleSheet()
    styles = StyleSheet1()
    styles.add(
        ParagraphStyle(
            name="TitleDoc",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=17,
            leading=22,
            textColor=colors.HexColor("#111827"),
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SubtitleDoc",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#4B5563"),
            spaceAfter=10,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionHeading",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=16,
            textColor=colors.HexColor("#111827"),
            spaceBefore=12,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SubHeading",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=14,
            textColor=colors.HexColor("#1F2937"),
            spaceBefore=8,
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="Body",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#1F2937"),
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="MonoSmall",
            parent=base["Normal"],
            fontName="Courier",
            fontSize=7.8,
            leading=10.5,
            textColor=colors.HexColor("#374151"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="Caption",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=10,
            textColor=colors.HexColor("#6B7280"),
        )
    )
    return styles


def _load_thumbnail_flowable(
    artifacts_dir: Path,
    relative_path: str,
    *,
    max_width_pts: float = 2.6 * inch,
    max_height_pts: float = 1.48 * inch,
) -> RLImage | None:
    try:
        resolved = resolve_confined_artifact_path(artifacts_dir, relative_path, must_exist=True)
    except PathSecurityError:
        return None
    try:
        with PilImage.open(resolved) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((480, 270), PilImage.Resampling.LANCZOS)
            w_px, h_px = rgb.size
            if w_px <= 0 or h_px <= 0:
                return None
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=80)
            buf.seek(0)
            scale = min(max_width_pts / float(w_px), max_height_pts / float(h_px))
            return RLImage(buf, width=w_px * scale, height=h_px * scale)
    except OSError:
        return None


def export_investigation_pdf(
    *,
    report_id: str,
    created_at: str,
    artifacts_dir: Path,
    video: VideoRecordDTO,
    assessment: RiskAssessmentResult,
    matches: list[PersistedMatchDTO],
    frame_rel_paths: dict[str, str] | None = None,
    source_candidates: list[SourceCandidateDTO] | None = None,
) -> GeneratedPdfInfo:
    """Render and atomically persist a local offline ReportLab PDF report."""
    report_dir = ensure_confined_artifact_dir(artifacts_dir, "reports", report_id)
    final_path = report_dir / "report.pdf"
    tmp_path = report_dir / "report.pdf.tmp"
    rel_map = frame_rel_paths or {}

    styles = _build_styles()
    story: list[Any] = []

    # Header block
    story.append(Paragraph("Kakapo VG — Local Video Investigation Report", styles["TitleDoc"]))
    story.append(
        Paragraph(
            f"Report ID: {_safe_text(report_id)} &nbsp;|&nbsp; Generated (UTC): "
            f"{_safe_text(created_at)} &nbsp;|&nbsp; Engine: kakapo-vg-engine {__version__} "
            f"({_safe_text(assessment.policy_version)})",
            styles["SubtitleDoc"],
        )
    )
    story.append(HRFlowable(width="100%", thickness=0.8, color=colors.HexColor("#D1D5DB")))
    story.append(Spacer(1, 8))

    # Executive Risk Summary Banner Table
    risk_col = _risk_color(assessment.overall_risk)
    summary_rows = [
        [
            Paragraph("<b>Overall Risk Category</b>", styles["Body"]),
            Paragraph(
                f"<font color='{risk_col.hexval()}'><b>{assessment.overall_risk.value}</b></font>",
                styles["Body"],
            ),
            Paragraph("<b>Scan Scope</b>", styles["Body"]),
            Paragraph(_safe_text(assessment.scan_scope), styles["MonoSmall"]),
        ],
        [
            Paragraph("<b>References Searched</b>", styles["Body"]),
            Paragraph(
                f"{assessment.references_searched_count} "
                f"({assessment.references_searched_video} video, "
                f"{assessment.references_searched_audio} audio)",
                styles["Body"],
            ),
            Paragraph("<b>Matched Coverage</b>", styles["Body"]),
            Paragraph(
                f"{assessment.total_matched_duration_sec:.1f}s "
                f"({assessment.coverage_ratio * 100:.1f}%)",
                styles["Body"],
            ),
        ],
        [
            Paragraph("<b>Audio Checked</b>", styles["Body"]),
            Paragraph("Yes" if assessment.audio_checked else "No", styles["Body"]),
            Paragraph("<b>Licensing Verified</b>", styles["Body"]),
            Paragraph(
                "Yes (user-attested)" if assessment.licensing_verified else "No (unverified)",
                styles["Body"],
            ),
        ],
    ]
    summary_table = Table(
        summary_rows,
        colWidths=[1.55 * inch, 1.85 * inch, 1.45 * inch, 1.85 * inch],
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F9FAFB")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E5E7EB")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(summary_table)
    story.append(Spacer(1, 8))

    # Inspected Video Metadata
    story.append(Paragraph("1. Inspected Media Summary", styles["SectionHeading"]))
    meta = video.metadata
    res_str = f"{meta.width}x{meta.height}" if (meta and meta.width and meta.height) else "—"
    dur_str = f"{meta.duration_seconds:.2f}s" if (meta and meta.duration_seconds) else "—"
    fps_str = f"{meta.fps:.2f} fps" if (meta and meta.fps) else "—"
    codecs_str = (
        f"{meta.video_codec or '—'} / {meta.audio_codec or 'none'}" if meta else "—"
    )
    meta_rows = [
        ["Display Name", Paragraph(_safe_text(video.display_name), styles["Body"])],
        ["Original File", Paragraph(_safe_text(video.original_filename), styles["MonoSmall"])],
        ["SHA-256", Paragraph(_safe_text(video.sha256_checksum), styles["MonoSmall"])],
        ["Duration / Resolution", f"{dur_str}  |  {res_str} @ {fps_str}"],
        ["Codecs (Video / Audio)", codecs_str],
        [
            "Keyframes / Scenes",
            f"{video.extracted_frame_count} frames / {video.scene_count} scenes",
        ],
        [
            "AI / Audio Engines",
            Paragraph(
                _safe_text(
                    f"Visual: {video.embedded_model_key or 'Perceptual + Spatial only'} | "
                    f"Audio: {video.audio_algorithm or 'Not fingerprinted'}"
                ),
                styles["Body"],
            ),
        ],
    ]
    meta_table = Table(meta_rows, colWidths=[1.7 * inch, 5.0 * inch])
    meta_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#374151")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E5E7EB")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(meta_table)

    # Rationale & Signal Breakdown
    story.append(Paragraph("2. Assessment Rationale & Detection Signals", styles["SectionHeading"]))
    for bullet in assessment.rationale_bullets:
        story.append(Paragraph(f"&bull; {_safe_text(bullet)}", styles["Body"]))

    sig_rows = [
        ["Signal Category", "Evidence Rows"],
        ["Exact File (SHA-256)", str(assessment.signal_counts.get("exact_file", 0))],
        ["Exact Frame (SHA-256)", str(assessment.signal_counts.get("exact_frame", 0))],
        [
            "Perceptual & Spatial ZNCC",
            str(assessment.signal_counts.get("perceptual_frame", 0)),
        ],
        ["AI Visual Embeddings", str(assessment.signal_counts.get("ai_visual", 0))],
        [
            "Temporal Sequence Alignment",
            str(assessment.signal_counts.get("temporal_sequence", 0)),
        ],
        [
            "Audio Fingerprint Alignment",
            str(assessment.signal_counts.get("audio_fingerprint", 0)),
        ],
    ]
    sig_table = Table(sig_rows, colWidths=[4.8 * inch, 1.9 * inch])
    sig_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E5E7EB")),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(Spacer(1, 4))
    story.append(sig_table)

    # Matched References, Aligned Segments & Visual Previews
    story.append(Paragraph("3. Matched References & Evidence", styles["SectionHeading"]))
    embedded_pairs = 0

    if not matches:
        story.append(
            Paragraph(
                "No aligned visual or audio segments were recorded against the searched local "
                "references.",
                styles["Body"],
            )
        )
    else:
        for idx, match in enumerate(matches, start=1):
            ref_name = (
                match.reference_video_name
                or match.reference_audio_name
                or "Local Reference"
            )
            ref_kind = "Reference Video" if match.reference_video_id else "Standalone Audio"
            block: list[Any] = [
                Paragraph(
                    f"3.{idx} {_safe_text(ref_name)} ({ref_kind}) — "
                    f"<b>{match.risk_category.value}</b>",
                    styles["SubHeading"],
                ),
                Paragraph(_safe_text(match.summary), styles["Body"]),
            ]
            if match.review_notes and match.review_notes.strip():
                block.append(
                    Paragraph(
                        f"<b>Manual Review Notes:</b> {_safe_text(match.review_notes)}",
                        styles["Body"],
                    )
                )

            if match.segments:
                seg_rows: list[list[Any]] = [
                    ["Draft Range", "Ref Range", "Dur", "Modality", "Conf", "Indicators"]
                ]
                for seg in match.segments:
                    ind_text = (
                        ", ".join(seg.transformation_indicators)
                        if seg.transformation_indicators
                        else "—"
                    )
                    seg_rows.append(
                        [
                            f"{_fmt_tc(seg.query_start_sec)}–{_fmt_tc(seg.query_end_sec)}",
                            f"{_fmt_tc(seg.ref_start_sec)}–{_fmt_tc(seg.ref_end_sec)}",
                            f"{seg.matched_duration_sec:.1f}s",
                            seg.modality,
                            f"{seg.confidence_score * 100:.0f}%",
                            Paragraph(_safe_text(ind_text), styles["Caption"]),
                        ]
                    )
                seg_table = Table(
                    seg_rows,
                    colWidths=[
                        1.2 * inch,
                        1.2 * inch,
                        0.6 * inch,
                        0.9 * inch,
                        0.65 * inch,
                        2.15 * inch,
                    ],
                )
                seg_table.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F3F4F6")),
                            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                            ("FONTSIZE", (0, 0), (-1, -1), 8),
                            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D1D5DB")),
                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 5),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                            ("TOPPADDING", (0, 0), (-1, -1), 3),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                        ]
                    )
                )
                block.append(seg_table)
                block.append(Spacer(1, 4))

                # Granular evidence bullets + bounded side-by-side frame thumbnail pair
                for seg in match.segments:
                    pair_rendered_for_seg = False
                    for ev in seg.evidence:
                        block.append(
                            Paragraph(
                                f"&bull; <b>[{_safe_text(ev.evidence_category)}]</b> "
                                f"{_safe_text(ev.detection_method)} "
                                f"({_safe_text(ev.metric_name)}={ev.metric_value:.3f}, "
                                f"{_safe_text(ev.algorithm_version)}): "
                                f"{_safe_text(ev.explanation)}",
                                styles["Caption"],
                            )
                        )
                        if (
                            not pair_rendered_for_seg
                            and embedded_pairs < _MAX_EMBEDDED_THUMBNAIL_PAIRS
                            and ev.query_frame_id
                            and ev.reference_frame_id
                            and ev.query_frame_id in rel_map
                            and ev.reference_frame_id in rel_map
                        ):
                            q_img = _load_thumbnail_flowable(
                                artifacts_dir, rel_map[ev.query_frame_id]
                            )
                            r_img = _load_thumbnail_flowable(
                                artifacts_dir, rel_map[ev.reference_frame_id]
                            )
                            if q_img is not None and r_img is not None:
                                q_tc = (
                                    _fmt_tc(ev.query_timestamp_sec)
                                    if ev.query_timestamp_sec is not None
                                    else ""
                                )
                                r_tc = (
                                    _fmt_tc(ev.reference_timestamp_sec)
                                    if ev.reference_timestamp_sec is not None
                                    else ""
                                )
                                thumb_table = Table(
                                    [
                                        [
                                            Paragraph(
                                                f"<b>Draft Frame</b> ({q_tc})",
                                                styles["Caption"],
                                            ),
                                            Paragraph(
                                                f"<b>Reference Frame</b> ({r_tc})",
                                                styles["Caption"],
                                            ),
                                        ],
                                        [q_img, r_img],
                                    ],
                                    colWidths=[3.35 * inch, 3.35 * inch],
                                )
                                thumb_table.setStyle(
                                    TableStyle(
                                        [
                                            (
                                                "BOX",
                                                (0, 0),
                                                (-1, -1),
                                                0.4,
                                                colors.HexColor("#D1D5DB"),
                                            ),
                                            ("ALIGN", (0, 1), (-1, 1), "CENTER"),
                                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                            ("TOPPADDING", (0, 0), (-1, -1), 4),
                                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                                        ]
                                    )
                                )
                                block.append(Spacer(1, 4))
                                block.append(thumb_table)
                                block.append(Spacer(1, 4))
                                embedded_pairs += 1
                                pair_rendered_for_seg = True

            story.append(KeepTogether(block[:4]))
            for extra in block[4:]:
                story.append(extra)
            story.append(Spacer(1, 6))

    # Optional Section 4: External Source Candidates (M9)
    candidates = list(source_candidates or [])
    show_sources = bool(candidates) or assessment.scan_scope == "local_and_online"
    limitations_section_num = 5 if show_sources else 4

    if show_sources:
        story.append(
            Paragraph(
                "4. External Source Candidates (Optional Online Discovery)",
                styles["SectionHeading"],
            )
        )
        if not candidates:
            story.append(
                Paragraph(
                    "Explicit online discovery was run for this video, with no external source "
                    "candidates saved.",
                    styles["Body"],
                )
            )
        else:
            cand_rows: list[list[Any]] = [
                ["Provider", "Status", "Title / Channel / Published", "Source URL"]
            ]
            for cand in candidates:
                detail_parts = [cand.title or "Untitled external source"]
                if cand.channel_or_author:
                    detail_parts.append(f"Author: {cand.channel_or_author}")
                if cand.published_at:
                    detail_parts.append(f"Published: {cand.published_at}")
                if cand.evidence_notes and cand.evidence_notes.strip():
                    detail_parts.append(f"Notes: {cand.evidence_notes.strip()}")
                cand_rows.append(
                    [
                        Paragraph(_safe_text(cand.provider), styles["MonoSmall"]),
                        Paragraph(_safe_text(cand.verification_status.value), styles["Caption"]),
                        Paragraph(
                            "<br/>".join(_safe_text(part) for part in detail_parts),
                            styles["Caption"],
                        ),
                        Paragraph(_safe_text(cand.source_url), styles["MonoSmall"]),
                    ]
                )
            cand_table = Table(
                cand_rows,
                colWidths=[1.15 * inch, 0.9 * inch, 2.45 * inch, 2.2 * inch],
            )
            cand_table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F3F4F6")),
                        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                        ("FONTSIZE", (0, 0), (-1, -1), 7.8),
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D1D5DB")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 5),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story.append(cand_table)
            story.append(Spacer(1, 6))

    # Mandatory Scope, Limitations & Non-Legal Disclosure
    story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#D1D5DB")))
    story.append(
        Paragraph(
            f"{limitations_section_num}. Scope, Limitations & Non-Legal Notice",
            styles["SectionHeading"],
        )
    )
    for lim in assessment.limitations:
        story.append(Paragraph(f"&bull; {_safe_text(lim)}", styles["Body"]))

    def _draw_footer(canvas_obj: Any, doc_obj: Any) -> None:
        canvas_obj.saveState()
        canvas_obj.setFont("Helvetica", 7.5)
        canvas_obj.setFillColor(colors.HexColor("#6B7280"))
        canvas_obj.drawString(
            0.75 * inch,
            0.45 * inch,
            f"Kakapo VG Local Investigation Report · {report_id} · Non-legal similarity evidence",
        )
        canvas_obj.drawRightString(
            letter[0] - 0.75 * inch,
            0.45 * inch,
            f"Page {doc_obj.page}",
        )
        canvas_obj.restoreState()

    try:
        doc = SimpleDocTemplate(
            str(tmp_path),
            pagesize=letter,
            leftMargin=0.75 * inch,
            rightMargin=0.75 * inch,
            topMargin=0.7 * inch,
            bottomMargin=0.75 * inch,
            title=f"Kakapo VG Report - {video.display_name}",
            author=f"Kakapo VG {__version__}",
        )
        doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
        os.replace(tmp_path, final_path)
    finally:
        with contextlib.suppress(OSError):
            if tmp_path.exists():
                tmp_path.unlink()

    size_bytes = final_path.stat().st_size
    checksum = compute_file_sha256(final_path)
    return GeneratedPdfInfo(
        relative_path=f"reports/{report_id}/report.pdf",
        absolute_path=final_path,
        size_bytes=size_bytes,
        sha256_checksum=checksum,
    )
