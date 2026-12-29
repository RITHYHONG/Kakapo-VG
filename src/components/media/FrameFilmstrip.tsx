import { useEffect, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Film,
  FolderOpen,
  Images,
  Loader2,
  Maximize2,
  StopCircle,
  X,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { Dialog, DialogContent, ProgressBar } from "@/components/ui/primitives";
import { getBridge } from "@/lib/ipc-client";
import { buildFrameImageUrl } from "@/lib/media-url";
import { cn, formatPreciseTimecode, shortHash } from "@/lib/utils";
import type {
  ExtractedFrame,
  ExtractionMode,
  JobRecord,
  SceneRecord,
  VideoRecord,
} from "@/types/ipc";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

export const EXTRACTION_MODE_OPTIONS = [
  { value: "scene", label: "Scene-Based (Recommended)" },
  { value: "adaptive", label: "Adaptive" },
  { value: "fixed", label: "Fixed Interval" },
  { value: "high_accuracy", label: "High Accuracy" },
];

function formatModeLabel(mode: string | null | undefined): string {
  switch (mode) {
    case "adaptive":
      return "Adaptive";
    case "fixed":
      return "Fixed interval";
    case "high_accuracy":
      return "High accuracy";
    case "scene":
      return "Scene-based";
    default:
      return mode ?? "";
  }
}

interface FrameFilmstripProps {
  video: VideoRecord;
  frames: ExtractedFrame[];
  totalFrames: number;
  extractionMode: string | null;
  loading: boolean;
  error: string | null;
  activeJob: JobRecord | null;
  selectedMode: ExtractionMode;
  onSelectedModeChange: (mode: ExtractionMode) => void;
  onExtractFrames: () => void;
  onCancelJob: (jobId: string) => void;
  onSeekToTime?: (seconds: number) => void;
  extractPending: boolean;
  actionError?: string | null;
  activeScene?: SceneRecord | null;
  onClearSceneFilter?: () => void;
}

export function FrameFilmstrip({
  video,
  frames,
  totalFrames,
  extractionMode,
  loading,
  error,
  activeJob,
  selectedMode,
  onSelectedModeChange,
  onExtractFrames,
  onCancelJob,
  onSeekToTime,
  extractPending,
  actionError = null,
  activeScene = null,
  onClearSceneFilter,
}: FrameFilmstripProps) {
  const desktopRuntime = getBridge().isDesktopRuntime();
  const [selectedFrameId, setSelectedFrameId] = useState<string | null>(null);
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);
  const [revealError, setRevealError] = useState<string | null>(null);
  const [failedFrameIds, setFailedFrameIds] = useState<Record<string, boolean>>({});

  // Reset frame selection when switching videos
  useEffect(() => {
    setSelectedFrameId(null);
    setLightboxIndex(null);
    setFailedFrameIds({});
  }, [video.id]);

  // Arrow-key navigation inside the frame lightbox
  useEffect(() => {
    if (lightboxIndex === null) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "ArrowRight") {
        event.preventDefault();
        setLightboxIndex((prev) =>
          prev === null ? null : Math.min(frames.length - 1, prev + 1),
        );
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        setLightboxIndex((prev) => (prev === null ? null : Math.max(0, prev - 1)));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightboxIndex, frames.length]);

  const isExtracting = Boolean(activeJob && !TERMINAL_STATES.has(activeJob.status));
  const lightboxFrame = lightboxIndex !== null ? frames[lightboxIndex] ?? null : null;

  const handleSelectFrame = (frame: ExtractedFrame) => {
    setSelectedFrameId(frame.id);
    onSeekToTime?.(frame.timestamp_sec);
  };

  return (
    <section
      aria-labelledby="filmstrip-heading"
      className="space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 id="filmstrip-heading" className="text-sm font-semibold text-[var(--text-primary)]">
            Extracted Keyframes
          </h3>
          <p className="mt-0.5 text-xs text-[var(--text-muted)]">
            {totalFrames > 0
              ? `${totalFrames} ${totalFrames === 1 ? "frame" : "frames"}${
                  extractionMode ? ` · ${formatModeLabel(extractionMode)}` : ""
                } · Click any frame to jump the preview`
              : "Extract keyframes offline to inspect frames across the timeline."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="w-64">
            <SelectField
              ariaLabel="Keyframe extraction mode"
              value={selectedMode}
              onValueChange={(val) => onSelectedModeChange(val as ExtractionMode)}
              options={EXTRACTION_MODE_OPTIONS}
            />
          </div>

          {isExtracting && activeJob ? (
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={() => onCancelJob(activeJob.id)}
            >
              <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
              Cancel
            </Button>
          ) : (
            <Button
              type="button"
              variant={totalFrames > 0 ? "secondary" : "default"}
              size="sm"
              disabled={!desktopRuntime || extractPending}
              onClick={onExtractFrames}
            >
              {extractPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Images className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {totalFrames > 0 ? "Re-extract" : "Extract Frames"}
            </Button>
          )}
        </div>
      </div>

      {isExtracting && activeJob ? (
        <div className="space-y-1.5 rounded-md bg-[var(--bg-elevated)] px-3.5 py-3">
          <div className="flex items-center justify-between gap-3 text-xs">
            <span className="flex items-center gap-2 text-[var(--text-primary)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              {activeJob.current_step_message ?? "Sampling keyframes locally…"}
            </span>
            <span className="font-mono-data text-[var(--text-secondary)]">
              {Math.round(activeJob.progress_percent)}%
            </span>
          </div>
          <ProgressBar
            value={activeJob.progress_percent}
            label={`Keyframe extraction progress for ${video.display_name}`}
          />
        </div>
      ) : null}

      {actionError ? <ErrorBanner title="Extraction failed" message={actionError} /> : null}
      {error ? <ErrorBanner title="Unable to load keyframes" message={error} /> : null}

      {activeScene ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-[var(--bg-elevated)] px-3 py-2 text-xs">
          <span className="font-mono-data text-[var(--text-primary)]">
            Showing Scene #{activeScene.scene_index + 1} (
            {formatPreciseTimecode(activeScene.start_time_sec)} –{" "}
            {formatPreciseTimecode(activeScene.end_time_sec)}) · {frames.length}{" "}
            {frames.length === 1 ? "frame" : "frames"}
          </span>
          {onClearSceneFilter ? (
            <button
              type="button"
              onClick={onClearSceneFilter}
              className="inline-flex items-center gap-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:underline cursor-pointer"
            >
              <X className="h-3 w-3" aria-hidden="true" />
              Show all frames
            </button>
          ) : null}
        </div>
      ) : null}

      {loading ? (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div
              key={idx}
              className="aspect-video animate-pulse rounded-md bg-[var(--bg-elevated)]"
            />
          ))}
        </div>
      ) : frames.length === 0 ? (
        <div className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-8 text-center">
          <Film className="mx-auto h-5 w-5 text-[var(--text-muted)]" aria-hidden="true" />
          <p className="mt-2 text-xs text-[var(--text-secondary)]">
            No keyframes saved for this video yet.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
          {frames.map((frame, index) => {
            const imgUrl = buildFrameImageUrl(frame.id, desktopRuntime);
            const isSelected = selectedFrameId === frame.id;
            return (
              <div
                key={frame.id}
                className={cn(
                  "group relative overflow-hidden rounded-md border bg-[var(--bg-elevated)] transition-colors",
                  isSelected
                    ? "border-[var(--text-primary)]"
                    : "border-[var(--border-subtle)] hover:border-[var(--border-strong)]",
                )}
              >
                <button
                  type="button"
                  onClick={() => handleSelectFrame(frame)}
                  onDoubleClick={() => setLightboxIndex(index)}
                  className="block w-full text-left cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)]"
                >
                  <div className="relative aspect-video w-full overflow-hidden bg-black text-zinc-300">
                    {imgUrl && !failedFrameIds[frame.id] ? (
                      <img
                        src={imgUrl}
                        alt={`Frame ${frame.frame_index + 1} at ${formatPreciseTimecode(
                          frame.timestamp_sec,
                        )}`}
                        loading="lazy"
                        decoding="async"
                        onError={() =>
                          setFailedFrameIds((prev) =>
                            prev[frame.id] ? prev : { ...prev, [frame.id]: true },
                          )
                        }
                        className="h-full w-full object-cover text-xs text-zinc-300"
                      />
                    ) : (
                      <div className="flex h-full w-full flex-col items-center justify-center gap-1 text-[11px] font-mono-data text-zinc-300">
                        <Film className="h-4 w-4 text-zinc-400" aria-hidden="true" />
                        <span>#{frame.frame_index + 1}</span>
                      </div>
                    )}
                  </div>
                  <div className="flex items-center justify-between px-2.5 py-1.5 text-[11px]">
                    <span className="font-mono-data font-medium text-[var(--text-primary)]">
                      {formatPreciseTimecode(frame.timestamp_sec)}
                    </span>
                    <span className="font-mono-data text-[var(--text-muted)]">
                      #{frame.frame_index + 1}
                    </span>
                  </div>
                </button>

                <button
                  type="button"
                  aria-label={`Inspect frame ${frame.frame_index + 1} full size`}
                  onClick={() => setLightboxIndex(index)}
                  className="absolute right-1.5 top-1.5 rounded bg-black/75 p-1 text-white opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 cursor-pointer"
                >
                  <Maximize2 className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
            );
          })}
        </div>
      )}

      {totalFrames > frames.length ? (
        <p className="text-xs text-[var(--text-muted)]">
          Showing first {frames.length} of {totalFrames} extracted keyframes.
        </p>
      ) : null}

      {/* Full-Resolution Keyframe Lightbox */}
      <Dialog
        open={lightboxFrame !== null}
        onOpenChange={(open) => !open && setLightboxIndex(null)}
      >
        <DialogContent
          title={
            lightboxFrame
              ? `Keyframe #${lightboxFrame.frame_index + 1} · ${formatPreciseTimecode(
                  lightboxFrame.timestamp_sec,
                )}`
              : "Keyframe"
          }
          description={
            lightboxFrame
              ? `${lightboxFrame.width} × ${lightboxFrame.height} · ${formatModeLabel(
                  lightboxFrame.extraction_mode,
                )}`
              : undefined
          }
        >
          {lightboxFrame ? (
            <div className="space-y-4">
              <div className="aspect-video w-full overflow-hidden rounded-md bg-black text-zinc-300">
                {buildFrameImageUrl(lightboxFrame.id, desktopRuntime) &&
                !failedFrameIds[lightboxFrame.id] ? (
                  <img
                    src={buildFrameImageUrl(lightboxFrame.id, desktopRuntime)!}
                    alt={`Keyframe ${lightboxFrame.frame_index + 1}`}
                    onError={() =>
                      setFailedFrameIds((prev) =>
                        prev[lightboxFrame.id] ? prev : { ...prev, [lightboxFrame.id]: true },
                      )
                    }
                    className="h-full w-full object-contain text-xs text-zinc-300"
                  />
                ) : (
                  <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 text-xs text-zinc-300">
                    <Film className="h-5 w-5 text-zinc-400" aria-hidden="true" />
                    <span>
                      {desktopRuntime
                        ? "Keyframe preview image unavailable"
                        : "Desktop app required to load local frame image"}
                    </span>
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
                <span className="font-mono-data text-[var(--text-muted)]">
                  SHA-256: {shortHash(lightboxFrame.sha256_checksum)}
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={!desktopRuntime}
                    onClick={() => {
                      setRevealError(null);
                      void getBridge()
                        .revealFrameInFolder(lightboxFrame.id)
                        .catch((err) => setRevealError(String(err)));
                    }}
                  >
                    <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    Reveal in Folder
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={lightboxIndex === null || lightboxIndex <= 0}
                    onClick={() =>
                      setLightboxIndex((prev) => (prev === null ? null : Math.max(0, prev - 1)))
                    }
                  >
                    <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                    Previous
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={lightboxIndex === null || lightboxIndex >= frames.length - 1}
                    onClick={() =>
                      setLightboxIndex((prev) =>
                        prev === null ? null : Math.min(frames.length - 1, prev + 1),
                      )
                    }
                  >
                    Next
                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                </div>
              </div>
              {revealError ? (
                <p role="alert" className="text-xs text-[var(--status-error)]">
                  {revealError}
                </p>
              ) : null}
            </div>
          ) : null}
        </DialogContent>
      </Dialog>
    </section>
  );
}
