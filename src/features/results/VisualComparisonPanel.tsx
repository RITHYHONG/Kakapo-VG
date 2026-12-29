import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Database,
  GitCompareArrows,
  Loader2,
  ShieldAlert,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { buildFrameImageUrl } from "@/lib/media-url";
import { cn, formatPreciseTimecode } from "@/lib/utils";
import type {
  FrameMatchPair,
  LibrarySearchResult,
  VideoComparison,
  VideoRecord,
} from "@/types/ipc";

type CompareMode = "library" | "single";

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
  const referenceCandidates = candidates.filter((v) => v.role === "reference");

  const [mode, setMode] = useState<CompareMode>(
    referenceCandidates.length > 0 ? "library" : "single",
  );
  const [collectionScope, setCollectionScope] = useState<string>("all");
  const [targetId, setTargetId] = useState<string>(candidates[0]?.id ?? "");
  const [comparison, setComparison] = useState<VideoComparison | null>(null);
  const [libraryResult, setLibraryResult] = useState<LibrarySearchResult | null>(null);
  const [expandedRefId, setExpandedRefId] = useState<string | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  const collectionsQuery = useQuery({
    queryKey: ["collections"],
    queryFn: () => getBridge().listCollections(),
    retry: false,
  });

  useEffect(() => {
    setComparison(null);
    setLibraryResult(null);
    setExpandedRefId(null);
    setCompareError(null);
    const nextCandidates = allVideos.filter((v) => v.id !== queryVideo.id);
    const nextRefCandidates = nextCandidates.filter((v) => v.role === "reference");
    setMode(nextRefCandidates.length > 0 ? "library" : "single");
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

  const librarySearchMutation = useMutation({
    mutationFn: () =>
      getBridge().searchReferenceLibrary({
        query_video_id: queryVideo.id,
        collection_id: collectionScope === "all" ? undefined : collectionScope,
        max_results: 15,
        max_pairs_per_video: 6,
      }),
    onSuccess: (data) => {
      setCompareError(null);
      setLibraryResult(data);
      setExpandedRefId(data.matches[0]?.reference_video_id ?? null);
    },
    onError: (err) => {
      setCompareError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const collections = collectionsQuery.data?.items ?? [];
  const scopeOptions = [
    { value: "all", label: `All Reference Library (${referenceCandidates.length})` },
    ...collections.map((c) => ({
      value: c.id,
      label: `${c.name} (${c.video_count})`,
    })),
  ];

  const canSingleCompare =
    desktopRuntime &&
    Boolean(targetId) &&
    queryVideo.extracted_frame_count > 0 &&
    !compareMutation.isPending;

  const canLibrarySearch =
    desktopRuntime &&
    referenceCandidates.length > 0 &&
    queryVideo.extracted_frame_count > 0 &&
    !librarySearchMutation.isPending;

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
            Visual Similarity Search
          </h3>
          <p className="mt-0.5 text-xs text-[var(--text-muted)]">
            Search across your indexed local Reference Library or compare directly against a single
            clip.
          </p>
        </div>

        {/* Calm Two-Mode Segmented Toggle */}
        <div
          role="group"
          aria-label="Visual comparison mode"
          className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5 text-xs select-none"
        >
          <button
            type="button"
            aria-pressed={mode === "library"}
            onClick={() => {
              setMode("library");
              setCompareError(null);
            }}
            className={cn(
              "rounded-md px-2.5 py-1 font-medium transition-colors cursor-pointer",
              mode === "library"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            Search Reference Library
          </button>
          <button
            type="button"
            aria-pressed={mode === "single"}
            onClick={() => {
              setMode("single");
              setCompareError(null);
            }}
            className={cn(
              "rounded-md px-2.5 py-1 font-medium transition-colors cursor-pointer",
              mode === "single"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            Compare Single Video
          </button>
        </div>
      </div>

      {/* MODE 1: SEARCH REFERENCE LIBRARY */}
      {mode === "library" ? (
        <div className="space-y-4">
          {referenceCandidates.length === 0 ? (
            <p className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-6 text-center text-xs text-[var(--text-secondary)]">
              Add one or more Reference Library videos in Video Scanner to search across your
              indexed local library.
            </p>
          ) : (
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="min-w-0 flex-1">
                <SelectField
                  ariaLabel="Select reference library scope"
                  value={collectionScope}
                  onValueChange={(val) => {
                    setCollectionScope(val);
                    setLibraryResult(null);
                  }}
                  options={scopeOptions}
                />
              </div>
              <Button
                type="button"
                size="sm"
                disabled={!canLibrarySearch}
                onClick={() => librarySearchMutation.mutate()}
              >
                {librarySearchMutation.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Database className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                Search Library
              </Button>
            </div>
          )}

          {queryVideo.extracted_frame_count === 0 && referenceCandidates.length > 0 ? (
            <p className="text-xs text-[var(--text-muted)]">
              Extract keyframes for this video first before searching the Reference Library.
            </p>
          ) : null}

          {compareError ? (
            <ErrorBanner title="Reference search failed" message={compareError} />
          ) : null}

          {libraryResult ? (
            <div className="space-y-4 border-t border-[var(--border-subtle)] pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                {libraryResult.search_mode === "vector_index" ? (
                  <StatusDot
                    tone="ok"
                    label={`USearch vector index (${libraryResult.embedding_model_key} · ${libraryResult.embedding_model_format})`}
                  />
                ) : (
                  <StatusDot
                    tone="neutral"
                    label="Perceptual hash fallback (no active vector index)"
                  />
                )}
                <span className="font-mono-data text-[11px] text-[var(--text-muted)]">
                  {libraryResult.searched_reference_count}{" "}
                  {libraryResult.searched_reference_count === 1 ? "reference" : "references"}{" "}
                  searched · {libraryResult.indexed_reference_count} indexed
                </span>
              </div>

              {libraryResult.search_mode !== "vector_index" ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-[var(--bg-elevated)] px-3 py-2 text-xs text-[var(--text-secondary)]">
                  <span>
                    Install an ONNX vision model and index reference clips to enable sub-linear
                    USearch AI vector retrieval.
                  </span>
                  <button
                    type="button"
                    onClick={onOpenModelSettings}
                    className="shrink-0 font-medium text-[var(--text-primary)] underline hover:opacity-80 cursor-pointer"
                  >
                    Open Model Settings
                  </button>
                </div>
              ) : null}

              {libraryResult.matches.length === 0 ? (
                <div className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-6 text-center text-xs text-[var(--text-secondary)]">
                  No matching reference videos crossed visual similarity thresholds in this scope.
                </div>
              ) : (
                <ul
                  aria-label="Matching reference videos"
                  className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]"
                >
                  {libraryResult.matches.map((match) => {
                    const isExpanded = expandedRefId === match.reference_video_id;
                    return (
                      <li key={match.reference_video_id} className="py-3.5">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                          <button
                            type="button"
                            aria-expanded={isExpanded}
                            onClick={() =>
                              setExpandedRefId(isExpanded ? null : match.reference_video_id)
                            }
                            className="flex min-w-0 flex-1 items-center gap-2 text-left cursor-pointer"
                          >
                            {isExpanded ? (
                              <ChevronDown
                                className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]"
                                aria-hidden="true"
                              />
                            ) : (
                              <ChevronRight
                                className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]"
                                aria-hidden="true"
                              />
                            )}
                            <span className="truncate text-sm font-medium text-[var(--text-primary)]">
                              {match.reference_video_name}
                            </span>
                            {match.exact_file_match ? (
                              <span className="shrink-0 text-[11px] font-medium text-[var(--status-warn)]">
                                Exact file
                              </span>
                            ) : null}
                          </button>

                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px]">
                            <span className="font-mono-data text-[var(--text-primary)]">
                              AI {formatScore(match.max_clip_cosine)}
                            </span>
                            <span className="font-mono-data text-[var(--text-secondary)]">
                              pHash {formatScore(match.max_phash_similarity)}
                            </span>
                            <span className="font-mono-data text-[var(--text-muted)]">
                              {match.notable_pair_count}{" "}
                              {match.notable_pair_count === 1 ? "pair" : "pairs"}
                            </span>
                            <button
                              type="button"
                              onClick={() => onOpenVideo(match.reference_video_id)}
                              className="inline-flex items-center gap-0.5 text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:underline cursor-pointer"
                            >
                              Inspect
                              <ArrowRight className="h-3 w-3" aria-hidden="true" />
                            </button>
                          </div>
                        </div>

                        {match.collections.length > 0 ? (
                          <div className="mt-1.5 flex flex-wrap gap-1 pl-5">
                            {match.collections.map((col) => (
                              <span
                                key={col.id}
                                className="rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]"
                              >
                                {col.name}
                              </span>
                            ))}
                          </div>
                        ) : null}

                        {isExpanded && match.top_pairs.length > 0 ? (
                          <ul
                            aria-label={`Matching frames for ${match.reference_video_name}`}
                            className="mt-3 divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] pl-5"
                          >
                            {match.top_pairs.map((pair, idx) => (
                              <FramePairRow
                                key={`${pair.query_frame_id}-${pair.target_frame_id}-${idx}`}
                                pair={pair}
                                targetVideoId={match.reference_video_id}
                                targetVideoName={match.reference_video_name}
                                desktopRuntime={desktopRuntime}
                                onSeekToTime={onSeekToTime}
                                onOpenVideo={onOpenVideo}
                              />
                            ))}
                          </ul>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              )}

              <div className="flex items-start gap-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
                <ShieldAlert
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--status-warn-dot)]"
                  aria-hidden="true"
                />
                <p>{libraryResult.limitations.join(" ")}</p>
              </div>
            </div>
          ) : null}
        </div>
      ) : (
        /* MODE 2: COMPARE SINGLE VIDEO (M4 1-TO-1 PAIRWISE) */
        <div className="space-y-4">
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
                disabled={!canSingleCompare}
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

              {comparison.embedding_layer_status === "used" ? (
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <StatusDot
                    tone="ok"
                    label={`AI embeddings active (${comparison.embedding_model_key} · ${comparison.embedding_model_format})`}
                  />
                  <span className="font-mono-data text-[11px] text-[var(--text-muted)]">
                    {comparison.perceptual_algorithm_version} ·{" "}
                    {comparison.summary.query_frame_count} vs{" "}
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

              {comparison.pairs.length === 0 ? (
                <div className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-6 text-center text-xs text-[var(--text-secondary)]">
                  No frame pairs crossed candidate visual similarity thresholds between these two
                  local videos.
                </div>
              ) : (
                <ul
                  aria-label="Matching frame pairs"
                  className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]"
                >
                  {comparison.pairs.map((pair, idx) => (
                    <FramePairRow
                      key={`${pair.query_frame_id}-${pair.target_frame_id}-${idx}`}
                      pair={pair}
                      targetVideoId={comparison.target_video_id}
                      targetVideoName={comparison.target_video_name}
                      desktopRuntime={desktopRuntime}
                      onSeekToTime={onSeekToTime}
                      onOpenVideo={onOpenVideo}
                    />
                  ))}
                </ul>
              )}

              <div className="flex items-start gap-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
                <ShieldAlert
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--status-warn-dot)]"
                  aria-hidden="true"
                />
                <p>{comparison.limitations.join(" ")}</p>
              </div>
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}

function FramePairRow({
  pair,
  targetVideoId,
  targetVideoName,
  desktopRuntime,
  onSeekToTime,
  onOpenVideo,
}: {
  pair: FrameMatchPair;
  targetVideoId: string;
  targetVideoName: string;
  desktopRuntime: boolean;
  onSeekToTime?: (seconds: number) => void;
  onOpenVideo: (videoId: string) => void;
}) {
  const queryImg = buildFrameImageUrl(pair.query_frame_id, desktopRuntime);
  const targetImg = buildFrameImageUrl(pair.target_frame_id, desktopRuntime);

  return (
    <li className="space-y-3 py-3.5">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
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

        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2 text-[11px]">
            <button
              type="button"
              onClick={() => onOpenVideo(targetVideoId)}
              className="inline-flex min-w-0 items-center gap-1 truncate font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
              title={targetVideoName}
            >
              <span className="truncate">
                {targetVideoName} · #{pair.target_frame_index + 1}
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

      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono-data text-[var(--text-secondary)]">
          {pair.exact_frame_match ? (
            <span className="font-medium text-[var(--status-warn)]">Exact SHA-256</span>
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
}

function MetricCell({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[var(--text-muted)]">{label}</dt>
      <dd className="font-mono-data mt-0.5 font-medium text-[var(--text-primary)]">{value}</dd>
    </div>
  );
}
