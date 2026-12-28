import { QueryClient } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
    indexing_status: "not_indexed",
    notes: "Owned studio clip — cleared for reuse",
    created_at: "2026-12-28T06:00:00Z",
    updated_at: "2026-12-28T06:00:00Z",
    duplicate_count: 0,
    has_thumbnail: true,
    has_preview_proxy: false,
    native_preview_supported: true,
    extracted_frame_count: 2,
    scene_count: 2,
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

  const sampleStorage = {
    data_dir: "/tmp/kakapo-vg",
    db_bytes: 163_840,
    thumbnails_bytes: 24_576,
    frames_bytes: 512_000,
    previews_bytes: 1_048_576,
    temp_bytes: 8_192,
    total_bytes: 1_757_184,
    thumbnail_count: 1,
    extracted_frame_count: 2,
    preview_proxy_count: 1,
    temp_entry_count: 1,
  };

  return {
    isDesktopRuntime: () => true,
    pickVideoFiles: vi.fn().mockResolvedValue([
      "/Users/demo/Movies/clip_one.mp4",
      "/Users/demo/Movies/clip_two.mp4",
    ]),
    subscribeFileDrop: vi.fn().mockResolvedValue(() => {}),
    getSidecarStatus: vi.fn().mockResolvedValue({
      running: true,
      host: "127.0.0.1",
      port: 54321,
      pid: 4242,
      version: "0.1.0",
      schema_revision: "0001_initial_schema",
      recovered_jobs: 0,
      restart_count: 0,
      last_error: null,
    }),
    restartSidecar: vi.fn().mockResolvedValue({
      running: true,
      host: "127.0.0.1",
      port: 54322,
      pid: 4243,
      version: "0.1.0",
      schema_revision: "0001_initial_schema",
      recovered_jobs: 0,
      restart_count: 1,
      last_error: null,
    }),
    getDiagnostics: vi.fn().mockResolvedValue({
      engine_version: "0.1.0",
      schema_revision: "0001_initial_schema",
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
        ffmpeg: { available: true, path: "/opt/homebrew/bin/ffmpeg", version: "9.0.1", gpl_enabled: true },
        ffprobe: { available: true, path: "/opt/homebrew/bin/ffprobe", version: "9.0.1", gpl_enabled: true },
        fpcalc: { available: false, path: null, version: null, gpl_enabled: null },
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
      index_health: "uninitialized",
      active_index_count: 0,
      recent_jobs: [sampleJob],
      recent_videos: [sampleVideo],
    }),
    importVideo: vi.fn().mockResolvedValue({
      video: sampleVideo,
      job: sampleJob,
      exact_duplicate_of_video_ids: [],
    }),
    listVideos: vi.fn().mockResolvedValue({ items: [sampleVideo], total: 1 }),
    getVideo: vi.fn().mockResolvedValue(sampleVideo),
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
    libraryViewMode: "table",
    librarySearch: "",
    libraryRoleFilter: "all",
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
    expect(screen.getByText(/not YouTube Content ID/i)).toBeInTheDocument();
    expect(screen.getByText(/Unique file — checksum check only/i)).toBeInTheDocument();
    expect(screen.queryByText(/Scheduled M4/i)).not.toBeInTheDocument();

    // Clicking Scene #2 in SceneTimeline filters FrameFilmstrip to Scene #2, and All Scenes resets it
    await user.click(screen.getByRole("button", { name: /Scene #2 · 00:45\.0/i }));
    await waitFor(() => {
      expect(screen.getByText(/Showing Scene #2/i)).toBeInTheDocument();
    });
    expect(screen.queryByText("00:00.0")).not.toBeInTheDocument();
    expect(screen.getByText("00:47.5")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /All Scenes/i }));
    await waitFor(() => {
      expect(screen.getByText("00:00.0")).toBeInTheDocument();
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
    expect(await screen.findByText("2 frames")).toBeInTheDocument();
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

    // Engine & Backup tab shows schema revision cleanly on demand
    await user.click(screen.getByRole("tab", { name: /Engine & Backup/i }));
    await waitFor(() => {
      expect(screen.getByText("0001_initial_schema")).toBeInTheDocument();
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
});
