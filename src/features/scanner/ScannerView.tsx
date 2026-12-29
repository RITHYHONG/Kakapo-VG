import { useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Film,
  FolderOpen,
  Layers,
  Loader2,
  StopCircle,
  X,
} from "lucide-react";
import { formatJobStatusLabel } from "@/components/layout/JobStatusBadge";
import { EXTRACTION_MODE_OPTIONS } from "@/components/media/FrameFilmstrip";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, SelectField, Textarea } from "@/components/ui/input";
import { ProgressBar, Switch } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { buildThumbnailUrl } from "@/lib/media-url";
import { cn, formatBitrate, formatBytes, formatDuration, shortHash } from "@/lib/utils";
import { ImportFormSchema } from "@/lib/validation";
import { useAppStore } from "@/stores/app-store";
import type {
  ExtractionMode,
  JobRecord,
  ProcessingProfile,
  VideoImportResult,
  VideoRole,
} from "@/types/ipc";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

interface QueuedImportResult {
  path: string;
  status: "pending" | "running" | "done" | "error";
  result?: VideoImportResult;
  extractionJob?: JobRecord | null;
  error?: string;
}

const PROFILE_OPTIONS = [
  { value: "eco", label: "Eco — Low memory usage" },
  { value: "balanced", label: "Balanced — Recommended" },
  { value: "performance", label: "Performance — Deeper sampling" },
];

export function ScannerView() {
  const queryClient = useQueryClient();
  const selectVideo = useAppStore((s) => s.selectVideo);
  const selectJob = useAppStore((s) => s.selectJob);
  const consumeDroppedPaths = useAppStore((s) => s.consumeDroppedPaths);
  const desktopRuntime = getBridge().isDesktopRuntime();

  const [role, setRole] = useState<VideoRole>("query");
  const [profile, setProfile] = useState<ProcessingProfile>("balanced");
  const [extractionMode, setExtractionMode] = useState<ExtractionMode>("scene");
  const [autoExtractFrames, setAutoExtractFrames] = useState(true);
  const [fullBatchInvestigation, setFullBatchInvestigation] = useState(false);
  const [batchCollectionScope, setBatchCollectionScope] = useState("all");
  const [batchJob, setBatchJob] = useState<JobRecord | null>(null);
  const [queuedPaths, setQueuedPaths] = useState<string[]>([]);
  const [manualPath, setManualPath] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [notes, setNotes] = useState("");
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [pathError, setPathError] = useState<string | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [results, setResults] = useState<QueuedImportResult[]>([]);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const addPaths = useCallback((incoming: string[]) => {
    const cleaned = incoming.map((p) => p.trim()).filter(Boolean);
    if (cleaned.length === 0) return;
    setPathError(null);
    setRunError(null);
    setQueuedPaths((prev) => Array.from(new Set([...prev, ...cleaned])));
  }, []);

  // Pick up files dropped globally onto another view
  useEffect(() => {
    const pending = consumeDroppedPaths();
    if (pending.length > 0) {
      addPaths(pending);
    }
  }, [consumeDroppedPaths, addPaths]);

  // Listen for native Tauri drag-and-drop events directly on Scanner
  useEffect(() => {
    let active = true;
    let unlisten: (() => void) | undefined;

    void getBridge()
      .subscribeFileDrop({
        onHoverChange: (hovered) => {
          if (active) setDragActive(hovered);
        },
        onDropPaths: (paths) => {
          if (!active) return;
          addPaths(paths);
        },
      })
      .then((fn) => {
        if (active) unlisten = fn;
        else fn();
      });

    return () => {
      active = false;
      unlisten?.();
    };
  }, [addPaths]);

  const collectionsQuery = useQuery({
    queryKey: ["collections"],
    queryFn: () => getBridge().listCollections(),
    retry: false,
  });

  // Poll active backend batch_analyze job if started from Scanner
  const batchActive = Boolean(batchJob && !TERMINAL_STATES.has(batchJob.status));
  useEffect(() => {
    if (!batchActive || !batchJob) return;
    let cancelled = false;
    const pollBatch = async () => {
      try {
        const latest = await getBridge().getJob(batchJob.id);
        if (cancelled) return;
        setBatchJob(latest);
        if (TERMINAL_STATES.has(latest.status)) {
          void queryClient.invalidateQueries({ queryKey: ["videos"] });
          void queryClient.invalidateQueries({ queryKey: ["video-matches"] });
          void queryClient.invalidateQueries({ queryKey: ["video-reports"] });
          void queryClient.invalidateQueries({ queryKey: ["reports"] });
          void queryClient.invalidateQueries({ queryKey: ["jobs"] });
          void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
          void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
        }
      } catch {
        // Retry on next interval
      }
    };
    const timer = window.setInterval(() => {
      void pollBatch();
    }, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [batchActive, batchJob, queryClient]);

  // Poll any active background frame-extraction jobs started from this Scanner session
  const hasActiveExtractions = results.some(
    (item) => item.extractionJob && !TERMINAL_STATES.has(item.extractionJob.status),
  );

  useEffect(() => {
    if (!hasActiveExtractions) return;
    let cancelled = false;

    const poll = async () => {
      const activeIds = results
        .map((item) => item.extractionJob)
        .filter((job): job is JobRecord => Boolean(job && !TERMINAL_STATES.has(job.status)))
        .map((job) => job.id);

      if (activeIds.length === 0) return;

      const fetched = await Promise.allSettled(activeIds.map((id) => getBridge().getJob(id)));
      if (cancelled) return;

      const byId = new Map<string, JobRecord>();
      let anyFinished = false;
      fetched.forEach((outcome) => {
        if (outcome.status === "fulfilled") {
          byId.set(outcome.value.id, outcome.value);
          if (TERMINAL_STATES.has(outcome.value.status)) {
            anyFinished = true;
          }
        }
      });

      if (byId.size > 0) {
        setResults((prev) =>
          prev.map((item) =>
            item.extractionJob && byId.has(item.extractionJob.id)
              ? { ...item, extractionJob: byId.get(item.extractionJob.id)! }
              : item,
          ),
        );
      }

      if (anyFinished) {
        void queryClient.invalidateQueries({ queryKey: ["videos"] });
        void queryClient.invalidateQueries({ queryKey: ["video-detail"] });
        void queryClient.invalidateQueries({ queryKey: ["video-frames"] });
        void queryClient.invalidateQueries({ queryKey: ["video-scenes"] });
        void queryClient.invalidateQueries({ queryKey: ["jobs"] });
        void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
        void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
      }
    };

    const timer = window.setInterval(() => {
      void poll();
    }, 1000);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [hasActiveExtractions, results, queryClient]);

  const handleChooseFiles = async () => {
    const picked = await getBridge().pickVideoFiles();
    if (picked.length > 0) {
      addPaths(picked);
    }
  };

  const handleAddManualPath = () => {
    const trimmed = manualPath.trim();
    if (!trimmed) return;
    const validation = ImportFormSchema.safeParse({
      source_path: trimmed,
      role,
      profile,
    });
    if (!validation.success) {
      setPathError(validation.error.issues[0]?.message ?? "Enter a valid local absolute path.");
      return;
    }
    addPaths([trimmed]);
    setManualPath("");
  };

  const handleRemoveQueued = (targetPath: string) => {
    setQueuedPaths((prev) => prev.filter((p) => p !== targetPath));
  };

  const handleCancelExtraction = async (jobId: string) => {
    try {
      const updated = await getBridge().cancelJob(jobId);
      setResults((prev) =>
        prev.map((item) =>
          item.extractionJob?.id === jobId ? { ...item, extractionJob: updated } : item,
        ),
      );
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    } catch (err) {
      setRunError(err instanceof IpcClientError ? err.message : String(err));
    }
  };

  const handleRunImport = async () => {
    const pathsToRun =
      queuedPaths.length > 0
        ? queuedPaths
        : manualPath.trim()
          ? [manualPath.trim()]
          : [];

    if (pathsToRun.length === 0) {
      setPathError("Select or drop at least one local video file first.");
      return;
    }

    for (const p of pathsToRun) {
      const check = ImportFormSchema.safeParse({
        source_path: p,
        role,
        profile,
        display_name: pathsToRun.length === 1 ? displayName || undefined : undefined,
        notes: notes || undefined,
      });
      if (!check.success) {
        setPathError(check.error.issues[0]?.message ?? "Invalid local file path.");
        return;
      }
    }

    setPathError(null);
    setRunError(null);
    setIsProcessing(true);

    const initial: QueuedImportResult[] = pathsToRun.map((p) => ({
      path: p,
      status: "pending",
    }));
    setResults(initial);

    const updated = [...initial];
    const runFullBatch = role === "query" && fullBatchInvestigation;
    const importedIdsForBatch: string[] = [];

    for (let i = 0; i < pathsToRun.length; i += 1) {
      const currentPath = pathsToRun[i];
      updated[i] = { ...updated[i], status: "running" };
      setResults([...updated]);

      try {
        const res = await getBridge().importVideo({
          source_path: currentPath,
          role,
          profile,
          display_name:
            pathsToRun.length === 1 && displayName.trim() ? displayName.trim() : undefined,
          notes: notes.trim() || undefined,
        });

        let extractionJob: JobRecord | null = null;
        if (runFullBatch) {
          importedIdsForBatch.push(res.video.id);
        } else if (autoExtractFrames) {
          try {
            extractionJob = await getBridge().extractVideoFrames({
              video_id: res.video.id,
              extraction_mode: extractionMode,
              profile,
            });
          } catch {
            // Keep metadata import successful even if background extraction could not enqueue
            extractionJob = null;
          }
        }

        updated[i] = { path: currentPath, status: "done", result: res, extractionJob };
      } catch (err) {
        const normalized = err instanceof IpcClientError ? err.message : String(err);
        updated[i] = { path: currentPath, status: "error", error: normalized };
        if (pathsToRun.length === 1) {
          setRunError(normalized);
        }
      }
      setResults([...updated]);
    }

    if (runFullBatch && importedIdsForBatch.length > 0) {
      try {
        const started = await getBridge().startBatchScan({
          video_ids: importedIdsForBatch,
          extraction_mode: extractionMode,
          profile,
          collection_id: batchCollectionScope === "all" ? undefined : batchCollectionScope,
          include_audio: true,
          generate_report: true,
          include_pdf: true,
        });
        setBatchJob(started);
      } catch (err) {
        setRunError(err instanceof IpcClientError ? err.message : String(err));
      }
    }

    setIsProcessing(false);
    setQueuedPaths([]);
    setManualPath("");
    setDisplayName("");
    setNotes("");
    void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    void queryClient.invalidateQueries({ queryKey: ["videos"] });
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
  };

  const handleCopyHash = async (videoId: string, checksum: string) => {
    try {
      await navigator.clipboard.writeText(checksum);
      setCopiedId(videoId);
      setTimeout(() => setCopiedId(null), 1800);
    } catch {
      // Ignore clipboard unavailability in headless environments.
    }
  };

  const latestCompleted = [...results].reverse().find((r) => r.status === "done" && r.result);
  const latestThumbUrl =
    latestCompleted?.result?.video.has_thumbnail
      ? buildThumbnailUrl(
          latestCompleted.result.video.id,
          desktopRuntime,
          latestCompleted.result.video.updated_at,
        )
      : null;

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      {/* Intent Selector (Calm Segmented Switch) */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div
          role="group"
          aria-label="Import purpose"
          className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1 select-none"
        >
          <button
            type="button"
            aria-pressed={role === "query"}
            onClick={() => setRole("query")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
              role === "query"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            Check Draft Video
          </button>
          <button
            type="button"
            aria-pressed={role === "reference"}
            onClick={() => setRole("reference")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
              role === "reference"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            Add to Reference Library
          </button>
        </div>

        <span className="text-xs text-[var(--text-muted)]">
          Files stay on your computer and are never modified.
        </span>
      </div>

      {/* Drop-First Stage */}
      <section
        aria-label="Local video drop zone"
        className={cn(
          "flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-12 text-center transition-colors duration-150",
          dragActive
            ? "border-[var(--text-primary)] bg-[var(--bg-elevated)]"
            : "border-[var(--border-strong)] bg-[var(--bg-surface)]",
        )}
      >
        <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--bg-elevated)] text-[var(--text-secondary)]">
          <Film className="h-5 w-5" aria-hidden="true" />
        </div>
        <h2 className="mt-4 text-sm font-semibold text-[var(--text-primary)]">
          {role === "query"
            ? "Drop one or more videos to inspect locally"
            : "Drop reference clips to add to your local library"}
        </h2>
        <p className="mt-1 text-xs text-[var(--text-muted)]">
          MP4, MOV, AVI, MKV, or WebM · Processed completely offline
        </p>

        <div className="mt-5 flex items-center gap-2.5">
          <Button type="button" variant="secondary" onClick={() => void handleChooseFiles()}>
            <FolderOpen className="h-4 w-4" aria-hidden="true" />
            Choose Files
          </Button>
          {queuedPaths.length > 0 ? (
            <Button type="button" disabled={isProcessing} onClick={() => void handleRunImport()}>
              {isProcessing ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  Inspecting…
                </>
              ) : role === "query" ? (
                `Inspect ${queuedPaths.length} ${queuedPaths.length === 1 ? "Video" : "Videos"}`
              ) : (
                `Add ${queuedPaths.length} to Library`
              )}
            </Button>
          ) : null}
        </div>
      </section>

      {/* Queued Multi-File List */}
      {queuedPaths.length > 0 ? (
        <section
          aria-label="Selected files"
          className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]"
        >
          <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-2.5 text-xs">
            <span className="font-medium text-[var(--text-secondary)]">
              Ready to inspect ({queuedPaths.length})
            </span>
            <button
              type="button"
              onClick={() => setQueuedPaths([])}
              className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              Clear list
            </button>
          </div>
          <ul className="divide-y divide-[var(--border-subtle)]">
            {queuedPaths.map((filePath) => (
              <li
                key={filePath}
                className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs"
              >
                <span
                  className="font-mono-data truncate text-[var(--text-primary)]"
                  title={filePath}
                >
                  {filePath}
                </span>
                <button
                  type="button"
                  aria-label={`Remove ${filePath} from queue`}
                  onClick={() => handleRemoveQueued(filePath)}
                  className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {/* Progressive Disclosure: Options & Manual Path */}
      <div className="border-t border-[var(--border-subtle)] pt-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            aria-expanded={optionsOpen}
            onClick={() => setOptionsOpen((open) => !open)}
            className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer select-none"
          >
            {optionsOpen ? (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Options &amp; manual file path
          </button>

          <span className="text-xs text-[var(--text-muted)]">
            {profile.charAt(0).toUpperCase() + profile.slice(1)} profile ·{" "}
            {autoExtractFrames
              ? extractionMode === "scene"
                ? "Scene-based sampling"
                : `${extractionMode.replace("_", " ")} frame sampling`
              : "Metadata only"}
          </span>
        </div>

        {optionsOpen ? (
          <div className="mt-4 space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
            <div>
              <label
                htmlFor="scanner-manual-path"
                className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Local File Path
              </label>
              <div className="flex gap-2">
                <Input
                  id="scanner-manual-path"
                  placeholder="/Users/name/Movies/video.mp4"
                  className="font-mono-data text-xs"
                  value={manualPath}
                  onChange={(e) => {
                    setManualPath(e.target.value);
                    setPathError(null);
                  }}
                />
                <Button type="button" variant="secondary" onClick={handleAddManualPath}>
                  Add
                </Button>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label
                  id="scanner-profile-label"
                  htmlFor="scanner-profile"
                  className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                >
                  Processing Profile
                </label>
                <SelectField
                  id="scanner-profile"
                  ariaLabelledBy="scanner-profile-label"
                  value={profile}
                  onValueChange={(v) => setProfile(v as ProcessingProfile)}
                  options={PROFILE_OPTIONS}
                />
              </div>

              <div>
                <label
                  id="scanner-extraction-mode-label"
                  htmlFor="scanner-extraction-mode"
                  className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                >
                  Frame Extraction Mode
                </label>
                <SelectField
                  id="scanner-extraction-mode"
                  ariaLabelledBy="scanner-extraction-mode-label"
                  value={extractionMode}
                  onValueChange={(v) => setExtractionMode(v as ExtractionMode)}
                  options={EXTRACTION_MODE_OPTIONS}
                />
              </div>
            </div>

            <div className="flex items-center justify-between gap-4 border-y border-[var(--border-subtle)] py-3">
              <div>
                <div className="text-xs font-medium text-[var(--text-primary)]">
                  Extract keyframes automatically
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  Runs offline in the background after metadata and thumbnail extraction.
                </div>
              </div>
              <Switch
                checked={autoExtractFrames}
                onCheckedChange={setAutoExtractFrames}
                aria-label="Extract keyframes automatically"
              />
            </div>

            {role === "query" ? (
              <div className="space-y-3 border-b border-[var(--border-subtle)] pb-3">
                <div className="flex items-center justify-between gap-4">
                  <div>
                    <div className="text-xs font-medium text-[var(--text-primary)]">
                      Full investigation batch scan (Match + PDF Report)
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                      Runs scenes, visual embeddings, audio analysis, temporal matching, and PDF
                      report generation sequentially for every queued video.
                    </div>
                  </div>
                  <Switch
                    checked={fullBatchInvestigation}
                    onCheckedChange={setFullBatchInvestigation}
                    aria-label="Full investigation batch scan"
                  />
                </div>

                {fullBatchInvestigation ? (
                  <div className="max-w-xs">
                    <label
                      id="scanner-batch-col-label"
                      htmlFor="scanner-batch-col"
                      className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                    >
                      Reference Collection Scope
                    </label>
                    <SelectField
                      id="scanner-batch-col"
                      ariaLabelledBy="scanner-batch-col-label"
                      value={batchCollectionScope}
                      onValueChange={setBatchCollectionScope}
                      options={[
                        { value: "all", label: "All Local References" },
                        ...(collectionsQuery.data?.items ?? []).map((c) => ({
                          value: c.id,
                          label: c.name,
                        })),
                      ]}
                    />
                  </div>
                ) : null}
              </div>
            ) : null}

            <div>
              <label
                htmlFor="scanner-display-name"
                className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Custom Label (single file)
              </label>
              <Input
                id="scanner-display-name"
                placeholder="Defaults to original filename"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
              />
            </div>

            <div>
              <label
                htmlFor="scanner-notes"
                className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Notes (optional)
              </label>
              <Textarea
                id="scanner-notes"
                placeholder="Record project context, source origin, or licensing notes..."
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </div>

            {manualPath.trim() && queuedPaths.length === 0 ? (
              <div className="flex justify-end">
                <Button
                  type="button"
                  size="sm"
                  disabled={isProcessing}
                  onClick={() => void handleRunImport()}
                >
                  {role === "query" ? "Inspect Video" : "Add to Library"}
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      {pathError ? (
        <p role="alert" className="text-xs text-[var(--status-error)]">
          {pathError}
        </p>
      ) : null}

      {runError ? <ErrorBanner title="Inspection failed" message={runError} /> : null}

      {/* Batch Status & Latest Result Summary */}
      <div aria-live="polite" className="space-y-4">
        {batchJob ? (
          <section className="space-y-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex items-center gap-2">
                {batchActive ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--text-secondary)]" aria-hidden="true" />
                ) : (
                  <Layers className="h-3.5 w-3.5 text-[var(--text-secondary)]" aria-hidden="true" />
                )}
                <span className="font-semibold text-[var(--text-primary)]">
                  Full Investigation Batch Scan — {formatJobStatusLabel(batchJob.status)}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span className="font-mono-data text-[var(--text-secondary)]">
                  {Math.round(batchJob.progress_percent)}%
                </span>
                {batchActive ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="h-6 px-2 text-xs"
                    onClick={() => void handleCancelExtraction(batchJob.id)}
                  >
                    <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                    Cancel
                  </Button>
                ) : null}
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="h-6 px-2.5 text-xs"
                  onClick={() => selectJob(batchJob.id, true)}
                >
                  View in History
                  <ArrowRight className="h-3 w-3" aria-hidden="true" />
                </Button>
              </div>
            </div>
            {batchJob.current_step_message ? (
              <p className="text-xs text-[var(--text-secondary)]">
                {batchJob.current_step_message}
              </p>
            ) : null}
            <ProgressBar value={batchJob.progress_percent} />
          </section>
        ) : null}

        {results.length > 1 ? (
          <section className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
            <div className="border-b border-[var(--border-subtle)] px-4 py-2.5 text-xs font-medium text-[var(--text-secondary)]">
              Batch Results ({results.filter((r) => r.status === "done").length}/{results.length})
            </div>
            <ul className="divide-y divide-[var(--border-subtle)]">
              {results.map((item) => {
                const extJob = item.extractionJob;
                const extActive = Boolean(extJob && !TERMINAL_STATES.has(extJob.status));
                return (
                  <li
                    key={item.path}
                    className="flex flex-wrap items-center justify-between gap-4 px-4 py-2.5 text-xs"
                  >
                    <span className="truncate font-medium text-[var(--text-primary)]">
                      {item.result?.video.display_name ?? item.path}
                    </span>
                    <div className="flex items-center gap-3">
                      {extActive && extJob ? (
                        <>
                          <span className="font-mono-data text-[var(--text-muted)]">
                            Sampling {Math.round(extJob.progress_percent)}%
                          </span>
                          <button
                            type="button"
                            onClick={() => void handleCancelExtraction(extJob.id)}
                            className="text-[var(--status-error)] hover:underline cursor-pointer"
                          >
                            Cancel
                          </button>
                        </>
                      ) : null}

                      {item.status === "done" && item.result ? (
                        <button
                          type="button"
                          onClick={() => selectVideo(item.result!.video.id, true)}
                          className="text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:underline cursor-pointer"
                        >
                          Inspect
                        </button>
                      ) : item.status === "error" ? (
                        <StatusDot tone="error" label={item.error ?? "Failed"} />
                      ) : (
                        <StatusDot
                          tone={item.status === "running" ? "info" : "neutral"}
                          label={item.status === "running" ? "Inspecting…" : "Queued"}
                        />
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        ) : null}

        {latestCompleted?.result ? (
          <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="flex min-w-0 flex-1 items-start gap-3.5">
                {latestThumbUrl ? (
                  <img
                    src={latestThumbUrl}
                    alt={`Poster for ${latestCompleted.result.video.display_name}`}
                    className="h-14 w-24 shrink-0 rounded border border-[var(--border-subtle)] bg-black object-cover"
                  />
                ) : null}
                <div className="min-w-0">
                  <h3 className="truncate text-sm font-semibold text-[var(--text-primary)]">
                    {latestCompleted.result.video.display_name}
                  </h3>
                  <p className="font-mono-data mt-0.5 text-xs text-[var(--text-muted)] break-all">
                    {latestCompleted.result.video.source_path}
                  </p>
                </div>
              </div>
              <StatusDot
                tone={
                  latestCompleted.result.exact_duplicate_of_video_ids.length > 0
                    ? "warn"
                    : "neutral"
                }
                label={
                  latestCompleted.result.exact_duplicate_of_video_ids.length > 0
                    ? `Exact match (${latestCompleted.result.exact_duplicate_of_video_ids.length})`
                    : "Unique file (checksum only)"
                }
              />
            </div>

            {/* Live Background Keyframe Extraction Progress */}
            {latestCompleted.extractionJob ? (
              <div className="mt-4 space-y-2 rounded-md bg-[var(--bg-elevated)] px-3.5 py-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[var(--text-primary)]">
                    {latestCompleted.extractionJob.current_step_message ??
                      "Sampling keyframes offline…"}
                  </span>
                  <div className="flex items-center gap-3">
                    <span className="font-mono-data text-[var(--text-secondary)]">
                      {Math.round(latestCompleted.extractionJob.progress_percent)}%
                    </span>
                    {!TERMINAL_STATES.has(latestCompleted.extractionJob.status) ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => void handleCancelExtraction(latestCompleted.extractionJob!.id)}
                        className="h-6 px-2 text-xs text-[var(--status-error)]"
                      >
                        <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                        Cancel
                      </Button>
                    ) : null}
                  </div>
                </div>
                <ProgressBar
                  value={latestCompleted.extractionJob.progress_percent}
                  label={`Keyframe extraction progress for ${latestCompleted.result.video.display_name}`}
                />
              </div>
            ) : null}

            {latestCompleted.result.exact_duplicate_of_video_ids.length > 0 ? (
              <div className="mt-3 flex flex-wrap items-center gap-2 rounded-md bg-[var(--status-warn-bg)] px-3 py-2 text-xs text-[var(--status-warn)]">
                <span>Matches existing local record:</span>
                {latestCompleted.result.exact_duplicate_of_video_ids.map((dupId, idx) => (
                  <button
                    key={dupId}
                    type="button"
                    onClick={() => selectVideo(dupId, true)}
                    className="underline hover:opacity-80 cursor-pointer"
                  >
                    Record #{idx + 1}
                  </button>
                ))}
              </div>
            ) : null}

            <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-2.5 border-t border-[var(--border-subtle)] pt-4 text-xs sm:grid-cols-4">
              <MetaPair
                label="Resolution"
                value={
                  latestCompleted.result.video.metadata?.width &&
                  latestCompleted.result.video.metadata?.height
                    ? `${latestCompleted.result.video.metadata.width}×${latestCompleted.result.video.metadata.height}`
                    : "—"
                }
              />
              <MetaPair
                label="Duration"
                value={formatDuration(latestCompleted.result.video.metadata?.duration_seconds)}
              />
              <MetaPair
                label="Codec"
                value={latestCompleted.result.video.metadata?.video_codec ?? "—"}
              />
              <MetaPair
                label="Bitrate · Size"
                value={`${formatBitrate(latestCompleted.result.video.metadata?.bitrate_bps)} · ${formatBytes(
                  latestCompleted.result.video.file_size_bytes,
                )}`}
              />
            </dl>

            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-subtle)] pt-3">
              <button
                type="button"
                onClick={() =>
                  void handleCopyHash(
                    latestCompleted.result!.video.id,
                    latestCompleted.result!.video.sha256_checksum,
                  )
                }
                className="font-mono-data inline-flex items-center gap-1.5 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                {copiedId === latestCompleted.result.video.id ? (
                  <Check className="h-3.5 w-3.5 text-[var(--status-ok)]" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                SHA-256: {shortHash(latestCompleted.result.video.sha256_checksum)}
              </button>

              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => selectVideo(latestCompleted.result!.video.id, true)}
              >
                Inspect Details
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </div>
          </section>
        ) : null}
      </div>
    </div>
  );
}

function MetaPair({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[var(--text-muted)]">{label}</dt>
      <dd className="font-mono-data mt-0.5 text-[var(--text-primary)]">{value}</dd>
    </div>
  );
}
