import { z } from "zod";

export const JobStatusSchema = z.enum([
  "QUEUED",
  "INITIALIZING",
  "EXTRACTING_METADATA",
  "EXTRACTING_FRAMES",
  "DETECTING_SCENES",
  "GENERATING_EMBEDDINGS",
  "ANALYZING_AUDIO",
  "SEARCHING_REFERENCES",
  "MATCHING_SEGMENTS",
  "GENERATING_REPORT",
  "COMPLETED",
  "FAILED",
  "CANCELLED",
]);

export type JobStatus = z.infer<typeof JobStatusSchema>;

export const VideoRoleSchema = z.enum(["query", "reference"]);
export type VideoRole = z.infer<typeof VideoRoleSchema>;

export const ProcessingProfileSchema = z.enum(["eco", "balanced", "performance"]);
export type ProcessingProfile = z.infer<typeof ProcessingProfileSchema>;

export const ExtractionModeSchema = z.enum(["fixed", "scene", "adaptive", "high_accuracy"]);
export type ExtractionMode = z.infer<typeof ExtractionModeSchema>;

export const SceneDetectorTypeSchema = z.enum(["adaptive", "content"]);
export type SceneDetectorType = z.infer<typeof SceneDetectorTypeSchema>;

export const SceneSensitivitySchema = z.enum(["low", "default", "high"]);
export type SceneSensitivity = z.infer<typeof SceneSensitivitySchema>;

export const ApiErrorSchema = z.object({
  code: z.string(),
  message: z.string(),
  retryable: z.boolean().default(false),
  details: z.record(z.string(), z.unknown()).nullable().optional(),
});
export type ApiError = z.infer<typeof ApiErrorSchema>;

export const VideoMetadataSchema = z.object({
  duration_seconds: z.number().nullable().optional(),
  width: z.number().int().nullable().optional(),
  height: z.number().int().nullable().optional(),
  fps: z.number().nullable().optional(),
  video_codec: z.string().nullable().optional(),
  video_profile: z.string().nullable().optional(),
  pixel_format: z.string().nullable().optional(),
  audio_codec: z.string().nullable().optional(),
  audio_sample_rate: z.number().int().nullable().optional(),
  audio_channels: z.number().int().nullable().optional(),
  bitrate_bps: z.number().int().nullable().optional(),
  stream_count: z.number().int(),
  video_stream_count: z.number().int(),
  audio_stream_count: z.number().int(),
  has_audio: z.boolean(),
  creation_time_utc: z.string().nullable().optional(),
  ffprobe_version: z.string().nullable().optional(),
  extracted_at: z.string(),
});
export type VideoMetadata = z.infer<typeof VideoMetadataSchema>;

export const CollectionRefSchema = z.object({
  id: z.string(),
  name: z.string(),
});
export type CollectionRef = z.infer<typeof CollectionRefSchema>;

export const VideoRecordSchema = z.object({
  id: z.string(),
  role: VideoRoleSchema,
  display_name: z.string(),
  original_filename: z.string(),
  source_path: z.string(),
  file_size_bytes: z.number().int(),
  sha256_checksum: z.string(),
  mime_type: z.string().nullable().optional(),
  container_format: z.string().nullable().optional(),
  import_status: z.string(),
  indexing_status: z.string(),
  notes: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
  metadata: VideoMetadataSchema.nullable().optional(),
  duplicate_count: z.number().int().default(0),
  has_thumbnail: z.boolean().default(false),
  has_preview_proxy: z.boolean().default(false),
  native_preview_supported: z.boolean().default(true),
  extracted_frame_count: z.number().int().default(0),
  scene_count: z.number().int().default(0),
  fingerprint_count: z.number().int().default(0),
  embedding_count: z.number().int().default(0),
  embedded_model_key: z.string().nullable().optional(),
  indexed_model_version_id: z.string().nullable().optional(),
  audio_asset_id: z.string().nullable().optional(),
  audio_fingerprint_count: z.number().int().default(0),
  audio_algorithm: z.string().nullable().optional(),
  matched_segment_count: z.number().int().default(0),
  report_count: z.number().int().default(0),
  latest_report_risk: z.enum(["LOW", "MEDIUM", "HIGH", "REVIEW_REQUIRED"]).nullable().optional(),
  source_candidate_count: z.number().int().default(0),
  collections: z.array(CollectionRefSchema).default([]),
});
export type VideoRecord = z.infer<typeof VideoRecordSchema>;

export const JobEventSchema = z.object({
  id: z.number().int(),
  job_id: z.string(),
  from_status: z.string().nullable().optional(),
  to_status: z.string(),
  level: z.string(),
  message: z.string(),
  progress_percent: z.number(),
  details: z.record(z.string(), z.unknown()).nullable().optional(),
  created_at: z.string(),
});
export type JobEvent = z.infer<typeof JobEventSchema>;

export const JobRecordSchema = z.object({
  id: z.string(),
  video_id: z.string().nullable().optional(),
  video_name: z.string().nullable().optional(),
  job_type: z.string(),
  status: JobStatusSchema,
  profile: ProcessingProfileSchema,
  progress_percent: z.number(),
  current_step_message: z.string().nullable().optional(),
  correlation_id: z.string(),
  error_code: z.string().nullable().optional(),
  error_message: z.string().nullable().optional(),
  recoverable: z.boolean().default(false),
  retry_of_job_id: z.string().nullable().optional(),
  started_at: z.string().nullable().optional(),
  completed_at: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
  events: z.array(JobEventSchema).default([]),
});
export type JobRecord = z.infer<typeof JobRecordSchema>;

export const VideoImportResultSchema = z.object({
  video: VideoRecordSchema,
  job: JobRecordSchema,
  exact_duplicate_of_video_ids: z.array(z.string()).default([]),
});
export type VideoImportResult = z.infer<typeof VideoImportResultSchema>;

export const VideoListSchema = z.object({
  items: z.array(VideoRecordSchema),
  total: z.number().int(),
});
export type VideoList = z.infer<typeof VideoListSchema>;

export const JobListSchema = z.object({
  items: z.array(JobRecordSchema),
  total: z.number().int(),
});
export type JobList = z.infer<typeof JobListSchema>;

export const DashboardStatsSchema = z.object({
  total_videos: z.number().int(),
  total_query_videos: z.number().int(),
  total_reference_videos: z.number().int(),
  total_scan_jobs: z.number().int(),
  completed_jobs: z.number().int(),
  failed_jobs: z.number().int(),
  active_jobs: z.number().int(),
  potential_matches: z.number().int(),
  videos_requiring_review: z.number().int(),
  index_health: z.string(),
  active_index_count: z.number().int(),
  indexed_reference_count: z.number().int().default(0),
  indexed_vector_count: z.number().int().default(0),
  total_reference_audio: z.number().int().default(0),
  indexed_audio_count: z.number().int().default(0),
  recent_jobs: z.array(JobRecordSchema),
  recent_videos: z.array(VideoRecordSchema),
});
export type DashboardStats = z.infer<typeof DashboardStatsSchema>;

export const SettingsDataSchema = z.object({
  settings: z.record(z.string(), z.unknown()),
  categories: z.record(z.string(), z.string()),
});
export type SettingsData = z.infer<typeof SettingsDataSchema>;

export const BinaryProbeSchema = z.object({
  available: z.boolean(),
  path: z.string().nullable().optional(),
  version: z.string().nullable().optional(),
  gpl_enabled: z.boolean().nullable().optional(),
  nonfree_enabled: z.boolean().nullable().optional(),
  lgpl_compliant: z.boolean().nullable().optional(),
  source: z.string().nullable().optional(),
});

export const DiagnosticsSchema = z.object({
  engine_version: z.string(),
  schema_revision: z.string(),
  pid: z.number().int(),
  data_dir: z.string(),
  db_path: z.string(),
  db_size_bytes: z.number().int(),
  active_job_count: z.number().int(),
  recovered_job_count: z.number().int(),
  offline_enforced: z.boolean(),
  hardware: z.object({
    os: z.string(),
    os_release: z.string(),
    architecture: z.string(),
    python_version: z.string(),
    cpu_physical_cores: z.number().int(),
    cpu_logical_cores: z.number().int(),
    total_ram_mb: z.number().int(),
    available_ram_mb: z.number().int(),
    constrained_memory: z.boolean(),
    recommended_profile: z.string(),
    onnxruntime_installed: z.boolean(),
    available_execution_providers: z.array(z.string()),
    bundled_mode: z.boolean().optional().default(false),
    ffmpeg: BinaryProbeSchema,
    ffprobe: BinaryProbeSchema,
    fpcalc: BinaryProbeSchema,
  }),
});
export type DiagnosticsData = z.infer<typeof DiagnosticsSchema>;

export const ReleaseNoticesSchema = z.object({
  app_version: z.string(),
  license: z.string(),
  notices_text: z.string(),
  notices_source: z.string(),
  sbom_available: z.boolean().default(false),
});
export type ReleaseNotices = z.infer<typeof ReleaseNoticesSchema>;

export const SidecarStatusSchema = z.object({
  running: z.boolean(),
  host: z.string(),
  port: z.number().int().nullable().optional(),
  pid: z.number().int().nullable().optional(),
  version: z.string().nullable().optional(),
  schema_revision: z.string().nullable().optional(),
  recovered_jobs: z.number().int().default(0),
  restart_count: z.number().int().default(0),
  last_error: z.string().nullable().optional(),
});
export type SidecarStatus = z.infer<typeof SidecarStatusSchema>;

export const BackupDataSchema = z.object({
  backup_path: z.string(),
  size_bytes: z.number().int(),
  integrity_check: z.string(),
  created_at: z.string(),
});
export type BackupData = z.infer<typeof BackupDataSchema>;

export const ExtractedFrameSchema = z.object({
  id: z.string(),
  video_id: z.string(),
  scene_id: z.string().nullable().optional(),
  frame_index: z.number().int(),
  timestamp_sec: z.number(),
  extraction_mode: z.string(),
  width: z.number().int(),
  height: z.number().int(),
  sha256_checksum: z.string(),
  is_representative: z.boolean().default(true),
  created_at: z.string(),
});
export type ExtractedFrame = z.infer<typeof ExtractedFrameSchema>;

export const ExtractedFrameListSchema = z.object({
  video_id: z.string(),
  items: z.array(ExtractedFrameSchema),
  total: z.number().int(),
  extraction_mode: z.string().nullable().optional(),
});
export type ExtractedFrameList = z.infer<typeof ExtractedFrameListSchema>;

export const SceneRecordSchema = z.object({
  id: z.string(),
  video_id: z.string(),
  scene_index: z.number().int(),
  start_time_sec: z.number(),
  end_time_sec: z.number(),
  duration_sec: z.number(),
  start_frame: z.number().int(),
  end_frame: z.number().int(),
  detector_name: z.string(),
  detector_params: z.record(z.string(), z.unknown()).default({}),
  frame_count: z.number().int().default(0),
  representative_frame_id: z.string().nullable().optional(),
  created_at: z.string(),
});
export type SceneRecord = z.infer<typeof SceneRecordSchema>;

export const SceneListSchema = z.object({
  video_id: z.string(),
  items: z.array(SceneRecordSchema),
  total: z.number().int(),
  detector_name: z.string().nullable().optional(),
  duration_seconds: z.number().nullable().optional(),
});
export type SceneList = z.infer<typeof SceneListSchema>;

export const StorageSummarySchema = z.object({
  data_dir: z.string(),
  db_bytes: z.number().int(),
  thumbnails_bytes: z.number().int(),
  frames_bytes: z.number().int(),
  previews_bytes: z.number().int(),
  embeddings_bytes: z.number().int().default(0),
  indexes_bytes: z.number().int().default(0),
  reports_bytes: z.number().int().default(0),
  models_bytes: z.number().int().default(0),
  temp_bytes: z.number().int(),
  total_bytes: z.number().int(),
  thumbnail_count: z.number().int(),
  extracted_frame_count: z.number().int(),
  preview_proxy_count: z.number().int(),
  embedding_count: z.number().int().default(0),
  indexed_vector_count: z.number().int().default(0),
  report_count: z.number().int().default(0),
  temp_entry_count: z.number().int(),
});
export type StorageSummary = z.infer<typeof StorageSummarySchema>;

export const StorageCleanupResultSchema = z.object({
  freed_bytes: z.number().int(),
  removed_files: z.number().int(),
  summary: StorageSummarySchema,
});
export type StorageCleanupResult = z.infer<typeof StorageCleanupResultSchema>;

export const RetryJobResultSchema = z.object({
  job: JobRecordSchema,
  video: VideoRecordSchema.nullable().optional(),
  exact_duplicate_of_video_ids: z.array(z.string()).default([]),
});
export type RetryJobResult = z.infer<typeof RetryJobResultSchema>;

export const ModelDownloadProgressSchema = z.object({
  status: z.string(),
  bytes_downloaded: z.number().int().default(0),
  total_bytes: z.number().int().default(0),
  progress_percent: z.number().default(0),
  error_message: z.string().nullable().optional(),
});
export type ModelDownloadProgress = z.infer<typeof ModelDownloadProgressSchema>;

export const ModelVersionSchema = z.object({
  id: z.string(),
  model_id: z.string(),
  model_key: z.string(),
  display_name: z.string(),
  modality: z.string(),
  license_spdx: z.string(),
  commercial_allowed: z.boolean(),
  embedding_dim: z.number().int().nullable().optional(),
  description: z.string(),
  version_tag: z.string(),
  format: z.string(),
  file_size_bytes: z.number().int().nullable().optional(),
  expected_sha256: z.string(),
  verified_sha256: z.string().nullable().optional(),
  install_status: z.string(),
  is_active: z.boolean().default(false),
  recommended: z.boolean().default(false),
  download_progress: ModelDownloadProgressSchema.nullable().optional(),
  created_at: z.string(),
});
export type ModelVersion = z.infer<typeof ModelVersionSchema>;

export const ModelListSchema = z.object({
  items: z.array(ModelVersionSchema),
  active_model_version_id: z.string().nullable().optional(),
  onnxruntime_installed: z.boolean().default(false),
  available_execution_providers: z.array(z.string()).default([]),
});
export type ModelList = z.infer<typeof ModelListSchema>;

export const ModelDeleteResultSchema = z.object({
  deleted_model_version_id: z.string(),
  freed_bytes: z.number().int(),
});
export type ModelDeleteResult = z.infer<typeof ModelDeleteResultSchema>;

export const ModelCancelResultSchema = z.object({
  model_version_id: z.string(),
  cancelled: z.boolean(),
});
export type ModelCancelResult = z.infer<typeof ModelCancelResultSchema>;

export const FrameMatchPairSchema = z.object({
  query_frame_id: z.string(),
  query_frame_index: z.number().int(),
  query_timestamp_sec: z.number(),
  target_frame_id: z.string(),
  target_frame_index: z.number().int(),
  target_timestamp_sec: z.number(),
  exact_frame_match: z.boolean(),
  phash_hamming: z.number().int().nullable().optional(),
  phash_similarity: z.number().nullable().optional(),
  dhash_hamming: z.number().int().nullable().optional(),
  dhash_similarity: z.number().nullable().optional(),
  color_hist_similarity: z.number().nullable().optional(),
  clip_cosine: z.number().nullable().optional(),
  signals: z.array(z.string()).default([]),
});
export type FrameMatchPair = z.infer<typeof FrameMatchPairSchema>;

export const ComparisonSummarySchema = z.object({
  exact_file_match: z.boolean(),
  exact_frame_match_count: z.number().int(),
  notable_pair_count: z.number().int(),
  strong_visual_pair_count: z.number().int(),
  query_frame_count: z.number().int(),
  target_frame_count: z.number().int(),
  max_phash_similarity: z.number().nullable().optional(),
  max_dhash_similarity: z.number().nullable().optional(),
  max_color_hist_similarity: z.number().nullable().optional(),
  max_clip_cosine: z.number().nullable().optional(),
});
export type ComparisonSummary = z.infer<typeof ComparisonSummarySchema>;

export const VideoComparisonSchema = z.object({
  query_video_id: z.string(),
  query_video_name: z.string(),
  target_video_id: z.string(),
  target_video_name: z.string(),
  summary: ComparisonSummarySchema,
  pairs: z.array(FrameMatchPairSchema),
  perceptual_algorithm_version: z.string(),
  embedding_layer_status: z.string(),
  embedding_model_key: z.string().nullable().optional(),
  embedding_model_version_tag: z.string().nullable().optional(),
  embedding_model_format: z.string().nullable().optional(),
  limitations: z.array(z.string()).default([]),
});
export type VideoComparison = z.infer<typeof VideoComparisonSchema>;

export const CollectionSummarySchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string().nullable().optional(),
  video_count: z.number().int().default(0),
  audio_count: z.number().int().default(0),
  created_at: z.string(),
  updated_at: z.string(),
});
export type CollectionSummary = z.infer<typeof CollectionSummarySchema>;

export const CollectionListSchema = z.object({
  items: z.array(CollectionSummarySchema),
  total: z.number().int(),
});
export type CollectionList = z.infer<typeof CollectionListSchema>;

export const CollectionDeleteResultSchema = z.object({
  deleted_collection_id: z.string(),
  videos_preserved: z.boolean(),
});
export type CollectionDeleteResult = z.infer<typeof CollectionDeleteResultSchema>;

export const CollectionMembershipSchema = z.object({
  collection_id: z.string(),
  video_id: z.string(),
  member: z.boolean(),
});
export type CollectionMembership = z.infer<typeof CollectionMembershipSchema>;

export const IndexVersionSchema = z.object({
  id: z.string(),
  index_type: z.string(),
  model_version_id: z.string().nullable().optional(),
  model_key: z.string().nullable().optional(),
  model_format: z.string().nullable().optional(),
  schema_version: z.number().int(),
  backend_engine: z.string(),
  relative_path: z.string(),
  entry_count: z.number().int(),
  checksum_sha256: z.string().nullable().optional(),
  status: z.string(),
  file_size_bytes: z.number().int().default(0),
  created_at: z.string(),
  updated_at: z.string(),
});
export type IndexVersionRecord = z.infer<typeof IndexVersionSchema>;

export const IndexStatusSchema = z.object({
  health: z.string(),
  active_index: IndexVersionSchema.nullable().optional(),
  all_indexes: z.array(IndexVersionSchema).default([]),
  active_model_version_id: z.string().nullable().optional(),
  active_model_key: z.string().nullable().optional(),
  active_model_format: z.string().nullable().optional(),
  total_reference_videos: z.number().int().default(0),
  indexed_reference_videos: z.number().int().default(0),
  stale_reference_videos: z.number().int().default(0),
  unindexed_reference_videos: z.number().int().default(0),
  total_indexed_vectors: z.number().int().default(0),
});
export type IndexStatus = z.infer<typeof IndexStatusSchema>;

export const IndexVerifySchema = z.object({
  healthy: z.boolean(),
  status: z.string(),
  index_version_id: z.string().nullable().optional(),
  checksum_valid: z.boolean(),
  loadable: z.boolean(),
  expected_vector_count: z.number().int(),
  actual_vector_count: z.number().int(),
  missing_key_count: z.number().int(),
  orphan_key_count: z.number().int(),
  issues: z.array(z.string()).default([]),
});
export type IndexVerifyResult = z.infer<typeof IndexVerifySchema>;

export const IndexBackupSchema = z.object({
  index_version_id: z.string(),
  backup_path: z.string(),
  manifest_path: z.string(),
  size_bytes: z.number().int(),
  checksum_sha256: z.string(),
  entry_count: z.number().int(),
  created_at: z.string(),
});
export type IndexBackupResult = z.infer<typeof IndexBackupSchema>;

export const LibraryVideoMatchSchema = z.object({
  reference_video_id: z.string(),
  reference_video_name: z.string(),
  collections: z.array(CollectionRefSchema).default([]),
  exact_file_match: z.boolean(),
  exact_frame_match_count: z.number().int(),
  notable_pair_count: z.number().int(),
  strong_visual_pair_count: z.number().int(),
  max_phash_similarity: z.number().nullable().optional(),
  max_dhash_similarity: z.number().nullable().optional(),
  max_color_hist_similarity: z.number().nullable().optional(),
  max_clip_cosine: z.number().nullable().optional(),
  top_pairs: z.array(FrameMatchPairSchema).default([]),
});
export type LibraryVideoMatch = z.infer<typeof LibraryVideoMatchSchema>;

export const LibrarySearchSchema = z.object({
  query_video_id: z.string(),
  query_video_name: z.string(),
  collection_id: z.string().nullable().optional(),
  collection_name: z.string().nullable().optional(),
  searched_reference_count: z.number().int(),
  indexed_reference_count: z.number().int(),
  index_version_id: z.string().nullable().optional(),
  search_mode: z.string(),
  perceptual_algorithm_version: z.string(),
  embedding_model_key: z.string().nullable().optional(),
  embedding_model_version_tag: z.string().nullable().optional(),
  embedding_model_format: z.string().nullable().optional(),
  matches: z.array(LibraryVideoMatchSchema).default([]),
  limitations: z.array(z.string()).default([]),
});
export type LibrarySearchResult = z.infer<typeof LibrarySearchSchema>;

export const AudioSourceKindSchema = z.enum(["standalone", "video"]);
export type AudioSourceKind = z.infer<typeof AudioSourceKindSchema>;

export const AudioAssetSchema = z.object({
  id: z.string(),
  video_id: z.string().nullable().optional(),
  video_display_name: z.string().nullable().optional(),
  role: VideoRoleSchema,
  source_kind: AudioSourceKindSchema,
  display_name: z.string(),
  source_path: z.string(),
  duration_seconds: z.number().nullable().optional(),
  sample_rate: z.number().int().default(11025),
  channels: z.number().int().default(1),
  sha256_checksum: z.string(),
  duplicate_count: z.number().int().default(0),
  algorithm: z.string().nullable().optional(),
  subfingerprint_count: z.number().int().default(0),
  fingerprint_created_at: z.string().nullable().optional(),
  collections: z.array(CollectionRefSchema).default([]),
  created_at: z.string(),
});
export type AudioAssetRecord = z.infer<typeof AudioAssetSchema>;

export const AudioImportResultSchema = z.object({
  audio: AudioAssetSchema,
  job: JobRecordSchema,
  exact_duplicate_of_audio_ids: z.array(z.string()).default([]),
});
export type AudioImportResult = z.infer<typeof AudioImportResultSchema>;

export const AudioAssetListSchema = z.object({
  items: z.array(AudioAssetSchema),
  total: z.number().int(),
  fpcalc_available: z.boolean().default(false),
  active_algorithm: z.string(),
  standalone_count: z.number().int().default(0),
  video_audio_count: z.number().int().default(0),
});
export type AudioAssetList = z.infer<typeof AudioAssetListSchema>;

export const DeleteAudioAssetSchema = z.object({
  deleted_audio_asset_id: z.string(),
  source_file_preserved: z.boolean(),
});
export type DeleteAudioAssetResult = z.infer<typeof DeleteAudioAssetSchema>;

export const CollectionAudioMembershipSchema = z.object({
  collection_id: z.string(),
  audio_asset_id: z.string(),
  member: z.boolean(),
});
export type CollectionAudioMembership = z.infer<typeof CollectionAudioMembershipSchema>;

export const AudioMatchSegmentSchema = z.object({
  query_start_sec: z.number(),
  query_end_sec: z.number(),
  ref_start_sec: z.number(),
  ref_end_sec: z.number(),
  matched_duration_sec: z.number(),
  subfingerprint_count: z.number().int(),
  mean_bit_similarity: z.number(),
  bit_error_rate: z.number(),
  peak_bit_similarity: z.number(),
  classification: z.string(),
});
export type AudioMatchSegment = z.infer<typeof AudioMatchSegmentSchema>;

export const AudioReferenceMatchSchema = z.object({
  reference_audio_asset_id: z.string(),
  reference_video_id: z.string().nullable().optional(),
  reference_display_name: z.string(),
  reference_source_kind: z.string(),
  algorithm: z.string(),
  exact_sha256_match: z.boolean(),
  best_similarity: z.number(),
  total_matched_duration_sec: z.number(),
  query_coverage_ratio: z.number(),
  match_classification: z.string(),
  segments: z.array(AudioMatchSegmentSchema).default([]),
});
export type AudioReferenceMatch = z.infer<typeof AudioReferenceMatchSchema>;

export const AudioSearchSchema = z.object({
  query_video_id: z.string(),
  query_video_name: z.string(),
  query_audio_asset_id: z.string(),
  query_algorithm: z.string(),
  query_duration_seconds: z.number(),
  query_subfingerprint_count: z.number().int(),
  collection_id: z.string().nullable().optional(),
  collection_name: z.string().nullable().optional(),
  references_searched: z.number().int(),
  standalone_references_searched: z.number().int(),
  video_references_searched: z.number().int(),
  skipped_incompatible_algorithm_count: z.number().int().default(0),
  matches: z.array(AudioReferenceMatchSchema).default([]),
  limitations: z.array(z.string()).default([]),
});
export type AudioSearchResult = z.infer<typeof AudioSearchSchema>;

export const RiskCategorySchema = z.enum(["LOW", "MEDIUM", "HIGH", "REVIEW_REQUIRED"]);
export type RiskCategory = z.infer<typeof RiskCategorySchema>;

export const MatchEvidenceSchema = z.object({
  id: z.string(),
  evidence_category: z.string(),
  detection_method: z.string(),
  query_frame_id: z.string().nullable().optional(),
  query_timestamp_sec: z.number().nullable().optional(),
  reference_frame_id: z.string().nullable().optional(),
  reference_timestamp_sec: z.number().nullable().optional(),
  metric_name: z.string(),
  metric_value: z.number(),
  algorithm_version: z.string(),
  explanation: z.string(),
  limitations_note: z.string(),
  created_at: z.string(),
});
export type MatchEvidence = z.infer<typeof MatchEvidenceSchema>;

export const MatchSegmentSchema = z.object({
  id: z.string(),
  modality: z.string(),
  query_start_sec: z.number(),
  query_end_sec: z.number(),
  ref_start_sec: z.number(),
  ref_end_sec: z.number(),
  matched_duration_sec: z.number(),
  supporting_frame_count: z.number().int(),
  confidence_score: z.number(),
  transformation_indicators: z.array(z.string()).default([]),
  evidence: z.array(MatchEvidenceSchema).default([]),
  created_at: z.string(),
});
export type MatchSegment = z.infer<typeof MatchSegmentSchema>;

export const PersistedMatchSchema = z.object({
  id: z.string(),
  scan_job_id: z.string(),
  query_video_id: z.string(),
  reference_video_id: z.string().nullable().optional(),
  reference_video_name: z.string().nullable().optional(),
  reference_audio_id: z.string().nullable().optional(),
  reference_audio_name: z.string().nullable().optional(),
  risk_category: RiskCategorySchema,
  visual_similarity_score: z.number().nullable().optional(),
  audio_similarity_score: z.number().nullable().optional(),
  matched_duration_sec: z.number(),
  coverage_ratio: z.number(),
  summary: z.string(),
  review_notes: z.string().nullable().optional(),
  created_at: z.string(),
  segments: z.array(MatchSegmentSchema).default([]),
});
export type PersistedMatch = z.infer<typeof PersistedMatchSchema>;

export const VideoMatchesDataSchema = z.object({
  query_video_id: z.string(),
  latest_scan_job_id: z.string().nullable().optional(),
  latest_scan_at: z.string().nullable().optional(),
  total_matches: z.number().int().default(0),
  total_segments: z.number().int().default(0),
  matches: z.array(PersistedMatchSchema).default([]),
  limitations: z.array(z.string()).default([]),
});
export type VideoMatchesData = z.infer<typeof VideoMatchesDataSchema>;

export const ClearMatchesDataSchema = z.object({
  query_video_id: z.string(),
  deleted_match_count: z.number().int().default(0),
});
export type ClearMatchesData = z.infer<typeof ClearMatchesDataSchema>;

export const ReportRecordSchema = z.object({
  id: z.string(),
  scan_job_id: z.string(),
  video_id: z.string(),
  video_name: z.string().nullable().optional(),
  overall_risk: RiskCategorySchema,
  scan_scope: z.string(),
  references_searched_count: z.number().int().default(0),
  audio_checked: z.boolean().default(false),
  licensing_verified: z.boolean().default(false),
  summary_markdown: z.string(),
  limitations: z.array(z.string()).default([]),
  has_pdf: z.boolean().default(false),
  pdf_relative_path: z.string().nullable().optional(),
  pdf_size_bytes: z.number().int().default(0),
  matched_reference_count: z.number().int().default(0),
  matched_segment_count: z.number().int().default(0),
  source_candidate_count: z.number().int().default(0),
  created_at: z.string(),
});
export type ReportRecord = z.infer<typeof ReportRecordSchema>;

export const ReportListSchema = z.object({
  items: z.array(ReportRecordSchema).default([]),
  total: z.number().int().default(0),
});
export type ReportList = z.infer<typeof ReportListSchema>;

export const DeleteReportResultSchema = z.object({
  deleted_report_id: z.string(),
  pdf_deleted: z.boolean().default(false),
});
export type DeleteReportResult = z.infer<typeof DeleteReportResultSchema>;

export const ExportReportResultSchema = z.object({
  exported_path: z.string(),
  format: z.enum(["pdf", "markdown"]),
  size_bytes: z.number().int().default(0),
});
export type ExportReportResult = z.infer<typeof ExportReportResultSchema>;

export const SourceVerificationStatusSchema = z.enum([
  "unverified",
  "user_confirmed",
  "dismissed",
]);
export type SourceVerificationStatus = z.infer<typeof SourceVerificationStatusSchema>;

export const DiscoveryCredentialsStatusSchema = z.object({
  youtube_configured: z.boolean(),
  acoustid_configured: z.boolean(),
});
export type DiscoveryCredentialsStatus = z.infer<typeof DiscoveryCredentialsStatusSchema>;

export const SourceCandidateSchema = z.object({
  id: z.string(),
  scan_job_id: z.string(),
  query_video_id: z.string(),
  provider: z.string(),
  source_url: z.string(),
  title: z.string().nullable().optional(),
  channel_or_author: z.string().nullable().optional(),
  published_at: z.string().nullable().optional(),
  verification_status: SourceVerificationStatusSchema.default("unverified"),
  evidence_notes: z.string().nullable().optional(),
  created_at: z.string(),
});
export type SourceCandidate = z.infer<typeof SourceCandidateSchema>;

export const SourceCandidateListSchema = z.object({
  query_video_id: z.string(),
  items: z.array(SourceCandidateSchema).default([]),
  total: z.number().int().default(0),
  online_discovery_ran: z.boolean().default(false),
  online_providers_used: z.array(z.string()).default([]),
});
export type SourceCandidateList = z.infer<typeof SourceCandidateListSchema>;

export const InspectReferenceUrlResultSchema = z.object({
  candidate: SourceCandidateSchema,
  metadata_fetched: z.boolean().default(false),
  metadata_note: z.string().nullable().optional(),
  deduplicated: z.boolean().default(false),
});
export type InspectReferenceUrlResult = z.infer<typeof InspectReferenceUrlResultSchema>;

export const DiscoverySearchHitSchema = z.object({
  provider: z.string(),
  source_url: z.string(),
  title: z.string().nullable().optional(),
  channel_or_author: z.string().nullable().optional(),
  published_at: z.string().nullable().optional(),
  score: z.number().nullable().optional(),
  summary: z.string().nullable().optional(),
  already_saved: z.boolean().default(false),
});
export type DiscoverySearchHit = z.infer<typeof DiscoverySearchHitSchema>;

export const YouTubeSearchResultSchema = z.object({
  scan_job_id: z.string(),
  query: z.string(),
  quota_units_estimated: z.number().int().default(100),
  items: z.array(DiscoverySearchHitSchema).default([]),
  limitations: z.array(z.string()).default([]),
});
export type YouTubeSearchResult = z.infer<typeof YouTubeSearchResultSchema>;

export const AcoustIdLookupResultSchema = z.object({
  scan_job_id: z.string(),
  duration_seconds: z.number(),
  items: z.array(DiscoverySearchHitSchema).default([]),
  limitations: z.array(z.string()).default([]),
});
export type AcoustIdLookupResult = z.infer<typeof AcoustIdLookupResultSchema>;

export const DeleteSourceCandidateResultSchema = z.object({
  deleted_candidate_id: z.string(),
});
export type DeleteSourceCandidateResult = z.infer<typeof DeleteSourceCandidateResultSchema>;

export const OpenExternalUrlResultSchema = z.object({
  opened: z.boolean(),
  url: z.string(),
});
export type OpenExternalUrlResult = z.infer<typeof OpenExternalUrlResultSchema>;

export const RevealFrameResultSchema = z.object({
  revealed: z.boolean(),
  frame_id: z.string(),
});
export type RevealFrameResult = z.infer<typeof RevealFrameResultSchema>;

export function envelopeSchema<T extends z.ZodTypeAny>(dataSchema: T) {
  return z.object({
    ok: z.boolean(),
    request_id: z.string(),
    correlation_id: z.string(),
    operation: z.string(),
    timestamp_utc: z.string(),
    data: dataSchema.nullable(),
    error: ApiErrorSchema.nullable(),
  });
}

export type NavSection =
  | "dashboard"
  | "scanner"
  | "results"
  | "library"
  | "history"
  | "settings";
