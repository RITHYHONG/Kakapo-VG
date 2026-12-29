import { QueryClient } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "@/App";
import { IpcClientError, setBridgeForTesting, type KakapoVgBridge } from "@/lib/ipc-client";
import { buildFrameImageUrl, buildThumbnailUrl, buildVideoStreamUrl } from "@/lib/media-url";
import {
  formatBitrate,
  formatBytes,
  formatDuration,
  formatPreciseTimecode,
  shortHash,
} from "@/lib/utils";
import { ImportFormSchema } from "@/lib/validation";
import { useAppStore } from "@/stores/app-store";

function createTestBridge(overrides?: Partial<KakapoVgBridge>): KakapoVgBridge {
  const sampleVideo = {
    id: "vid-001",
    role: "reference" as const,
    display_name: "Original Reference Footage",
    original_filename: "reference.mp4",
    source_path: "/Users/demo/Movies/reference.mp4",
    file_size_bytes: 12_500_000,
    sha256_checksum: "a".repeat(64),
    mime_type: "video/mp4",
    container_format: "mov,mp4,m4a,3gp,3g2,mj2",
    import_status: "imported",
    indexing_status: "indexed",
    notes: "Owned studio clip — cleared for reuse",
    created_at: "2026-12-28T06:00:00Z",
    updated_at: "2026-12-28T06:00:00Z",
    duplicate_count: 0,
    has_thumbnail: true,
    has_preview_proxy: false,
    native_preview_supported: true,
    extracted_frame_count: 2,
    scene_count: 2,
    fingerprint_count: 2,
    embedding_count: 2,
    embedded_model_key: "siglip-base-patch16-224 (onnx_int8)",
    indexed_model_version_id: "mv-siglip-int8",
    audio_asset_id: "aud-vid-001",
    audio_fingerprint_count: 142,
    audio_algorithm: "chromaprint_fpcalc_v2",
    matched_segment_count: 1,
    report_count: 1,
    latest_report_risk: "HIGH" as const,
    collections: [{ id: "col-001", name: "Studio Masters" }],
    metadata: {
      duration_seconds: 94.5,
      width: 1920,
      height: 1080,
      fps: 30,
      video_codec: "h264",
      video_profile: "High",
      pixel_format: "yuv420p",
      audio_codec: "aac",
      audio_sample_rate: 48000,
      audio_channels: 2,
      bitrate_bps: 4_500_000,
      stream_count: 2,
      video_stream_count: 1,
      audio_stream_count: 1,
      has_audio: true,
      creation_time_utc: "2026-12-20T12:00:00Z",
      ffprobe_version: "ffprobe version 9.0.1",
      extracted_at: "2026-12-28T06:00:00Z",
    },
  };

  const sampleJob = {
    id: "job-001",
    video_id: "vid-001",
    video_name: "Original Reference Footage",
    job_type: "import_metadata",
    status: "COMPLETED" as const,
    profile: "balanced" as const,
    progress_percent: 100,
    current_step_message: "Video metadata persisted locally.",
    correlation_id: "corr-001",
    error_code: null,
    error_message: null,
    recoverable: false,
    retry_of_job_id: null,
    started_at: "2026-12-28T06:00:00Z",
    completed_at: "2026-12-28T06:00:01Z",
    created_at: "2026-12-28T06:00:00Z",
    updated_at: "2026-12-28T06:00:01Z",
    events: [
      {
        id: 1,
        job_id: "job-001",
        from_status: null,
        to_status: "QUEUED",
        level: "info",
        message: "Queued",
        progress_percent: 0,
        details: null,
        created_at: "2026-12-28T06:00:00Z",
      },
      {
        id: 2,
        job_id: "job-001",
        from_status: "EXTRACTING_METADATA",
        to_status: "COMPLETED",
        level: "info",
        message: "Metadata persisted",
        progress_percent: 100,
        details: null,
        created_at: "2026-12-28T06:00:01Z",
      },
    ],
  };

  const sampleScenes = [
    {
      id: "scene-001",
      video_id: "vid-001",
      scene_index: 0,
      start_time_sec: 0,
      end_time_sec: 45,
      duration_sec: 45,
      start_frame: 0,
      end_frame: 1350,
      detector_name: "AdaptiveDetector",
      detector_params: { sensitivity: "default" },
      frame_count: 1,
      representative_frame_id: "frame-001",
      created_at: "2026-12-28T06:00:30Z",
    },
    {
      id: "scene-002",
      video_id: "vid-001",
      scene_index: 1,
      start_time_sec: 45,
      end_time_sec: 94.5,
      duration_sec: 49.5,
      start_frame: 1350,
      end_frame: 2835,
      detector_name: "AdaptiveDetector",
      detector_params: { sensitivity: "default" },
      frame_count: 1,
      representative_frame_id: "frame-002",
      created_at: "2026-12-28T06:00:30Z",
    },
  ];

  const sampleFrames = [
    {
      id: "frame-001",
      video_id: "vid-001",
      scene_id: "scene-001",
      frame_index: 0,
      timestamp_sec: 0,
      extraction_mode: "scene",
      width: 1280,
      height: 720,
      sha256_checksum: "b".repeat(64),
      is_representative: true,
      created_at: "2026-12-28T06:01:00Z",
    },
    {
      id: "frame-002",
      video_id: "vid-001",
      scene_id: "scene-002",
      frame_index: 1,
      timestamp_sec: 47.5,
      extraction_mode: "scene",
      width: 1280,
      height: 720,
      sha256_checksum: "c".repeat(64),
      is_representative: true,
      created_at: "2026-12-28T06:01:01Z",
    },
  ];

  const secondVideo = {
    ...sampleVideo,
    id: "vid-002",
    role: "query" as const,
    indexing_status: "not_indexed",
    indexed_model_version_id: null,
    collections: [],
    display_name: "Edited Draft Cut",
    original_filename: "edited_draft.mp4",
    source_path: "/Users/demo/Movies/edited_draft.mp4",
    sha256_checksum: "e".repeat(64),
    notes: "Edited cut for comparison",
  };

  const sampleCollection = {
    id: "col-001",
    name: "Studio Masters",
    description: "Owned original studio clips",
    video_count: 1,
    audio_count: 1,
    created_at: "2026-12-28T06:00:00Z",
    updated_at: "2026-12-28T06:00:00Z",
  };

  const sampleStandaloneAudio = {
    id: "aud-001",
    video_id: null,
    video_display_name: null,
    role: "reference" as const,
    source_kind: "standalone" as const,
    display_name: "Licensed Synth Theme",
    source_path: "/Users/demo/Music/synth_theme.mp3",
    duration_seconds: 124.0,
    sample_rate: 11025,
    channels: 1,
    sha256_checksum: "d".repeat(64),
    duplicate_count: 0,
    algorithm: "chromaprint_fpcalc_v2",
    subfingerprint_count: 980,
    fingerprint_created_at: "2026-12-29T06:00:00Z",
    collections: [{ id: "col-001", name: "Studio Masters" }],
    created_at: "2026-12-29T06:00:00Z",
  };

  const sampleAudioSearch = {
    query_video_id: "vid-002",
    query_video_name: "Edited Draft Cut",
    query_audio_asset_id: "aud-vid-002",
    query_algorithm: "chromaprint_fpcalc_v2",
    query_duration_seconds: 94.5,
    query_subfingerprint_count: 740,
    collection_id: null,
    collection_name: null,
    references_searched: 2,
    standalone_references_searched: 1,
    video_references_searched: 1,
    skipped_incompatible_algorithm_count: 0,
    matches: [
      {
        reference_audio_asset_id: "aud-001",
        reference_video_id: null,
        reference_display_name: "Licensed Synth Theme",
        reference_source_kind: "standalone",
        algorithm: "chromaprint_fpcalc_v2",
        exact_sha256_match: false,
        best_similarity: 0.946,
        total_matched_duration_sec: 14.2,
        query_coverage_ratio: 0.15,
        match_classification: "exact_recording_match",
        segments: [
          {
            query_start_sec: 12.0,
            query_end_sec: 26.2,
            ref_start_sec: 30.5,
            ref_end_sec: 44.7,
            matched_duration_sec: 14.2,
            subfingerprint_count: 112,
            mean_bit_similarity: 0.946,
            bit_error_rate: 0.054,
            peak_bit_similarity: 1.0,
            classification: "exact_recording_match",
          },
        ],
      },
    ],
    limitations: [
      "Local offline acoustic comparison only using Chromaprint (fpcalc algorithm 2); no cloud AcoustID, YouTube Content ID, or Meta Rights Manager databases were queried.",
      "Audio fingerprint similarity detects potential recording overlap and does not verify music licensing, ownership, or fair-use rights.",
    ],
  };

  const sampleIndexStatus = {
    health: "healthy",
    active_index: {
      id: "idx-001",
      index_type: "visual_vector",
      model_version_id: "mv-siglip-int8",
      model_key: "siglip-base-patch16-224",
      model_format: "onnx_int8",
      schema_version: 1,
      backend_engine: "usearch",
      relative_path: "indexes/visual_idx-001.usearch",
      entry_count: 6,
      checksum_sha256: "f".repeat(64),
      status: "active",
      file_size_bytes: 32_768,
      created_at: "2026-12-28T06:00:00Z",
      updated_at: "2026-12-28T06:01:00Z",
    },
    all_indexes: [],
    active_model_version_id: "mv-siglip-int8",
    active_model_key: "siglip-base-patch16-224",
    active_model_format: "onnx_int8",
    total_reference_videos: 1,
    indexed_reference_videos: 1,
    stale_reference_videos: 0,
    unindexed_reference_videos: 0,
    total_indexed_vectors: 6,
  };

  const sampleLibrarySearch = {
    query_video_id: "vid-002",
    query_video_name: "Edited Draft Cut",
    collection_id: null,
    collection_name: null,
    searched_reference_count: 1,
    indexed_reference_count: 1,
    index_version_id: "idx-001",
    search_mode: "vector_index",
    perceptual_algorithm_version: "perceptual-v1",
    embedding_model_key: "siglip-base-patch16-224",
    embedding_model_version_tag: "v1",
    embedding_model_format: "onnx_int8",
    matches: [
      {
        reference_video_id: "vid-001",
        reference_video_name: "Original Reference Footage",
        collections: [{ id: "col-001", name: "Studio Masters" }],
        exact_file_match: false,
        exact_frame_match_count: 0,
        notable_pair_count: 1,
        strong_visual_pair_count: 1,
        max_phash_similarity: 0.9375,
        max_dhash_similarity: 0.9219,
        max_color_hist_similarity: 0.962,
        max_clip_cosine: 0.953,
        top_pairs: [
          {
            query_frame_id: "frame-001",
            query_frame_index: 0,
            query_timestamp_sec: 0,
            target_frame_id: "frame-901",
            target_frame_index: 1,
            target_timestamp_sec: 18.5,
            exact_frame_match: false,
            phash_hamming: 4,
            phash_similarity: 0.9375,
            dhash_hamming: 5,
            dhash_similarity: 0.9219,
            color_hist_similarity: 0.962,
            clip_cosine: 0.953,
            signals: ["ai_visual", "perceptual_hash"],
          },
        ],
      },
    ],
    limitations: [
      "Searched strictly against 1 local reference video.",
      "Visual similarity against local references does not establish copyright ownership, licensing, or legal clearance.",
    ],
  };

  const sampleModel = {
    id: "mv-siglip-int8",
    model_id: "mod-siglip",
    model_key: "siglip-base-patch16-224",
    display_name: "SigLIP Base (Patch16-224)",
    modality: "visual",
    license_spdx: "Apache-2.0",
    commercial_allowed: true,
    embedding_dim: 768,
    description: "Compact INT8 quantized Google SigLIP vision encoder (~90 MB).",
    version_tag: "v1",
    format: "onnx_int8",
    file_size_bytes: 94_098_316,
    expected_sha256: "6".repeat(64),
    verified_sha256: null,
    install_status: "not_installed",
    is_active: false,
    recommended: true,
    download_progress: null,
    created_at: "2026-12-28T06:00:00Z",
  };

  const sampleComparison = {
    query_video_id: "vid-001",
    query_video_name: "Original Reference Footage",
    target_video_id: "vid-002",
    target_video_name: "Edited Draft Cut",
    summary: {
      exact_file_match: false,
      exact_frame_match_count: 0,
      notable_pair_count: 1,
      strong_visual_pair_count: 1,
      query_frame_count: 2,
      target_frame_count: 2,
      max_phash_similarity: 0.9375,
      max_dhash_similarity: 0.9219,
      max_color_hist_similarity: 0.962,
      max_clip_cosine: 0.941,
    },
    pairs: [
      {
        query_frame_id: "frame-001",
        query_frame_index: 0,
        query_timestamp_sec: 0,
        target_frame_id: "frame-901",
        target_frame_index: 1,
        target_timestamp_sec: 12.5,
        exact_frame_match: false,
        phash_hamming: 4,
        phash_similarity: 0.9375,
        dhash_hamming: 5,
        dhash_similarity: 0.9219,
        color_hist_similarity: 0.962,
        clip_cosine: 0.941,
        signals: ["ai_visual", "perceptual_hash", "color_histogram"],
      },
    ],
    perceptual_algorithm_version: "perceptual-v1",
    embedding_layer_status: "used",
    embedding_model_key: "siglip-base-patch16-224",
    embedding_model_version_tag: "v1",
    embedding_model_format: "onnx_int8",
    limitations: [
      "Comparison evaluates only the two selected local videos against each other.",
      "Frame-level visual similarity does not establish copyright ownership, licensing, or infringement.",
    ],
  };

  const sampleStorage = {
    data_dir: "/tmp/kakapo-vg",
    db_bytes: 163_840,
    thumbnails_bytes: 24_576,
    frames_bytes: 512_000,
    previews_bytes: 1_048_576,
    embeddings_bytes: 16_384,
    indexes_bytes: 32_768,
    reports_bytes: 48_128,
    models_bytes: 94_098_316,
    temp_bytes: 8_192,
    total_bytes: 95_952_780,
    thumbnail_count: 1,
    extracted_frame_count: 2,
    preview_proxy_count: 1,
    embedding_count: 4,
    indexed_vector_count: 6,
    report_count: 1,
    temp_entry_count: 1,
  };

  const sampleReport = {
    id: "rep-001",
    scan_job_id: "job-rep-001",
    video_id: "vid-001",
    video_name: "Original Reference Footage",
    overall_risk: "HIGH" as const,
    scan_scope: "local_only",
    references_searched_count: 2,
    audio_checked: true,
    licensing_verified: false,
    summary_markdown:
      "# Kakapo VG Investigation Report — Original Reference Footage\n\n- **Overall Risk Category:** **HIGH**\n- Local comparison only.",
    limitations: [
      "Searched strictly offline against 1 local reference video and 1 local audio reference.",
      "Scan scope: local_only. Kakapo VG did NOT query YouTube Content ID or Meta Rights Manager.",
    ],
    has_pdf: true,
    pdf_relative_path: "reports/rep-001/report.pdf",
    pdf_size_bytes: 48_128,
    matched_reference_count: 1,
    matched_segment_count: 1,
    created_at: "2026-12-29T07:30:00Z",
  };

  return {
    isDesktopRuntime: () => true,
    pickVideoFiles: vi.fn().mockResolvedValue([
      "/Users/demo/Movies/clip_one.mp4",
      "/Users/demo/Movies/clip_two.mp4",
    ]),
    pickAudioFiles: vi.fn().mockResolvedValue(["/Users/demo/Music/new_cue.wav"]),
    pickModelFile: vi.fn().mockResolvedValue("/Users/demo/Models/vision_model_int8.onnx"),
    pickSaveReportPath: vi
      .fn()
      .mockImplementation(async (defaultName: string) => `/Users/demo/Documents/${defaultName}`),
    subscribeFileDrop: vi.fn().mockResolvedValue(() => {}),
    getSidecarStatus: vi.fn().mockResolvedValue({
      running: true,
      host: "127.0.0.1",
      port: 54321,
      pid: 4242,
      version: "1.0.0",
      schema_revision: "0002_collection_audio_assets",
      recovered_jobs: 0,
      restart_count: 0,
      last_error: null,
    }),
    restartSidecar: vi.fn().mockResolvedValue({
      running: true,
      host: "127.0.0.1",
      port: 54322,
      pid: 4243,
      version: "1.0.0",
      schema_revision: "0002_collection_audio_assets",
      recovered_jobs: 0,
      restart_count: 1,
      last_error: null,
    }),
    getDiagnostics: vi.fn().mockResolvedValue({
      engine_version: "1.0.0",
      schema_revision: "0002_collection_audio_assets",
      pid: 4242,
      data_dir: "/tmp/kakapo-vg",
      db_path: "/tmp/kakapo-vg/db/kakapo_vg.db",
      db_size_bytes: 163_840,
      active_job_count: 0,
      recovered_job_count: 0,
      offline_enforced: true,
      hardware: {
        os: "Darwin",
        os_release: "25.2.0",
        architecture: "arm64",
        python_version: "3.12.14",
        cpu_physical_cores: 8,
        cpu_logical_cores: 8,
        total_ram_mb: 8192,
        available_ram_mb: 4096,
        constrained_memory: true,
        recommended_profile: "balanced",
        onnxruntime_installed: false,
        available_execution_providers: ["CPUExecutionProvider"],
        bundled_mode: true,
        ffmpeg: {
          available: true,
          path: "/Applications/Kakapo VG.app/Contents/Resources/bin/ffmpeg",
          version: "ffmpeg version 7.1.1",
          gpl_enabled: false,
          nonfree_enabled: false,
          lgpl_compliant: true,
          source: "bundled",
        },
        ffprobe: {
          available: true,
          path: "/Applications/Kakapo VG.app/Contents/Resources/bin/ffprobe",
          version: "ffprobe version 7.1.1",
          gpl_enabled: false,
          nonfree_enabled: false,
          lgpl_compliant: true,
          source: "bundled",
        },
        fpcalc: {
          available: true,
          path: "/Applications/Kakapo VG.app/Contents/Resources/bin/fpcalc",
          version: "fpcalc version 1.6.2",
          gpl_enabled: null,
          nonfree_enabled: null,
          lgpl_compliant: true,
          source: "bundled",
        },
      },
    }),
    getDashboardStats: vi.fn().mockResolvedValue({
      total_videos: 1,
      total_query_videos: 0,
      total_reference_videos: 1,
      total_scan_jobs: 1,
      completed_jobs: 1,
      failed_jobs: 0,
      active_jobs: 0,
      potential_matches: 0,
      videos_requiring_review: 0,
      index_health: "healthy",
      active_index_count: 1,
      indexed_reference_count: 1,
      indexed_vector_count: 6,
      total_reference_audio: 1,
      indexed_audio_count: 2,
      recent_jobs: [sampleJob],
      recent_videos: [sampleVideo],
    }),
    importVideo: vi.fn().mockResolvedValue({
      video: sampleVideo,
      job: sampleJob,
      exact_duplicate_of_video_ids: [],
    }),
    listVideos: vi.fn().mockResolvedValue({ items: [sampleVideo, secondVideo], total: 2 }),
    getVideo: vi.fn().mockImplementation(async (videoId: string) =>
      videoId === "vid-002" ? secondVideo : sampleVideo,
    ),
    deleteVideo: vi.fn().mockResolvedValue({
      deleted_video_id: "vid-001",
      source_file_preserved: true,
    }),
    listJobs: vi.fn().mockResolvedValue({ items: [sampleJob], total: 1 }),
    getJob: vi.fn().mockResolvedValue(sampleJob),
    cancelJob: vi.fn().mockResolvedValue({ ...sampleJob, status: "CANCELLED" }),
    retryJob: vi.fn().mockResolvedValue({
      video: sampleVideo,
      job: sampleJob,
      exact_duplicate_of_video_ids: [],
    }),
    extractVideoFrames: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-extract-001",
      job_type: "analyze_video",
      status: "COMPLETED" as const,
      current_step_message: "Extracted 2 keyframes offline.",
    }),
    detectVideoScenes: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-scenes-001",
      job_type: "analyze_video",
      status: "COMPLETED" as const,
      current_step_message: "Detected 2 scenes offline.",
    }),
    listVideoScenes: vi.fn().mockResolvedValue({
      video_id: "vid-001",
      items: sampleScenes,
      total: 2,
      detector_name: "AdaptiveDetector",
      duration_seconds: 94.5,
    }),
    listVideoFrames: vi.fn().mockResolvedValue({
      video_id: "vid-001",
      items: sampleFrames,
      total: 2,
      extraction_mode: "scene",
    }),
    generatePreviewProxy: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-proxy-001",
      job_type: "import_metadata",
      status: "QUEUED" as const,
      progress_percent: 0,
      current_step_message: "Queued local preview proxy generation.",
    }),
    getStorageSummary: vi.fn().mockResolvedValue(sampleStorage),
    cleanupStorage: vi.fn().mockResolvedValue({
      freed_bytes: 8_192,
      removed_files: 1,
      summary: {
        ...sampleStorage,
        temp_bytes: 0,
        temp_entry_count: 0,
        total_bytes: sampleStorage.total_bytes - 8_192,
      },
    }),
    getSettings: vi.fn().mockResolvedValue({
      settings: {
        "processing.profile": "balanced",
        "processing.extraction_mode": "scene",
        "processing.scene_detector": "adaptive",
        "processing.scene_sensitivity": "default",
        "processing.min_scene_len_seconds": 0.6,
        "processing.max_memory_mb": 2560,
        "processing.max_cpu_threads": 4,
        "processing.hardware_acceleration": "auto",
        "processing.frame_interval_seconds": 2.5,
        "storage.copy_imported_videos": false,
        "storage.auto_clean_temp": true,
        "privacy.online_discovery_enabled": false,
        "privacy.telemetry_enabled": false,
        "ui.theme": "dark",
      },
      categories: { "processing.profile": "processing" },
    }),
    updateSettings: vi.fn().mockResolvedValue({
      settings: { "processing.profile": "eco" },
      categories: { "processing.profile": "processing" },
    }),
    backupDatabase: vi.fn().mockResolvedValue({
      backup_path: "/tmp/kakapo-vg/db/backups/backup.db",
      size_bytes: 163_840,
      integrity_check: "ok",
      created_at: "2026-12-28T06:05:00Z",
    }),
    listModels: vi.fn().mockResolvedValue({
      items: [sampleModel],
      active_model_version_id: null,
      onnxruntime_installed: true,
      available_execution_providers: ["CoreMLExecutionProvider", "CPUExecutionProvider"],
    }),
    downloadModel: vi.fn().mockResolvedValue({
      ...sampleModel,
      install_status: "downloading",
      download_progress: {
        status: "downloading",
        bytes_downloaded: 10_000_000,
        total_bytes: 94_098_316,
        progress_percent: 10.6,
        error_message: null,
      },
    }),
    cancelModelDownload: vi.fn().mockResolvedValue({
      model_version_id: "mv-siglip-int8",
      cancelled: true,
    }),
    importModelFile: vi.fn().mockResolvedValue({
      ...sampleModel,
      install_status: "installed",
      verified_sha256: "6".repeat(64),
      is_active: true,
    }),
    activateModel: vi.fn().mockResolvedValue({
      items: [{ ...sampleModel, install_status: "installed", is_active: true }],
      active_model_version_id: "mv-siglip-int8",
      onnxruntime_installed: true,
      available_execution_providers: ["CoreMLExecutionProvider", "CPUExecutionProvider"],
    }),
    deleteModel: vi.fn().mockResolvedValue({
      deleted_model_version_id: "mv-siglip-int8",
      freed_bytes: 94_098_316,
    }),
    embedVideoFrames: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-embed-001",
      job_type: "analyze_video",
      status: "COMPLETED" as const,
      current_step_message: "Generated 2 local visual embeddings.",
    }),
    compareVideos: vi.fn().mockResolvedValue(sampleComparison),
    listCollections: vi.fn().mockResolvedValue({ items: [sampleCollection], total: 1 }),
    createCollection: vi.fn().mockResolvedValue({
      ...sampleCollection,
      id: "col-002",
      name: "Client B-Roll",
      video_count: 0,
    }),
    updateCollection: vi.fn().mockResolvedValue(sampleCollection),
    deleteCollection: vi.fn().mockResolvedValue({
      deleted_collection_id: "col-001",
      videos_preserved: true,
    }),
    addVideoToCollection: vi.fn().mockResolvedValue({
      collection_id: "col-001",
      video_id: "vid-001",
      member: true,
    }),
    removeVideoFromCollection: vi.fn().mockResolvedValue({
      collection_id: "col-001",
      video_id: "vid-001",
      member: false,
    }),
    getIndexStatus: vi.fn().mockResolvedValue(sampleIndexStatus),
    verifyIndex: vi.fn().mockResolvedValue({
      healthy: true,
      status: "active",
      index_version_id: "idx-001",
      checksum_valid: true,
      loadable: true,
      expected_vector_count: 6,
      actual_vector_count: 6,
      missing_key_count: 0,
      orphan_key_count: 0,
      issues: [],
    }),
    backupIndex: vi.fn().mockResolvedValue({
      index_version_id: "idx-001",
      backup_path: "/tmp/kakapo-vg/db/backups/indexes/visual_2026.usearch",
      manifest_path: "/tmp/kakapo-vg/db/backups/indexes/visual_2026.manifest.json",
      size_bytes: 32_768,
      checksum_sha256: "f".repeat(64),
      entry_count: 6,
      created_at: "2026-12-28T06:10:00Z",
    }),
    rebuildIndex: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-rebuild-001",
      video_id: null,
      job_type: "reindex_library",
      status: "COMPLETED" as const,
      current_step_message: "Rebuilt local vector index (1 references, 6 vectors).",
    }),
    indexReferenceVideo: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-index-001",
      job_type: "index_reference",
      status: "COMPLETED" as const,
      current_step_message: "Indexed 2 visual vectors for reference clip.",
    }),
    searchReferenceLibrary: vi.fn().mockResolvedValue(sampleLibrarySearch),
    importAudioReference: vi.fn().mockResolvedValue({
      audio: sampleStandaloneAudio,
      job: { ...sampleJob, id: "job-audio-import-001", status: "COMPLETED" as const },
      exact_duplicate_of_audio_ids: [],
    }),
    listAudioAssets: vi.fn().mockResolvedValue({
      items: [sampleStandaloneAudio],
      total: 1,
      fpcalc_available: true,
      active_algorithm: "chromaprint_fpcalc_v2",
      standalone_count: 1,
      video_audio_count: 1,
    }),
    deleteAudioAsset: vi.fn().mockResolvedValue({
      deleted_audio_asset_id: "aud-001",
      source_file_preserved: true,
    }),
    addAudioToCollection: vi.fn().mockResolvedValue({
      collection_id: "col-001",
      audio_asset_id: "aud-001",
      member: true,
    }),
    removeAudioFromCollection: vi.fn().mockResolvedValue({
      collection_id: "col-001",
      audio_asset_id: "aud-001",
      member: false,
    }),
    analyzeVideoAudio: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-audio-001",
      job_type: "analyze_video",
      status: "COMPLETED" as const,
      current_step_message: "Generated local audio fingerprint (chromaprint_fpcalc_v2).",
    }),
    searchVideoAudio: vi.fn().mockResolvedValue(sampleAudioSearch),
    startSegmentMatching: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-match-001",
      job_type: "analyze_video",
      status: "COMPLETED" as const,
      current_step_message: "Matched 1 reference (1 aligned segment).",
    }),
    listVideoMatches: vi.fn().mockResolvedValue({
      query_video_id: "vid-001",
      latest_scan_job_id: "job-match-001",
      latest_scan_at: "2026-12-29T07:00:00Z",
      total_matches: 1,
      total_segments: 1,
      matches: [
        {
          id: "match-001",
          scan_job_id: "job-match-001",
          query_video_id: "vid-001",
          reference_video_id: "vid-002",
          reference_video_name: "Edited Draft Cut",
          reference_audio_id: "aud-vid-002",
          reference_audio_name: null,
          risk_category: "HIGH" as const,
          visual_similarity_score: 0.912,
          audio_similarity_score: 0.946,
          matched_duration_sec: 14.0,
          coverage_ratio: 0.58,
          summary:
            "Detected 1 aligned multimodal segment (14.0s) against 'Edited Draft Cut'. Preliminary local evidence only — manual review required.",
          review_notes: null,
          created_at: "2026-12-29T07:00:00Z",
          segments: [
            {
              id: "seg-001",
              modality: "multimodal",
              query_start_sec: 2.0,
              query_end_sec: 16.0,
              ref_start_sec: 10.0,
              ref_end_sec: 24.0,
              matched_duration_sec: 14.0,
              supporting_frame_count: 6,
              confidence_score: 0.95,
              transformation_indicators: ["mirrored", "border_trimmed", "audio_match"],
              evidence: [
                {
                  id: "ev-001",
                  evidence_category: "temporal_sequence",
                  detection_method: "ransac_monotonic_alignment",
                  query_frame_id: "frame-001",
                  query_timestamp_sec: 2.0,
                  reference_frame_id: "frame-002",
                  reference_timestamp_sec: 10.0,
                  metric_name: "aligned_duration_sec",
                  metric_value: 14.0,
                  algorithm_version: "temporal-ransac-v1",
                  explanation: "6 keyframes aligned monotonically over 14.0s (mean timing residual 0.12s).",
                  limitations_note: "Preliminary local similarity evidence only.",
                  created_at: "2026-12-29T07:00:00Z",
                },
                {
                  id: "ev-002",
                  evidence_category: "audio_fingerprint",
                  detection_method: "audio_subfingerprint_alignment",
                  query_frame_id: null,
                  query_timestamp_sec: null,
                  reference_frame_id: null,
                  reference_timestamp_sec: null,
                  metric_name: "mean_bit_similarity",
                  metric_value: 0.946,
                  algorithm_version: "chromaprint_fpcalc_v2",
                  explanation: "Audio fingerprint aligned 14.0s (112 sub-fingerprints, 94.6% bit similarity).",
                  limitations_note: "Audio fingerprint alignment detects acoustic overlap locally.",
                  created_at: "2026-12-29T07:00:00Z",
                },
              ],
              created_at: "2026-12-29T07:00:00Z",
            },
          ],
        },
      ],
      limitations: [
        "Local offline matching only — Kakapo VG is not YouTube Content ID, Meta Rights Manager, or legal clearance.",
      ],
    }),
    clearVideoMatches: vi.fn().mockResolvedValue({
      query_video_id: "vid-001",
      deleted_match_count: 1,
    }),
    updateMatchReviewNotes: vi.fn().mockImplementation(async (_matchId: string, notes: string | null) => ({
      id: "match-001",
      scan_job_id: "job-match-001",
      query_video_id: "vid-001",
      reference_video_id: "vid-002",
      reference_video_name: "Edited Draft Cut",
      reference_audio_id: "aud-vid-002",
      reference_audio_name: null,
      risk_category: "HIGH" as const,
      visual_similarity_score: 0.912,
      audio_similarity_score: 0.946,
      matched_duration_sec: 14.0,
      coverage_ratio: 0.58,
      summary: "Detected 1 aligned multimodal segment.",
      review_notes: notes,
      created_at: "2026-12-29T07:00:00Z",
      segments: [],
    })),
    generateVideoReport: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-rep-001",
      job_type: "analyze_video",
      status: "COMPLETED" as const,
      current_step_message: "Generated investigation report (HIGH, PDF ready).",
    }),
    listReports: vi.fn().mockResolvedValue({
      items: [sampleReport],
      total: 1,
    }),
    getReport: vi.fn().mockResolvedValue(sampleReport),
    deleteReport: vi.fn().mockResolvedValue({
      deleted_report_id: "rep-001",
      pdf_deleted: true,
    }),
    exportReportFile: vi.fn().mockImplementation(async (input: { format: "pdf" | "markdown"; destination_path: string }) => ({
      exported_path: input.destination_path,
      format: input.format,
      size_bytes: input.format === "pdf" ? 48_128 : 2_048,
    })),
    startBatchScan: vi.fn().mockResolvedValue({
      ...sampleJob,
      id: "job-batch-001",
      job_type: "batch_analyze",
      status: "COMPLETED" as const,
      current_step_message: "Batch scan finished: 2/2 videos completed.",
    }),
    getDiscoveryCredentialsStatus: vi.fn().mockResolvedValue({
      youtube_configured: false,
      acoustid_configured: false,
    }),
    setDiscoveryCredential: vi.fn().mockImplementation(async (provider: string) => ({
      youtube_configured: provider === "youtube_data_api",
      acoustid_configured: provider === "acoustid",
    })),
    deleteDiscoveryCredential: vi.fn().mockResolvedValue({
      youtube_configured: false,
      acoustid_configured: false,
    }),
    listSourceCandidates: vi.fn().mockResolvedValue({
      query_video_id: "vid-001",
      items: [],
      total: 0,
      online_discovery_ran: false,
      online_providers_used: [],
    }),
    saveSourceCandidate: vi.fn().mockImplementation(async (input) => ({
      id: "cand-saved-001",
      scan_job_id: input.scan_job_id ?? "job-disc-001",
      query_video_id: input.video_id,
      provider: input.provider,
      source_url: input.source_url,
      title: input.title ?? "Saved External Source",
      channel_or_author: input.channel_or_author ?? "Original Studio",
      published_at: input.published_at ?? "2024-03-10T00:00:00Z",
      verification_status: "unverified" as const,
      evidence_notes: input.evidence_notes ?? null,
      created_at: "2026-12-29T08:00:00Z",
    })),
    inspectReferenceUrl: vi.fn().mockImplementation(async (input) => ({
      candidate: {
        id: "cand-url-001",
        scan_job_id: "job-disc-url-001",
        query_video_id: input.video_id,
        provider: input.fetch_metadata ? "youtube_oembed" : "manual_url",
        source_url: input.url,
        title: input.title ?? "Reference YouTube Upload",
        channel_or_author: "Original Archive Channel",
        published_at: null,
        verification_status: "unverified" as const,
        evidence_notes: input.evidence_notes ?? null,
        created_at: "2026-12-29T08:00:00Z",
      },
      metadata_fetched: Boolean(input.fetch_metadata),
      metadata_note: input.fetch_metadata
        ? "Public metadata fetched via YouTube oEmbed (no API key required)."
        : "Attached manually offline without making any external network request.",
      deduplicated: false,
    })),
    updateSourceCandidate: vi.fn().mockImplementation(async (input) => ({
      id: input.candidate_id,
      scan_job_id: "job-disc-001",
      query_video_id: "vid-001",
      provider: "youtube_oembed",
      source_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
      title: "Reference YouTube Upload",
      channel_or_author: "Original Archive Channel",
      published_at: "2024-03-10T00:00:00Z",
      verification_status: input.verification_status ?? "user_confirmed",
      evidence_notes: input.evidence_notes ?? "Verified original date",
      created_at: "2026-12-29T08:00:00Z",
    })),
    deleteSourceCandidate: vi.fn().mockResolvedValue({
      deleted_candidate_id: "cand-001",
    }),
    searchYouTubeDiscovery: vi.fn().mockResolvedValue({
      scan_job_id: "job-yt-001",
      query: "Original Reference Footage",
      quota_units_estimated: 100,
      items: [
        {
          provider: "youtube_data_api",
          source_url: "https://www.youtube.com/watch?v=abc123XYZ_0",
          title: "Original Reference Footage Official Upload",
          channel_or_author: "Creator Archive",
          published_at: "2023-11-20T09:00:00Z",
          score: null,
          summary: "Official high-definition release.",
          already_saved: false,
        },
      ],
      limitations: [
        "Searches public YouTube Data API v3 text metadata only (~100 quota units per request).",
      ],
    }),
    lookupAcoustIdDiscovery: vi.fn().mockResolvedValue({
      scan_job_id: "job-ac-001",
      duration_seconds: 24.5,
      items: [
        {
          provider: "acoustid",
          source_url: "https://musicbrainz.org/recording/f277189f-86f2-4e8b-9679-b1d31fa8efd2",
          title: "Ambient Score Track 1",
          channel_or_author: "Studio Composer",
          published_at: null,
          score: 0.94,
          summary: "AcoustID acoustic fingerprint match (94.0% score).",
          already_saved: false,
        },
      ],
      limitations: [
        "Only the compact Chromaprint acoustic fingerprint and clip duration were sent to AcoustID v2.",
      ],
    }),
    openExternalUrl: vi.fn().mockImplementation(async (url: string) => ({
      opened: true,
      url,
    })),
    revealFrameInFolder: vi.fn().mockImplementation(async (frameId: string) => ({
      revealed: true,
      frame_id: frameId,
    })),
    getReleaseNotices: vi.fn().mockResolvedValue({
      app_version: "1.0.0",
      license: "Apache-2.0",
      notices_text:
        "KAKAPO VG v1.0.0 — THIRD-PARTY SOFTWARE NOTICES\nFFmpeg & Chromaprint (LGPLv2.1+ subprocesses)\nSigLIP Base (Apache-2.0), OpenCLIP ViT-B/32 (MIT)",
      notices_source: "bundled",
      sbom_available: true,
    }),
    ...overrides,
  };
}

afterEach(() => {
  setBridgeForTesting(null);
  useAppStore.setState({
    activeSection: "dashboard",
    theme: "dark",
    selectedVideoId: null,
    selectedJobId: null,
    libraryTab: "videos",
    historyTab: "jobs",
    settingsTab: "general",
    libraryViewMode: "table",
    librarySearch: "",
    libraryRoleFilter: "all",
    libraryCollectionFilter: "all",
    libraryDuplicatesOnly: false,
    historyStatusFilter: "all",
    diagnosticsOpen: false,
    pendingDroppedPaths: [],
  });
});

describe("Kakapo VG formatting, media URLs, and schema utilities", () => {
  it("formats technical media metrics and timecodes deterministically", () => {
    expect(formatBytes(1024 * 1024 * 12.5)).toBe("12.5 MB");
    expect(formatDuration(94.5)).toBe("01:34");
    expect(formatDuration(3661)).toBe("1:01:01");
    expect(formatPreciseTimecode(2.5)).toBe("00:02.5");
    expect(formatPreciseTimecode(3661.4)).toBe("1:01:01.4");
    expect(formatBitrate(4_500_000)).toBe("4.50 Mbps");
    expect(shortHash("abcdef01234567890000ffff")).toBe("abcdef012345…ffff");
  });

  it("builds strictly ID-based kakapomedia URLs only in desktop runtime", () => {
    expect(buildThumbnailUrl("vid-1", false)).toBeNull();
    expect(buildVideoStreamUrl("vid-1", false)).toBeNull();
    expect(buildFrameImageUrl("frm-1", false)).toBeNull();

    expect(buildThumbnailUrl("vid-1", true)).toContain("/videos/vid-1/thumbnail");
    expect(buildVideoStreamUrl("vid-1", true, "v2")).toContain("/videos/vid-1/stream?v=v2");
    expect(buildFrameImageUrl("frm-1", true)).toContain("/frames/frm-1");
  });

  it("validates import form absolute paths via Zod", () => {
    expect(
      ImportFormSchema.safeParse({
        source_path: "relative/clip.mp4",
        role: "query",
        profile: "balanced",
      }).success,
    ).toBe(false);

    expect(
      ImportFormSchema.safeParse({
        source_path: "/Users/creator/clip.mp4",
        role: "reference",
        profile: "eco",
      }).success,
    ).toBe(true);
  });
});

describe("Kakapo VG Studio Monochrome desktop interface (M1–M2)", () => {
  it("navigates all 6 sections cleanly, queues multi-file imports + auto frame extraction, and avoids milestone jargon", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Dashboard renders persisted video with clean local status (no port/PID or M1 chrome leakage)
    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: "Original Reference Footage" }).length).toBeGreaterThan(0);
    });
    expect(screen.getByText("Kakapo VG")).toBeInTheDocument();
    expect(screen.getByText("Local engine ready")).toBeInTheDocument();
    expect(screen.queryByText(/M1 Foundation Scope/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/127\.0\.0\.1:54321/)).not.toBeInTheDocument();

    // Multi-file selection queues, imports ALL chosen files, and triggers auto frame extraction
    await user.click(screen.getByRole("button", { name: /Video Scanner/i }));
    await user.click(screen.getByRole("button", { name: /Choose Files/i }));
    expect(screen.getByText("Ready to inspect (2)")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Inspect 2 Videos" }));
    await waitFor(() => {
      expect(bridge.importVideo).toHaveBeenCalledTimes(2);
      expect(bridge.extractVideoFrames).toHaveBeenCalledTimes(2);
    });

    // Analysis Results renders video preview player, persisted keyframes, saved notes, and legal boundary
    await user.click(screen.getByRole("button", { name: /Analysis Results/i }));
    await waitFor(() => {
      expect(screen.getByText("Owned studio clip — cleared for reuse")).toBeInTheDocument();
    });
    const videoSelector = screen.getByRole("combobox", { name: "Select inspected video" });
    expect(videoSelector).toHaveAttribute("title", "Original Reference Footage (Reference)");
    expect(videoSelector.className).toContain("overflow-hidden");
    expect(screen.getByLabelText("Local preview for Original Reference Footage")).toBeInTheDocument();
    expect(screen.getByText("Scene Timeline")).toBeInTheDocument();
    expect(screen.getByText("Extracted Keyframes")).toBeInTheDocument();
    expect(screen.getByText("00:47.5")).toBeInTheDocument();
    expect(screen.getAllByText(/not YouTube Content ID/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Unique file — checksum check only/i)).toBeInTheDocument();
    expect(screen.queryByText(/Scheduled M4/i)).not.toBeInTheDocument();

    // Clicking Scene #2 in SceneTimeline filters FrameFilmstrip to Scene #2, and All Scenes resets it
    const filmstripSection = screen.getByText("Extracted Keyframes").closest("section")!;
    await user.click(screen.getByRole("button", { name: /Scene #2 · 00:45\.0/i }));
    await waitFor(() => {
      expect(screen.getByText(/Showing Scene #2/i)).toBeInTheDocument();
    });
    expect(within(filmstripSection).queryByText("00:00.0")).not.toBeInTheDocument();
    expect(within(filmstripSection).getByText("00:47.5")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /All Scenes/i }));
    await waitFor(() => {
      expect(within(filmstripSection).getByText("00:00.0")).toBeInTheDocument();
    });

    // Expanding collapsible Scene List and triggering Re-detect
    await user.click(screen.getByRole("button", { name: /Scene List \(2\)/i }));
    expect(screen.getByRole("button", { name: "Scene #1" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Re-detect/i }));
    await waitFor(() => {
      expect(bridge.detectVideoScenes).toHaveBeenCalledWith({
        video_id: "vid-001",
        detector: "adaptive",
        sensitivity: "default",
        extract_keyframes: true,
      });
    });

    // Opening full-size frame lightbox and triggering Re-extract
    await user.click(screen.getByRole("button", { name: "Inspect frame 1 full size" }));
    await waitFor(() => {
      expect(screen.getByText(/Keyframe #1 · 00:00\.0/)).toBeInTheDocument();
    });
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("button", { name: /Re-extract/i }));
    await waitFor(() => {
      expect(bridge.extractVideoFrames).toHaveBeenCalledTimes(3);
    });

    // Keyboard shortcut Cmd+4 jumps to Reference Library with frame count visible
    fireEvent.keyDown(window, { key: "4", metaKey: true });
    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Reference Library" })).toBeInTheDocument();
    });
    expect((await screen.findAllByText("2 frames")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "List view" })).toHaveAttribute("aria-pressed", "true");

    // Scan History renders keyboard-accessible job button, timeline, and Open Video link
    await user.click(screen.getByRole("button", { name: /Scan History/i }));
    await waitFor(() => {
      expect(screen.getByText(/Timeline \(2\)/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Open Video/i })).toBeInTheDocument();
  });

  it("offers on-demand local preview generation for non-native containers like MKV/AVI", async () => {
    const mkvVideo = {
      id: "vid-mkv",
      role: "query" as const,
      display_name: "Archive Capture",
      original_filename: "archive.mkv",
      source_path: "/Users/demo/Movies/archive.mkv",
      file_size_bytes: 5_000_000,
      sha256_checksum: "d".repeat(64),
      mime_type: "video/x-matroska",
      container_format: "matroska,webm",
      import_status: "imported",
      indexing_status: "not_indexed",
      notes: null,
      created_at: "2026-12-28T06:00:00Z",
      updated_at: "2026-12-28T06:00:00Z",
      duplicate_count: 0,
      has_thumbnail: true,
      has_preview_proxy: false,
      native_preview_supported: false,
      extracted_frame_count: 0,
      scene_count: 0,
      fingerprint_count: 0,
      embedding_count: 0,
      embedded_model_key: null,
      indexed_model_version_id: null,
      collections: [],
      metadata: null,
    };

    const bridge = createTestBridge({
      listVideos: vi.fn().mockResolvedValue({ items: [mkvVideo], total: 1 }),
      getVideo: vi.fn().mockResolvedValue(mkvVideo),
      listVideoScenes: vi.fn().mockResolvedValue({
        video_id: "vid-mkv",
        items: [],
        total: 0,
        detector_name: null,
        duration_seconds: null,
      }),
      listVideoFrames: vi.fn().mockResolvedValue({
        video_id: "vid-mkv",
        items: [],
        total: 0,
        extraction_mode: null,
      }),
    });
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);
    await user.click(screen.getByRole("button", { name: /Analysis Results/i }));

    const createBtn = await screen.findByRole("button", { name: /Create Local Preview/i });
    await user.click(createBtn);
    await waitFor(() => {
      expect(bridge.generatePreviewProxy).toHaveBeenCalledWith("vid-mkv");
    });
  });

  it("associates Settings labels properly, validates via Zod, and runs local storage cleanup", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);
    await user.click(screen.getByRole("button", { name: /Settings/i }));

    const memInput = await screen.findByLabelText("Memory Limit (MB)");
    await user.clear(memInput);
    await user.type(memInput, "10");
    await user.click(screen.getByRole("button", { name: /Save Preferences/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(bridge.updateSettings).not.toHaveBeenCalled();

    // Storage & Privacy tab displays real storage breakdown and safe cleanup action
    await user.click(screen.getByRole("tab", { name: /Storage & Privacy/i }));
    await waitFor(() => {
      expect(screen.getByText("Local Storage & Cache")).toBeInTheDocument();
      expect(screen.getByText("Extracted Keyframes (2)")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Clean Temp Files/i }));
    await waitFor(() => {
      expect(bridge.cleanupStorage).toHaveBeenCalledWith({
        clean_temp: true,
        clean_previews: false,
        clean_orphan_artifacts: true,
      });
      expect(screen.getByText(/Freed 8\.0 KB/i)).toBeInTheDocument();
    });

    // Engine & Backup tab shows schema revision and Audio Fingerprinter cleanly on demand
    await user.click(screen.getByRole("tab", { name: /Engine & Backup/i }));
    await waitFor(() => {
      expect(screen.getByText("0002_collection_audio_assets")).toBeInTheDocument();
      expect(screen.getByText(/Chromaprint \(fpcalc/i)).toBeInTheDocument();
    });
  });

  it("renders ErrorBanner instead of misleading empty state when Library fetch fails", async () => {
    const bridge = createTestBridge({
      listVideos: vi.fn().mockRejectedValue(
        new IpcClientError("IPC_TRANSPORT_ERROR", "Local engine is temporarily unreachable.", true),
      ),
    });
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);
    await user.click(screen.getByRole("button", { name: /Reference Library/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Local engine is temporarily unreachable.");
    });
    expect(screen.queryByText(/Your local library is empty/i)).not.toBeInTheDocument();
  });

  it("manages local ONNX models in Settings → Models and compares videos side-by-side in Results (M4)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Settings → Models tab renders curated model catalog, providers, download & offline import
    await user.click(screen.getByRole("button", { name: /Settings/i }));
    await user.click(screen.getByRole("tab", { name: /^Models$/i }));

    await waitFor(() => {
      expect(screen.getByText("SigLIP Base (Patch16-224)")).toBeInTheDocument();
      expect(screen.getByText(/Apple CoreML · CPU/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /^Download$/i }));
    await waitFor(() => {
      expect(bridge.downloadModel).toHaveBeenCalledWith("mv-siglip-int8");
    });

    await user.click(screen.getByRole("button", { name: /Import \.onnx/i }));
    await waitFor(() => {
      expect(bridge.pickModelFile).toHaveBeenCalledTimes(1);
      expect(bridge.importModelFile).toHaveBeenCalledWith(
        "mv-siglip-int8",
        "/Users/demo/Models/vision_model_int8.onnx",
      );
    });

    // Analysis Results displays Visual AI signals, triggers on-demand embedding, and runs pairwise comparison
    await user.click(screen.getByRole("button", { name: /Analysis Results/i }));
    await waitFor(() => {
      expect(screen.getByText("Visual Similarity Search")).toBeInTheDocument();
      expect(screen.getByText("siglip-base-patch16-224 (onnx_int8)")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Refresh Visual AI/i }));
    await waitFor(() => {
      expect(bridge.embedVideoFrames).toHaveBeenCalledWith({ video_id: "vid-001" });
    });

    await user.click(screen.getByRole("button", { name: /Compare Single Video/i }));
    await user.click(screen.getByRole("button", { name: /Compare Visually/i }));
    await waitFor(() => {
      expect(bridge.compareVideos).toHaveBeenCalledWith({
        query_video_id: "vid-001",
        target_video_id: "vid-002",
        max_pairs: 24,
      });
      expect(screen.getByText(/AI Cosine 0\.941/)).toBeInTheDocument();
      expect(screen.getByText(/pHash 0\.938 \(H=4\/64\)/)).toBeInTheDocument();
      expect(screen.getByText(/00:12\.5/)).toBeInTheDocument();
    });
  });

  it("manages Reference Collections, Vector Index Health, and multi-reference Library Search (M5)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Dashboard shows live indexed reference, vector & audio ref counts
    await waitFor(() => {
      expect(screen.getByText("1 indexed · 6 vectors · 2 audio refs")).toBeInTheDocument();
    });

    // Reference Library displays Vector Index Health bar, collections, Verify, Backup & Rebuild
    await user.click(screen.getByRole("button", { name: /Reference Library/i }));
    await waitFor(() => {
      expect(screen.getByText("Local Vector Index")).toBeInTheDocument();
      expect(screen.getByText("Index healthy")).toBeInTheDocument();
      expect(screen.getByText("1/1 references indexed")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /^Verify$/i }));
    await waitFor(() => {
      expect(bridge.verifyIndex).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/Integrity verified \(6 vectors/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /^Backup$/i }));
    await waitFor(() => {
      expect(bridge.backupIndex).toHaveBeenCalledTimes(1);
    });

    await user.click(screen.getByRole("button", { name: /Rebuild Index/i }));
    await waitFor(() => {
      expect(bridge.rebuildIndex).toHaveBeenCalledWith({ embed_missing: true });
    });

    // Per-clip Reindex button triggers incremental/forced reference indexing
    await user.click(screen.getByRole("button", { name: /Reindex Original Reference Footage/i }));
    await waitFor(() => {
      expect(bridge.indexReferenceVideo).toHaveBeenCalledWith({
        video_id: "vid-001",
        force: true,
      });
    });

    // Manage Collections dialog creates a new collection
    await user.click(screen.getByRole("button", { name: /Manage Collections/i }));
    const colInput = await screen.findByLabelText("New collection name");
    await user.type(colInput, "Client B-Roll");
    await user.click(screen.getByRole("button", { name: /^Create$/i }));
    await waitFor(() => {
      expect(bridge.createCollection).toHaveBeenCalledWith({
        name: "Client B-Roll",
        description: undefined,
      });
    });
    await user.keyboard("{Escape}");

    // Clicking Edited Draft Cut in Library opens Analysis Results in Search Reference Library mode
    await user.click(screen.getByRole("button", { name: "Edited Draft Cut" }));
    const searchBtn = await screen.findByRole("button", { name: /Search Library/i });
    await user.click(searchBtn);
    await waitFor(() => {
      expect(bridge.searchReferenceLibrary).toHaveBeenCalledWith({
        query_video_id: "vid-002",
        collection_id: undefined,
        max_results: 15,
        max_pairs_per_video: 6,
      });
      expect(screen.getByText(/AI Cosine 0\.953/)).toBeInTheDocument();
      expect(screen.getByText(/00:18\.5/)).toBeInTheDocument();
    });
  });

  it("manages Audio Tracks in Reference Library and searches Audio Fingerprint Matches in Results (M6)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Open Reference Library -> Audio Tracks tab
    await user.click(screen.getByRole("button", { name: /Reference Library/i }));
    await user.click(screen.getByRole("tab", { name: /Audio Tracks/i }));

    await waitFor(() => {
      expect(screen.getByText("Audio Engine: Chromaprint (fpcalc)")).toBeInTheDocument();
      expect(screen.getByText("Licensed Synth Theme")).toBeInTheDocument();
      expect(screen.getByText("980 sub-fps")).toBeInTheDocument();
    });

    // Import a standalone audio reference track
    await user.click(screen.getByRole("button", { name: /Import Audio Track/i }));
    await waitFor(() => {
      expect(bridge.pickAudioFiles).toHaveBeenCalledTimes(1);
      expect(bridge.importAudioReference).toHaveBeenCalledWith({
        source_path: "/Users/demo/Music/new_cue.wav",
        collection_id: undefined,
      });
    });

    // Open safe delete confirmation for standalone track and confirm removal
    await user.click(
      screen.getByRole("button", { name: /Remove Licensed Synth Theme from audio library/i }),
    );
    await waitFor(() => {
      expect(screen.getByText(/original audio file on disk is never modified/i)).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: /^Remove Record$/i }));
    await waitFor(() => {
      expect(bridge.deleteAudioAsset).toHaveBeenCalledWith("aud-001");
    });

    // Open Analysis Results -> check live Audio fingerprinting signal + search audio matches
    await user.click(screen.getByRole("button", { name: /Analysis Results/i }));
    await waitFor(() => {
      expect(screen.getByText("Audio Fingerprint Matches")).toBeInTheDocument();
      expect(screen.getByText("Chromaprint (142)")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Refresh Audio/i }));
    await waitFor(() => {
      expect(bridge.analyzeVideoAudio).toHaveBeenCalledWith({
        video_id: "vid-001",
        force: true,
      });
    });

    await user.click(screen.getByRole("button", { name: /Search Audio References/i }));
    await waitFor(() => {
      expect(bridge.searchVideoAudio).toHaveBeenCalledWith({
        video_id: "vid-001",
        collection_id: undefined,
        source_kind: "all",
      });
      expect(screen.getByText("Licensed Synth Theme")).toBeInTheDocument();
      expect(screen.getAllByText("Exact recording match").length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText(/94\.6% sim \(BER 0\.054\)/)).toBeInTheDocument();
    });
  });

  it("runs temporal segment matching, inspects persisted multimodal evidence, toggles transforms, and clears matches (M7)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Open Analysis Results -> verify Temporal Matches & Evidence panel + persisted multimodal match
    await user.click(screen.getByRole("button", { name: /Analysis Results/i }));
    await waitFor(() => {
      expect(screen.getByText("Temporal Matches & Evidence")).toBeInTheDocument();
      expect(screen.getByText("1 aligned segment · 1 reference")).toBeInTheDocument();
      expect(screen.getByText("Preliminary: High")).toBeInTheDocument();
      expect(screen.getByText("Mirrored")).toBeInTheDocument();
      expect(screen.getByText("Border-Trimmed")).toBeInTheDocument();
      expect(screen.getByText("Audio Match")).toBeInTheDocument();
      expect(screen.getByText("1 segment")).toBeInTheDocument();
    });

    // Expand segment evidence rows and confirm explainable metrics render
    await user.click(screen.getByRole("button", { name: /Evidence \(2\)/i }));
    await waitFor(() => {
      expect(screen.getByText(/ransac_monotonic_alignment/)).toBeInTheDocument();
      expect(
        screen.getByText(/6 keyframes aligned monotonically over 14\.0s/),
      ).toBeInTheDocument();
      expect(screen.getByText(/audio_subfingerprint_alignment/)).toBeInTheDocument();
    });

    // Toggle Crop off and start Match Segments scan
    const cropToggle = screen.getByRole("button", { name: /^Crop$/i });
    await user.click(cropToggle);
    expect(cropToggle).toHaveAttribute("aria-pressed", "false");

    await user.click(screen.getByRole("button", { name: /Match Segments/i }));
    await waitFor(() => {
      expect(bridge.startSegmentMatching).toHaveBeenCalledWith({
        video_id: "vid-001",
        collection_id: undefined,
        enable_mirror: true,
        enable_crop: false,
        enable_border_trim: true,
        include_audio: true,
      });
    });

    // Clear persisted matches
    await user.click(screen.getByRole("button", { name: /^Clear$/i }));
    await waitFor(() => {
      expect(bridge.clearVideoMatches).toHaveBeenCalledWith("vid-001");
    });
  });

  it("renders Comparison Timeline, saves manual review notes, generates and exports PDF/Markdown reports (M8)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Open Analysis Results -> verify Comparison Timeline & Investigation Report panel
    await user.click(screen.getByRole("button", { name: /Analysis Results/i }));
    await waitFor(() => {
      expect(screen.getByText("Comparison Timeline")).toBeInTheDocument();
      expect(screen.getByText("Investigation Report & Export")).toBeInTheDocument();
      expect(screen.getAllByText("High Risk").length).toBeGreaterThanOrEqual(1);
    });

    // Click segment bar on Comparison Timeline -> opens & focuses evidence
    const segBar = screen.getByRole("button", { name: /Edited Draft Cut: Draft 00:02\.0/i });
    await user.click(segBar);
    await waitFor(() => {
      expect(screen.getByText(/ransac_monotonic_alignment/)).toBeInTheDocument();
    });

    // Save manual review notes on the matched reference
    const noteBox = screen.getByLabelText("Manual Review Notes");
    await user.type(noteBox, "Licensed studio B-roll #42");
    await user.click(screen.getByRole("button", { name: /Save Note/i }));
    await waitFor(() => {
      expect(bridge.updateMatchReviewNotes).toHaveBeenCalledWith(
        "match-001",
        "Licensed studio B-roll #42",
      );
    });

    // Toggle licensing attestation checkbox, add note, and regenerate report
    const licCheckbox = screen.getByRole("checkbox", {
      name: /I have verified ownership or licensing/i,
    });
    await user.click(licCheckbox);
    const licNoteInput = screen.getByLabelText("Licensing or ownership reference note");
    await user.type(licNoteInput, "Receipt #99");
    await user.click(screen.getByRole("button", { name: /Regenerate Report/i }));
    await waitFor(() => {
      expect(bridge.generateVideoReport).toHaveBeenCalledWith({
        video_id: "vid-001",
        include_pdf: true,
        licensing_verified: true,
        licensing_note: "Receipt #99",
      });
    });

    // Export PDF and Markdown via native Save-As dialog
    await user.click(screen.getByRole("button", { name: /Export PDF/i }));
    await waitFor(() => {
      expect(bridge.pickSaveReportPath).toHaveBeenCalledWith(
        "kakapo-vg-report-Original_Reference_Footage.pdf",
        "pdf",
      );
      expect(bridge.exportReportFile).toHaveBeenCalledWith({
        report_id: "rep-001",
        format: "pdf",
        destination_path: "/Users/demo/Documents/kakapo-vg-report-Original_Reference_Footage.pdf",
      });
    });

    await user.click(screen.getByRole("button", { name: /Export Markdown/i }));
    await waitFor(() => {
      expect(bridge.exportReportFile).toHaveBeenCalledWith({
        report_id: "rep-001",
        format: "markdown",
        destination_path: "/Users/demo/Documents/kakapo-vg-report-Original_Reference_Footage.md",
      });
    });
  });

  it("launches Full Investigation Batch Scan from Video Scanner and manages Generated Reports in Scan History (M8)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Open Video Scanner -> enable Full Investigation Batch Scan in options and queue 2 files
    await user.click(screen.getByRole("button", { name: /Video Scanner/i }));
    await user.click(screen.getByRole("button", { name: /Options & manual file path/i }));
    await user.click(screen.getByRole("switch", { name: /Full investigation batch scan/i }));
    await user.click(screen.getByRole("button", { name: /Choose Files/i }));
    await user.click(screen.getByRole("button", { name: /Inspect 2 Videos/i }));

    await waitFor(() => {
      expect(bridge.startBatchScan).toHaveBeenCalledWith({
        video_ids: ["vid-001", "vid-001"],
        extraction_mode: "scene",
        profile: "balanced",
        collection_id: undefined,
        include_audio: true,
        generate_report: true,
        include_pdf: true,
      });
      expect(screen.getByText(/Full Investigation Batch Scan — Completed/i)).toBeInTheDocument();
    });

    // Open Scan History -> switch to Generated Reports tab, export, and delete archived report
    await user.click(screen.getByRole("button", { name: /Scan History/i }));
    await user.click(screen.getByRole("tab", { name: /Generated Reports/i }));
    await waitFor(() => {
      expect(screen.getByText(/Kakapo VG Investigation Report/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /^Delete$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Delete generated report\?/i)).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: /^Delete Report$/i }));
    await waitFor(() => {
      expect(bridge.deleteReport).toHaveBeenCalledWith("rep-001");
    });
  });

  it("manages opt-in Online Discovery toggles and OS Keychain API keys in Settings (M9)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Open Settings -> Storage & Privacy tab
    await user.click(screen.getByRole("button", { name: /Settings/i }));
    await user.click(screen.getByRole("tab", { name: /Storage & Privacy/i }));

    await waitFor(() => {
      expect(screen.getByText(/Discovery API Keys \(OS Keychain\)/i)).toBeInTheDocument();
      expect(screen.getByText(/free for non-commercial use only/i)).toBeInTheDocument();
    });

    // Master toggle starts off -> YouTube & AcoustID sub-toggles stay hidden until enabled
    expect(
      screen.queryByRole("switch", { name: /Enable YouTube Data API v3 metadata search/i }),
    ).not.toBeInTheDocument();

    await user.click(
      screen.getByRole("switch", { name: /Allow optional online source lookup/i }),
    );
    await waitFor(() => {
      expect(
        screen.getByRole("switch", { name: /Enable YouTube Data API v3 metadata search/i }),
      ).toBeInTheDocument();
      expect(
        screen.getByRole("switch", { name: /Enable optional AcoustID audio lookup/i }),
      ).toBeInTheDocument();
    });

    // Save a YouTube API key to OS Keychain -> input clears and never echoes key back
    const ytInput = screen.getByLabelText("YouTube Data API v3 key");
    await user.type(ytInput, "AIzaSyMockKeyForUiTest123");
    const saveButtons = screen.getAllByRole("button", { name: /^Save Key$/i });
    await user.click(saveButtons[0]);

    await waitFor(() => {
      expect(bridge.setDiscoveryCredential).toHaveBeenCalledWith(
        "youtube_data_api",
        "AIzaSyMockKeyForUiTest123",
      );
      expect(ytInput).toHaveValue("");
    });
  });

  it("supports offline-first Online Discovery panel, YouTube search, source verification, and manual reverse-image helpers (M9)", async () => {
    const savedCandidate = {
      id: "cand-001",
      scan_job_id: "job-yt-001",
      query_video_id: "vid-001",
      provider: "youtube_oembed",
      source_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
      title: "Original Archive Footage",
      channel_or_author: "Archive Channel",
      published_at: "2023-06-15T00:00:00Z",
      verification_status: "unverified" as const,
      evidence_notes: null,
      created_at: "2026-12-29T08:00:00Z",
    };

    const bridge = createTestBridge({
      getSettings: vi.fn().mockResolvedValue({
        settings: {
          "processing.profile": "balanced",
          "processing.extraction_mode": "scene",
          "processing.scene_detector": "adaptive",
          "processing.scene_sensitivity": "default",
          "processing.max_memory_mb": 2560,
          "processing.max_cpu_threads": 4,
          "processing.hardware_acceleration": "auto",
          "processing.frame_interval_seconds": 2.5,
          "storage.copy_imported_videos": false,
          "storage.auto_clean_temp": true,
          "privacy.online_discovery_enabled": true,
          "discovery.youtube_api_enabled": true,
          "discovery.acoustid_enabled": true,
          "privacy.telemetry_enabled": false,
          "ui.theme": "dark",
        },
        categories: {},
      }),
      getDiscoveryCredentialsStatus: vi.fn().mockResolvedValue({
        youtube_configured: true,
        acoustid_configured: true,
      }),
      listSourceCandidates: vi.fn().mockResolvedValue({
        query_video_id: "vid-001",
        items: [savedCandidate],
        total: 1,
        online_discovery_ran: true,
        online_providers_used: ["youtube_oembed"],
      }),
    });
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    // Open Analysis Results -> verify Optional Online Source Discovery section & saved candidate
    await user.click(screen.getByRole("button", { name: /Analysis Results/i }));
    await waitFor(() => {
      expect(screen.getByText("Optional Online Source Discovery")).toBeInTheDocument();
      expect(screen.getByText("Original Archive Footage")).toBeInTheDocument();
    });

    // Confirm saved source candidate status
    await user.click(screen.getByRole("button", { name: /^Confirmed$/i }));
    await waitFor(() => {
      expect(bridge.updateSourceCandidate).toHaveBeenCalledWith({
        candidate_id: "cand-001",
        verification_status: "user_confirmed",
      });
    });

    // Attach & check a reference URL via oEmbed
    await user.type(
      screen.getByLabelText(/Public Reference URL/i),
      "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    );
    await user.click(screen.getByRole("button", { name: /Check & Save URL/i }));
    await waitFor(() => {
      expect(bridge.inspectReferenceUrl).toHaveBeenCalledWith({
        video_id: "vid-001",
        url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        fetch_metadata: true,
        title: undefined,
        evidence_notes: undefined,
      });
    });

    // Switch to YouTube Search tab -> explicit keyword search -> save candidate
    await user.click(screen.getByRole("tab", { name: /YouTube Search/i }));
    await user.type(
      screen.getByLabelText(/Public YouTube Metadata Keywords/i),
      "Original Reference Footage",
    );
    await user.click(screen.getByRole("button", { name: /Search YouTube/i }));
    await waitFor(() => {
      expect(bridge.searchYouTubeDiscovery).toHaveBeenCalledWith({
        video_id: "vid-001",
        query: "Original Reference Footage",
        max_results: 5,
      });
      expect(screen.getByText("Original Reference Footage Official Upload")).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: /Save Candidate/i }));
    await waitFor(() => {
      expect(bridge.saveSourceCandidate).toHaveBeenCalledWith(
        expect.objectContaining({
          video_id: "vid-001",
          provider: "youtube_data_api",
          source_url: "https://www.youtube.com/watch?v=abc123XYZ_0",
        }),
      );
    });

    // Switch to Reverse-Image tab -> reveal local keyframe + open Google Lens safely
    await user.click(screen.getByRole("tab", { name: /Reverse-Image/i }));
    await user.click(screen.getByRole("button", { name: /Reveal Frame File/i }));
    await waitFor(() => {
      expect(bridge.revealFrameInFolder).toHaveBeenCalledWith("frame-001");
    });
    await user.click(screen.getByRole("button", { name: /Open Google Lens/i }));
    await waitFor(() => {
      expect(bridge.openExternalUrl).toHaveBeenCalledWith("https://lens.google.com/");
    });
  });

  it("displays LGPL binary diagnostics and embedded Third-Party Notices in Settings → Engine & Backup (M10)", async () => {
    const bridge = createTestBridge();
    setBridgeForTesting(bridge);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(<App queryClient={qc} />);

    await user.click(screen.getByRole("button", { name: /Settings/i }));
    await user.click(screen.getByRole("tab", { name: /Engine & Backup/i }));

    await waitFor(() => {
      expect(screen.getByText(/v1\.0\.0 \(Bundled\)/i)).toBeInTheDocument();
      expect(screen.getByText(/Ready · LGPLv2\.1\+ verified · Bundled/i)).toBeInTheDocument();
      expect(screen.getByText(/About & Third-Party Notices/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /View Third-Party Notices/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/KAKAPO VG v1\.0\.0 — THIRD-PARTY SOFTWARE NOTICES/i),
      ).toBeInTheDocument();
      expect(screen.getByText(/CycloneDX SBOM bundled/i)).toBeInTheDocument();
    });
  });
});
