import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AudioWaveform, Check, Copy, Cpu, Film, Loader2, ShieldAlert } from "lucide-react";
import { ComparisonTimeline } from "@/components/media/ComparisonTimeline";
import { FrameFilmstrip } from "@/components/media/FrameFilmstrip";
import { SceneTimeline } from "@/components/media/SceneTimeline";
import { VideoPreviewPlayer, type SeekRequest } from "@/components/media/VideoPreviewPlayer";
import { formatAudioAlgorithm } from "@/features/library/AudioLibraryTab";
import { AudioMatchesPanel } from "@/features/results/AudioMatchesPanel";
import { OnlineDiscoveryPanel } from "@/features/results/OnlineDiscoveryPanel";
import { ReportExportPanel, riskBadgeMeta } from "@/features/results/ReportExportPanel";
import { TemporalMatchesPanel } from "@/features/results/TemporalMatchesPanel";
import { VisualComparisonPanel } from "@/features/results/VisualComparisonPanel";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatBitrate, formatBytes, formatDuration, formatTimestamp } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import type {
  ExtractionMode,
  SceneDetectorType,
  SceneRecord,
  SceneSensitivity,
} from "@/types/ipc";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

export function ResultsView() {
  const queryClient = useQueryClient();
  const selectedVideoId = useAppStore((s) => s.selectedVideoId);
  const selectVideo = useAppStore((s) => s.selectVideo);
  const setActiveSection = useAppStore((s) => s.setActiveSection);
  const setLibraryTab = useAppStore((s) => s.setLibraryTab);
  const setSettingsTab = useAppStore((s) => s.setSettingsTab);

  const [copiedField, setCopiedField] = useState<"sha" | "path" | null>(null);
  const [selectedMode, setSelectedMode] = useState<ExtractionMode>("scene");
  const [sceneDetector, setSceneDetector] = useState<SceneDetectorType>("adaptive");
  const [sceneSensitivity, setSceneSensitivity] = useState<SceneSensitivity>("default");
  const [selectedSceneId, setSelectedSceneId] = useState<string | null>(null);
  const [focusedMatchId, setFocusedMatchId] = useState<string | null>(null);
  const [focusedSegmentId, setFocusedSegmentId] = useState<string | null>(null);
  const [seekRequest, setSeekRequest] = useState<SeekRequest | null>(null);
  const [trackedExtractJobId, setTrackedExtractJobId] = useState<string | null>(null);
  const [trackedProxyJobId, setTrackedProxyJobId] = useState<string | null>(null);
  const [extractError, setExtractError] = useState<string | null>(null);
  const [sceneError, setSceneError] = useState<string | null>(null);
  const [embedError, setEmbedError] = useState<string | null>(null);
  const [audioError, setAudioError] = useState<string | null>(null);
  const [proxyError, setProxyError] = useState<string | null>(null);

  const videosQuery = useQuery({
    queryKey: ["videos", "all"],
    queryFn: () => getBridge().listVideos(),
    retry: false,
  });

  const activeId = selectedVideoId ?? videosQuery.data?.items[0]?.id ?? null;

  useEffect(() => {
    setSeekRequest(null);
    setSelectedSceneId(null);
    setFocusedMatchId(null);
    setFocusedSegmentId(null);
    setTrackedExtractJobId(null);
    setTrackedProxyJobId(null);
    setExtractError(null);
    setSceneError(null);
    setEmbedError(null);
    setAudioError(null);
    setProxyError(null);
  }, [activeId]);

  const videoDetailQuery = useQuery({
    queryKey: ["video-detail", activeId],
    queryFn: () => getBridge().getVideo(activeId!),
    enabled: Boolean(activeId),
    retry: false,
  });

  const scenesQuery = useQuery({
    queryKey: ["video-scenes", activeId],
    queryFn: () => getBridge().listVideoScenes(activeId!),
    enabled: Boolean(activeId),
    retry: false,
  });

  const framesQuery = useQuery({
    queryKey: ["video-frames", activeId],
    queryFn: () => getBridge().listVideoFrames(activeId!, { limit: 200 }),
    enabled: Boolean(activeId),
    retry: false,
  });

  const videoMatchesQuery = useQuery({
    queryKey: ["video-matches", activeId],
    queryFn: () => getBridge().listVideoMatches(activeId!),
    enabled: Boolean(activeId),
    retry: false,
  });

  // Discover any active job already running for this video (e.g. kicked off from Scanner)
  const jobsQuery = useQuery({
    queryKey: ["jobs", "all"],
    queryFn: () => getBridge().listJobs(),
    enabled: Boolean(activeId),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((j) => j.video_id === activeId && !TERMINAL_STATES.has(j.status))
        ? 1000
        : false;
    },
    retry: false,
  });

  const discoveredExtractJob = (jobsQuery.data?.items ?? []).find(
    (j) =>
      j.video_id === activeId &&
      !TERMINAL_STATES.has(j.status) &&
      (j.job_type === "analyze_video" || j.job_type === "index_reference"),
  );
  const discoveredProxyJob = (jobsQuery.data?.items ?? []).find(
    (j) =>
      j.video_id === activeId &&
      !TERMINAL_STATES.has(j.status) &&
      j.job_type === "import_metadata",
  );

  const activeExtractJobId = trackedExtractJobId ?? discoveredExtractJob?.id ?? null;
  const activeProxyJobId = trackedProxyJobId ?? discoveredProxyJob?.id ?? null;

  const extractJobQuery = useQuery({
    queryKey: ["job-detail", activeExtractJobId],
    queryFn: () => getBridge().getJob(activeExtractJobId!),
    enabled: Boolean(activeExtractJobId),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return st && !TERMINAL_STATES.has(st) ? 1000 : false;
    },
    retry: false,
  });

  const proxyJobQuery = useQuery({
    queryKey: ["job-detail", activeProxyJobId],
    queryFn: () => getBridge().getJob(activeProxyJobId!),
    enabled: Boolean(activeProxyJobId),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return st && !TERMINAL_STATES.has(st) ? 1000 : false;
    },
    retry: false,
  });

  // Refresh frames and video detail as soon as an extraction job finishes
  const extractJobStatus = extractJobQuery.data?.status;
  useEffect(() => {
    if (!trackedExtractJobId || !extractJobStatus || !TERMINAL_STATES.has(extractJobStatus)) {
      return;
    }
    if (extractJobStatus === "FAILED" && extractJobQuery.data?.error_message) {
      setExtractError(extractJobQuery.data.error_message);
    }
    setTrackedExtractJobId(null);
    void queryClient.invalidateQueries({ queryKey: ["video-scenes", activeId] });
    void queryClient.invalidateQueries({ queryKey: ["video-frames", activeId] });
    void queryClient.invalidateQueries({ queryKey: ["video-matches", activeId] });
    void queryClient.invalidateQueries({ queryKey: ["video-reports", activeId] });
    void queryClient.invalidateQueries({ queryKey: ["reports"] });
    void queryClient.invalidateQueries({ queryKey: ["video-detail", activeId] });
    void queryClient.invalidateQueries({ queryKey: ["videos"] });
    void queryClient.invalidateQueries({ queryKey: ["audio-assets"] });
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
  }, [trackedExtractJobId, extractJobStatus, extractJobQuery.data?.error_message, activeId, queryClient]);

  // Refresh video detail as soon as a preview proxy job finishes
  const proxyJobStatus = proxyJobQuery.data?.status;
  useEffect(() => {
    if (!trackedProxyJobId || !proxyJobStatus || !TERMINAL_STATES.has(proxyJobStatus)) {
      return;
    }
    if (proxyJobStatus === "FAILED" && proxyJobQuery.data?.error_message) {
      setProxyError(proxyJobQuery.data.error_message);
    }
    setTrackedProxyJobId(null);
    void queryClient.invalidateQueries({ queryKey: ["video-detail", activeId] });
    void queryClient.invalidateQueries({ queryKey: ["videos"] });
    void queryClient.invalidateQueries({ queryKey: ["audio-assets"] });
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
  }, [trackedProxyJobId, proxyJobStatus, proxyJobQuery.data?.error_message, activeId, queryClient]);

  const extractMutation = useMutation({
    mutationFn: () =>
      getBridge().extractVideoFrames({
        video_id: activeId!,
        extraction_mode: selectedMode,
        detector: selectedMode === "scene" ? sceneDetector : undefined,
        sensitivity: selectedMode === "scene" ? sceneSensitivity : undefined,
      }),
    onSuccess: (job) => {
      setExtractError(null);
      setSceneError(null);
      setSelectedSceneId(null);
      setTrackedExtractJobId(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setExtractError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const detectScenesMutation = useMutation({
    mutationFn: () =>
      getBridge().detectVideoScenes({
        video_id: activeId!,
        detector: sceneDetector,
        sensitivity: sceneSensitivity,
        extract_keyframes: true,
      }),
    onSuccess: (job) => {
      setSceneError(null);
      setExtractError(null);
      setEmbedError(null);
      setSelectedSceneId(null);
      setTrackedExtractJobId(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setSceneError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const embedMutation = useMutation({
    mutationFn: () =>
      getBridge().embedVideoFrames({
        video_id: activeId!,
      }),
    onSuccess: (job) => {
      setEmbedError(null);
      setTrackedExtractJobId(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setEmbedError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const analyzeAudioMutation = useMutation({
    mutationFn: (force: boolean) =>
      getBridge().analyzeVideoAudio({
        video_id: activeId!,
        force,
      }),
    onSuccess: (job) => {
      setAudioError(null);
      setTrackedExtractJobId(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setAudioError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const proxyMutation = useMutation({
    mutationFn: () => getBridge().generatePreviewProxy(activeId!),
    onSuccess: (job) => {
      setProxyError(null);
      setTrackedProxyJobId(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setProxyError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => getBridge().cancelJob(jobId),
    onSuccess: (job) => {
      if (job.id === activeExtractJobId) {
        setTrackedExtractJobId(null);
      }
      if (job.id === activeProxyJobId) {
        setTrackedProxyJobId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["job-detail", job.id] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
  });

  const handleCopy = async (field: "sha" | "path", value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedField(field);
      setTimeout(() => setCopiedField(null), 1800);
    } catch {
      // Clipboard unavailable in headless environments.
    }
  };

  if (videosQuery.isError) {
    return (
      <ErrorBanner
        title="Unable to load inspection results"
        message={(videosQuery.error as IpcClientError).message}
        onRetry={() => void videosQuery.refetch()}
      />
    );
  }

  const allVideos = videosQuery.data?.items ?? [];
  const video = videoDetailQuery.data;
  const scenes = scenesQuery.data?.items ?? [];
  const totalScenes = scenesQuery.data?.total ?? video?.scene_count ?? 0;
  const allFrames = framesQuery.data?.items ?? [];
  const activeScene: SceneRecord | null =
    selectedSceneId ? scenes.find((s) => s.id === selectedSceneId) ?? null : null;
  const visibleFrames = activeScene
    ? allFrames.filter((f) => f.scene_id === activeScene.id)
    : allFrames;
  const totalFrames = framesQuery.data?.total ?? video?.extracted_frame_count ?? 0;

  const handleSelectScene = (scene: SceneRecord | null) => {
    setSelectedSceneId(scene ? scene.id : null);
    if (scene) {
      setSeekRequest((prev) => ({ time: scene.start_time_sec, seq: (prev?.seq ?? 0) + 1 }));
    }
  };

  const matchingDuplicates = video
    ? allVideos.filter(
        (candidate) =>
          candidate.id !== video.id && candidate.sha256_checksum === video.sha256_checksum,
      )
    : [];

  return (
    <div className="space-y-6">
      {/* Selector Row */}
      {allVideos.length > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0 flex-1 max-w-md">
            <SelectField
              ariaLabel="Select inspected video"
              value={activeId ?? ""}
              onValueChange={(val) => selectVideo(val || null)}
              options={allVideos.map((item) => ({
                value: item.id,
                label: `${item.display_name} (${item.role === "reference" ? "Reference" : "Draft"})`,
              }))}
            />
          </div>
          <Button variant="secondary" size="sm" onClick={() => setActiveSection("scanner")}>
            Check Another Video
          </Button>
        </div>
      ) : null}

      {videoDetailQuery.isError ? (
        <ErrorBanner
          title="Unable to load video details"
          message={(videoDetailQuery.error as IpcClientError).message}
          onRetry={() => void videoDetailQuery.refetch()}
        />
      ) : !video ? (
        <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-12 text-center">
          <Film className="mx-auto h-6 w-6 text-[var(--text-muted)]" aria-hidden="true" />
          <h2 className="mt-3 text-sm font-medium text-[var(--text-primary)]">
            No video selected
          </h2>
          <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-[var(--text-secondary)]">
            Inspect a local video in Video Scanner to preview playback, browse extracted keyframes,
            and review media fingerprints here.
          </p>
          <div className="mt-4">
            <Button size="sm" onClick={() => setActiveSection("scanner")}>
              Open Video Scanner
            </Button>
          </div>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
          {/* Primary Media Column: Preview + Keyframe Filmstrip + Technical Specs */}
          <div className="space-y-6 lg:col-span-2">
            <VideoPreviewPlayer
              video={video}
              seekRequest={seekRequest}
              activeProxyJob={proxyJobQuery.data ?? discoveredProxyJob ?? null}
              proxyPending={proxyMutation.isPending}
              proxyError={proxyError}
              onGenerateProxy={() => proxyMutation.mutate()}
              onCancelProxy={(jobId) => cancelMutation.mutate(jobId)}
            />

            <ComparisonTimeline
              durationSec={video.metadata?.duration_seconds ?? 0}
              matches={videoMatchesQuery.data?.matches ?? []}
              selectedSegmentId={focusedSegmentId}
              onSelectSegment={(matchId, seg) => {
                setFocusedMatchId(matchId);
                setFocusedSegmentId(seg.id);
                setSeekRequest((prev) => ({
                  time: seg.query_start_sec,
                  seq: (prev?.seq ?? 0) + 1,
                }));
              }}
            />

            <SceneTimeline
              video={video}
              scenes={scenes}
              detectorName={scenesQuery.data?.detector_name ?? null}
              totalDurationSec={
                scenesQuery.data?.duration_seconds ?? video.metadata?.duration_seconds ?? null
              }
              loading={scenesQuery.isLoading}
              error={scenesQuery.isError ? (scenesQuery.error as IpcClientError).message : null}
              selectedSceneId={selectedSceneId}
              onSelectScene={handleSelectScene}
              detector={sceneDetector}
              onDetectorChange={setSceneDetector}
              sensitivity={sceneSensitivity}
              onSensitivityChange={setSceneSensitivity}
              activeJob={extractJobQuery.data ?? discoveredExtractJob ?? null}
              detectPending={detectScenesMutation.isPending}
              actionError={sceneError}
              onDetectScenes={() => detectScenesMutation.mutate()}
              onCancelJob={(jobId) => cancelMutation.mutate(jobId)}
            />

            <FrameFilmstrip
              video={video}
              frames={visibleFrames}
              totalFrames={totalFrames}
              extractionMode={framesQuery.data?.extraction_mode ?? null}
              loading={framesQuery.isLoading}
              error={
                framesQuery.isError ? (framesQuery.error as IpcClientError).message : null
              }
              activeJob={extractJobQuery.data ?? discoveredExtractJob ?? null}
              selectedMode={selectedMode}
              onSelectedModeChange={setSelectedMode}
              onExtractFrames={() => extractMutation.mutate()}
              onCancelJob={(jobId) => cancelMutation.mutate(jobId)}
              onSeekToTime={(seconds) =>
                setSeekRequest((prev) => ({ time: seconds, seq: (prev?.seq ?? 0) + 1 }))
              }
              extractPending={extractMutation.isPending}
              actionError={extractError}
              activeScene={activeScene}
              onClearSceneFilter={() => setSelectedSceneId(null)}
            />

            <ReportExportPanel
              queryVideo={video}
              activeJob={extractJobQuery.data ?? discoveredExtractJob ?? null}
              onJobStarted={(jobId) => setTrackedExtractJobId(jobId)}
              onCancelJob={(jobId) => cancelMutation.mutate(jobId)}
            />

            <TemporalMatchesPanel
              queryVideo={video}
              activeJob={extractJobQuery.data ?? discoveredExtractJob ?? null}
              focusedMatchId={focusedMatchId}
              focusedSegmentId={focusedSegmentId}
              onJobStarted={(jobId) => setTrackedExtractJobId(jobId)}
              onCancelJob={(jobId) => cancelMutation.mutate(jobId)}
              onSeekToTime={(seconds) =>
                setSeekRequest((prev) => ({ time: seconds, seq: (prev?.seq ?? 0) + 1 }))
              }
              onOpenVideo={(targetVideoId) => selectVideo(targetVideoId)}
            />

            <VisualComparisonPanel
              queryVideo={video}
              allVideos={allVideos}
              onSeekToTime={(seconds) =>
                setSeekRequest((prev) => ({ time: seconds, seq: (prev?.seq ?? 0) + 1 }))
              }
              onOpenVideo={(targetVideoId) => selectVideo(targetVideoId)}
              onOpenModelSettings={() => setActiveSection("settings")}
            />

            <AudioMatchesPanel
              queryVideo={video}
              analyzePending={analyzeAudioMutation.isPending}
              onAnalyzeAudio={() =>
                analyzeAudioMutation.mutate(video.audio_fingerprint_count > 0)
              }
              onSeekToTime={(seconds) =>
                setSeekRequest((prev) => ({ time: seconds, seq: (prev?.seq ?? 0) + 1 }))
              }
              onOpenVideo={(targetVideoId) => selectVideo(targetVideoId)}
              onOpenAudioLibrary={() => {
                setLibraryTab("audio");
                setActiveSection("library");
              }}
            />

            <OnlineDiscoveryPanel
              queryVideo={video}
              frames={allFrames}
              onOpenPrivacySettings={() => {
                setSettingsTab("privacy");
                setActiveSection("settings");
              }}
            />

            <section className="space-y-6 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
                <div className="min-w-0">
                  <h2 className="text-base font-semibold tracking-tight text-[var(--text-primary)]">
                    {video.display_name}
                  </h2>
                  <div className="mt-1 flex items-center gap-2">
                    <span
                      className="font-mono-data truncate text-xs text-[var(--text-muted)]"
                      title={video.source_path}
                    >
                      {video.source_path}
                    </span>
                    <button
                      type="button"
                      aria-label="Copy file path"
                      onClick={() => void handleCopy("path", video.source_path)}
                      className="shrink-0 rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      {copiedField === "path" ? (
                        <Check className="h-3.5 w-3.5 text-[var(--status-ok)]" aria-hidden="true" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                    </button>
                  </div>
                </div>

                <span className="text-xs font-medium text-[var(--text-secondary)]">
                  {video.role === "reference" ? "Reference Clip" : "Draft Video"}
                </span>
              </div>

              <div className="space-y-5">
                <div>
                  <h3 className="text-xs font-semibold text-[var(--text-secondary)]">
                    Video Stream
                  </h3>
                  <dl className="mt-2.5 grid grid-cols-2 gap-x-6 gap-y-3 text-xs sm:grid-cols-4">
                    <SpecItem
                      label="Resolution"
                      value={
                        video.metadata?.width && video.metadata?.height
                          ? `${video.metadata.width} × ${video.metadata.height}`
                          : "—"
                      }
                    />
                    <SpecItem
                      label="Duration"
                      value={formatDuration(video.metadata?.duration_seconds)}
                    />
                    <SpecItem
                      label="Frame Rate"
                      value={video.metadata?.fps ? `${video.metadata.fps} fps` : "—"}
                    />
                    <SpecItem label="Codec" value={video.metadata?.video_codec ?? "—"} />
                  </dl>
                </div>

                <div className="border-t border-[var(--border-subtle)] pt-4">
                  <h3 className="text-xs font-semibold text-[var(--text-secondary)]">
                    Audio Stream
                  </h3>
                  <dl className="mt-2.5 grid grid-cols-2 gap-x-6 gap-y-3 text-xs sm:grid-cols-4">
                    <SpecItem
                      label="Track"
                      value={video.metadata?.has_audio ? "Present" : "No audio"}
                    />
                    <SpecItem label="Codec" value={video.metadata?.audio_codec ?? "—"} />
                    <SpecItem
                      label="Channels"
                      value={
                        video.metadata?.audio_channels != null
                          ? String(video.metadata.audio_channels)
                          : "—"
                      }
                    />
                    <SpecItem
                      label="Sample Rate"
                      value={
                        video.metadata?.audio_sample_rate
                          ? `${video.metadata.audio_sample_rate} Hz`
                          : "—"
                      }
                    />
                  </dl>
                </div>

                <div className="border-t border-[var(--border-subtle)] pt-4">
                  <h3 className="text-xs font-semibold text-[var(--text-secondary)]">
                    File &amp; Fingerprint
                  </h3>
                  <dl className="mt-2.5 grid grid-cols-2 gap-x-6 gap-y-3 text-xs sm:grid-cols-4">
                    <SpecItem label="File Size" value={formatBytes(video.file_size_bytes)} />
                    <SpecItem label="Bitrate" value={formatBitrate(video.metadata?.bitrate_bps)} />
                    <SpecItem label="Container" value={video.container_format ?? "—"} />
                    <SpecItem label="Checked" value={formatTimestamp(video.created_at)} />
                  </dl>

                  <div className="mt-4">
                    <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                      <span>File SHA-256</span>
                      <button
                        type="button"
                        onClick={() => void handleCopy("sha", video.sha256_checksum)}
                        className="inline-flex items-center gap-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        {copiedField === "sha" ? (
                          <>
                            <Check
                              className="h-3 w-3 text-[var(--status-ok)]"
                              aria-hidden="true"
                            />
                            Copied
                          </>
                        ) : (
                          <>
                            <Copy className="h-3 w-3" aria-hidden="true" />
                            Copy
                          </>
                        )}
                      </button>
                    </div>
                    <div className="font-mono-data mt-1.5 break-all rounded-md bg-[var(--bg-elevated)] px-3 py-2 text-xs text-[var(--text-primary)]">
                      {video.sha256_checksum}
                    </div>
                  </div>
                </div>

                {video.notes ? (
                  <div className="border-t border-[var(--border-subtle)] pt-4">
                    <h3 className="text-xs font-semibold text-[var(--text-secondary)]">Notes</h3>
                    <p className="mt-1.5 whitespace-pre-wrap text-xs leading-relaxed text-[var(--text-primary)]">
                      {video.notes}
                    </p>
                  </div>
                ) : null}
              </div>
            </section>
          </div>

          {/* Assessment & Boundary Column */}
          <aside className="space-y-4">
            <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                Verification Signals
              </h3>

              <div className="mt-3">
                {video.duplicate_count > 0 ? (
                  <StatusDot
                    tone="warn"
                    label={`Exact file match (${video.duplicate_count} ${
                      video.duplicate_count === 1 ? "clip" : "clips"
                    })`}
                  />
                ) : (
                  <StatusDot tone="neutral" label="Unique file — checksum check only" />
                )}
              </div>

              {matchingDuplicates.length > 0 ? (
                <div className="mt-3 border-t border-[var(--border-subtle)] pt-3">
                  <div className="text-xs font-medium text-[var(--text-secondary)]">
                    Matching Local Records
                  </div>
                  <ul className="mt-2 space-y-1.5 text-xs">
                    {matchingDuplicates.map((dup) => (
                      <li key={dup.id}>
                        <button
                          type="button"
                          onClick={() => selectVideo(dup.id)}
                          className="truncate text-left text-[var(--text-primary)] underline hover:opacity-80 cursor-pointer"
                        >
                          {dup.display_name} ({dup.role === "reference" ? "Reference" : "Draft"})
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              <dl className="mt-4 divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] text-xs">
                <div className="flex items-center justify-between py-2.5">
                  <dt className="text-[var(--text-secondary)]">Exact file checksum</dt>
                  <dd>
                    <StatusDot
                      tone={video.duplicate_count > 0 ? "warn" : "ok"}
                      label={video.duplicate_count > 0 ? "Match found" : "Checked"}
                    />
                  </dd>
                </div>
                <div className="flex items-center justify-between py-2.5">
                  <dt className="text-[var(--text-secondary)]">Detected scenes</dt>
                  <dd>
                    {totalScenes > 0 ? (
                      <StatusDot
                        tone="ok"
                        label={`${totalScenes} ${totalScenes === 1 ? "scene" : "scenes"}`}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">Not detected</span>
                    )}
                  </dd>
                </div>
                <div className="flex items-center justify-between py-2.5">
                  <dt className="text-[var(--text-secondary)]">Extracted keyframes</dt>
                  <dd>
                    {totalFrames > 0 ? (
                      <StatusDot
                        tone="ok"
                        label={`${totalFrames} ${totalFrames === 1 ? "frame" : "frames"}`}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">Not extracted</span>
                    )}
                  </dd>
                </div>
                <div className="flex items-center justify-between py-2.5">
                  <dt className="text-[var(--text-secondary)]">Perceptual hashes</dt>
                  <dd>
                    {video.fingerprint_count > 0 ? (
                      <StatusDot
                        tone="ok"
                        label={`${video.fingerprint_count} ${
                          video.fingerprint_count === 1 ? "frame" : "frames"
                        }`}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">Not computed</span>
                    )}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <dt className="text-[var(--text-secondary)]">Visual AI embeddings</dt>
                  <dd className="text-right">
                    {video.embedding_count > 0 ? (
                      <StatusDot
                        tone="ok"
                        label={`${video.embedding_count} ${
                          video.embedding_count === 1 ? "vector" : "vectors"
                        }`}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">Not generated</span>
                    )}
                  </dd>
                </div>
                {video.embedded_model_key ? (
                  <div className="flex items-center justify-between gap-2 py-2.5">
                    <dt className="text-[var(--text-secondary)]">Embedding model</dt>
                    <dd
                      className="font-mono-data truncate text-right text-[11px] text-[var(--text-primary)]"
                      title={video.embedded_model_key}
                    >
                      {video.embedded_model_key}
                    </dd>
                  </div>
                ) : null}
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <dt className="text-[var(--text-secondary)]">Audio fingerprinting</dt>
                  <dd className="text-right">
                    {!video.metadata?.has_audio ? (
                      <span className="text-[var(--text-muted)]">No audio stream</span>
                    ) : video.audio_fingerprint_count > 0 ? (
                      <StatusDot
                        tone="ok"
                        label={`${formatAudioAlgorithm(video.audio_algorithm)} (${video.audio_fingerprint_count})`}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">Not analyzed</span>
                    )}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <dt className="text-[var(--text-secondary)]">Matched segments</dt>
                  <dd className="text-right">
                    {video.matched_segment_count > 0 ? (
                      <StatusDot
                        tone="warn"
                        label={`${video.matched_segment_count} ${
                          video.matched_segment_count === 1 ? "segment" : "segments"
                        }`}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">None recorded</span>
                    )}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <dt className="text-[var(--text-secondary)]">External sources</dt>
                  <dd className="text-right">
                    {video.source_candidate_count > 0 ? (
                      <StatusDot
                        tone="info"
                        label={`${video.source_candidate_count} ${
                          video.source_candidate_count === 1 ? "candidate" : "candidates"
                        }`}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">Offline only</span>
                    )}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <dt className="text-[var(--text-secondary)]">Latest report</dt>
                  <dd className="text-right">
                    {video.latest_report_risk ? (
                      <StatusDot
                        tone={riskBadgeMeta(video.latest_report_risk).tone}
                        label={riskBadgeMeta(video.latest_report_risk).label}
                      />
                    ) : (
                      <span className="text-[var(--text-muted)]">Not generated</span>
                    )}
                  </dd>
                </div>
              </dl>

              {totalFrames > 0 || video.metadata?.has_audio ? (
                <div className="mt-4 space-y-2 border-t border-[var(--border-subtle)] pt-3">
                  {totalFrames > 0 ? (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      className="w-full"
                      disabled={
                        !getBridge().isDesktopRuntime() ||
                        embedMutation.isPending ||
                        Boolean(
                          activeExtractJobId &&
                            extractJobQuery.data &&
                            !TERMINAL_STATES.has(extractJobQuery.data.status),
                        )
                      }
                      onClick={() => embedMutation.mutate()}
                    >
                      {embedMutation.isPending ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      {video.embedding_count > 0 ? "Refresh Visual AI" : "Generate Visual AI"}
                    </Button>
                  ) : null}
                  {video.metadata?.has_audio ? (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      className="w-full"
                      disabled={
                        !getBridge().isDesktopRuntime() ||
                        analyzeAudioMutation.isPending ||
                        Boolean(
                          activeExtractJobId &&
                            extractJobQuery.data &&
                            !TERMINAL_STATES.has(extractJobQuery.data.status),
                        )
                      }
                      onClick={() =>
                        analyzeAudioMutation.mutate(video.audio_fingerprint_count > 0)
                      }
                    >
                      {analyzeAudioMutation.isPending ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <AudioWaveform className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      {video.audio_fingerprint_count > 0 ? "Refresh Audio" : "Analyze Audio"}
                    </Button>
                  ) : null}
                  {embedError ? (
                    <p role="alert" className="text-xs text-[var(--status-error)]">
                      {embedError}
                    </p>
                  ) : null}
                  {audioError ? (
                    <p role="alert" className="text-xs text-[var(--status-error)]">
                      {audioError}
                    </p>
                  ) : null}
                </div>
              ) : null}
            </section>

            {/* Concise Mandatory Legal Boundary */}
            <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs leading-relaxed text-[var(--text-secondary)]">
              <div className="flex items-center gap-2 font-medium text-[var(--text-primary)]">
                <ShieldAlert
                  className="h-3.5 w-3.5 text-[var(--status-warn-dot)]"
                  aria-hidden="true"
                />
                Scope &amp; Legal Boundary
              </div>
              <p className="mt-1.5">
                Kakapo VG compares footage strictly against your local library. It is not YouTube
                Content ID, Meta Rights Manager, or legal clearance — no match never confirms a
                video is copyright-free.
              </p>
            </section>
          </aside>
        </div>
      )}
    </div>
  );
}

function SpecItem({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[var(--text-muted)]">{label}</dt>
      <dd className="font-mono-data mt-0.5 text-[var(--text-primary)]">{value}</dd>
    </div>
  );
}
