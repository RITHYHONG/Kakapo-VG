"""Multimodal visual + audio temporal matching and explainable evidence aggregation (M7)."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from kakapo_vg_engine.audio.fingerprint import active_audio_algorithm
from kakapo_vg_engine.audio.matcher import AudioReferenceMatch, match_audio_against_candidates
from kakapo_vg_engine.contracts.schemas import ProcessingProfile, RiskCategory, VideoRole
from kakapo_vg_engine.db import repository
from kakapo_vg_engine.db.models import (
    CollectionVideo,
    ExtractedFrame,
    FrameEmbedding,
    IndexVersion,
    ReferenceCollection,
    Video,
)
from kakapo_vg_engine.indexing.manager import VisualIndexManager
from kakapo_vg_engine.matching.temporal import (
    TEMPORAL_ALGORITHM_VERSION,
    AlignedVisualSegment,
    align_video_pair_temporally,
)
from kakapo_vg_engine.matching.transforms import (
    AugmentationConfig,
    FrameSpatialData,
    extract_frame_spatial_features,
)
from kakapo_vg_engine.media.hashing import OperationCancelledError
from kakapo_vg_engine.security.paths import PathSecurityError, resolve_confined_artifact_path
from kakapo_vg_engine.vision.embedder import OnnxVisualEmbedder, load_video_embedding_matrix
from kakapo_vg_engine.vision.model_manager import ModelManager
from kakapo_vg_engine.vision.perceptual import PERCEPTUAL_ALGORITHM_VERSION
from kakapo_vg_engine.vision.similarity import FrameVisualInput

_DEFAULT_LIMITATION = (
    "Preliminary local similarity evidence only; does not establish copyright ownership, "
    "licensing, fair use, or legal clearance."
)


@dataclass(frozen=True)
class AggregatedEvidenceItem:
    evidence_category: str
    detection_method: str
    query_frame_id: str | None
    reference_frame_id: str | None
    metric_name: str
    metric_value: float
    algorithm_version: str
    explanation: str
    limitations_note: str


@dataclass(frozen=True)
class AggregatedSegmentItem:
    modality: str  # visual | audio | multimodal
    query_start_sec: float
    query_end_sec: float
    ref_start_sec: float
    ref_end_sec: float
    matched_duration_sec: float
    supporting_frame_count: int
    confidence_score: float
    transformation_indicators: list[str]
    evidence: list[AggregatedEvidenceItem]


@dataclass(frozen=True)
class AggregatedMatchResult:
    reference_video_id: str | None
    reference_audio_id: str | None
    reference_display_name: str
    risk_category: RiskCategory
    visual_similarity_score: float | None
    audio_similarity_score: float | None
    matched_duration_sec: float
    coverage_ratio: float
    summary: str
    segments: list[AggregatedSegmentItem]


@dataclass(frozen=True)
class LibrarySegmentMatchOutcome:
    query_video_id: str
    searched_video_references: int
    searched_audio_references: int
    matches: list[AggregatedMatchResult] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


def _load_video_frames_with_paths(
    session: Session,
    artifacts_dir: Path,
    video_id: str,
) -> tuple[list[FrameVisualInput], list[tuple[str, Path]]]:
    pairs = repository.list_video_frames_with_fingerprints(session, video_id)
    inputs: list[FrameVisualInput] = []
    paths: list[tuple[str, Path]] = []
    for frame, fp in pairs:
        inputs.append(
            FrameVisualInput(
                frame_id=frame.id,
                frame_index=frame.frame_index,
                timestamp_sec=frame.timestamp_sec,
                sha256_checksum=frame.sha256_checksum,
                phash_hex=fp.phash_hex if fp else None,
                dhash_hex=fp.dhash_hex if fp else None,
                color_hist_blob=fp.color_hist_blob if fp else None,
            )
        )
        with contextlib.suppress(PathSecurityError):
            resolved = resolve_confined_artifact_path(
                artifacts_dir, frame.relative_path, must_exist=True
            )
            paths.append((frame.id, resolved))
    return inputs, paths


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


def _build_visual_segment_evidence(
    seg: AlignedVisualSegment,
    *,
    exact_file_match: bool,
    model_version_label: str | None,
) -> list[AggregatedEvidenceItem]:
    items: list[AggregatedEvidenceItem] = []
    best_corr = max(seg.correspondences, key=lambda c: c.score)

    if exact_file_match:
        items.append(
            AggregatedEvidenceItem(
                evidence_category="exact_file",
                detection_method="sha256_file_checksum",
                query_frame_id=best_corr.query_frame_id,
                reference_frame_id=best_corr.ref_frame_id,
                metric_name="sha256_exact_match",
                metric_value=1.0,
                algorithm_version="sha256",
                explanation="Query and reference files share an identical SHA-256 checksum.",
                limitations_note=_DEFAULT_LIMITATION,
            )
        )

    if any(c.exact_frame for c in seg.correspondences):
        ex_corr = next(c for c in seg.correspondences if c.exact_frame)
        items.append(
            AggregatedEvidenceItem(
                evidence_category="exact_frame",
                detection_method="sha256_frame_checksum",
                query_frame_id=ex_corr.query_frame_id,
                reference_frame_id=ex_corr.ref_frame_id,
                metric_name="exact_frame_matches",
                metric_value=float(sum(1 for c in seg.correspondences if c.exact_frame)),
                algorithm_version="sha256",
                explanation="Extracted keyframes matched identically by SHA-256 frame digest.",
                limitations_note=_DEFAULT_LIMITATION,
            )
        )

    if seg.mean_clip_cosine is not None and model_version_label:
        items.append(
            AggregatedEvidenceItem(
                evidence_category="ai_visual",
                detection_method="onnx_clip_cosine",
                query_frame_id=best_corr.query_frame_id,
                reference_frame_id=best_corr.ref_frame_id,
                metric_name="mean_clip_cosine",
                metric_value=seg.mean_clip_cosine,
                algorithm_version=model_version_label,
                explanation=(
                    f"AI visual embeddings aligned across {seg.supporting_frame_count} keyframes "
                    f"(mean cosine {seg.mean_clip_cosine:.3f})."
                ),
                limitations_note=_DEFAULT_LIMITATION,
            )
        )

    if seg.mean_zncc_similarity is not None or seg.mean_phash_similarity is not None:
        metric_name = (
            "mean_spatial_zncc" if seg.mean_zncc_similarity is not None else "mean_phash_similarity"
        )
        metric_val = (
            seg.mean_zncc_similarity
            if seg.mean_zncc_similarity is not None
            else (seg.mean_phash_similarity or 0.0)
        )
        detail_bits: list[str] = []
        if seg.mean_phash_similarity is not None:
            detail_bits.append(f"pHash {seg.mean_phash_similarity:.3f}")
        if seg.mean_zncc_similarity is not None:
            detail_bits.append(f"structural ZNCC {seg.mean_zncc_similarity:.3f}")
        if seg.transformation_indicators:
            detail_bits.append(f"indicators: {', '.join(seg.transformation_indicators)}")
        items.append(
            AggregatedEvidenceItem(
                evidence_category="perceptual_frame",
                detection_method="perceptual_and_spatial_zncc",
                query_frame_id=best_corr.query_frame_id,
                reference_frame_id=best_corr.ref_frame_id,
                metric_name=metric_name,
                metric_value=metric_val,
                algorithm_version=PERCEPTUAL_ALGORITHM_VERSION,
                explanation="Visual perceptual & spatial check: " + "; ".join(detail_bits) + ".",
                limitations_note=_DEFAULT_LIMITATION,
            )
        )

    speed_note = (
        f" at ~{seg.estimated_speed_factor:.2f}x playback speed"
        if "speed_change" in seg.transformation_indicators
        else ""
    )
    items.append(
        AggregatedEvidenceItem(
            evidence_category="temporal_sequence",
            detection_method="ransac_monotonic_alignment",
            query_frame_id=best_corr.query_frame_id,
            reference_frame_id=best_corr.ref_frame_id,
            metric_name="aligned_duration_sec",
            metric_value=seg.matched_duration_sec,
            algorithm_version=TEMPORAL_ALGORITHM_VERSION,
            explanation=(
                f"{seg.supporting_frame_count} keyframes aligned monotonically over "
                f"{seg.matched_duration_sec:.1f}s{speed_note} "
                f"(mean timing residual {seg.mean_alignment_residual_sec:.2f}s)."
            ),
            limitations_note=_DEFAULT_LIMITATION,
        )
    )
    return items


def _build_audio_segment_evidence(
    *,
    algorithm: str,
    mean_sim: float,
    ber: float,
    subfp_count: int,
    matched_dur: float,
    classification: str,
) -> AggregatedEvidenceItem:
    return AggregatedEvidenceItem(
        evidence_category="audio_fingerprint",
        detection_method="audio_subfingerprint_alignment",
        query_frame_id=None,
        reference_frame_id=None,
        metric_name="mean_bit_similarity",
        metric_value=round(mean_sim, 4),
        algorithm_version=algorithm,
        explanation=(
            f"Audio fingerprint aligned {matched_dur:.1f}s ({subfp_count} sub-fingerprints, "
            f"{mean_sim * 100:.1f}% bit similarity, BER {ber:.3f}, {classification})."
        ),
        limitations_note=(
            "Audio fingerprint alignment detects acoustic overlap locally and does not verify "
            "music licensing or ownership."
        ),
    )


def _preliminary_risk_category(
    *,
    exact_file_match: bool,
    segments: list[AggregatedSegmentItem],
    best_visual: float | None,
    best_audio: float | None,
    total_matched_dur: float,
) -> RiskCategory:
    """Assign conservative preliminary M7 evidence tier (formal M8 risk policy comes in M8)."""
    if exact_file_match:
        return RiskCategory.HIGH
    if any(s.modality == "multimodal" for s in segments):
        return RiskCategory.HIGH
    if (
        best_visual is not None
        and best_visual >= 0.85
        and total_matched_dur >= 4.0
        and any(s.supporting_frame_count >= 3 for s in segments)
    ):
        return RiskCategory.HIGH
    if best_audio is not None and best_audio >= 0.88 and total_matched_dur >= 4.0:
        return RiskCategory.HIGH
    if (best_visual is not None and best_visual >= 0.78) or (
        best_audio is not None and best_audio >= 0.78
    ):
        return RiskCategory.MEDIUM
    return RiskCategory.REVIEW_REQUIRED


def run_multimodal_library_matching(
    session: Session,
    *,
    query_video_id: str,
    artifacts_dir: Path,
    index_manager: VisualIndexManager,
    model_manager: ModelManager,
    embedder: OnnxVisualEmbedder,
    profile: ProcessingProfile,
    hardware_acceleration: str = "auto",
    max_cpu_threads: int | None = None,
    fpcalc_bin: str | None = None,
    collection_id: str | None = None,
    enable_mirror: bool | None = None,
    enable_crop: bool | None = None,
    enable_border_trim: bool | None = None,
    include_audio: bool = True,
    max_references: int = 20,
    cancel_check: Callable[[], bool] | None = None,
    on_stage_matching: Callable[[int], None] | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> LibrarySegmentMatchOutcome:
    """Run multi-stage offline visual temporal + audio alignment against the local library."""
    query_video = session.get(Video, query_video_id)
    if query_video is None:
        raise KeyError("VIDEO_NOT_FOUND")

    collection_name: str | None = None
    ref_stmt = select(Video).where(
        Video.role == VideoRole.REFERENCE.value,
        Video.id != query_video_id,
    )
    if collection_id:
        col = session.get(ReferenceCollection, collection_id)
        if col is None:
            raise KeyError("COLLECTION_NOT_FOUND")
        collection_name = col.name
        ref_stmt = ref_stmt.join(
            CollectionVideo, CollectionVideo.video_id == Video.id
        ).where(CollectionVideo.collection_id == collection_id)

    scoped_refs = list(session.scalars(ref_stmt.order_by(Video.created_at.desc())).all())
    scoped_by_id = {v.id: v for v in scoped_refs}

    config = AugmentationConfig.for_profile(
        profile,
        enable_mirror=enable_mirror,
        enable_crop=enable_crop,
        enable_border_trim=enable_border_trim,
    )

    q_meta = query_video.video_metadata
    q_dur = float(q_meta.duration_seconds) if (q_meta and q_meta.duration_seconds) else 0.0
    q_res = (q_meta.width, q_meta.height) if (q_meta and q_meta.width and q_meta.height) else None

    if progress_callback:
        progress_callback(15.0, "Loading query keyframes and spatial descriptors…")

    q_inputs, q_paths = _load_video_frames_with_paths(session, artifacts_dir, query_video_id)
    q_spatial: dict[str, FrameSpatialData] = {}
    if q_paths:
        q_spatial = extract_frame_spatial_features(
            q_paths,
            allow_border_trim=config.enable_border_trim,
            allow_mirror=config.enable_mirror,
            cancel_check=cancel_check,
        )

    if cancel_check and cancel_check():
        raise OperationCancelledError("Segment matching cancelled by user.")

    # Resolve optional active ONNX visual model & query embeddings (plus mirrored query pass)
    active_idx: IndexVersion | None = None
    active_mv_id: str | None = None
    model_version_label: str | None = None
    query_embs = None
    query_mirror_embs = None
    query_crop_embs = None

    resolved_model = model_manager.resolve_active_installed_model(session)
    if resolved_model is not None:
        ver, reg, onnx_path, preprocess_profile = resolved_model
        active_mv_id = ver.id
        model_version_label = f"{reg.model_key} ({ver.format})"
        active_idx = session.scalar(
            select(IndexVersion)
            .where(
                IndexVersion.index_type == "visual_vector",
                IndexVersion.model_version_id == active_mv_id,
                IndexVersion.status == "active",
            )
            .order_by(IndexVersion.updated_at.desc())
            .limit(1)
        )
        q_emb_rows = [
            (str(fid), int(dim), int(off), str(rel))
            for fid, dim, off, rel in session.execute(
                select(
                    FrameEmbedding.frame_id,
                    FrameEmbedding.embedding_dim,
                    FrameEmbedding.storage_offset_bytes,
                    FrameEmbedding.storage_relative_path,
                )
                .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                .where(
                    ExtractedFrame.video_id == query_video_id,
                    FrameEmbedding.model_version_id == active_mv_id,
                )
                .order_by(ExtractedFrame.frame_index.asc())
            ).all()
        ]
        if q_emb_rows:
            with contextlib.suppress(PathSecurityError):
                query_embs = load_video_embedding_matrix(
                    artifacts_dir=artifacts_dir,
                    embedding_rows=q_emb_rows,
                )

        # Profile-aware query-time mirrored ONNX pass (single resident session, in-memory only)
        if config.enable_mirror and q_paths and query_embs is not None:
            if progress_callback:
                progress_callback(28.0, "Running mirrored visual query pass…")
            mirrored_imgs: list[tuple[str, Image.Image]] = []
            for fid, img_path in q_paths:
                if cancel_check and cancel_check():
                    raise OperationCancelledError("Segment matching cancelled by user.")
                try:
                    with Image.open(img_path) as im:
                        mirrored_imgs.append((fid, ImageOps.mirror(im.convert("RGB"))))
                except OSError:
                    continue
            if mirrored_imgs:
                with contextlib.suppress(Exception):
                    mat = embedder.embed_in_memory_images(
                        images=[im for _, im in mirrored_imgs],
                        model_version_id=ver.id,
                        onnx_path=onnx_path,
                        expected_sha256=ver.expected_sha256,
                        preprocess_profile=preprocess_profile,
                        profile=profile,
                        hardware_acceleration=hardware_acceleration,
                        max_cpu_threads=max_cpu_threads,
                        cancel_check=cancel_check,
                    )
                    query_mirror_embs = ([fid for fid, _ in mirrored_imgs], mat)

        # Performance-profile query-time center-crop ONNX pass for cropped candidate recall
        if config.enable_crop_embedding and q_paths and query_embs is not None:
            if progress_callback:
                progress_callback(33.0, "Running center-crop visual query pass…")
            cropped_imgs: list[tuple[str, Image.Image]] = []
            for fid, img_path in q_paths:
                if cancel_check and cancel_check():
                    raise OperationCancelledError("Segment matching cancelled by user.")
                try:
                    with Image.open(img_path) as im:
                        rgb = im.convert("RGB")
                        w, h = rgb.size
                        mx = int(w * 0.125)
                        my = int(h * 0.125)
                        if w - 2 * mx >= 16 and h - 2 * my >= 16:
                            cropped_imgs.append((fid, rgb.crop((mx, my, w - mx, h - my))))
                except OSError:
                    continue
            if cropped_imgs:
                with contextlib.suppress(Exception):
                    crop_mat = embedder.embed_in_memory_images(
                        images=[im for _, im in cropped_imgs],
                        model_version_id=ver.id,
                        onnx_path=onnx_path,
                        expected_sha256=ver.expected_sha256,
                        preprocess_profile=preprocess_profile,
                        profile=profile,
                        hardware_acceleration=hardware_acceleration,
                        max_cpu_threads=max_cpu_threads,
                        cancel_check=cancel_check,
                    )
                    query_crop_embs = ([fid for fid, _ in cropped_imgs], crop_mat)

    # Stage 1: Visual candidate retrieval (exact SHA-256 + USearch original/mirrored + scoped refs)
    candidate_ref_ids: list[str] = []
    seen_ref_ids: set[str] = set()

    def _add_candidate(vid_id: str) -> None:
        if vid_id in scoped_by_id and vid_id not in seen_ref_ids:
            seen_ref_ids.add(vid_id)
            candidate_ref_ids.append(vid_id)

    for ref_vid in scoped_refs:
        if ref_vid.sha256_checksum == query_video.sha256_checksum:
            _add_candidate(ref_vid.id)

    # Sub-linear USearch retrieval when active index exists (plus mirrored query vectors!)
    if active_idx is not None and query_embs is not None and query_embs[1].size > 0:
        with contextlib.suppress(Exception):
            q_matrices = [query_embs[1]]
            if query_mirror_embs is not None and query_mirror_embs[1].size > 0:
                q_matrices.append(query_mirror_embs[1])
            if query_crop_embs is not None and query_crop_embs[1].size > 0:
                q_matrices.append(query_crop_embs[1])
            hit_vid_ids = index_manager.retrieve_candidate_video_ids(
                session,
                index_version=active_idx,
                query_matrices=q_matrices,
                scoped_video_ids=set(scoped_by_id.keys()),
                top_k_per_frame=12,
            )
            for vid_id in hit_vid_ids:
                _add_candidate(vid_id)

    # Always allow perceptual / crop / unembedded candidate discovery for remaining scoped refs
    for ref_vid in scoped_refs:
        if len(candidate_ref_ids) >= max(max_references * 2, 40):
            break
        _add_candidate(ref_vid.id)

    # Stage 2: Audio fingerprint search (M6) across reference videos & standalone audio tracks
    audio_by_ref_video: dict[str, AudioReferenceMatch] = {}
    standalone_audio_matches: list[AudioReferenceMatch] = []
    searched_audio_count = 0
    audio_limitations: list[str] = []

    if include_audio:
        if progress_callback:
            progress_callback(42.0, "Searching local audio reference fingerprints…")
        active_algo, _ = active_audio_algorithm(fpcalc_bin)
        q_audio_pair = repository.get_video_audio_fingerprint(
            session, query_video_id, preferred_algorithm=active_algo
        )
        if q_audio_pair is not None:
            q_asset, q_fp = q_audio_pair
            audio_candidates = repository.list_reference_audio_fingerprints(
                session,
                preferred_algorithm=q_fp.algorithm,
                collection_id=collection_id,
                exclude_video_id=query_video_id,
            )
            audio_outcome = match_audio_against_candidates(
                query_algorithm=q_fp.algorithm,
                query_duration_seconds=q_fp.duration_seconds,
                query_sha256=q_asset.sha256_checksum,
                query_raw_blob=q_fp.raw_fingerprint_blob,
                candidates=audio_candidates,
                min_segment_seconds=2.0,
                max_results=max_references,
            )
            searched_audio_count = audio_outcome.references_searched
            if audio_outcome.skipped_incompatible_algorithm_count > 0:
                audio_limitations.append(
                    f"{audio_outcome.skipped_incompatible_algorithm_count} audio reference(s) "
                    "used a different fingerprinting algorithm and were skipped."
                )
            for am in audio_outcome.matches:
                if am.reference_video_id:
                    audio_by_ref_video[am.reference_video_id] = am
                    _add_candidate(am.reference_video_id)
                else:
                    standalone_audio_matches.append(am)

    if on_stage_matching:
        on_stage_matching(len(candidate_ref_ids))

    # Stage 3: Detailed temporal visual alignment + multimodal fusion per candidate reference
    aggregated_matches: list[AggregatedMatchResult] = []
    total_cands = max(1, len(candidate_ref_ids))

    for idx_c, ref_id in enumerate(candidate_ref_ids):
        if cancel_check and cancel_check():
            raise OperationCancelledError("Segment matching cancelled by user.")

        ref_vid = scoped_by_id[ref_id]
        if progress_callback:
            pct = 50.0 + ((idx_c + 1) / total_cands) * 45.0
            progress_callback(pct, f"Aligning segments against {ref_vid.display_name}…")

        r_inputs, r_paths = _load_video_frames_with_paths(session, artifacts_dir, ref_id)
        r_spatial: dict[str, FrameSpatialData] = {}
        if r_paths and q_spatial:
            r_spatial = extract_frame_spatial_features(
                r_paths,
                allow_border_trim=False,
                allow_mirror=False,
                cancel_check=cancel_check,
            )

        r_embs = None
        if active_mv_id and query_embs is not None:
            r_emb_rows = [
                (str(fid), int(dim), int(off), str(rel))
                for fid, dim, off, rel in session.execute(
                    select(
                        FrameEmbedding.frame_id,
                        FrameEmbedding.embedding_dim,
                        FrameEmbedding.storage_offset_bytes,
                        FrameEmbedding.storage_relative_path,
                    )
                    .join(ExtractedFrame, ExtractedFrame.id == FrameEmbedding.frame_id)
                    .where(
                        ExtractedFrame.video_id == ref_id,
                        FrameEmbedding.model_version_id == active_mv_id,
                    )
                    .order_by(ExtractedFrame.frame_index.asc())
                ).all()
            ]
            if r_emb_rows:
                with contextlib.suppress(PathSecurityError):
                    r_embs = load_video_embedding_matrix(
                        artifacts_dir=artifacts_dir,
                        embedding_rows=r_emb_rows,
                    )

        r_meta = ref_vid.video_metadata
        r_dur = float(r_meta.duration_seconds) if (r_meta and r_meta.duration_seconds) else 0.0
        r_res = (
            (r_meta.width, r_meta.height) if (r_meta and r_meta.width and r_meta.height) else None
        )
        exact_file = query_video.sha256_checksum == ref_vid.sha256_checksum

        visual_res = align_video_pair_temporally(
            query_frames=q_inputs,
            ref_frames=r_inputs,
            query_duration_sec=q_dur,
            ref_duration_sec=r_dur,
            query_resolution=q_res,
            ref_resolution=r_res,
            exact_file_match=exact_file,
            config=config,
            query_spatial=q_spatial,
            ref_spatial=r_spatial,
            query_embeddings=query_embs,
            query_mirror_embeddings=query_mirror_embs,
            ref_embeddings=r_embs,
        )

        audio_match = audio_by_ref_video.get(ref_id)
        if not exact_file and not visual_res.segments and audio_match is None:
            continue

        # Fuse visual + audio segments into unified multimodal/visual/audio segments
        merged_segments: list[AggregatedSegmentItem] = []
        used_audio_seg_indices: set[int] = set()
        audio_segs = audio_match.segments if audio_match is not None else []

        for v_seg in visual_res.segments:
            ev_list = _build_visual_segment_evidence(
                v_seg,
                exact_file_match=exact_file,
                model_version_label=model_version_label if v_seg.mean_clip_cosine else None,
            )
            indicators = list(v_seg.transformation_indicators)
            modality = "visual"
            q_s, q_e = v_seg.query_start_sec, v_seg.query_end_sec
            r_s, r_e = v_seg.ref_start_sec, v_seg.ref_end_sec
            conf = v_seg.confidence_score

            for a_idx, a_seg in enumerate(audio_segs):
                overlap = min(q_e, a_seg.query_end_sec) - max(q_s, a_seg.query_start_sec)
                min_len = max(0.1, min(q_e - q_s, a_seg.query_end_sec - a_seg.query_start_sec))
                if overlap >= 1.0 or (overlap / min_len) >= 0.35:
                    used_audio_seg_indices.add(a_idx)
                    modality = "multimodal"
                    q_s = round(min(q_s, a_seg.query_start_sec), 2)
                    q_e = round(max(q_e, a_seg.query_end_sec), 2)
                    r_s = round(min(r_s, a_seg.ref_start_sec), 2)
                    r_e = round(max(r_e, a_seg.ref_end_sec), 2)
                    conf = round(min(1.0, max(conf, a_seg.mean_bit_similarity) + 0.04), 4)
                    if "audio_match" not in indicators:
                        indicators.append("audio_match")
                    ev_list.append(
                        _build_audio_segment_evidence(
                            algorithm=audio_match.algorithm if audio_match else "local",
                            mean_sim=a_seg.mean_bit_similarity,
                            ber=a_seg.bit_error_rate,
                            subfp_count=a_seg.subfingerprint_count,
                            matched_dur=a_seg.matched_duration_sec,
                            classification=a_seg.classification,
                        )
                    )

            merged_segments.append(
                AggregatedSegmentItem(
                    modality=modality,
                    query_start_sec=q_s,
                    query_end_sec=q_e,
                    ref_start_sec=r_s,
                    ref_end_sec=r_e,
                    matched_duration_sec=round(max(0.0, q_e - q_s), 2),
                    supporting_frame_count=v_seg.supporting_frame_count,
                    confidence_score=conf,
                    transformation_indicators=indicators,
                    evidence=ev_list,
                )
            )

        # Add remaining audio-only segments for this reference video
        if audio_match is not None:
            for a_idx, a_seg in enumerate(audio_segs):
                if a_idx in used_audio_seg_indices:
                    continue
                merged_segments.append(
                    AggregatedSegmentItem(
                        modality="audio",
                        query_start_sec=a_seg.query_start_sec,
                        query_end_sec=a_seg.query_end_sec,
                        ref_start_sec=a_seg.ref_start_sec,
                        ref_end_sec=a_seg.ref_end_sec,
                        matched_duration_sec=a_seg.matched_duration_sec,
                        supporting_frame_count=0,
                        confidence_score=a_seg.mean_bit_similarity,
                        transformation_indicators=["audio_match", a_seg.classification],
                        evidence=[
                            _build_audio_segment_evidence(
                                algorithm=audio_match.algorithm,
                                mean_sim=a_seg.mean_bit_similarity,
                                ber=a_seg.bit_error_rate,
                                subfp_count=a_seg.subfingerprint_count,
                                matched_dur=a_seg.matched_duration_sec,
                                classification=a_seg.classification,
                            )
                        ],
                    )
                )

        # Exact file copy with zero extracted frames yet: still record explicit exact_file segment
        if exact_file and not merged_segments:
            full_dur = round(q_dur or r_dur, 2)
            merged_segments.append(
                AggregatedSegmentItem(
                    modality="visual",
                    query_start_sec=0.0,
                    query_end_sec=full_dur,
                    ref_start_sec=0.0,
                    ref_end_sec=full_dur,
                    matched_duration_sec=full_dur,
                    supporting_frame_count=0,
                    confidence_score=1.0,
                    transformation_indicators=["exact_file"],
                    evidence=[
                        AggregatedEvidenceItem(
                            evidence_category="exact_file",
                            detection_method="sha256_file_checksum",
                            query_frame_id=None,
                            reference_frame_id=None,
                            metric_name="sha256_exact_match",
                            metric_value=1.0,
                            algorithm_version="sha256",
                            explanation="Exact binary duplicate detected via SHA-256 checksum.",
                            limitations_note=_DEFAULT_LIMITATION,
                        )
                    ],
                )
            )

        merged_segments.sort(key=lambda s: (s.query_start_sec, -s.confidence_score))
        total_dur = _union_duration([(s.query_start_sec, s.query_end_sec) for s in merged_segments])
        coverage = min(1.0, round(total_dur / q_dur, 4)) if q_dur > 0.0 else 0.0
        best_vis = visual_res.best_visual_confidence or (1.0 if exact_file else None)
        best_aud = audio_match.best_similarity if audio_match is not None else None
        risk_cat = _preliminary_risk_category(
            exact_file_match=exact_file,
            segments=merged_segments,
            best_visual=best_vis,
            best_audio=best_aud,
            total_matched_dur=total_dur,
        )

        modalities = sorted({s.modality for s in merged_segments})
        summary = (
            f"Detected {len(merged_segments)} aligned {'/'.join(modalities)} "
            f"{'segment' if len(merged_segments) == 1 else 'segments'} "
            f"({total_dur:.1f}s) against '{ref_vid.display_name}'. "
            "Preliminary local evidence only — manual review required."
        )

        aggregated_matches.append(
            AggregatedMatchResult(
                reference_video_id=ref_vid.id,
                reference_audio_id=(
                    audio_match.reference_audio_asset_id if audio_match is not None else None
                ),
                reference_display_name=ref_vid.display_name,
                risk_category=risk_cat,
                visual_similarity_score=best_vis,
                audio_similarity_score=best_aud,
                matched_duration_sec=total_dur,
                coverage_ratio=coverage,
                summary=summary,
                segments=merged_segments,
            )
        )

    # Stage 4: Append standalone audio reference matches
    for am in standalone_audio_matches:
        segs = [
            AggregatedSegmentItem(
                modality="audio",
                query_start_sec=s.query_start_sec,
                query_end_sec=s.query_end_sec,
                ref_start_sec=s.ref_start_sec,
                ref_end_sec=s.ref_end_sec,
                matched_duration_sec=s.matched_duration_sec,
                supporting_frame_count=0,
                confidence_score=s.mean_bit_similarity,
                transformation_indicators=["audio_match", s.classification],
                evidence=[
                    _build_audio_segment_evidence(
                        algorithm=am.algorithm,
                        mean_sim=s.mean_bit_similarity,
                        ber=s.bit_error_rate,
                        subfp_count=s.subfingerprint_count,
                        matched_dur=s.matched_duration_sec,
                        classification=s.classification,
                    )
                ],
            )
            for s in am.segments
        ]
        if not segs:
            continue
        risk_cat = _preliminary_risk_category(
            exact_file_match=am.exact_sha256_match,
            segments=segs,
            best_visual=None,
            best_audio=am.best_similarity,
            total_matched_dur=am.total_matched_duration_sec,
        )
        aggregated_matches.append(
            AggregatedMatchResult(
                reference_video_id=None,
                reference_audio_id=am.reference_audio_asset_id,
                reference_display_name=am.reference_display_name,
                risk_category=risk_cat,
                visual_similarity_score=None,
                audio_similarity_score=am.best_similarity,
                matched_duration_sec=am.total_matched_duration_sec,
                coverage_ratio=am.query_coverage_ratio,
                summary=(
                    f"Detected {len(segs)} aligned audio "
                    f"{'segment' if len(segs) == 1 else 'segments'} "
                    f"({am.total_matched_duration_sec:.1f}s) against standalone track "
                    f"'{am.reference_display_name}'. Preliminary local evidence only."
                ),
                segments=segs,
            )
        )

    aggregated_matches.sort(
        key=lambda m: (
            -m.matched_duration_sec,
            -(m.visual_similarity_score or 0.0),
            -(m.audio_similarity_score or 0.0),
            m.reference_display_name.lower(),
        )
    )

    limitations = [
        (
            f"Searched {len(scoped_refs)} local reference "
            f"{'video' if len(scoped_refs) == 1 else 'videos'} and "
            f"{searched_audio_count} local audio "
            f"{'reference' if searched_audio_count == 1 else 'references'}"
            + (f" in collection '{collection_name}'." if collection_name else ".")
        ),
        (
            "Local offline matching only — Kakapo VG is not YouTube Content ID, Meta Rights "
            "Manager, or legal clearance. Zero matches never confirm a video is copyright-free."
        ),
        *audio_limitations,
    ]

    return LibrarySegmentMatchOutcome(
        query_video_id=query_video_id,
        searched_video_references=len(scoped_refs),
        searched_audio_references=searched_audio_count,
        matches=aggregated_matches[:max_references],
        limitations=limitations,
    )
