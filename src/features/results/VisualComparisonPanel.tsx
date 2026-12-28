import { useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ArrowRight, GitCompareArrows, Loader2, ShieldAlert } from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { buildFrameImageUrl } from "@/lib/media-url";
import { formatPreciseTimecode } from "@/lib/utils";
import type { VideoComparison, VideoRecord } from "@/types/ipc";

interface VisualComparisonPanelProps {
  queryVideo: VideoRecord;
  allVideos: VideoRecord[];
  onSeekToTime?: (seconds: number) => void;
  onOpenVideo: (videoId: string) => void;
  onOpenModelSettings: () => void;
}

function formatScore(val: number | null | undefined): string {
  if (val === null || val === undefined) return "—";
  return val.toFixed(3);
}

function formatSignalLabel(signal: string): string {
  switch (signal) {
    case "exact_frame":
      return "Exact frame SHA-256";
    case "ai_visual":
      return "AI visual embedding";
    case "perceptual_hash":
      return "Perceptual hash";
    case "color_histogram":
      return "Color histogram";
    default:
      return signal;
  }
}

export function VisualComparisonPanel({
  queryVideo,
  allVideos,
  onSeekToTime,
  onOpenVideo,
  onOpenModelSettings,
}: VisualComparisonPanelProps) {
  const desktopRuntime = getBridge().isDesktopRuntime();
  const candidates = allVideos.filter((v) => v.id !== queryVideo.id);
  const [targetId, setTargetId] = useState<string>(candidates[0]?.id ?? "");
  const [comparison, setComparison] = useState<VideoComparison | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  useEffect(() => {
    setComparison(null);
    setCompareError(null);
    const nextCandidates = allVideos.filter((v) => v.id !== queryVideo.id);
    setTargetId((prev) =>
      nextCandidates.some((v) => v.id === prev) ? prev : (nextCandidates[0]?.id ?? ""),
    );
  }, [queryVideo.id, allVideos]);

  const compareMutation = useMutation({
    mutationFn: () =>
      getBridge().compareVideos({
        query_video_id: queryVideo.id,
        target_video_id: targetId,
        max_pairs: 24,
      }),
    onSuccess: (data) => {
      setCompareError(null);
      setComparison(data);
    },
    onError: (err) => {
      setCompareError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const canCompare =
    desktopRuntime &&
    Boolean(targetId) &&
    queryVideo.extracted_frame_count > 0 &&
    !compareMutation.isPending;

  return (
    <section
      aria-labelledby="visual-compare-heading"
      className="space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3
            id="visual-compare-heading"
            className="text-sm font-semibold text-[var(--text-primary)]"
          >
            Compare Against Local Video
          </h3>
          <p className="mt-0.5 text-xs text-[var(--text-muted)]">
            Evaluates exact frame hashes, perceptual hashes, color histograms, and local ONNX AI
            embeddings side-by-side.
          </p>
        </div>
      </div>

      {candidates.length === 0 ? (
        <p className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-6 text-center text-xs text-[var(--text-secondary)]">
          Import a second local video to compare visual frames side-by-side.
        </p>
      ) : (
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="min-w-0 flex-1">
            <SelectField
              ariaLabel="Select comparison video"
              value={targetId}
              onValueChange={(val) => {
                setTargetId(val);
                setComparison(null);
              }}
              options={candidates.map((item) => ({
                value: item.id,
                label: `${item.display_name} (${
                  item.role === "reference" ? "Reference" : "Draft"
                })`,
              }))}
            />
          </div>
          <Button
            type="button"
            size="sm"
            disabled={!canCompare}
            onClick={() => compareMutation.mutate()}
          >
            {compareMutation.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <GitCompareArrows className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Compare Visually
          </Button>
        </div>
      )}

      {queryVideo.extracted_frame_count === 0 && candidates.length > 0 ? (
        <p className="text-xs text-[var(--text-muted)]">
          Extract keyframes for this video first before running visual comparison.
        </p>
      ) : null}

      {compareError ? (
        <ErrorBanner title="Visual comparison failed" message={compareError} />
      ) : null}

      {comparison ? (
        <div className="space-y-4 border-t border-[var(--border-subtle)] pt-4">
          {/* Separated Signal Summary Strip */}
          <dl className="grid grid-cols-2 gap-x-5 gap-y-3 text-xs sm:grid-cols-4 lg:grid-cols-6">
            <MetricCell
              label="Exact File"
              value={comparison.summary.exact_file_match ? "Identical" : "Different"}
            />
            <MetricCell
              label="Exact Frames"
              value={String(comparison.summary.exact_frame_match_count)}
            />
            <MetricCell
              label="Notable Pairs"
              value={String(comparison.summary.notable_pair_count)}
            />
            <MetricCell
              label="Peak pHash"
              value={formatScore(comparison.summary.max_phash_similarity)}
            />
            <MetricCell
              label="Peak dHash"
              value={formatScore(comparison.summary.max_dhash_similarity)}
            />
            <MetricCell
              label="Peak AI Cosine"
              value={formatScore(comparison.summary.max_clip_cosine)}
            />
          </dl>

          {/* Embedding Layer Status Disclosure */}
          {comparison.embedding_layer_status === "used" ? (
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <StatusDot
                tone="ok"
                label={`AI embeddings active (${comparison.embedding_model_key} · ${comparison.embedding_model_format})`}
              />
              <span className="font-mono-data text-[11px] text-[var(--text-muted)]">
                {comparison.perceptual_algorithm_version} · {comparison.summary.query_frame_count} vs{" "}
                {comparison.summary.target_frame_count} frames
              </span>
            </div>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-[var(--bg-elevated)] px-3 py-2 text-xs text-[var(--text-secondary)]">
              <span>
                {comparison.embedding_layer_status === "unavailable_no_model"
                  ? "Compared using exact & perceptual hashes only. Install a local ONNX vision model in Settings → Models for AI cosine similarity."
                  : "Compared using exact & perceptual hashes only. Generate Visual AI embeddings for both videos to enable AI cosine scores."}
              </span>
              {comparison.embedding_layer_status === "unavailable_no_model" ? (
                <button
                  type="button"
                  onClick={onOpenModelSettings}
                  className="shrink-0 font-medium text-[var(--text-primary)] underline hover:opacity-80 cursor-pointer"
                >
                  Open Model Settings
                </button>
              ) : null}
            </div>
          )}

          {/* Side-by-Side Frame Match List */}
          {comparison.pairs.length === 0 ? (
            <div className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-6 text-center text-xs text-[var(--text-secondary)]">
              No frame pairs crossed candidate visual similarity thresholds between these two local
              videos.
            </div>
          ) : (
            <ul
              aria-label="Matching frame pairs"
              className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]"
            >
              {comparison.pairs.map((pair, idx) => {
                const queryImg = buildFrameImageUrl(pair.query_frame_id, desktopRuntime);
                const targetImg = buildFrameImageUrl(pair.target_frame_id, desktopRuntime);
                return (
                  <li
                    key={`${pair.query_frame_id}-${pair.target_frame_id}-${idx}`}
                    className="space-y-3 py-3.5"
                  >
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {/* Query Frame */}
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="truncate font-medium text-[var(--text-secondary)]">
                            Current · #{pair.query_frame_index + 1}
                          </span>
                          <button
                            type="button"
                            onClick={() => onSeekToTime?.(pair.query_timestamp_sec)}
                            className="font-mono-data text-[var(--text-primary)] underline hover:opacity-80 cursor-pointer"
                          >
                            {formatPreciseTimecode(pair.query_timestamp_sec)}
                          </button>
                        </div>
                        <button
                          type="button"
                          onClick={() => onSeekToTime?.(pair.query_timestamp_sec)}
                          className="block aspect-video w-full overflow-hidden rounded border border-[var(--border-subtle)] bg-black cursor-pointer"
                        >
                          {queryImg ? (
                            <img
                              src={queryImg}
                              alt={`Current video frame ${pair.query_frame_index + 1} at ${formatPreciseTimecode(
                                pair.query_timestamp_sec,
                              )}`}
                              loading="lazy"
                              decoding="async"
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <div className="flex h-full w-full items-center justify-center font-mono-data text-[11px] text-zinc-400">
                              Frame #{pair.query_frame_index + 1}
                            </div>
                          )}
                        </button>
                      </div>

                      {/* Target Frame */}
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <button
                            type="button"
                            onClick={() => onOpenVideo(comparison.target_video_id)}
                            className="inline-flex min-w-0 items-center gap-1 truncate font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                            title={comparison.target_video_name}
                          >
                            <span className="truncate">
                              {comparison.target_video_name} · #{pair.target_frame_index + 1}
                            </span>
                            <ArrowRight className="h-3 w-3 shrink-0" aria-hidden="true" />
                          </button>
                          <span className="font-mono-data shrink-0 text-[var(--text-primary)]">
                            {formatPreciseTimecode(pair.target_timestamp_sec)}
                          </span>
                        </div>
                        <div className="aspect-video w-full overflow-hidden rounded border border-[var(--border-subtle)] bg-black">
                          {targetImg ? (
                            <img
                              src={targetImg}
                              alt={`Compared video frame ${pair.target_frame_index + 1} at ${formatPreciseTimecode(
                                pair.target_timestamp_sec,
                              )}`}
                              loading="lazy"
                              decoding="async"
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <div className="flex h-full w-full items-center justify-center font-mono-data text-[11px] text-zinc-400">
                              Frame #{pair.target_frame_index + 1}
                            </div>
                          )}
                        </div>
                      </div>
                    </div>

                    {/* Separated Per-Pair Signal Metrics */}
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono-data text-[var(--text-secondary)]">
                        {pair.exact_frame_match ? (
                          <span className="font-medium text-[var(--status-warn)]">
                            Exact SHA-256
                          </span>
                        ) : null}
                        {pair.clip_cosine != null ? (
                          <span className="text-[var(--text-primary)]">
                            AI Cosine {formatScore(pair.clip_cosine)}
                          </span>
                        ) : null}
                        {pair.phash_similarity != null ? (
                          <span>
                            pHash {formatScore(pair.phash_similarity)} (H={pair.phash_hamming}/64)
                          </span>
                        ) : null}
                        {pair.dhash_similarity != null ? (
                          <span>
                            dHash {formatScore(pair.dhash_similarity)} (H={pair.dhash_hamming}/64)
                          </span>
                        ) : null}
                        {pair.color_hist_similarity != null ? (
                          <span>HSV {formatScore(pair.color_hist_similarity)}</span>
                        ) : null}
                      </div>

                      <span className="text-[var(--text-muted)]">
                        {pair.signals.map(formatSignalLabel).join(" · ")}
                      </span>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}

          {/* Explicit Limitations Footer */}
          <div className="flex items-start gap-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
            <ShieldAlert
              className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--status-warn-dot)]"
              aria-hidden="true"
            />
            <p>{comparison.limitations.join(" ")}</p>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function MetricCell({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[var(--text-muted)]">{label}</dt>
      <dd className="font-mono-data mt-0.5 font-medium text-[var(--text-primary)]">{value}</dd>
    </div>
  );
}
