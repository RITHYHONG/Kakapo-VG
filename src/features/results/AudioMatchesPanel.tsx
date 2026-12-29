import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  AudioWaveform,
  ChevronDown,
  ChevronRight,
  Loader2,
  Music,
  ShieldAlert,
} from "lucide-react";
import { formatAudioAlgorithm } from "@/features/library/AudioLibraryTab";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot, type StatusTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatPreciseTimecode } from "@/lib/utils";
import type { AudioReferenceMatch, AudioSearchResult, VideoRecord } from "@/types/ipc";

interface AudioMatchesPanelProps {
  queryVideo: VideoRecord;
  analyzePending: boolean;
  onAnalyzeAudio: () => void;
  onSeekToTime?: (seconds: number) => void;
  onOpenVideo: (videoId: string) => void;
  onOpenAudioLibrary: () => void;
}

const SOURCE_SCOPE_OPTIONS = [
  { value: "all", label: "All Reference Audio" },
  { value: "standalone", label: "Standalone Audio Only" },
  { value: "video", label: "Video Soundtracks Only" },
];

function classificationMeta(classification: string): { label: string; tone: StatusTone } {
  switch (classification) {
    case "exact_recording_match":
      return { label: "Exact recording match", tone: "warn" };
    case "probable_audio_reuse":
      return { label: "Probable audio reuse", tone: "warn" };
    default:
      return { label: "Partial acoustic overlap", tone: "info" };
  }
}

export function AudioMatchesPanel({
  queryVideo,
  analyzePending,
  onAnalyzeAudio,
  onSeekToTime,
  onOpenVideo,
  onOpenAudioLibrary,
}: AudioMatchesPanelProps) {
  const desktopRuntime = getBridge().isDesktopRuntime();
  const [collectionScope, setCollectionScope] = useState("all");
  const [sourceScope, setSourceScope] = useState<"all" | "standalone" | "video">("all");
  const [searchResult, setSearchResult] = useState<AudioSearchResult | null>(null);
  const [expandedRefId, setExpandedRefId] = useState<string | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);

  const collectionsQuery = useQuery({
    queryKey: ["collections"],
    queryFn: () => getBridge().listCollections(),
    retry: false,
  });

  useEffect(() => {
    setSearchResult(null);
    setExpandedRefId(null);
    setSearchError(null);
  }, [queryVideo.id, queryVideo.audio_fingerprint_count, queryVideo.audio_algorithm]);

  const searchMutation = useMutation({
    mutationFn: () =>
      getBridge().searchVideoAudio({
        video_id: queryVideo.id,
        collection_id: collectionScope === "all" ? undefined : collectionScope,
        source_kind: sourceScope,
      }),
    onSuccess: (res) => {
      setSearchError(null);
      setSearchResult(res);
      setExpandedRefId(res.matches[0]?.reference_audio_asset_id ?? null);
    },
    onError: (err) => {
      setSearchError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const hasAudioStream = Boolean(queryVideo.metadata?.has_audio);
  const hasFingerprint = queryVideo.audio_fingerprint_count > 0;
  const collections = collectionsQuery.data?.items ?? [];

  const collectionOptions = [
    { value: "all", label: "All Collections" },
    ...collections.map((col) => ({
      value: col.id,
      label: `${col.name} (${col.audio_count + col.video_count})`,
    })),
  ];

  return (
    <section className="space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <AudioWaveform className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">
            Audio Fingerprint Matches
          </h2>
        </div>

        <div className="flex items-center gap-3 text-xs">
          {!hasAudioStream ? (
            <StatusDot tone="neutral" label="No audio stream" />
          ) : hasFingerprint ? (
            <StatusDot
              tone="ok"
              label={`${formatAudioAlgorithm(queryVideo.audio_algorithm)} · ${queryVideo.audio_fingerprint_count.toLocaleString()} sub-fps`}
            />
          ) : (
            <StatusDot tone="neutral" label="Audio not fingerprinted" />
          )}
        </div>
      </div>

      {!hasAudioStream ? (
        <p className="text-xs leading-relaxed text-[var(--text-muted)]">
          This video contains no decodable audio stream, so local audio fingerprint comparison is
          not applicable.
        </p>
      ) : !hasFingerprint ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3 text-xs">
          <p className="text-[var(--text-secondary)]">
            Extract and fingerprint this clip&apos;s mono audio track offline to compare it against
            your reference audio library and reference video soundtracks.
          </p>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={!desktopRuntime || analyzePending}
            onClick={onAnalyzeAudio}
          >
            {analyzePending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Music className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Analyze Audio
          </Button>
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="w-44">
              <SelectField
                ariaLabel="Filter audio references by collection"
                value={collectionScope}
                onValueChange={setCollectionScope}
                options={collectionOptions}
              />
            </div>

            <div className="w-48">
              <SelectField
                ariaLabel="Filter audio references by source"
                value={sourceScope}
                onValueChange={(v) => setSourceScope(v as "all" | "standalone" | "video")}
                options={SOURCE_SCOPE_OPTIONS}
              />
            </div>

            <Button
              type="button"
              size="sm"
              disabled={!desktopRuntime || searchMutation.isPending}
              onClick={() => searchMutation.mutate()}
            >
              {searchMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <AudioWaveform className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {searchMutation.isPending ? "Searching Audio…" : "Search Audio References"}
            </Button>

            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={onOpenAudioLibrary}
              className="ml-auto text-xs"
            >
              Audio Library
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          </div>

          {searchError ? (
            <ErrorBanner title="Audio comparison failed" message={searchError} />
          ) : null}

          {searchResult ? (
            <div className="space-y-3 pt-1">
              <div className="flex flex-wrap items-center justify-between gap-2 border-y border-[var(--border-subtle)] py-2 text-xs text-[var(--text-secondary)]">
                <span className="font-mono-data">
                  Searched {searchResult.references_searched}{" "}
                  {searchResult.references_searched === 1 ? "reference" : "references"} (
                  {searchResult.standalone_references_searched} standalone ·{" "}
                  {searchResult.video_references_searched} video)
                </span>
                <span className="font-mono-data text-[var(--text-muted)]">
                  Engine: {formatAudioAlgorithm(searchResult.query_algorithm)}
                </span>
              </div>

              {searchResult.skipped_incompatible_algorithm_count > 0 ? (
                <p className="text-xs text-[var(--status-warn)]">
                  {searchResult.skipped_incompatible_algorithm_count} reference audio{" "}
                  {searchResult.skipped_incompatible_algorithm_count === 1 ? "track" : "tracks"}{" "}
                  used a different fingerprinting algorithm and{" "}
                  {searchResult.skipped_incompatible_algorithm_count === 1 ? "was" : "were"}{" "}
                  skipped to avoid invalid cross-algorithm matches.
                </p>
              ) : null}

              {searchResult.matches.length === 0 ? (
                <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-4 text-xs text-[var(--text-secondary)]">
                  {searchResult.references_searched === 0
                    ? "No compatible indexed reference audio tracks were found in this scope. Import audio tracks or analyze reference videos in Reference Library → Audio Tracks."
                    : "No aligned audio segments exceeded the similarity threshold across the searched local references. This checks your local library only and does not confirm a video is copyright-free."}
                </div>
              ) : (
                <ul className="space-y-2">
                  {searchResult.matches.map((match) => (
                    <AudioMatchRow
                      key={match.reference_audio_asset_id}
                      match={match}
                      expanded={expandedRefId === match.reference_audio_asset_id}
                      onToggle={() =>
                        setExpandedRefId((prev) =>
                          prev === match.reference_audio_asset_id
                            ? null
                            : match.reference_audio_asset_id,
                        )
                      }
                      onSeekToTime={onSeekToTime}
                      onOpenVideo={onOpenVideo}
                    />
                  ))}
                </ul>
              )}

              {searchResult.limitations.length > 0 ? (
                <div className="flex items-start gap-2 pt-1 text-[11px] leading-relaxed text-[var(--text-muted)]">
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <p>{searchResult.limitations.join(" ")}</p>
                </div>
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}

function AudioMatchRow({
  match,
  expanded,
  onToggle,
  onSeekToTime,
  onOpenVideo,
}: {
  match: AudioReferenceMatch;
  expanded: boolean;
  onToggle: () => void;
  onSeekToTime?: (seconds: number) => void;
  onOpenVideo: (videoId: string) => void;
}) {
  const meta = classificationMeta(match.match_classification);
  return (
    <li className="overflow-hidden rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)]">
      <div className="flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 text-xs">
        <button
          type="button"
          onClick={onToggle}
          className="flex min-w-0 flex-1 items-center gap-2 text-left cursor-pointer"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" aria-hidden="true" />
          )}
          <span
            className="truncate font-medium text-[var(--text-primary)]"
            title={match.reference_display_name}
          >
            {match.reference_display_name}
          </span>
          <span className="shrink-0 text-[11px] text-[var(--text-muted)]">
            ({match.reference_source_kind === "video" ? "Video audio" : "Standalone"})
          </span>
        </button>

        <div className="flex flex-wrap items-center gap-3">
          {match.exact_sha256_match ? (
            <span className="font-mono-data rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--status-warn)]">
              Exact SHA-256
            </span>
          ) : null}
          <StatusDot tone={meta.tone} label={meta.label} />
          <span className="font-mono-data text-[var(--text-secondary)]">
            {match.total_matched_duration_sec.toFixed(1)}s ·{" "}
            {(match.best_similarity * 100).toFixed(1)}%
          </span>
          {match.reference_video_id ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-6 px-2 text-[11px]"
              onClick={() => onOpenVideo(match.reference_video_id!)}
            >
              Open Clip
            </Button>
          ) : null}
        </div>
      </div>

      {expanded && match.segments.length > 0 ? (
        <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2">
          <div className="mb-1.5 text-[11px] text-[var(--text-muted)]">
            Aligned timestamp ranges (click a segment to seek preview)
          </div>
          <ul className="divide-y divide-[var(--border-subtle)] text-xs">
            {match.segments.map((seg, idx) => {
              const segMeta = classificationMeta(seg.classification);
              return (
                <li key={`${seg.query_start_sec}-${seg.ref_start_sec}-${idx}`} className="py-1.5">
                  <button
                    type="button"
                    onClick={() => onSeekToTime?.(seg.query_start_sec)}
                    className="flex w-full flex-wrap items-center justify-between gap-2 rounded px-1.5 py-1 text-left transition-colors hover:bg-[var(--bg-elevated)] cursor-pointer"
                  >
                    <span className="font-mono-data text-[var(--text-primary)]">
                      Draft {formatPreciseTimecode(seg.query_start_sec)}–
                      {formatPreciseTimecode(seg.query_end_sec)}{" "}
                      <span className="text-[var(--text-muted)]">↔</span> Ref{" "}
                      {formatPreciseTimecode(seg.ref_start_sec)}–
                      {formatPreciseTimecode(seg.ref_end_sec)}
                    </span>
                    <span className="font-mono-data flex items-center gap-3 text-[11px] text-[var(--text-secondary)]">
                      <span>{seg.matched_duration_sec.toFixed(1)}s</span>
                      <span>
                        {(seg.mean_bit_similarity * 100).toFixed(1)}% sim (BER{" "}
                        {seg.bit_error_rate.toFixed(3)})
                      </span>
                      <span className="text-[var(--text-muted)]">{segMeta.label}</span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </li>
  );
}
