import { useEffect, useRef, useState } from "react";
import { Film, Loader2, Play, StopCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ProgressBar } from "@/components/ui/primitives";
import { getBridge } from "@/lib/ipc-client";
import { buildThumbnailUrl, buildVideoStreamUrl } from "@/lib/media-url";
import { formatDuration } from "@/lib/utils";
import type { JobRecord, VideoRecord } from "@/types/ipc";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

export interface SeekRequest {
  time: number;
  seq: number;
}

interface VideoPreviewPlayerProps {
  video: VideoRecord;
  seekRequest?: SeekRequest | null;
  activeProxyJob?: JobRecord | null;
  proxyPending?: boolean;
  proxyError?: string | null;
  onGenerateProxy: () => void;
  onCancelProxy?: (jobId: string) => void;
}

export function VideoPreviewPlayer({
  video,
  seekRequest,
  activeProxyJob,
  proxyPending = false,
  proxyError = null,
  onGenerateProxy,
  onCancelProxy,
}: VideoPreviewPlayerProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const desktopRuntime = getBridge().isDesktopRuntime();
  const [playbackError, setPlaybackError] = useState(false);
  const [thumbError, setThumbError] = useState(false);

  // Reset error flags cleanly when switching videos or after a preview proxy finishes
  useEffect(() => {
    setPlaybackError(false);
    setThumbError(false);
  }, [video.id, video.has_preview_proxy, video.has_thumbnail, video.updated_at]);

  // Programmatic click-to-seek from FrameFilmstrip
  useEffect(() => {
    if (!seekRequest || !videoRef.current) return;
    const el = videoRef.current;
    try {
      const clamped =
        Number.isFinite(el.duration) && el.duration > 0
          ? Math.max(0, Math.min(seekRequest.time, el.duration))
          : Math.max(0, seekRequest.time);
      el.currentTime = clamped;
      el.pause();
    } catch {
      // Ignore seek calls prior to loadedmetadata on non-ready streams.
    }
  }, [seekRequest]);

  const versionTag = `${video.has_preview_proxy ? "p1" : "p0"}-${video.updated_at}`;
  const thumbnailUrl = video.has_thumbnail
    ? buildThumbnailUrl(video.id, desktopRuntime, video.updated_at)
    : null;
  const streamUrl = buildVideoStreamUrl(video.id, desktopRuntime, versionTag);

  const canAttemptPlayback =
    Boolean(streamUrl) && (video.native_preview_supported || video.has_preview_proxy) && !playbackError;

  const isProxyRunning = Boolean(activeProxyJob && !TERMINAL_STATES.has(activeProxyJob.status));

  return (
    <div className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
      <div className="relative aspect-video w-full bg-black">
        {canAttemptPlayback && streamUrl ? (
          <video
            key={streamUrl}
            ref={videoRef}
            controls
            playsInline
            preload="metadata"
            poster={!thumbError && thumbnailUrl ? thumbnailUrl : undefined}
            src={streamUrl}
            onError={() => setPlaybackError(true)}
            aria-label={`Local preview for ${video.display_name}`}
            className="h-full w-full object-contain"
          />
        ) : !thumbError && thumbnailUrl ? (
          <img
            src={thumbnailUrl}
            alt={`Poster frame for ${video.display_name}`}
            onError={() => setThumbError(true)}
            className="h-full w-full object-contain"
          />
        ) : (
          <div className="flex h-full w-full flex-col items-center justify-center gap-2 text-zinc-400">
            <Film className="h-7 w-7" aria-hidden="true" />
            <span className="text-xs">
              {desktopRuntime ? "Preview unavailable" : "Local video preview requires desktop app"}
            </span>
          </div>
        )}

        {!canAttemptPlayback && video.metadata?.duration_seconds != null ? (
          <span className="font-mono-data pointer-events-none absolute bottom-3 right-3 rounded bg-black/80 px-2 py-0.5 text-[11px] text-white">
            {formatDuration(video.metadata.duration_seconds)}
          </span>
        ) : null}
      </div>

      {/* Contextual Preview Footer (shown only when proxy is active, needed, or failed) */}
      {isProxyRunning && activeProxyJob ? (
        <div className="space-y-2 border-t border-[var(--border-subtle)] px-4 py-3">
          <div className="flex items-center justify-between gap-3 text-xs">
            <span className="flex items-center gap-2 text-[var(--text-secondary)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              {activeProxyJob.current_step_message ?? "Creating local preview copy…"}
            </span>
            <div className="flex items-center gap-3">
              <span className="font-mono-data text-[var(--text-muted)]">
                {Math.round(activeProxyJob.progress_percent)}%
              </span>
              {onCancelProxy ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => onCancelProxy(activeProxyJob.id)}
                  className="h-7 px-2 text-xs text-[var(--status-error)]"
                >
                  <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                  Cancel
                </Button>
              ) : null}
            </div>
          </div>
          <ProgressBar
            value={activeProxyJob.progress_percent}
            label={`Preview generation progress for ${video.display_name}`}
          />
        </div>
      ) : !canAttemptPlayback ? (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-subtle)] px-4 py-3 text-xs">
          <p className="max-w-lg text-[var(--text-secondary)]">
            {playbackError
              ? "In-app playback could not decode this stream directly. Create a lightweight local preview copy to scrub smoothly."
              : `This container (${video.container_format ?? "format"}) cannot play natively in the preview player. Create a local preview copy or browse extracted keyframes below.`}
          </p>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={!desktopRuntime || proxyPending}
            onClick={onGenerateProxy}
          >
            {proxyPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Create Local Preview
          </Button>
        </div>
      ) : video.has_preview_proxy ? (
        <div className="border-t border-[var(--border-subtle)] px-4 py-2 text-[11px] text-[var(--text-muted)]">
          Playing cached local preview copy · Original video file remains untouched.
        </div>
      ) : null}

      {proxyError ? (
        <div
          role="alert"
          className="border-t border-[var(--border-subtle)] bg-[var(--status-error-bg)] px-4 py-2.5 text-xs text-[var(--status-error)]"
        >
          {proxyError}
        </div>
      ) : null}
    </div>
  );
}
