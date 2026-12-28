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
    ffmpeg: BinaryProbeSchema,
    ffprobe: BinaryProbeSchema,
    fpcalc: BinaryProbeSchema,
  }),
});
export type DiagnosticsData = z.infer<typeof DiagnosticsSchema>;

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
  temp_bytes: z.number().int(),
  total_bytes: z.number().int(),
  thumbnail_count: z.number().int(),
  extracted_frame_count: z.number().int(),
  preview_proxy_count: z.number().int(),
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
