import { useCallback, useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Film,
  FolderOpen,
  Loader2,
  X,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, SelectField, Textarea } from "@/components/ui/input";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { cn, formatBitrate, formatBytes, formatDuration, shortHash } from "@/lib/utils";
import { ImportFormSchema } from "@/lib/validation";
import { useAppStore } from "@/stores/app-store";
import type { ProcessingProfile, VideoImportResult, VideoRole } from "@/types/ipc";

interface QueuedImportResult {
  path: string;
  status: "pending" | "running" | "done" | "error";
  result?: VideoImportResult;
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
  const consumeDroppedPaths = useAppStore((s) => s.consumeDroppedPaths);

  const [role, setRole] = useState<VideoRole>("query");
  const [profile, setProfile] = useState<ProcessingProfile>("balanced");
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
    for (let i = 0; i < pathsToRun.length; i += 1) {
      const currentPath = pathsToRun[i];
      updated[i] = { ...updated[i], status: "running" };
      setResults([...updated]);

      try {
        const res = await getBridge().importVideo({
          source_path: currentPath,
          role,
          profile,
          display_name: pathsToRun.length === 1 && displayName.trim() ? displayName.trim() : undefined,
          notes: notes.trim() || undefined,
        });
        updated[i] = { path: currentPath, status: "done", result: res };
      } catch (err) {
        const normalized = err instanceof IpcClientError ? err.message : String(err);
        updated[i] = { path: currentPath, status: "error", error: normalized };
        if (pathsToRun.length === 1) {
          setRunError(normalized);
        }
      }
      setResults([...updated]);
    }

    setIsProcessing(false);
    setQueuedPaths([]);
    setManualPath("");
    setDisplayName("");
    setNotes("");
    void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    void queryClient.invalidateQueries({ queryKey: ["videos"] });
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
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
                <span className="font-mono-data truncate text-[var(--text-primary)]" title={filePath}>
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
                <Button type="button" size="sm" disabled={isProcessing} onClick={() => void handleRunImport()}>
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
        {results.length > 1 ? (
          <section className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
            <div className="border-b border-[var(--border-subtle)] px-4 py-2.5 text-xs font-medium text-[var(--text-secondary)]">
              Batch Results ({results.filter((r) => r.status === "done").length}/{results.length})
            </div>
            <ul className="divide-y divide-[var(--border-subtle)]">
              {results.map((item) => (
                <li
                  key={item.path}
                  className="flex items-center justify-between gap-4 px-4 py-2.5 text-xs"
                >
                  <span className="truncate font-medium text-[var(--text-primary)]">
                    {item.result?.video.display_name ?? item.path}
                  </span>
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
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {latestCompleted?.result ? (
          <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                  {latestCompleted.result.video.display_name}
                </h3>
                <p className="font-mono-data mt-0.5 text-xs text-[var(--text-muted)] break-all">
                  {latestCompleted.result.video.source_path}
                </p>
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
