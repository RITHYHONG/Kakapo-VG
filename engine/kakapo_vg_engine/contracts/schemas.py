"""Pydantic v2 schemas defining all Kakapo VG local IPC contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    INITIALIZING = "INITIALIZING"
    EXTRACTING_METADATA = "EXTRACTING_METADATA"
    EXTRACTING_FRAMES = "EXTRACTING_FRAMES"
    DETECTING_SCENES = "DETECTING_SCENES"
    GENERATING_EMBEDDINGS = "GENERATING_EMBEDDINGS"
    ANALYZING_AUDIO = "ANALYZING_AUDIO"
    SEARCHING_REFERENCES = "SEARCHING_REFERENCES"
    MATCHING_SEGMENTS = "MATCHING_SEGMENTS"
    GENERATING_REPORT = "GENERATING_REPORT"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}
)


class JobType(StrEnum):
    IMPORT_METADATA = "import_metadata"
    INDEX_REFERENCE = "index_reference"
    ANALYZE_VIDEO = "analyze_video"
    BATCH_ANALYZE = "batch_analyze"
    REINDEX_LIBRARY = "reindex_library"


class VideoRole(StrEnum):
    QUERY = "query"
    REFERENCE = "reference"


class ProcessingProfile(StrEnum):
    ECO = "eco"
    BALANCED = "balanced"
    PERFORMANCE = "performance"


class ExtractionMode(StrEnum):
    FIXED = "fixed"
    SCENE = "scene"
    ADAPTIVE = "adaptive"
    HIGH_ACCURACY = "high_accuracy"


class SceneDetectorType(StrEnum):
    ADAPTIVE = "adaptive"
    CONTENT = "content"


class SceneSensitivity(StrEnum):
    LOW = "low"
    DEFAULT = "default"
    HIGH = "high"


class RiskCategory(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class EventLevel(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ApiError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] | None = None


class ApiEnvelope[T](BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    request_id: str
    correlation_id: str
    operation: str
    timestamp_utc: str = Field(default_factory=utc_now_iso)
    data: T | None = None
    error: ApiError | None = None


class HealthData(BaseModel):
    status: str
    engine_version: str
    schema_revision: str
    offline_mode: bool = True
    pid: int
    db_path: str
    hardware_summary: dict[str, Any]


class DiagnosticsData(BaseModel):
    engine_version: str
    schema_revision: str
    pid: int
    data_dir: str
    db_path: str
    db_size_bytes: int
    active_job_count: int
    recovered_job_count: int
    hardware: dict[str, Any]
    offline_enforced: bool = True


class VideoImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_path: str = Field(min_length=1, max_length=4096)
    role: VideoRole = VideoRole.QUERY
    display_name: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=2000)
    profile: ProcessingProfile = ProcessingProfile.BALANCED


class VideoMetadataDTO(BaseModel):
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    video_codec: str | None = None
    video_profile: str | None = None
    pixel_format: str | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    bitrate_bps: int | None = None
    stream_count: int = 0
    video_stream_count: int = 0
    audio_stream_count: int = 0
    has_audio: bool = False
    creation_time_utc: str | None = None
    ffprobe_version: str | None = None
    extracted_at: str


class CollectionRefDTO(BaseModel):
    id: str
    name: str


class VideoRecordDTO(BaseModel):
    id: str
    role: VideoRole
    display_name: str
    original_filename: str
    source_path: str
    file_size_bytes: int
    sha256_checksum: str
    mime_type: str | None = None
    container_format: str | None = None
    import_status: str
    indexing_status: str
    notes: str | None = None
    created_at: str
    updated_at: str
    metadata: VideoMetadataDTO | None = None
    duplicate_count: int = 0
    has_thumbnail: bool = False
    has_preview_proxy: bool = False
    native_preview_supported: bool = True
    extracted_frame_count: int = 0
    scene_count: int = 0
    fingerprint_count: int = 0
    embedding_count: int = 0
    embedded_model_key: str | None = None
    indexed_model_version_id: str | None = None
    audio_asset_id: str | None = None
    audio_fingerprint_count: int = 0
    audio_algorithm: str | None = None
    matched_segment_count: int = 0
    report_count: int = 0
    latest_report_risk: RiskCategory | None = None
    source_candidate_count: int = 0
    collections: list[CollectionRefDTO] = Field(default_factory=list)


class VideoImportData(BaseModel):
    video: VideoRecordDTO
    job: JobRecordDTO
    exact_duplicate_of_video_ids: list[str] = Field(default_factory=list)


class VideoListData(BaseModel):
    items: list[VideoRecordDTO]
    total: int


class DeleteVideoData(BaseModel):
    deleted_video_id: str
    source_file_preserved: bool = True


class JobEventDTO(BaseModel):
    id: int
    job_id: str
    from_status: str | None = None
    to_status: str
    level: str
    message: str
    progress_percent: float
    details: dict[str, Any] | None = None
    created_at: str


class JobRecordDTO(BaseModel):
    id: str
    video_id: str | None = None
    video_name: str | None = None
    job_type: str
    status: JobStatus
    profile: ProcessingProfile
    progress_percent: float
    current_step_message: str | None = None
    correlation_id: str
    error_code: str | None = None
    error_message: str | None = None
    recoverable: bool = False
    retry_of_job_id: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    created_at: str
    updated_at: str
    events: list[JobEventDTO] = Field(default_factory=list)


class JobListData(BaseModel):
    items: list[JobRecordDTO]
    total: int


class DashboardStatsData(BaseModel):
    total_videos: int
    total_query_videos: int
    total_reference_videos: int
    total_scan_jobs: int
    completed_jobs: int
    failed_jobs: int
    active_jobs: int
    potential_matches: int
    videos_requiring_review: int
    index_health: str
    active_index_count: int
    indexed_reference_count: int = 0
    indexed_vector_count: int = 0
    total_reference_audio: int = 0
    indexed_audio_count: int = 0
    recent_jobs: list[JobRecordDTO]
    recent_videos: list[VideoRecordDTO]


class SettingsData(BaseModel):
    settings: dict[str, Any]
    categories: dict[str, str]


class SettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    updates: dict[str, Any] = Field(min_length=1)


class BackupData(BaseModel):
    backup_path: str
    size_bytes: int
    integrity_check: str
    created_at: str


class ShutdownData(BaseModel):
    shutting_down: bool = True
    cancelled_jobs: int = 0


class ExtractFramesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extraction_mode: ExtractionMode = ExtractionMode.SCENE
    profile: ProcessingProfile | None = None
    interval_seconds: float | None = Field(default=None, ge=0.5, le=30.0)
    detector: SceneDetectorType | None = None
    sensitivity: SceneSensitivity | None = None
    min_scene_len_seconds: float | None = Field(default=None, ge=0.2, le=10.0)


class DetectScenesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detector: SceneDetectorType | None = None
    sensitivity: SceneSensitivity | None = None
    min_scene_len_seconds: float | None = Field(default=None, ge=0.2, le=10.0)
    profile: ProcessingProfile | None = None
    extract_keyframes: bool = True


class SceneDTO(BaseModel):
    id: str
    video_id: str
    scene_index: int
    start_time_sec: float
    end_time_sec: float
    duration_sec: float
    start_frame: int
    end_frame: int
    detector_name: str
    detector_params: dict[str, Any] = Field(default_factory=dict)
    frame_count: int = 0
    representative_frame_id: str | None = None
    created_at: str


class SceneListData(BaseModel):
    video_id: str
    items: list[SceneDTO]
    total: int
    detector_name: str | None = None
    duration_seconds: float | None = None


class ExtractedFrameDTO(BaseModel):
    id: str
    video_id: str
    scene_id: str | None = None
    frame_index: int
    timestamp_sec: float
    extraction_mode: str
    width: int
    height: int
    sha256_checksum: str
    is_representative: bool = True
    created_at: str


class ExtractedFrameListData(BaseModel):
    video_id: str
    items: list[ExtractedFrameDTO]
    total: int
    extraction_mode: str | None = None


class StorageSummaryData(BaseModel):
    data_dir: str
    db_bytes: int
    thumbnails_bytes: int
    frames_bytes: int
    previews_bytes: int
    embeddings_bytes: int = 0
    indexes_bytes: int = 0
    reports_bytes: int = 0
    models_bytes: int = 0
    temp_bytes: int
    total_bytes: int
    thumbnail_count: int
    extracted_frame_count: int
    preview_proxy_count: int
    embedding_count: int = 0
    indexed_vector_count: int = 0
    report_count: int = 0
    temp_entry_count: int


class StorageCleanupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clean_temp: bool = True
    clean_previews: bool = False
    clean_orphan_artifacts: bool = False


class StorageCleanupData(BaseModel):
    freed_bytes: int
    removed_files: int
    summary: StorageSummaryData


class ResolvedMediaData(BaseModel):
    file_path: str
    mime_type: str
    file_size_bytes: int
    etag: str


class RetryJobData(BaseModel):
    job: JobRecordDTO
    video: VideoRecordDTO | None = None
    exact_duplicate_of_video_ids: list[str] = Field(default_factory=list)


class ModelDownloadProgressDTO(BaseModel):
    status: str
    bytes_downloaded: int = 0
    total_bytes: int = 0
    progress_percent: float = 0.0
    error_message: str | None = None


class ModelVersionDTO(BaseModel):
    id: str
    model_id: str
    model_key: str
    display_name: str
    modality: str
    license_spdx: str
    commercial_allowed: bool
    embedding_dim: int | None = None
    description: str
    version_tag: str
    format: str
    file_size_bytes: int | None = None
    expected_sha256: str
    verified_sha256: str | None = None
    install_status: str
    is_active: bool = False
    recommended: bool = False
    download_progress: ModelDownloadProgressDTO | None = None
    created_at: str


class ModelListData(BaseModel):
    items: list[ModelVersionDTO]
    active_model_version_id: str | None = None
    onnxruntime_installed: bool = False
    available_execution_providers: list[str] = Field(default_factory=list)


class ModelImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_path: str = Field(min_length=1, max_length=4096)


class ModelDeleteData(BaseModel):
    deleted_model_version_id: str
    freed_bytes: int


class ModelCancelData(BaseModel):
    model_version_id: str
    cancelled: bool


class EmbedVideoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version_id: str | None = Field(default=None, max_length=64)
    profile: ProcessingProfile | None = None
    recompute_fingerprints: bool = False


class CompareVideosRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_video_id: str = Field(min_length=1, max_length=64)
    target_video_id: str = Field(min_length=1, max_length=64)
    model_version_id: str | None = Field(default=None, max_length=64)
    max_pairs: int = Field(default=24, ge=1, le=100)


class FrameMatchPairDTO(BaseModel):
    query_frame_id: str
    query_frame_index: int
    query_timestamp_sec: float
    target_frame_id: str
    target_frame_index: int
    target_timestamp_sec: float
    exact_frame_match: bool
    phash_hamming: int | None = None
    phash_similarity: float | None = None
    dhash_hamming: int | None = None
    dhash_similarity: float | None = None
    color_hist_similarity: float | None = None
    clip_cosine: float | None = None
    signals: list[str] = Field(default_factory=list)


class ComparisonSummaryDTO(BaseModel):
    exact_file_match: bool
    exact_frame_match_count: int
    notable_pair_count: int
    strong_visual_pair_count: int
    query_frame_count: int
    target_frame_count: int
    max_phash_similarity: float | None = None
    max_dhash_similarity: float | None = None
    max_color_hist_similarity: float | None = None
    max_clip_cosine: float | None = None


class VideoComparisonData(BaseModel):
    query_video_id: str
    query_video_name: str
    target_video_id: str
    target_video_name: str
    summary: ComparisonSummaryDTO
    pairs: list[FrameMatchPairDTO]
    perceptual_algorithm_version: str
    embedding_layer_status: str
    embedding_model_key: str | None = None
    embedding_model_version_tag: str | None = None
    embedding_model_format: str | None = None
    limitations: list[str] = Field(default_factory=list)


class CollectionSummaryDTO(BaseModel):
    id: str
    name: str
    description: str | None = None
    video_count: int = 0
    audio_count: int = 0
    created_at: str
    updated_at: str


class CollectionListData(BaseModel):
    items: list[CollectionSummaryDTO]
    total: int


class CreateCollectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class UpdateCollectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class CollectionVideoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: str = Field(min_length=1, max_length=64)


class CollectionDeleteData(BaseModel):
    deleted_collection_id: str
    videos_preserved: bool = True


class CollectionMembershipData(BaseModel):
    collection_id: str
    video_id: str
    member: bool


class IndexVersionDTO(BaseModel):
    id: str
    index_type: str
    model_version_id: str | None = None
    model_key: str | None = None
    model_format: str | None = None
    schema_version: int
    backend_engine: str
    relative_path: str
    entry_count: int
    checksum_sha256: str | None = None
    status: str
    file_size_bytes: int = 0
    created_at: str
    updated_at: str


class IndexStatusData(BaseModel):
    health: str
    active_index: IndexVersionDTO | None = None
    all_indexes: list[IndexVersionDTO] = Field(default_factory=list)
    active_model_version_id: str | None = None
    active_model_key: str | None = None
    active_model_format: str | None = None
    total_reference_videos: int = 0
    indexed_reference_videos: int = 0
    stale_reference_videos: int = 0
    unindexed_reference_videos: int = 0
    total_indexed_vectors: int = 0


class IndexVerifyData(BaseModel):
    healthy: bool
    status: str
    index_version_id: str | None = None
    checksum_valid: bool
    loadable: bool
    expected_vector_count: int
    actual_vector_count: int
    missing_key_count: int
    orphan_key_count: int
    issues: list[str] = Field(default_factory=list)


class IndexBackupData(BaseModel):
    index_version_id: str
    backup_path: str
    manifest_path: str
    size_bytes: int
    checksum_sha256: str
    entry_count: int
    created_at: str


class IndexVideoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version_id: str | None = Field(default=None, max_length=64)
    profile: ProcessingProfile | None = None
    force: bool = False


class RebuildIndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version_id: str | None = Field(default=None, max_length=64)
    profile: ProcessingProfile | None = None
    embed_missing: bool = True


class LibrarySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_video_id: str = Field(min_length=1, max_length=64)
    collection_id: str | None = Field(default=None, max_length=64)
    model_version_id: str | None = Field(default=None, max_length=64)
    top_k_per_frame: int = Field(default=10, ge=1, le=50)
    max_results: int = Field(default=10, ge=1, le=50)
    max_pairs_per_video: int = Field(default=6, ge=1, le=20)


class LibraryVideoMatchDTO(BaseModel):
    reference_video_id: str
    reference_video_name: str
    collections: list[CollectionRefDTO] = Field(default_factory=list)
    exact_file_match: bool
    exact_frame_match_count: int
    notable_pair_count: int
    strong_visual_pair_count: int
    max_phash_similarity: float | None = None
    max_dhash_similarity: float | None = None
    max_color_hist_similarity: float | None = None
    max_clip_cosine: float | None = None
    top_pairs: list[FrameMatchPairDTO] = Field(default_factory=list)


class LibrarySearchData(BaseModel):
    query_video_id: str
    query_video_name: str
    collection_id: str | None = None
    collection_name: str | None = None
    searched_reference_count: int
    indexed_reference_count: int
    index_version_id: str | None = None
    search_mode: str
    perceptual_algorithm_version: str
    embedding_model_key: str | None = None
    embedding_model_version_tag: str | None = None
    embedding_model_format: str | None = None
    matches: list[LibraryVideoMatchDTO] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class AudioImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_path: str = Field(min_length=1, max_length=4096)
    display_name: str | None = Field(default=None, max_length=255)
    collection_id: str | None = Field(default=None, max_length=64)
    profile: ProcessingProfile = ProcessingProfile.BALANCED


class AudioAssetDTO(BaseModel):
    id: str
    video_id: str | None = None
    video_display_name: str | None = None
    role: VideoRole
    source_kind: str  # "standalone" | "video"
    display_name: str
    source_path: str
    duration_seconds: float | None = None
    sample_rate: int = 11025
    channels: int = 1
    sha256_checksum: str
    duplicate_count: int = 0
    algorithm: str | None = None
    subfingerprint_count: int = 0
    fingerprint_created_at: str | None = None
    collections: list[CollectionRefDTO] = Field(default_factory=list)
    created_at: str


class AudioImportData(BaseModel):
    audio: AudioAssetDTO
    job: JobRecordDTO
    exact_duplicate_of_audio_ids: list[str] = Field(default_factory=list)


class AudioAssetListData(BaseModel):
    items: list[AudioAssetDTO]
    total: int
    fpcalc_available: bool = False
    active_algorithm: str
    standalone_count: int = 0
    video_audio_count: int = 0


class DeleteAudioAssetData(BaseModel):
    deleted_audio_asset_id: str
    source_file_preserved: bool = True


class CollectionAudioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    audio_asset_id: str = Field(min_length=1, max_length=64)


class CollectionAudioMembershipData(BaseModel):
    collection_id: str
    audio_asset_id: str
    member: bool


class AnalyzeVideoAudioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: ProcessingProfile | None = None
    force: bool = False


class SearchVideoAudioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collection_id: str | None = Field(default=None, max_length=64)
    source_kind: str | None = Field(default=None, pattern="^(all|standalone|video)$")
    min_segment_seconds: float = Field(default=2.0, ge=1.0, le=30.0)
    max_results: int = Field(default=20, ge=1, le=50)


class AudioMatchSegmentDTO(BaseModel):
    query_start_sec: float
    query_end_sec: float
    ref_start_sec: float
    ref_end_sec: float
    matched_duration_sec: float
    subfingerprint_count: int
    mean_bit_similarity: float
    bit_error_rate: float
    peak_bit_similarity: float
    classification: str


class AudioReferenceMatchDTO(BaseModel):
    reference_audio_asset_id: str
    reference_video_id: str | None = None
    reference_display_name: str
    reference_source_kind: str
    algorithm: str
    exact_sha256_match: bool
    best_similarity: float
    total_matched_duration_sec: float
    query_coverage_ratio: float
    match_classification: str
    segments: list[AudioMatchSegmentDTO] = Field(default_factory=list)


class AudioSearchData(BaseModel):
    query_video_id: str
    query_video_name: str
    query_audio_asset_id: str
    query_algorithm: str
    query_duration_seconds: float
    query_subfingerprint_count: int
    collection_id: str | None = None
    collection_name: str | None = None
    references_searched: int
    standalone_references_searched: int
    video_references_searched: int
    skipped_incompatible_algorithm_count: int = 0
    matches: list[AudioReferenceMatchDTO] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class MatchSegmentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collection_id: str | None = Field(default=None, max_length=64)
    profile: ProcessingProfile | None = None
    enable_mirror: bool | None = None
    enable_crop: bool | None = None
    enable_border_trim: bool | None = None
    include_audio: bool = True
    max_references: int = Field(default=20, ge=1, le=50)


class MatchEvidenceDTO(BaseModel):
    id: str
    evidence_category: str
    detection_method: str
    query_frame_id: str | None = None
    query_timestamp_sec: float | None = None
    reference_frame_id: str | None = None
    reference_timestamp_sec: float | None = None
    metric_name: str
    metric_value: float
    algorithm_version: str
    explanation: str
    limitations_note: str
    created_at: str


class MatchSegmentDTO(BaseModel):
    id: str
    modality: str
    query_start_sec: float
    query_end_sec: float
    ref_start_sec: float
    ref_end_sec: float
    matched_duration_sec: float
    supporting_frame_count: int
    confidence_score: float
    transformation_indicators: list[str] = Field(default_factory=list)
    evidence: list[MatchEvidenceDTO] = Field(default_factory=list)
    created_at: str


class PersistedMatchDTO(BaseModel):
    id: str
    scan_job_id: str
    query_video_id: str
    reference_video_id: str | None = None
    reference_video_name: str | None = None
    reference_audio_id: str | None = None
    reference_audio_name: str | None = None
    risk_category: RiskCategory
    visual_similarity_score: float | None = None
    audio_similarity_score: float | None = None
    matched_duration_sec: float
    coverage_ratio: float
    summary: str
    review_notes: str | None = None
    created_at: str
    segments: list[MatchSegmentDTO] = Field(default_factory=list)


class VideoMatchesData(BaseModel):
    query_video_id: str
    latest_scan_job_id: str | None = None
    latest_scan_at: str | None = None
    total_matches: int = 0
    total_segments: int = 0
    matches: list[PersistedMatchDTO] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ClearMatchesData(BaseModel):
    query_video_id: str
    deleted_match_count: int = 0


class UpdateMatchReviewNotesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_notes: str | None = Field(default=None, max_length=4000)


class GenerateReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include_pdf: bool = True
    licensing_verified: bool = False
    licensing_note: str | None = Field(default=None, max_length=500)
    collection_id: str | None = Field(default=None, max_length=64)
    profile: ProcessingProfile | None = None


class ReportRecordDTO(BaseModel):
    id: str
    scan_job_id: str
    video_id: str
    video_name: str | None = None
    overall_risk: RiskCategory
    scan_scope: str
    references_searched_count: int = 0
    audio_checked: bool = False
    licensing_verified: bool = False
    summary_markdown: str
    limitations: list[str] = Field(default_factory=list)
    has_pdf: bool = False
    pdf_relative_path: str | None = None
    pdf_size_bytes: int = 0
    matched_reference_count: int = 0
    matched_segment_count: int = 0
    source_candidate_count: int = 0
    created_at: str


class ReportListData(BaseModel):
    items: list[ReportRecordDTO] = Field(default_factory=list)
    total: int = 0


class DeleteReportData(BaseModel):
    deleted_report_id: str
    pdf_deleted: bool = False


class ResolvedReportPdfData(BaseModel):
    report_id: str
    file_path: str
    file_size_bytes: int
    suggested_filename: str


class BatchScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_ids: list[str] = Field(min_length=1, max_length=50)
    extraction_mode: ExtractionMode = ExtractionMode.SCENE
    profile: ProcessingProfile | None = None
    collection_id: str | None = Field(default=None, max_length=64)
    enable_mirror: bool | None = None
    enable_crop: bool | None = None
    enable_border_trim: bool | None = None
    include_audio: bool = True
    generate_report: bool = True
    include_pdf: bool = True


class SourceVerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    USER_CONFIRMED = "user_confirmed"
    DISMISSED = "dismissed"


class SourceCandidateDTO(BaseModel):
    id: str
    scan_job_id: str
    query_video_id: str
    provider: str
    source_url: str
    title: str | None = None
    channel_or_author: str | None = None
    published_at: str | None = None
    verification_status: SourceVerificationStatus = SourceVerificationStatus.UNVERIFIED
    evidence_notes: str | None = None
    created_at: str


class SourceCandidateListData(BaseModel):
    query_video_id: str
    items: list[SourceCandidateDTO] = Field(default_factory=list)
    total: int = 0
    online_discovery_ran: bool = False
    online_providers_used: list[str] = Field(default_factory=list)


class InspectReferenceUrlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)
    fetch_metadata: bool = True
    title: str | None = Field(default=None, max_length=300)
    channel_or_author: str | None = Field(default=None, max_length=200)
    evidence_notes: str | None = Field(default=None, max_length=4000)


class InspectReferenceUrlData(BaseModel):
    candidate: SourceCandidateDTO
    metadata_fetched: bool = False
    metadata_note: str | None = None
    deduplicated: bool = False


class SaveSourceCandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scan_job_id: str | None = Field(default=None, max_length=64)
    provider: str = Field(
        pattern="^(manual_url|youtube_oembed|vimeo_oembed|youtube_data_api|acoustid)$"
    )
    source_url: str = Field(min_length=1, max_length=2048)
    title: str | None = Field(default=None, max_length=300)
    channel_or_author: str | None = Field(default=None, max_length=200)
    published_at: str | None = Field(default=None, max_length=64)
    evidence_notes: str | None = Field(default=None, max_length=4000)


class UpdateSourceCandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_status: SourceVerificationStatus | None = None
    evidence_notes: str | None = Field(default=None, max_length=4000)


class DeleteSourceCandidateData(BaseModel):
    deleted_candidate_id: str


class DiscoverySearchHitDTO(BaseModel):
    provider: str
    source_url: str
    title: str | None = None
    channel_or_author: str | None = None
    published_at: str | None = None
    score: float | None = None
    summary: str | None = None
    already_saved: bool = False


class YouTubeSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=1, max_length=256)
    max_results: int = Field(default=5, ge=1, le=10)
    published_before: str | None = Field(default=None, max_length=64)
    published_after: str | None = Field(default=None, max_length=64)


class YouTubeSearchData(BaseModel):
    scan_job_id: str
    query: str
    quota_units_estimated: int = 100
    items: list[DiscoverySearchHitDTO] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class AcoustIdLookupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: str = Field(min_length=1, max_length=64)
    min_score: float = Field(default=0.5, ge=0.0, le=1.0)


class AcoustIdLookupData(BaseModel):
    scan_job_id: str
    duration_seconds: float
    items: list[DiscoverySearchHitDTO] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


VideoImportData.model_rebuild()
AudioImportData.model_rebuild()
RetryJobData.model_rebuild()
