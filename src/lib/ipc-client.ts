import { invoke } from "@tauri-apps/api/core";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { open as openDialog, save as saveDialog } from "@tauri-apps/plugin-dialog";
import { z } from "zod";
import {
  AcoustIdLookupResultSchema,
  AudioAssetListSchema,
  AudioImportResultSchema,
  AudioSearchSchema,
  BackupDataSchema,
  ClearMatchesDataSchema,
  CollectionAudioMembershipSchema,
  CollectionDeleteResultSchema,
  CollectionListSchema,
  CollectionMembershipSchema,
  CollectionSummarySchema,
  DashboardStatsSchema,
  DeleteAudioAssetSchema,
  DeleteReportResultSchema,
  DeleteSourceCandidateResultSchema,
  DiagnosticsSchema,
  DiscoveryCredentialsStatusSchema,
  ExportReportResultSchema,
  ExtractedFrameListSchema,
  IndexBackupSchema,
  IndexStatusSchema,
  IndexVerifySchema,
  InspectReferenceUrlResultSchema,
  JobListSchema,
  JobRecordSchema,
  LibrarySearchSchema,
  ModelCancelResultSchema,
  ModelDeleteResultSchema,
  ModelListSchema,
  ModelVersionSchema,
  OpenExternalUrlResultSchema,
  PersistedMatchSchema,
  ReleaseNoticesSchema,
  ReportListSchema,
  ReportRecordSchema,
  RetryJobResultSchema,
  RevealFrameResultSchema,
  SceneListSchema,
  SettingsDataSchema,
  SidecarStatusSchema,
  SourceCandidateListSchema,
  SourceCandidateSchema,
  StorageCleanupResultSchema,
  StorageSummarySchema,
  VideoComparisonSchema,
  VideoImportResultSchema,
  VideoListSchema,
  VideoMatchesDataSchema,
  VideoRecordSchema,
  YouTubeSearchResultSchema,
  envelopeSchema,
  type AcoustIdLookupResult,
  type AudioAssetList,
  type AudioImportResult,
  type AudioSearchResult,
  type BackupData,
  type ClearMatchesData,
  type CollectionAudioMembership,
  type CollectionDeleteResult,
  type CollectionList,
  type CollectionMembership,
  type CollectionSummary,
  type DashboardStats,
  type DeleteAudioAssetResult,
  type DeleteReportResult,
  type DeleteSourceCandidateResult,
  type DiagnosticsData,
  type DiscoveryCredentialsStatus,
  type ExportReportResult,
  type ExtractedFrameList,
  type ExtractionMode,
  type IndexBackupResult,
  type IndexStatus,
  type IndexVerifyResult,
  type InspectReferenceUrlResult,
  type JobList,
  type JobRecord,
  type LibrarySearchResult,
  type ModelCancelResult,
  type ModelDeleteResult,
  type ModelList,
  type ModelVersion,
  type OpenExternalUrlResult,
  type PersistedMatch,
  type ProcessingProfile,
  type ReleaseNotices,
  type ReportList,
  type ReportRecord,
  type RetryJobResult,
  type RevealFrameResult,
  type RiskCategory,
  type SceneDetectorType,
  type SceneList,
  type SceneSensitivity,
  type SettingsData,
  type SidecarStatus,
  type SourceCandidate,
  type SourceCandidateList,
  type SourceVerificationStatus,
  type StorageCleanupResult,
  type StorageSummary,
  type VideoComparison,
  type VideoImportResult,
  type VideoList,
  type VideoMatchesData,
  type VideoRecord,
  type VideoRole,
  type YouTubeSearchResult,
} from "@/types/ipc";

export class IpcClientError extends Error {
  readonly code: string;
  readonly retryable: boolean;

  constructor(code: string, message: string, retryable = false) {
    super(message);
    this.name = "IpcClientError";
    this.code = code;
    this.retryable = retryable;
  }
}

export interface ImportVideoInput {
  source_path: string;
  role: VideoRole;
  display_name?: string;
  notes?: string;
  profile?: ProcessingProfile;
}

export interface ExtractFramesInput {
  video_id: string;
  extraction_mode?: ExtractionMode;
  profile?: ProcessingProfile;
  interval_seconds?: number;
  detector?: SceneDetectorType;
  sensitivity?: SceneSensitivity;
  min_scene_len_seconds?: number;
}

export interface DetectScenesInput {
  video_id: string;
  detector?: SceneDetectorType;
  sensitivity?: SceneSensitivity;
  min_scene_len_seconds?: number;
  profile?: ProcessingProfile;
  extract_keyframes?: boolean;
}

export interface StorageCleanupInput {
  clean_temp?: boolean;
  clean_previews?: boolean;
  clean_orphan_artifacts?: boolean;
}

export interface EmbedVideoInput {
  video_id: string;
  model_version_id?: string;
  profile?: ProcessingProfile;
  recompute_fingerprints?: boolean;
}

export interface CompareVideosInput {
  query_video_id: string;
  target_video_id: string;
  model_version_id?: string;
  max_pairs?: number;
}

export interface IndexReferenceInput {
  video_id: string;
  model_version_id?: string;
  profile?: ProcessingProfile;
  force?: boolean;
}

export interface RebuildIndexInput {
  model_version_id?: string;
  profile?: ProcessingProfile;
  embed_missing?: boolean;
}

export interface LibrarySearchInput {
  query_video_id: string;
  collection_id?: string;
  model_version_id?: string;
  top_k_per_frame?: number;
  max_results?: number;
  max_pairs_per_video?: number;
}

export interface ImportAudioInput {
  source_path: string;
  display_name?: string;
  collection_id?: string;
  profile?: ProcessingProfile;
}

export interface AnalyzeVideoAudioInput {
  video_id: string;
  profile?: ProcessingProfile;
  force?: boolean;
}

export interface SearchVideoAudioInput {
  video_id: string;
  collection_id?: string;
  source_kind?: "all" | "standalone" | "video";
  min_segment_seconds?: number;
  max_results?: number;
}

export interface MatchSegmentsInput {
  video_id: string;
  collection_id?: string;
  profile?: ProcessingProfile;
  enable_mirror?: boolean;
  enable_crop?: boolean;
  enable_border_trim?: boolean;
  include_audio?: boolean;
  max_references?: number;
}

export interface GenerateReportInput {
  video_id: string;
  include_pdf?: boolean;
  licensing_verified?: boolean;
  licensing_note?: string;
  collection_id?: string;
  profile?: ProcessingProfile;
}

export interface ExportReportInput {
  report_id: string;
  format: "pdf" | "markdown";
  destination_path: string;
}

export interface BatchScanInput {
  video_ids: string[];
  extraction_mode?: ExtractionMode;
  profile?: ProcessingProfile;
  collection_id?: string;
  enable_mirror?: boolean;
  enable_crop?: boolean;
  enable_border_trim?: boolean;
  include_audio?: boolean;
  generate_report?: boolean;
  include_pdf?: boolean;
}

export type DiscoveryCredentialProvider = "youtube_data_api" | "acoustid";

export interface SaveSourceCandidateInput {
  video_id: string;
  scan_job_id?: string;
  provider: string;
  source_url: string;
  title?: string | null;
  channel_or_author?: string | null;
  published_at?: string | null;
  evidence_notes?: string | null;
}

export interface InspectReferenceUrlInput {
  video_id: string;
  url: string;
  fetch_metadata?: boolean;
  title?: string;
  channel_or_author?: string;
  evidence_notes?: string;
}

export interface UpdateSourceCandidateInput {
  candidate_id: string;
  verification_status?: SourceVerificationStatus;
  evidence_notes?: string;
}

export interface YouTubeSearchInput {
  video_id: string;
  query: string;
  max_results?: number;
  published_before?: string;
  published_after?: string;
}

export interface AcoustIdLookupInput {
  video_id: string;
  min_score?: number;
}

export interface FileDropHandlers {
  onHoverChange?: (active: boolean) => void;
  onDropPaths: (paths: string[]) => void;
}

export interface KakapoVgBridge {
  isDesktopRuntime(): boolean;
  pickVideoFiles(): Promise<string[]>;
  pickAudioFiles(): Promise<string[]>;
  pickModelFile(): Promise<string | null>;
  pickSaveReportPath(defaultFilename: string, format: "pdf" | "markdown"): Promise<string | null>;
  subscribeFileDrop(handlers: FileDropHandlers): Promise<() => void>;
  getSidecarStatus(): Promise<SidecarStatus>;
  restartSidecar(): Promise<SidecarStatus>;
  getDiagnostics(): Promise<DiagnosticsData>;
  getDashboardStats(): Promise<DashboardStats>;
  importVideo(input: ImportVideoInput): Promise<VideoImportResult>;
  listVideos(params?: {
    role?: VideoRole;
    collection_id?: string;
    duplicates_only?: boolean;
    search?: string;
  }): Promise<VideoList>;
  getVideo(videoId: string): Promise<VideoRecord>;
  deleteVideo(videoId: string): Promise<{ deleted_video_id: string; source_file_preserved: boolean }>;
  listJobs(params?: { status?: string }): Promise<JobList>;
  getJob(jobId: string): Promise<JobRecord>;
  cancelJob(jobId: string): Promise<JobRecord>;
  retryJob(jobId: string): Promise<RetryJobResult>;
  extractVideoFrames(input: ExtractFramesInput): Promise<JobRecord>;
  detectVideoScenes(input: DetectScenesInput): Promise<JobRecord>;
  listVideoScenes(videoId: string): Promise<SceneList>;
  listVideoFrames(
    videoId: string,
    params?: { scene_id?: string; limit?: number; offset?: number },
  ): Promise<ExtractedFrameList>;
  generatePreviewProxy(videoId: string): Promise<JobRecord>;
  getStorageSummary(): Promise<StorageSummary>;
  cleanupStorage(input?: StorageCleanupInput): Promise<StorageCleanupResult>;
  getSettings(): Promise<SettingsData>;
  updateSettings(updates: Record<string, unknown>): Promise<SettingsData>;
  backupDatabase(): Promise<BackupData>;
  listModels(): Promise<ModelList>;
  downloadModel(modelVersionId: string): Promise<ModelVersion>;
  cancelModelDownload(modelVersionId: string): Promise<ModelCancelResult>;
  importModelFile(modelVersionId: string, sourcePath: string): Promise<ModelVersion>;
  activateModel(modelVersionId: string): Promise<ModelList>;
  deleteModel(modelVersionId: string): Promise<ModelDeleteResult>;
  embedVideoFrames(input: EmbedVideoInput): Promise<JobRecord>;
  compareVideos(input: CompareVideosInput): Promise<VideoComparison>;
  listCollections(): Promise<CollectionList>;
  createCollection(input: { name: string; description?: string }): Promise<CollectionSummary>;
  updateCollection(input: {
    collection_id: string;
    name?: string;
    description?: string;
  }): Promise<CollectionSummary>;
  deleteCollection(collectionId: string): Promise<CollectionDeleteResult>;
  addVideoToCollection(collectionId: string, videoId: string): Promise<CollectionMembership>;
  removeVideoFromCollection(collectionId: string, videoId: string): Promise<CollectionMembership>;
  getIndexStatus(): Promise<IndexStatus>;
  verifyIndex(): Promise<IndexVerifyResult>;
  backupIndex(): Promise<IndexBackupResult>;
  rebuildIndex(input?: RebuildIndexInput): Promise<JobRecord>;
  indexReferenceVideo(input: IndexReferenceInput): Promise<JobRecord>;
  searchReferenceLibrary(input: LibrarySearchInput): Promise<LibrarySearchResult>;
  importAudioReference(input: ImportAudioInput): Promise<AudioImportResult>;
  listAudioAssets(params?: {
    role?: VideoRole;
    source_kind?: "all" | "standalone" | "video";
    collection_id?: string;
    search?: string;
  }): Promise<AudioAssetList>;
  deleteAudioAsset(audioAssetId: string): Promise<DeleteAudioAssetResult>;
  addAudioToCollection(
    collectionId: string,
    audioAssetId: string,
  ): Promise<CollectionAudioMembership>;
  removeAudioFromCollection(
    collectionId: string,
    audioAssetId: string,
  ): Promise<CollectionAudioMembership>;
  analyzeVideoAudio(input: AnalyzeVideoAudioInput): Promise<JobRecord>;
  searchVideoAudio(input: SearchVideoAudioInput): Promise<AudioSearchResult>;
  startSegmentMatching(input: MatchSegmentsInput): Promise<JobRecord>;
  listVideoMatches(videoId: string): Promise<VideoMatchesData>;
  clearVideoMatches(videoId: string): Promise<ClearMatchesData>;
  updateMatchReviewNotes(matchId: string, reviewNotes: string | null): Promise<PersistedMatch>;
  generateVideoReport(input: GenerateReportInput): Promise<JobRecord>;
  listReports(params?: { video_id?: string; risk?: RiskCategory }): Promise<ReportList>;
  getReport(reportId: string): Promise<ReportRecord>;
  deleteReport(reportId: string): Promise<DeleteReportResult>;
  exportReportFile(input: ExportReportInput): Promise<ExportReportResult>;
  startBatchScan(input: BatchScanInput): Promise<JobRecord>;
  getDiscoveryCredentialsStatus(): Promise<DiscoveryCredentialsStatus>;
  setDiscoveryCredential(
    provider: DiscoveryCredentialProvider,
    apiKey: string,
  ): Promise<DiscoveryCredentialsStatus>;
  deleteDiscoveryCredential(
    provider: DiscoveryCredentialProvider,
  ): Promise<DiscoveryCredentialsStatus>;
  listSourceCandidates(videoId: string): Promise<SourceCandidateList>;
  saveSourceCandidate(input: SaveSourceCandidateInput): Promise<SourceCandidate>;
  inspectReferenceUrl(input: InspectReferenceUrlInput): Promise<InspectReferenceUrlResult>;
  updateSourceCandidate(input: UpdateSourceCandidateInput): Promise<SourceCandidate>;
  deleteSourceCandidate(candidateId: string): Promise<DeleteSourceCandidateResult>;
  searchYouTubeDiscovery(input: YouTubeSearchInput): Promise<YouTubeSearchResult>;
  lookupAcoustIdDiscovery(input: AcoustIdLookupInput): Promise<AcoustIdLookupResult>;
  openExternalUrl(url: string): Promise<OpenExternalUrlResult>;
  revealFrameInFolder(frameId: string): Promise<RevealFrameResult>;
  getReleaseNotices(): Promise<ReleaseNotices>;
}

function hasTauriRuntime(): boolean {
  return (
    typeof window !== "undefined" &&
    "__TAURI_INTERNALS__" in window &&
    Boolean((window as unknown as Record<string, unknown>).__TAURI_INTERNALS__)
  );
}

function normalizeError(err: unknown): IpcClientError {
  if (err instanceof IpcClientError) return err;
  if (typeof err === "object" && err !== null && "code" in err && "message" in err) {
    const e = err as { code: unknown; message: unknown; retryable?: unknown };
    return new IpcClientError(
      String(e.code),
      String(e.message),
      Boolean(e.retryable),
    );
  }
  if (err instanceof Error) {
    return new IpcClientError("IPC_ERROR", err.message, true);
  }
  return new IpcClientError("IPC_ERROR", String(err), true);
}

async function invokeEnvelope<T extends z.ZodTypeAny>(
  command: string,
  schema: T,
  args?: Record<string, unknown>,
): Promise<z.infer<T>> {
  if (!hasTauriRuntime()) {
    throw new IpcClientError(
      "DESKTOP_HOST_REQUIRED",
      "Kakapo VG's local engine is only available inside the desktop application. Open the Kakapo VG desktop window to inspect videos.",
      false,
    );
  }
  try {
    const raw = await invoke<unknown>(command, args);
    const parsed = envelopeSchema(schema).parse(raw);
    if (!parsed.ok || parsed.data === null) {
      throw new IpcClientError(
        parsed.error?.code ?? "ENGINE_ERROR",
        parsed.error?.message ?? "Local processing engine returned an error.",
        parsed.error?.retryable ?? false,
      );
    }
    return parsed.data;
  } catch (err) {
    throw normalizeError(err);
  }
}

const DeleteVideoSchema = z.object({
  deleted_video_id: z.string(),
  source_file_preserved: z.boolean(),
});

const defaultTauriBridge: KakapoVgBridge = {
  isDesktopRuntime: hasTauriRuntime,

  async pickVideoFiles(): Promise<string[]> {
    if (!hasTauriRuntime()) return [];
    const selected = await openDialog({
      multiple: true,
      directory: false,
      title: "Select Local Video Files",
      filters: [
        {
          name: "Video Files",
          extensions: ["mp4", "mov", "avi", "mkv", "webm", "m4v"],
        },
      ],
    });
    if (!selected) return [];
    return Array.isArray(selected) ? selected : [selected];
  },

  async pickAudioFiles(): Promise<string[]> {
    if (!hasTauriRuntime()) return [];
    const selected = await openDialog({
      multiple: true,
      directory: false,
      title: "Select Local Audio Reference Files",
      filters: [
        {
          name: "Audio Files",
          extensions: ["mp3", "wav", "flac", "m4a", "ogg", "aac", "opus", "wma"],
        },
      ],
    });
    if (!selected) return [];
    return Array.isArray(selected) ? selected : [selected];
  },

  async pickModelFile(): Promise<string | null> {
    if (!hasTauriRuntime()) return null;
    const selected = await openDialog({
      multiple: false,
      directory: false,
      title: "Select Local ONNX Vision Model",
      filters: [
        {
          name: "ONNX Model",
          extensions: ["onnx"],
        },
      ],
    });
    if (!selected) return null;
    return Array.isArray(selected) ? (selected[0] ?? null) : selected;
  },

  async pickSaveReportPath(
    defaultFilename: string,
    format: "pdf" | "markdown",
  ): Promise<string | null> {
    if (!hasTauriRuntime()) return null;
    const selected = await saveDialog({
      title: format === "pdf" ? "Export PDF Investigation Report" : "Export Markdown Report",
      defaultPath: defaultFilename,
      filters: [
        {
          name: format === "pdf" ? "PDF Document" : "Markdown Document",
          extensions: [format === "pdf" ? "pdf" : "md"],
        },
      ],
    });
    return selected ?? null;
  },

  async subscribeFileDrop(handlers: FileDropHandlers): Promise<() => void> {
    if (!hasTauriRuntime()) {
      return () => {};
    }
    try {
      return await getCurrentWebview().onDragDropEvent((event) => {
        const payload = event.payload;
        if (payload.type === "enter" || payload.type === "over") {
          handlers.onHoverChange?.(true);
        } else if (payload.type === "drop") {
          handlers.onHoverChange?.(false);
          if (payload.paths?.length) {
            handlers.onDropPaths(payload.paths);
          }
        } else {
          handlers.onHoverChange?.(false);
        }
      });
    } catch {
      return () => {};
    }
  },

  async getSidecarStatus(): Promise<SidecarStatus> {
    if (!hasTauriRuntime()) {
      return {
        running: false,
        host: "127.0.0.1",
        port: null,
        pid: null,
        version: null,
        schema_revision: null,
        recovered_jobs: 0,
        restart_count: 0,
        last_error: "Desktop host not attached (browser preview mode).",
      };
    }
    try {
      const raw = await invoke<unknown>("get_sidecar_status");
      return SidecarStatusSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },

  async restartSidecar(): Promise<SidecarStatus> {
    if (!hasTauriRuntime()) {
      throw new IpcClientError(
        "DESKTOP_HOST_REQUIRED",
        "Sidecar management requires the Tauri desktop host.",
        false,
      );
    }
    try {
      const raw = await invoke<unknown>("restart_sidecar");
      return SidecarStatusSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },

  getDiagnostics: () => invokeEnvelope("get_diagnostics", DiagnosticsSchema),
  getDashboardStats: () => invokeEnvelope("get_dashboard_stats", DashboardStatsSchema),
  importVideo: (input) =>
    invokeEnvelope("import_video", VideoImportResultSchema, { args: input }),
  listVideos: (params) =>
    invokeEnvelope("list_videos", VideoListSchema, {
      role: params?.role ?? null,
      collectionId: params?.collection_id ?? null,
      duplicatesOnly: params?.duplicates_only ?? null,
      search: params?.search ?? null,
    }),
  getVideo: (videoId) => invokeEnvelope("get_video", VideoRecordSchema, { videoId }),
  deleteVideo: (videoId) => invokeEnvelope("delete_video", DeleteVideoSchema, { videoId }),
  listJobs: (params) =>
    invokeEnvelope("list_jobs", JobListSchema, { status: params?.status ?? null }),
  getJob: (jobId) => invokeEnvelope("get_job", JobRecordSchema, { jobId }),
  cancelJob: (jobId) => invokeEnvelope("cancel_job", JobRecordSchema, { jobId }),
  retryJob: (jobId) => invokeEnvelope("retry_job", RetryJobResultSchema, { jobId }),
  extractVideoFrames: (input) =>
    invokeEnvelope("extract_video_frames", JobRecordSchema, { args: input }),
  detectVideoScenes: (input) =>
    invokeEnvelope("detect_video_scenes", JobRecordSchema, { args: input }),
  listVideoScenes: (videoId) => invokeEnvelope("list_video_scenes", SceneListSchema, { videoId }),
  listVideoFrames: (videoId, params) =>
    invokeEnvelope("list_video_frames", ExtractedFrameListSchema, {
      videoId,
      sceneId: params?.scene_id ?? null,
      limit: params?.limit ?? null,
      offset: params?.offset ?? null,
    }),
  generatePreviewProxy: (videoId) =>
    invokeEnvelope("generate_preview_proxy", JobRecordSchema, { videoId }),
  getStorageSummary: () => invokeEnvelope("get_storage_summary", StorageSummarySchema),
  cleanupStorage: (input) =>
    invokeEnvelope("cleanup_storage", StorageCleanupResultSchema, { args: input ?? null }),
  getSettings: () => invokeEnvelope("get_settings", SettingsDataSchema),
  updateSettings: (updates) =>
    invokeEnvelope("update_settings", SettingsDataSchema, { updates }),
  backupDatabase: () => invokeEnvelope("backup_database", BackupDataSchema),
  listModels: () => invokeEnvelope("list_models", ModelListSchema),
  downloadModel: (modelVersionId) =>
    invokeEnvelope("download_model", ModelVersionSchema, { modelVersionId }),
  cancelModelDownload: (modelVersionId) =>
    invokeEnvelope("cancel_model_download", ModelCancelResultSchema, { modelVersionId }),
  importModelFile: (modelVersionId, sourcePath) =>
    invokeEnvelope("import_model_file", ModelVersionSchema, {
      args: { model_version_id: modelVersionId, source_path: sourcePath },
    }),
  activateModel: (modelVersionId) =>
    invokeEnvelope("activate_model", ModelListSchema, { modelVersionId }),
  deleteModel: (modelVersionId) =>
    invokeEnvelope("delete_model", ModelDeleteResultSchema, { modelVersionId }),
  embedVideoFrames: (input) =>
    invokeEnvelope("embed_video_frames", JobRecordSchema, { args: input }),
  compareVideos: (input) =>
    invokeEnvelope("compare_videos", VideoComparisonSchema, { args: input }),
  listCollections: () => invokeEnvelope("list_collections", CollectionListSchema),
  createCollection: (input) =>
    invokeEnvelope("create_collection", CollectionSummarySchema, { args: input }),
  updateCollection: (input) =>
    invokeEnvelope("update_collection", CollectionSummarySchema, { args: input }),
  deleteCollection: (collectionId) =>
    invokeEnvelope("delete_collection", CollectionDeleteResultSchema, { collectionId }),
  addVideoToCollection: (collectionId, videoId) =>
    invokeEnvelope("add_video_to_collection", CollectionMembershipSchema, {
      args: { collection_id: collectionId, video_id: videoId },
    }),
  removeVideoFromCollection: (collectionId, videoId) =>
    invokeEnvelope("remove_video_from_collection", CollectionMembershipSchema, {
      args: { collection_id: collectionId, video_id: videoId },
    }),
  getIndexStatus: () => invokeEnvelope("get_index_status", IndexStatusSchema),
  verifyIndex: () => invokeEnvelope("verify_index", IndexVerifySchema),
  backupIndex: () => invokeEnvelope("backup_index", IndexBackupSchema),
  rebuildIndex: (input) =>
    invokeEnvelope("rebuild_index", JobRecordSchema, { args: input ?? null }),
  indexReferenceVideo: (input) =>
    invokeEnvelope("index_reference_video", JobRecordSchema, { args: input }),
  searchReferenceLibrary: (input) =>
    invokeEnvelope("search_reference_library", LibrarySearchSchema, { args: input }),
  importAudioReference: (input) =>
    invokeEnvelope("import_audio_reference", AudioImportResultSchema, { args: input }),
  listAudioAssets: (params) =>
    invokeEnvelope("list_audio_assets", AudioAssetListSchema, {
      role: params?.role ?? null,
      sourceKind: params?.source_kind ?? null,
      collectionId: params?.collection_id ?? null,
      search: params?.search ?? null,
    }),
  deleteAudioAsset: (audioAssetId) =>
    invokeEnvelope("delete_audio_asset", DeleteAudioAssetSchema, { audioAssetId }),
  addAudioToCollection: (collectionId, audioAssetId) =>
    invokeEnvelope("add_audio_to_collection", CollectionAudioMembershipSchema, {
      args: { collection_id: collectionId, audio_asset_id: audioAssetId },
    }),
  removeAudioFromCollection: (collectionId, audioAssetId) =>
    invokeEnvelope("remove_audio_from_collection", CollectionAudioMembershipSchema, {
      args: { collection_id: collectionId, audio_asset_id: audioAssetId },
    }),
  analyzeVideoAudio: (input) =>
    invokeEnvelope("analyze_video_audio", JobRecordSchema, { args: input }),
  searchVideoAudio: (input) =>
    invokeEnvelope("search_video_audio", AudioSearchSchema, { args: input }),
  startSegmentMatching: (input) =>
    invokeEnvelope("start_segment_matching", JobRecordSchema, { args: input }),
  listVideoMatches: (videoId) =>
    invokeEnvelope("list_video_matches", VideoMatchesDataSchema, { videoId }),
  clearVideoMatches: (videoId) =>
    invokeEnvelope("clear_video_matches", ClearMatchesDataSchema, { videoId }),
  updateMatchReviewNotes: (matchId, reviewNotes) =>
    invokeEnvelope("update_match_review_notes", PersistedMatchSchema, {
      args: { match_id: matchId, review_notes: reviewNotes },
    }),
  generateVideoReport: (input) =>
    invokeEnvelope("generate_video_report", JobRecordSchema, { args: input }),
  listReports: (params) =>
    invokeEnvelope("list_reports", ReportListSchema, {
      videoId: params?.video_id ?? null,
      risk: params?.risk ?? null,
    }),
  getReport: (reportId) => invokeEnvelope("get_report", ReportRecordSchema, { reportId }),
  deleteReport: (reportId) =>
    invokeEnvelope("delete_report", DeleteReportResultSchema, { reportId }),
  async exportReportFile(input: ExportReportInput): Promise<ExportReportResult> {
    if (!hasTauriRuntime()) {
      throw new IpcClientError(
        "DESKTOP_HOST_REQUIRED",
        "Report export requires the Kakapo VG desktop application.",
        false,
      );
    }
    try {
      const raw = await invoke<unknown>("export_report_file", { args: input });
      return ExportReportResultSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },
  startBatchScan: (input) =>
    invokeEnvelope("start_batch_scan", JobRecordSchema, { args: input }),
  async getDiscoveryCredentialsStatus(): Promise<DiscoveryCredentialsStatus> {
    if (!hasTauriRuntime()) {
      return { youtube_configured: false, acoustid_configured: false };
    }
    try {
      const raw = await invoke<unknown>("get_discovery_credentials_status");
      return DiscoveryCredentialsStatusSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },
  async setDiscoveryCredential(
    provider: DiscoveryCredentialProvider,
    apiKey: string,
  ): Promise<DiscoveryCredentialsStatus> {
    if (!hasTauriRuntime()) {
      throw new IpcClientError(
        "DESKTOP_HOST_REQUIRED",
        "Saving API keys to OS Keychain requires the Kakapo VG desktop application.",
        false,
      );
    }
    try {
      const raw = await invoke<unknown>("set_discovery_credential", {
        args: { provider, api_key: apiKey },
      });
      return DiscoveryCredentialsStatusSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },
  async deleteDiscoveryCredential(
    provider: DiscoveryCredentialProvider,
  ): Promise<DiscoveryCredentialsStatus> {
    if (!hasTauriRuntime()) {
      throw new IpcClientError(
        "DESKTOP_HOST_REQUIRED",
        "Removing API keys from OS Keychain requires the Kakapo VG desktop application.",
        false,
      );
    }
    try {
      const raw = await invoke<unknown>("delete_discovery_credential", { provider });
      return DiscoveryCredentialsStatusSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },
  listSourceCandidates: (videoId) =>
    invokeEnvelope("list_source_candidates", SourceCandidateListSchema, { videoId }),
  saveSourceCandidate: (input) =>
    invokeEnvelope("save_source_candidate", SourceCandidateSchema, { args: input }),
  inspectReferenceUrl: (input) =>
    invokeEnvelope("inspect_reference_url", InspectReferenceUrlResultSchema, { args: input }),
  updateSourceCandidate: (input) =>
    invokeEnvelope("update_source_candidate", SourceCandidateSchema, { args: input }),
  deleteSourceCandidate: (candidateId) =>
    invokeEnvelope("delete_source_candidate", DeleteSourceCandidateResultSchema, { candidateId }),
  searchYouTubeDiscovery: (input) =>
    invokeEnvelope("search_youtube_discovery", YouTubeSearchResultSchema, { args: input }),
  lookupAcoustIdDiscovery: (input) =>
    invokeEnvelope("lookup_acoustid_discovery", AcoustIdLookupResultSchema, { args: input }),
  async openExternalUrl(url: string): Promise<OpenExternalUrlResult> {
    if (!hasTauriRuntime()) {
      throw new IpcClientError(
        "DESKTOP_HOST_REQUIRED",
        "Opening verified external URLs requires the Kakapo VG desktop application.",
        false,
      );
    }
    try {
      const raw = await invoke<unknown>("open_external_url", { url });
      return OpenExternalUrlResultSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },
  async revealFrameInFolder(frameId: string): Promise<RevealFrameResult> {
    if (!hasTauriRuntime()) {
      throw new IpcClientError(
        "DESKTOP_HOST_REQUIRED",
        "Revealing local keyframe files requires the Kakapo VG desktop application.",
        false,
      );
    }
    try {
      const raw = await invoke<unknown>("reveal_frame_in_folder", { frameId });
      return RevealFrameResultSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },
  async getReleaseNotices(): Promise<ReleaseNotices> {
    if (!hasTauriRuntime()) {
      return {
        app_version: "1.0.0",
        license: "Apache-2.0",
        notices_text:
          "Kakapo VG v1.0.0 — Apache License 2.0.\nBundled third-party notices and LGPLv2.1+ source links are available inside the desktop application package.",
        notices_source: "browser_preview",
        sbom_available: false,
      };
    }
    try {
      const raw = await invoke<unknown>("get_release_notices");
      return ReleaseNoticesSchema.parse(raw);
    } catch (err) {
      throw normalizeError(err);
    }
  },
};

let activeBridge: KakapoVgBridge = defaultTauriBridge;

export function getBridge(): KakapoVgBridge {
  return activeBridge;
}

export function setBridgeForTesting(bridge: KakapoVgBridge | null): void {
  activeBridge = bridge ?? defaultTauriBridge;
}
