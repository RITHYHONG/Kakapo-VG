"""Initial Kakapo VG normalized 22-table SQLite schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-28 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_STATUS_CHECK = (
    "status IN ("
    "'QUEUED','INITIALIZING','EXTRACTING_METADATA','EXTRACTING_FRAMES',"
    "'DETECTING_SCENES','GENERATING_EMBEDDINGS','ANALYZING_AUDIO',"
    "'SEARCHING_REFERENCES','MATCHING_SEGMENTS','GENERATING_REPORT',"
    "'COMPLETED','FAILED','CANCELLED')"
)

RISK_CHECK = "risk_category IN ('LOW','MEDIUM','HIGH','REVIEW_REQUIRED')"
REPORT_RISK_CHECK = "overall_risk IN ('LOW','MEDIUM','HIGH','REVIEW_REQUIRED')"


def upgrade() -> None:
    # 1. videos
    op.create_table(
        "videos",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("original_filename", sa.Text(), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("managed_copy_path", sa.Text(), nullable=True),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256_checksum", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("container_format", sa.Text(), nullable=True),
        sa.Column("import_status", sa.Text(), nullable=False, server_default="imported"),
        sa.Column("indexing_status", sa.Text(), nullable=False, server_default="not_indexed"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("role IN ('query','reference')", name="ck_videos_role"),
        sa.CheckConstraint(
            "import_status IN ('imported','missing_source','corrupted','archived')",
            name="ck_videos_import_status",
        ),
        sa.CheckConstraint(
            "indexing_status IN ('not_indexed','indexing','indexed','stale','failed')",
            name="ck_videos_indexing_status",
        ),
        sa.CheckConstraint("file_size_bytes >= 0", name="ck_videos_file_size"),
    )
    op.create_index("ix_videos_sha256", "videos", ["sha256_checksum"])
    op.create_index("ix_videos_role_created_at", "videos", ["role", "created_at"])
    op.create_index("ix_videos_source_path", "videos", ["source_path"])

    # 2. video_assets
    op.create_table(
        "video_assets",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("asset_type", sa.Text(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256_checksum", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("ix_video_assets_video_type", "video_assets", ["video_id", "asset_type"])

    # 3. video_metadata
    op.create_table(
        "video_metadata",
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("fps", sa.Float(), nullable=True),
        sa.Column("video_codec", sa.Text(), nullable=True),
        sa.Column("video_profile", sa.Text(), nullable=True),
        sa.Column("pixel_format", sa.Text(), nullable=True),
        sa.Column("audio_codec", sa.Text(), nullable=True),
        sa.Column("audio_sample_rate", sa.Integer(), nullable=True),
        sa.Column("audio_channels", sa.Integer(), nullable=True),
        sa.Column("bitrate_bps", sa.BigInteger(), nullable=True),
        sa.Column("stream_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("video_stream_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("audio_stream_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("has_audio", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("creation_time_utc", sa.Text(), nullable=True),
        sa.Column("ffprobe_version", sa.Text(), nullable=True),
        sa.Column("raw_tags_json", sa.Text(), nullable=True),
        sa.Column("extracted_at", sa.Text(), nullable=False),
        sa.CheckConstraint("has_audio IN (0, 1)", name="ck_video_metadata_has_audio"),
    )

    # 4. scan_jobs
    op.create_table(
        "scan_jobs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("job_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("profile", sa.Text(), nullable=False, server_default="balanced"),
        sa.Column("progress_percent", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("current_step_message", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.Text(), nullable=False),
        sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("recoverable", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "retry_of_job_id",
            sa.Text(),
            sa.ForeignKey("scan_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("started_at", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "job_type IN ('import_metadata','index_reference','analyze_video','batch_analyze','reindex_library')",
            name="ck_scan_jobs_type",
        ),
        sa.CheckConstraint(JOB_STATUS_CHECK, name="ck_scan_jobs_status"),
        sa.CheckConstraint("profile IN ('eco','balanced','performance')", name="ck_scan_jobs_profile"),
        sa.CheckConstraint("recoverable IN (0, 1)", name="ck_scan_jobs_recoverable"),
    )
    op.create_index("ix_scan_jobs_status_created_at", "scan_jobs", ["status", "created_at"])
    op.create_index("ix_scan_jobs_video_id", "scan_jobs", ["video_id"])

    # 5. scan_job_events
    op.create_table(
        "scan_job_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "job_id",
            sa.Text(),
            sa.ForeignKey("scan_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.Text(), nullable=True),
        sa.Column("to_status", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False, server_default="info"),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("progress_percent", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("details_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("level IN ('info','warning','error')", name="ck_scan_job_events_level"),
    )
    op.create_index("ix_scan_job_events_job_id_id", "scan_job_events", ["job_id", "id"])

    # 6. scenes
    op.create_table(
        "scenes",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("scene_index", sa.Integer(), nullable=False),
        sa.Column("start_time_sec", sa.Float(), nullable=False),
        sa.Column("end_time_sec", sa.Float(), nullable=False),
        sa.Column("start_frame", sa.Integer(), nullable=False),
        sa.Column("end_frame", sa.Integer(), nullable=False),
        sa.Column("detector_name", sa.Text(), nullable=False),
        sa.Column("detector_params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("video_id", "scene_index", name="uq_scenes_video_index"),
    )

    # 7. extracted_frames
    op.create_table(
        "extracted_frames",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "scene_id",
            sa.Text(),
            sa.ForeignKey("scenes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("frame_index", sa.Integer(), nullable=False),
        sa.Column("timestamp_sec", sa.Float(), nullable=False),
        sa.Column("extraction_mode", sa.Text(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("sha256_checksum", sa.Text(), nullable=False),
        sa.Column("is_representative", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "extraction_mode IN ('fixed','scene','adaptive','high_accuracy')",
            name="ck_extracted_frames_mode",
        ),
        sa.CheckConstraint("is_representative IN (0, 1)", name="ck_extracted_frames_rep"),
    )
    op.create_index(
        "ix_extracted_frames_video_ts", "extracted_frames", ["video_id", "timestamp_sec"]
    )
    op.create_index("ix_extracted_frames_sha256", "extracted_frames", ["sha256_checksum"])

    # 8. frame_fingerprints
    op.create_table(
        "frame_fingerprints",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "frame_id",
            sa.Text(),
            sa.ForeignKey("extracted_frames.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("phash_hex", sa.Text(), nullable=False),
        sa.Column("dhash_hex", sa.Text(), nullable=False),
        sa.Column("color_hist_blob", sa.LargeBinary(), nullable=True),
        sa.Column("algorithm_version", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("ix_frame_fingerprints_phash", "frame_fingerprints", ["phash_hex"])
    op.create_index("ix_frame_fingerprints_dhash", "frame_fingerprints", ["dhash_hex"])

    # 19. model_registry (created before model_versions & frame_embeddings for FK clarity)
    op.create_table(
        "model_registry",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("model_key", sa.Text(), nullable=False, unique=True),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("modality", sa.Text(), nullable=False),
        sa.Column("license_spdx", sa.Text(), nullable=False),
        sa.Column("commercial_allowed", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("embedding_dim", sa.Integer(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("modality IN ('visual','audio','scene')", name="ck_model_registry_mod"),
        sa.CheckConstraint("commercial_allowed IN (0, 1)", name="ck_model_registry_comm"),
    )

    # 20. model_versions
    op.create_table(
        "model_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "model_id",
            sa.Text(),
            sa.ForeignKey("model_registry.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_tag", sa.Text(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("file_relative_path", sa.Text(), nullable=True),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("expected_sha256", sa.Text(), nullable=False),
        sa.Column("verified_sha256", sa.Text(), nullable=True),
        sa.Column("install_status", sa.Text(), nullable=False, server_default="not_installed"),
        sa.Column(
            "supported_providers_json",
            sa.Text(),
            nullable=False,
            server_default='["CPUExecutionProvider"]',
        ),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("model_id", "version_tag", "format", name="uq_model_versions_triplet"),
        sa.CheckConstraint(
            "format IN ('onnx_fp32','onnx_fp16','onnx_int8','native')",
            name="ck_model_versions_format",
        ),
        sa.CheckConstraint(
            "install_status IN ('not_installed','downloading','installed','corrupted')",
            name="ck_model_versions_install",
        ),
    )

    # 22. index_versions (created before frame_embeddings for FK clarity)
    op.create_table(
        "index_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("index_type", sa.Text(), nullable=False),
        sa.Column(
            "model_version_id",
            sa.Text(),
            sa.ForeignKey("model_versions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("backend_engine", sa.Text(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("entry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("checksum_sha256", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "index_type IN ('visual_vector','audio_subfingerprint')",
            name="ck_index_versions_type",
        ),
        sa.CheckConstraint(
            "status IN ('active','building','stale','corrupted','archived')",
            name="ck_index_versions_status",
        ),
    )

    # 9. frame_embeddings
    op.create_table(
        "frame_embeddings",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "frame_id",
            sa.Text(),
            sa.ForeignKey("extracted_frames.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "model_version_id",
            sa.Text(),
            sa.ForeignKey("model_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "index_version_id",
            sa.Text(),
            sa.ForeignKey("index_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("vector_key", sa.BigInteger(), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column("dtype", sa.Text(), nullable=False),
        sa.Column("storage_relative_path", sa.Text(), nullable=False),
        sa.Column("storage_offset_bytes", sa.BigInteger(), nullable=False),
        sa.Column("l2_norm", sa.Float(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("frame_id", "model_version_id", name="uq_frame_embeddings_frame_model"),
    )
    op.create_index("ix_frame_embeddings_vector_key", "frame_embeddings", ["vector_key"])

    # 10. audio_assets
    op.create_table(
        "audio_assets",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("normalized_relative_path", sa.Text(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("sample_rate", sa.Integer(), nullable=False, server_default="11025"),
        sa.Column("channels", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("sha256_checksum", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("role IN ('query','reference')", name="ck_audio_assets_role"),
    )
    op.create_index("ix_audio_assets_sha256", "audio_assets", ["sha256_checksum"])

    # 11. audio_fingerprints
    op.create_table(
        "audio_fingerprints",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "audio_asset_id",
            sa.Text(),
            sa.ForeignKey("audio_assets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("algorithm", sa.Text(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("subfingerprint_count", sa.Integer(), nullable=False),
        sa.Column("raw_fingerprint_blob", sa.LargeBinary(), nullable=False),
        sa.Column("encoded_fingerprint", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index(
        "ix_audio_fingerprints_asset_id", "audio_fingerprints", ["audio_asset_id"]
    )

    # 12. reference_collections
    op.create_table(
        "reference_collections",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    # 13. collection_videos
    op.create_table(
        "collection_videos",
        sa.Column(
            "collection_id",
            sa.Text(),
            sa.ForeignKey("reference_collections.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("added_at", sa.Text(), nullable=False),
    )

    # 14. matches
    op.create_table(
        "matches",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "scan_job_id",
            sa.Text(),
            sa.ForeignKey("scan_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "query_video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "reference_video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "reference_audio_id",
            sa.Text(),
            sa.ForeignKey("audio_assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("risk_category", sa.Text(), nullable=False),
        sa.Column("visual_similarity_score", sa.Float(), nullable=True),
        sa.Column("audio_similarity_score", sa.Float(), nullable=True),
        sa.Column("matched_duration_sec", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("coverage_ratio", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint(RISK_CHECK, name="ck_matches_risk"),
    )
    op.create_index("ix_matches_scan_job", "matches", ["scan_job_id"])
    op.create_index("ix_matches_query_video", "matches", ["query_video_id"])

    # 15. match_segments
    op.create_table(
        "match_segments",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "match_id",
            sa.Text(),
            sa.ForeignKey("matches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("modality", sa.Text(), nullable=False),
        sa.Column("query_start_sec", sa.Float(), nullable=False),
        sa.Column("query_end_sec", sa.Float(), nullable=False),
        sa.Column("ref_start_sec", sa.Float(), nullable=False),
        sa.Column("ref_end_sec", sa.Float(), nullable=False),
        sa.Column("matched_duration_sec", sa.Float(), nullable=False),
        sa.Column("supporting_frame_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column(
            "transformation_indicators_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "modality IN ('visual','audio','multimodal')", name="ck_match_segments_mod"
        ),
    )
    op.create_index("ix_match_segments_match_id", "match_segments", ["match_id"])

    # 16. match_evidence
    op.create_table(
        "match_evidence",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "segment_id",
            sa.Text(),
            sa.ForeignKey("match_segments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("evidence_category", sa.Text(), nullable=False),
        sa.Column("detection_method", sa.Text(), nullable=False),
        sa.Column(
            "query_frame_id",
            sa.Text(),
            sa.ForeignKey("extracted_frames.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "reference_frame_id",
            sa.Text(),
            sa.ForeignKey("extracted_frames.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("metric_name", sa.Text(), nullable=False),
        sa.Column("metric_value", sa.Float(), nullable=False),
        sa.Column("algorithm_version", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("limitations_note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "evidence_category IN ("
            "'exact_file','exact_frame','perceptual_frame','ai_visual',"
            "'temporal_sequence','audio_fingerprint','potential_source',"
            "'ownership','license')",
            name="ck_match_evidence_category",
        ),
    )
    op.create_index("ix_match_evidence_segment_id", "match_evidence", ["segment_id"])

    # 17. source_candidates
    op.create_table(
        "source_candidates",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "scan_job_id",
            sa.Text(),
            sa.ForeignKey("scan_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "query_video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("channel_or_author", sa.Text(), nullable=True),
        sa.Column("published_at", sa.Text(), nullable=True),
        sa.Column("verification_status", sa.Text(), nullable=False, server_default="unverified"),
        sa.Column("evidence_notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "verification_status IN ('unverified','user_confirmed','dismissed')",
            name="ck_source_candidates_status",
        ),
    )

    # 18. reports
    op.create_table(
        "reports",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "scan_job_id",
            sa.Text(),
            sa.ForeignKey("scan_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "video_id",
            sa.Text(),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("overall_risk", sa.Text(), nullable=False),
        sa.Column("scan_scope", sa.Text(), nullable=False, server_default="local_only"),
        sa.Column("references_searched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("audio_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("licensing_verified", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary_markdown", sa.Text(), nullable=False),
        sa.Column("limitations_json", sa.Text(), nullable=False),
        sa.Column("pdf_relative_path", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint(REPORT_RISK_CHECK, name="ck_reports_risk"),
        sa.CheckConstraint(
            "scan_scope IN ('local_only','local_and_online')", name="ck_reports_scope"
        ),
        sa.CheckConstraint("audio_checked IN (0, 1)", name="ck_reports_audio"),
        sa.CheckConstraint("licensing_verified IN (0, 1)", name="ck_reports_license"),
    )
    op.create_index("ix_reports_video_id", "reports", ["video_id"])

    # 21. application_settings
    op.create_table(
        "application_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    for table in [
        "application_settings",
        "reports",
        "source_candidates",
        "match_evidence",
        "match_segments",
        "matches",
        "collection_videos",
        "reference_collections",
        "audio_fingerprints",
        "audio_assets",
        "frame_embeddings",
        "index_versions",
        "model_versions",
        "model_registry",
        "frame_fingerprints",
        "extracted_frames",
        "scenes",
        "scan_job_events",
        "scan_jobs",
        "video_metadata",
        "video_assets",
        "videos",
    ]:
        op.drop_table(table)
