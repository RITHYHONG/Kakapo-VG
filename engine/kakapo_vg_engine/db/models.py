"""SQLAlchemy 2.0 declarative models for all 22 normalized Kakapo VG tables."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Base declarative class for Kakapo VG SQLite schema."""


class Video(Base):
    __tablename__ = "videos"
    __table_args__ = (
        CheckConstraint("role IN ('query','reference')", name="ck_videos_role"),
        CheckConstraint(
            "import_status IN ('imported','missing_source','corrupted','archived')",
            name="ck_videos_import_status",
        ),
        CheckConstraint(
            "indexing_status IN ('not_indexed','indexing','indexed','stale','failed')",
            name="ck_videos_indexing_status",
        ),
        CheckConstraint("file_size_bytes >= 0", name="ck_videos_file_size"),
        Index("ix_videos_sha256", "sha256_checksum"),
        Index("ix_videos_role_created_at", "role", "created_at"),
        Index("ix_videos_source_path", "source_path"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    managed_copy_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    container_format: Mapped[str | None] = mapped_column(Text, nullable=True)
    import_status: Mapped[str] = mapped_column(Text, nullable=False, default="imported")
    indexing_status: Mapped[str] = mapped_column(Text, nullable=False, default="not_indexed")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)

    video_metadata: Mapped[VideoMetadata | None] = relationship(
        back_populates="video", cascade="all, delete-orphan", uselist=False
    )
    assets: Mapped[list[VideoAsset]] = relationship(
        back_populates="video", cascade="all, delete-orphan"
    )


class VideoAsset(Base):
    __tablename__ = "video_assets"
    __table_args__ = (Index("ix_video_assets_video_type", "video_id", "asset_type"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    asset_type: Mapped[str] = mapped_column(Text, nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)

    video: Mapped[Video] = relationship(back_populates="assets")


class VideoMetadata(Base):
    __tablename__ = "video_metadata"
    __table_args__ = (CheckConstraint("has_audio IN (0, 1)", name="ck_video_metadata_has_audio"),)

    video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True
    )
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    video_codec: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_profile: Mapped[str | None] = mapped_column(Text, nullable=True)
    pixel_format: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_codec: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audio_channels: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bitrate_bps: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stream_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    video_stream_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    audio_stream_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    has_audio: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    creation_time_utc: Mapped[str | None] = mapped_column(Text, nullable=True)
    ffprobe_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_tags_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_at: Mapped[str] = mapped_column(Text, nullable=False)

    video: Mapped[Video] = relationship(back_populates="video_metadata")


class ScanJob(Base):
    __tablename__ = "scan_jobs"
    __table_args__ = (
        Index("ix_scan_jobs_status_created_at", "status", "created_at"),
        Index("ix_scan_jobs_video_id", "video_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    video_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="SET NULL"), nullable=True
    )
    job_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    profile: Mapped[str] = mapped_column(Text, nullable=False, default="balanced")
    progress_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_step_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str] = mapped_column(Text, nullable=False)
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    recoverable: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_of_job_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("scan_jobs.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)

    events: Mapped[list[ScanJobEvent]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="ScanJobEvent.id"
    )


class ScanJobEvent(Base):
    __tablename__ = "scan_job_events"
    __table_args__ = (Index("ix_scan_job_events_job_id_id", "job_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scan_jobs.id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False, default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    progress_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)

    job: Mapped[ScanJob] = relationship(back_populates="events")


class Scene(Base):
    __tablename__ = "scenes"
    __table_args__ = (UniqueConstraint("video_id", "scene_index", name="uq_scenes_video_index"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    scene_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time_sec: Mapped[float] = mapped_column(Float, nullable=False)
    end_time_sec: Mapped[float] = mapped_column(Float, nullable=False)
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    end_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    detector_name: Mapped[str] = mapped_column(Text, nullable=False)
    detector_params_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class ExtractedFrame(Base):
    __tablename__ = "extracted_frames"
    __table_args__ = (
        Index("ix_extracted_frames_video_ts", "video_id", "timestamp_sec"),
        Index("ix_extracted_frames_sha256", "sha256_checksum"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    scene_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True
    )
    frame_index: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp_sec: Mapped[float] = mapped_column(Float, nullable=False)
    extraction_mode: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(Text, nullable=False)
    is_representative: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class FrameFingerprint(Base):
    __tablename__ = "frame_fingerprints"
    __table_args__ = (
        Index("ix_frame_fingerprints_phash", "phash_hex"),
        Index("ix_frame_fingerprints_dhash", "dhash_hex"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    frame_id: Mapped[str] = mapped_column(
        Text, ForeignKey("extracted_frames.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    phash_hex: Mapped[str] = mapped_column(Text, nullable=False)
    dhash_hex: Mapped[str] = mapped_column(Text, nullable=False)
    color_hist_blob: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    algorithm_version: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class ModelRegistry(Base):
    __tablename__ = "model_registry"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    model_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    modality: Mapped[str] = mapped_column(Text, nullable=False)
    license_spdx: Mapped[str] = mapped_column(Text, nullable=False)
    commercial_allowed: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    embedding_dim: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint("model_id", "version_tag", "format", name="uq_model_versions_triplet"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    model_id: Mapped[str] = mapped_column(
        Text, ForeignKey("model_registry.id", ondelete="CASCADE"), nullable=False
    )
    version_tag: Mapped[str] = mapped_column(Text, nullable=False)
    format: Mapped[str] = mapped_column(Text, nullable=False)
    file_relative_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expected_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    verified_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    install_status: Mapped[str] = mapped_column(Text, nullable=False, default="not_installed")
    supported_providers_json: Mapped[str] = mapped_column(
        Text, nullable=False, default='["CPUExecutionProvider"]'
    )
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class IndexVersion(Base):
    __tablename__ = "index_versions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    index_type: Mapped[str] = mapped_column(Text, nullable=False)
    model_version_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("model_versions.id", ondelete="RESTRICT"), nullable=True
    )
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    backend_engine: Mapped[str] = mapped_column(Text, nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    entry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checksum_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)


class FrameEmbedding(Base):
    __tablename__ = "frame_embeddings"
    __table_args__ = (
        UniqueConstraint("frame_id", "model_version_id", name="uq_frame_embeddings_frame_model"),
        Index("ix_frame_embeddings_vector_key", "vector_key"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    frame_id: Mapped[str] = mapped_column(
        Text, ForeignKey("extracted_frames.id", ondelete="CASCADE"), nullable=False
    )
    model_version_id: Mapped[str] = mapped_column(
        Text, ForeignKey("model_versions.id", ondelete="RESTRICT"), nullable=False
    )
    index_version_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("index_versions.id", ondelete="SET NULL"), nullable=True
    )
    vector_key: Mapped[int] = mapped_column(BigInteger, nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False)
    dtype: Mapped[str] = mapped_column(Text, nullable=False)
    storage_relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    storage_offset_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    l2_norm: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class AudioAsset(Base):
    __tablename__ = "audio_assets"
    __table_args__ = (Index("ix_audio_assets_sha256", "sha256_checksum"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    video_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), nullable=True
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_relative_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_rate: Mapped[int] = mapped_column(Integer, nullable=False, default=11025)
    channels: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sha256_checksum: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class AudioFingerprint(Base):
    __tablename__ = "audio_fingerprints"
    __table_args__ = (
        Index("ix_audio_fingerprints_asset_id", "audio_asset_id"),
        UniqueConstraint("audio_asset_id", "algorithm", name="ux_audio_fingerprints_asset_algo"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    audio_asset_id: Mapped[str] = mapped_column(
        Text, ForeignKey("audio_assets.id", ondelete="CASCADE"), nullable=False
    )
    algorithm: Mapped[str] = mapped_column(Text, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    subfingerprint_count: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_fingerprint_blob: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    encoded_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class ReferenceCollection(Base):
    __tablename__ = "reference_collections"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)


class CollectionVideo(Base):
    __tablename__ = "collection_videos"

    collection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("reference_collections.id", ondelete="CASCADE"), primary_key=True
    )
    video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True
    )
    added_at: Mapped[str] = mapped_column(Text, nullable=False)


class CollectionAudioAsset(Base):
    __tablename__ = "collection_audio_assets"
    __table_args__ = (Index("ix_collection_audio_assets_asset_id", "audio_asset_id"),)

    collection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("reference_collections.id", ondelete="CASCADE"), primary_key=True
    )
    audio_asset_id: Mapped[str] = mapped_column(
        Text, ForeignKey("audio_assets.id", ondelete="CASCADE"), primary_key=True
    )
    added_at: Mapped[str] = mapped_column(Text, nullable=False)


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (
        Index("ix_matches_scan_job", "scan_job_id"),
        Index("ix_matches_query_video", "query_video_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    scan_job_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scan_jobs.id", ondelete="CASCADE"), nullable=False
    )
    query_video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    reference_video_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="SET NULL"), nullable=True
    )
    reference_audio_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("audio_assets.id", ondelete="SET NULL"), nullable=True
    )
    risk_category: Mapped[str] = mapped_column(Text, nullable=False)
    visual_similarity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    audio_similarity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_duration_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    coverage_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class MatchSegment(Base):
    __tablename__ = "match_segments"
    __table_args__ = (Index("ix_match_segments_match_id", "match_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    match_id: Mapped[str] = mapped_column(
        Text, ForeignKey("matches.id", ondelete="CASCADE"), nullable=False
    )
    modality: Mapped[str] = mapped_column(Text, nullable=False)
    query_start_sec: Mapped[float] = mapped_column(Float, nullable=False)
    query_end_sec: Mapped[float] = mapped_column(Float, nullable=False)
    ref_start_sec: Mapped[float] = mapped_column(Float, nullable=False)
    ref_end_sec: Mapped[float] = mapped_column(Float, nullable=False)
    matched_duration_sec: Mapped[float] = mapped_column(Float, nullable=False)
    supporting_frame_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    transformation_indicators_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class MatchEvidence(Base):
    __tablename__ = "match_evidence"
    __table_args__ = (Index("ix_match_evidence_segment_id", "segment_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    segment_id: Mapped[str] = mapped_column(
        Text, ForeignKey("match_segments.id", ondelete="CASCADE"), nullable=False
    )
    evidence_category: Mapped[str] = mapped_column(Text, nullable=False)
    detection_method: Mapped[str] = mapped_column(Text, nullable=False)
    query_frame_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("extracted_frames.id", ondelete="SET NULL"), nullable=True
    )
    reference_frame_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("extracted_frames.id", ondelete="SET NULL"), nullable=True
    )
    metric_name: Mapped[str] = mapped_column(Text, nullable=False)
    metric_value: Mapped[float] = mapped_column(Float, nullable=False)
    algorithm_version: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    limitations_note: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class SourceCandidate(Base):
    __tablename__ = "source_candidates"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    scan_job_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scan_jobs.id", ondelete="CASCADE"), nullable=False
    )
    query_video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    channel_or_author: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_status: Mapped[str] = mapped_column(Text, nullable=False, default="unverified")
    evidence_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class Report(Base):
    __tablename__ = "reports"
    __table_args__ = (Index("ix_reports_video_id", "video_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    scan_job_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scan_jobs.id", ondelete="CASCADE"), nullable=False
    )
    video_id: Mapped[str] = mapped_column(
        Text, ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    overall_risk: Mapped[str] = mapped_column(Text, nullable=False)
    scan_scope: Mapped[str] = mapped_column(Text, nullable=False, default="local_only")
    references_searched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    audio_checked: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    licensing_verified: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    limitations_json: Mapped[str] = mapped_column(Text, nullable=False)
    pdf_relative_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class ApplicationSetting(Base):
    __tablename__ = "application_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
