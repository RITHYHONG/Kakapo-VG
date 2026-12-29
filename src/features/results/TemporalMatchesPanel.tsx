import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  ChevronRight,
  GitCompareArrows,
  Layers,
  Loader2,
  ShieldAlert,
  StopCircle,
  Trash2,
} from "lucide-react";
import { formatJobStatusLabel } from "@/components/layout/JobStatusBadge";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot, type StatusTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField, Textarea } from "@/components/ui/input";
import { ProgressBar } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { buildFrameImageUrl } from "@/lib/media-url";
import { cn, formatPreciseTimecode, formatTimestamp } from "@/lib/utils";
import type {
  JobRecord,
  MatchEvidence,
  MatchSegment,
  PersistedMatch,
  RiskCategory,
  VideoRecord,
} from "@/types/ipc";

interface TemporalMatchesPanelProps {
  queryVideo: VideoRecord;
  activeJob: JobRecord | null;
  focusedMatchId?: string | null;
  focusedSegmentId?: string | null;
  onJobStarted: (jobId: string) => void;
  onCancelJob: (jobId: string) => void;
  onSeekToTime?: (seconds: number) => void;
  onOpenVideo: (videoId: string) => void;
}

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

const INDICATOR_LABELS: Record<string, string> = {
  exact_file: "Exact File",
  exact_frame: "Exact Frame",
  mirrored: "Mirrored",
  cropped: "Cropped",
  border_trimmed: "Border-Trimmed",
  resized: "Resized",
  color_modified: "Color Modified",
  speed_change: "Speed Change",
  audio_match: "Audio Match",
  exact_recording_match: "Exact Audio",
  probable_audio_reuse: "Probable Audio",
  partial_audio_overlap: "Partial Audio",
};

const EVIDENCE_CATEGORY_LABELS: Record<string, string> = {
  exact_file: "Exact file",
  exact_frame: "Exact frame",
  perceptual_frame: "Perceptual / spatial",
  ai_visual: "AI visual",
  temporal_sequence: "Temporal sequence",
  audio_fingerprint: "Audio fingerprint",
  potential_source: "Potential source",
  ownership: "Ownership",
  license: "License",
};

function formatIndicatorLabel(indicator: string): string {
  return INDICATOR_LABELS[indicator] ?? indicator.replace(/_/g, " ");
}

function formatEvidenceCategory(category: string): string {
  return EVIDENCE_CATEGORY_LABELS[category] ?? category.replace(/_/g, " ");
}

function riskTierMeta(risk: RiskCategory): { label: string; tone: StatusTone } {
  switch (risk) {
    case "HIGH":
      return { label: "Preliminary: High", tone: "error" };
    case "MEDIUM":
      return { label: "Preliminary: Medium", tone: "warn" };
    case "REVIEW_REQUIRED":
      return { label: "Review required", tone: "info" };
    default:
      return { label: "Preliminary: Low", tone: "ok" };
  }
}

function modalityLabel(modality: string): string {
  if (modality === "multimodal") return "Multimodal";
  if (modality === "audio") return "Audio";
  return "Visual";
}

function deriveMatchModality(match: PersistedMatch): string {
  const modalities = new Set(match.segments.map((s) => s.modality));
  if (modalities.has("multimodal") || (modalities.has("visual") && modalities.has("audio"))) {
    return "multimodal";
  }
  if (modalities.has("audio") && !modalities.has("visual")) {
    return "audio";
  }
  return "visual";
}

export function TemporalMatchesPanel({
  queryVideo,
  activeJob,
  focusedMatchId = null,
  focusedSegmentId = null,
  onJobStarted,
  onCancelJob,
  onSeekToTime,
  onOpenVideo,
}: TemporalMatchesPanelProps) {
  const queryClient = useQueryClient();
  const desktopRuntime = getBridge().isDesktopRuntime();

  const [collectionScope, setCollectionScope] = useState("all");
  const [enableMirror, setEnableMirror] = useState(true);
  const [enableBorderTrim, setEnableBorderTrim] = useState(true);
  const [enableCrop, setEnableCrop] = useState(true);
  const [includeAudio, setIncludeAudio] = useState(true);
  const [profileInitialized, setProfileInitialized] = useState(false);

  const [expandedMatchId, setExpandedMatchId] = useState<string | null>(null);
  const [expandedEvidenceSegmentId, setExpandedEvidenceSegmentId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => getBridge().getSettings(),
    retry: false,
  });

  useEffect(() => {
    if (profileInitialized || !settingsQuery.data) return;
    const activeProfile = String(settingsQuery.data.settings["processing.profile"] ?? "balanced");
    const isEco = activeProfile === "eco";
    setEnableMirror(!isEco);
    setEnableBorderTrim(!isEco);
    setEnableCrop(!isEco);
    setProfileInitialized(true);
  }, [profileInitialized, settingsQuery.data]);

  const collectionsQuery = useQuery({
    queryKey: ["collections"],
    queryFn: () => getBridge().listCollections(),
    retry: false,
  });

  const matchesQuery = useQuery({
    queryKey: ["video-matches", queryVideo.id],
    queryFn: () => getBridge().listVideoMatches(queryVideo.id),
    retry: false,
  });

  useEffect(() => {
    setExpandedEvidenceSegmentId(null);
    setActionError(null);
  }, [queryVideo.id]);

  useEffect(() => {
    if (focusedMatchId) {
      setExpandedMatchId(focusedMatchId);
    }
    if (focusedSegmentId) {
      setExpandedEvidenceSegmentId(focusedSegmentId);
    }
  }, [focusedMatchId, focusedSegmentId]);

  const persistedMatches = matchesQuery.data?.matches ?? [];
  const firstMatchId = persistedMatches[0]?.id ?? null;

  useEffect(() => {
    if (firstMatchId && !persistedMatches.some((m) => m.id === expandedMatchId)) {
      setExpandedMatchId(firstMatchId);
    } else if (!firstMatchId) {
      setExpandedMatchId(null);
    }
  }, [firstMatchId, persistedMatches, expandedMatchId]);

  const startMatchMutation = useMutation({
    mutationFn: () =>
      getBridge().startSegmentMatching({
        video_id: queryVideo.id,
        collection_id: collectionScope === "all" ? undefined : collectionScope,
        enable_mirror: enableMirror,
        enable_crop: enableCrop,
        enable_border_trim: enableBorderTrim,
        include_audio: includeAudio,
      }),
    onSuccess: (job) => {
      setActionError(null);
      onJobStarted(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const clearMatchesMutation = useMutation({
    mutationFn: () => getBridge().clearVideoMatches(queryVideo.id),
    onSuccess: () => {
      setActionError(null);
      setExpandedMatchId(null);
      setExpandedEvidenceSegmentId(null);
      void queryClient.invalidateQueries({ queryKey: ["video-matches", queryVideo.id] });
      void queryClient.invalidateQueries({ queryKey: ["video-detail", queryVideo.id] });
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const jobRunning = Boolean(activeJob && !TERMINAL_STATES.has(activeJob.status));
  const isMatchingJobActive = Boolean(
    jobRunning &&
      activeJob &&
      (activeJob.status === "SEARCHING_REFERENCES" ||
        activeJob.status === "MATCHING_SEGMENTS" ||
        activeJob.status === "QUEUED" ||
        activeJob.status === "INITIALIZING"),
  );

  const hasInputs =
    queryVideo.extracted_frame_count > 0 || queryVideo.audio_fingerprint_count > 0;

  const collections = collectionsQuery.data?.items ?? [];
  const collectionOptions = [
    { value: "all", label: "All Collections" },
    ...collections.map((col) => ({
      value: col.id,
      label: `${col.name} (${col.video_count + col.audio_count})`,
    })),
  ];

  const totalMatches = matchesQuery.data?.total_matches ?? 0;
  const totalSegments = matchesQuery.data?.total_segments ?? 0;
  const latestScanAt = matchesQuery.data?.latest_scan_at ?? null;
  const limitations = matchesQuery.data?.limitations ?? [];

  return (
    <section className="space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <GitCompareArrows className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">
            Temporal Matches &amp; Evidence
          </h2>
        </div>

        <div className="flex items-center gap-3 text-xs">
          {totalSegments > 0 ? (
            <StatusDot
              tone="warn"
              label={`${totalSegments} aligned ${totalSegments === 1 ? "segment" : "segments"} · ${totalMatches} ${totalMatches === 1 ? "reference" : "references"}`}
            />
          ) : latestScanAt ? (
            <StatusDot tone="ok" label="No aligned segments found" />
          ) : (
            <StatusDot tone="neutral" label="Not scanned yet" />
          )}
        </div>
      </div>

      {/* Controls Bar */}
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="w-44">
          <SelectField
            ariaLabel="Scope temporal matching by collection"
            value={collectionScope}
            onValueChange={setCollectionScope}
            options={collectionOptions}
          />
        </div>

        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Matching checks">
          <ToggleChip label="Mirror" active={enableMirror} onToggle={() => setEnableMirror((v) => !v)} />
          <ToggleChip
            label="Border Trim"
            active={enableBorderTrim}
            onToggle={() => setEnableBorderTrim((v) => !v)}
          />
          <ToggleChip label="Crop" active={enableCrop} onToggle={() => setEnableCrop((v) => !v)} />
          <ToggleChip label="Audio" active={includeAudio} onToggle={() => setIncludeAudio((v) => !v)} />
        </div>

        <div className="ml-auto flex items-center gap-2">
          {totalMatches > 0 ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={!desktopRuntime || clearMatchesMutation.isPending || jobRunning}
              onClick={() => clearMatchesMutation.mutate()}
              className="text-xs text-[var(--text-secondary)]"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              Clear
            </Button>
          ) : null}

          <Button
            type="button"
            size="sm"
            disabled={!desktopRuntime || startMatchMutation.isPending || jobRunning}
            onClick={() => startMatchMutation.mutate()}
          >
            {startMatchMutation.isPending || isMatchingJobActive ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {isMatchingJobActive ? "Matching…" : "Match Segments"}
          </Button>
        </div>
      </div>

      {!hasInputs ? (
        <p className="text-xs leading-relaxed text-[var(--text-muted)]">
          Extract keyframes or analyze audio for this clip to run temporal segment alignment and
          transformation checks (exact SHA-256 duplicates can still be checked immediately).
        </p>
      ) : null}

      {/* Active Job Progress */}
      {isMatchingJobActive && activeJob ? (
        <div className="space-y-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--text-secondary)]" aria-hidden="true" />
              <span className="font-medium text-[var(--text-primary)]">
                {formatJobStatusLabel(activeJob.status)}
              </span>
              {activeJob.current_step_message ? (
                <span className="text-[var(--text-secondary)]">
                  — {activeJob.current_step_message}
                </span>
              ) : null}
            </div>
            <div className="flex items-center gap-3">
              <span className="font-mono-data text-[var(--text-secondary)]">
                {Math.round(activeJob.progress_percent)}%
              </span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-6 px-2 text-xs"
                onClick={() => onCancelJob(activeJob.id)}
              >
                <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                Cancel
              </Button>
            </div>
          </div>
          <ProgressBar value={activeJob.progress_percent} />
        </div>
      ) : null}

      {actionError ? <ErrorBanner title="Segment matching failed" message={actionError} /> : null}
      {matchesQuery.isError ? (
        <ErrorBanner
          title="Unable to load persisted matches"
          message={(matchesQuery.error as IpcClientError).message}
          onRetry={() => void matchesQuery.refetch()}
        />
      ) : null}

      {/* Persisted Match Results */}
      {matchesQuery.isLoading ? (
        <div className="py-4 text-xs text-[var(--text-muted)]">Loading persisted matches…</div>
      ) : persistedMatches.length === 0 ? (
        <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-4 text-xs leading-relaxed text-[var(--text-secondary)]">
          {latestScanAt
            ? `Last scan (${formatTimestamp(latestScanAt)}) found no aligned visual or audio segments against your local reference library. Local comparison only — zero matches never confirm a video is copyright-free.`
            : "Run Match Segments to align continuous visual sequences and audio segments across your local Reference Library with mirror, border-trim, crop, color, and speed checks."}
        </div>
      ) : (
        <div className="space-y-3">
          {latestScanAt ? (
            <div className="flex flex-wrap items-center justify-between gap-2 border-y border-[var(--border-subtle)] py-2 text-xs text-[var(--text-secondary)]">
              <span className="font-mono-data">
                {totalMatches} matched {totalMatches === 1 ? "reference" : "references"} ·{" "}
                {totalSegments} aligned {totalSegments === 1 ? "segment" : "segments"}
              </span>
              <span className="font-mono-data text-[var(--text-muted)]">
                Saved {formatTimestamp(latestScanAt)}
              </span>
            </div>
          ) : null}

          <ul className="space-y-2.5">
            {persistedMatches.map((match) => (
              <PersistedMatchRow
                key={match.id}
                match={match}
                queryVideoId={queryVideo.id}
                desktopRuntime={desktopRuntime}
                expanded={expandedMatchId === match.id}
                expandedEvidenceSegmentId={expandedEvidenceSegmentId}
                focusedSegmentId={focusedSegmentId}
                onToggle={() =>
                  setExpandedMatchId((prev) => (prev === match.id ? null : match.id))
                }
                onToggleSegmentEvidence={(segId) =>
                  setExpandedEvidenceSegmentId((prev) => (prev === segId ? null : segId))
                }
                onSeekToTime={onSeekToTime}
                onOpenVideo={onOpenVideo}
              />
            ))}
          </ul>
        </div>
      )}

      {/* Explicit Offline & Non-Legal Disclaimer */}
      <div className="flex items-start gap-2 pt-1 text-[11px] leading-relaxed text-[var(--text-muted)]">
        <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <p>
          {limitations.length > 0
            ? limitations.join(" ")
            : "Preliminary local match evidence only — Kakapo VG is not YouTube Content ID, Meta Rights Manager, or legal clearance."}
        </p>
      </div>
    </section>
  );
}

function ToggleChip({
  label,
  active,
  onToggle,
}: {
  label: string;
  active: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onToggle}
      className={cn(
        "rounded-md border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
        active
          ? "border-[var(--border-strong)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
          : "border-[var(--border-subtle)] bg-transparent text-[var(--text-muted)] hover:text-[var(--text-secondary)]",
      )}
    >
      {label}
    </button>
  );
}

function PersistedMatchRow({
  match,
  queryVideoId,
  desktopRuntime,
  expanded,
  expandedEvidenceSegmentId,
  focusedSegmentId,
  onToggle,
  onToggleSegmentEvidence,
  onSeekToTime,
  onOpenVideo,
}: {
  match: PersistedMatch;
  queryVideoId: string;
  desktopRuntime: boolean;
  expanded: boolean;
  expandedEvidenceSegmentId: string | null;
  focusedSegmentId: string | null;
  onToggle: () => void;
  onToggleSegmentEvidence: (segmentId: string) => void;
  onSeekToTime?: (seconds: number) => void;
  onOpenVideo: (videoId: string) => void;
}) {
  const queryClient = useQueryClient();
  const [noteDraft, setNoteDraft] = useState(match.review_notes ?? "");
  const [noteSaved, setNoteSaved] = useState(false);
  const [noteError, setNoteError] = useState<string | null>(null);

  useEffect(() => {
    setNoteDraft(match.review_notes ?? "");
  }, [match.id, match.review_notes]);

  const saveNoteMutation = useMutation({
    mutationFn: () =>
      getBridge().updateMatchReviewNotes(match.id, noteDraft.trim() || null),
    onSuccess: () => {
      setNoteError(null);
      setNoteSaved(true);
      setTimeout(() => setNoteSaved(false), 1800);
      void queryClient.invalidateQueries({ queryKey: ["video-matches", queryVideoId] });
    },
    onError: (err) => {
      setNoteError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const tier = riskTierMeta(match.risk_category);
  const modality = deriveMatchModality(match);
  const refName =
    match.reference_video_name ?? match.reference_audio_name ?? "Local reference";
  const coveragePct = Math.round(match.coverage_ratio * 100);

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
          <span className="truncate font-medium text-[var(--text-primary)]" title={refName}>
            {refName}
          </span>
          <span className="shrink-0 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]">
            {modalityLabel(modality)}
          </span>
        </button>

        <div className="flex flex-wrap items-center gap-3">
          <StatusDot tone={tier.tone} label={tier.label} />
          <span className="font-mono-data text-[var(--text-secondary)]">
            {match.matched_duration_sec.toFixed(1)}s · {coveragePct}%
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

      {expanded ? (
        <div className="border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-3 space-y-2.5">
          <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{match.summary}</p>

          {match.segments.length > 0 ? (
            <ul className="divide-y divide-[var(--border-subtle)] rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40">
              {match.segments.map((seg) => (
                <SegmentRow
                  key={seg.id}
                  segment={seg}
                  desktopRuntime={desktopRuntime}
                  focused={focusedSegmentId === seg.id}
                  evidenceExpanded={expandedEvidenceSegmentId === seg.id}
                  onToggleEvidence={() => onToggleSegmentEvidence(seg.id)}
                  onSeekToTime={onSeekToTime}
                />
              ))}
            </ul>
          ) : null}

          {/* Manual Review Notes (Persisted to SQLite & Included in Exported Reports) */}
          <div className="space-y-2 border-t border-[var(--border-subtle)] pt-3">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor={`review-note-${match.id}`}
                className="text-[11px] font-medium text-[var(--text-secondary)]"
              >
                Manual Review Notes
              </label>
              <div className="flex items-center gap-2">
                {noteSaved ? (
                  <span className="inline-flex items-center gap-1 text-[11px] text-[var(--status-ok)]">
                    <Check className="h-3 w-3" aria-hidden="true" />
                    Saved
                  </span>
                ) : null}
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="h-6 px-2.5 text-[11px]"
                  disabled={
                    !desktopRuntime ||
                    saveNoteMutation.isPending ||
                    noteDraft.trim() === (match.review_notes ?? "").trim()
                  }
                  onClick={() => saveNoteMutation.mutate()}
                >
                  {saveNoteMutation.isPending ? "Saving…" : "Save Note"}
                </Button>
              </div>
            </div>
            <Textarea
              id={`review-note-${match.id}`}
              rows={2}
              placeholder="Document ownership context, license reference, or fair-use review notes…"
              className="min-h-[56px] text-xs"
              value={noteDraft}
              onChange={(e) => setNoteDraft(e.target.value)}
            />
            {noteError ? (
              <p role="alert" className="text-[11px] text-[var(--status-error)]">
                {noteError}
              </p>
            ) : null}
          </div>
        </div>
      ) : null}
    </li>
  );
}

function SegmentRow({
  segment,
  desktopRuntime,
  focused,
  evidenceExpanded,
  onToggleEvidence,
  onSeekToTime,
}: {
  segment: MatchSegment;
  desktopRuntime: boolean;
  focused: boolean;
  evidenceExpanded: boolean;
  onToggleEvidence: () => void;
  onSeekToTime?: (seconds: number) => void;
}) {
  return (
    <li
      className={cn(
        "px-3 py-2.5 text-xs transition-colors",
        focused ? "bg-[var(--nav-active-bg)]/60" : "",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => onSeekToTime?.(segment.query_start_sec)}
          className="font-mono-data text-left text-[var(--text-primary)] underline-offset-2 hover:underline cursor-pointer"
          title="Click to seek preview player to segment start"
        >
          Draft {formatPreciseTimecode(segment.query_start_sec)}–
          {formatPreciseTimecode(segment.query_end_sec)}{" "}
          <span className="text-[var(--text-muted)]">↔</span> Ref{" "}
          {formatPreciseTimecode(segment.ref_start_sec)}–
          {formatPreciseTimecode(segment.ref_end_sec)}
        </button>

        <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-secondary)]">
          <span className="font-mono-data">
            {segment.matched_duration_sec.toFixed(1)}s
            {segment.supporting_frame_count > 0
              ? ` · ${segment.supporting_frame_count} ${segment.supporting_frame_count === 1 ? "frame" : "frames"}`
              : ""}
          </span>
          <span className="font-mono-data text-[var(--text-primary)]">
            {Math.round(segment.confidence_score * 100)}% match
          </span>
          <button
            type="button"
            onClick={onToggleEvidence}
            className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            {evidenceExpanded ? (
              <ChevronDown className="h-3 w-3" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-3 w-3" aria-hidden="true" />
            )}
            Evidence ({segment.evidence.length})
          </button>
        </div>
      </div>

      {/* Modality + Transformation Indicator Badges */}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <span className="rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]">
          {modalityLabel(segment.modality)}
        </span>
        {segment.transformation_indicators.map((ind) => (
          <span
            key={ind}
            className="rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]"
          >
            {formatIndicatorLabel(ind)}
          </span>
        ))}
      </div>

      {/* Expandable Explainable Evidence Breakdown */}
      {evidenceExpanded && segment.evidence.length > 0 ? (
        <div className="mt-2.5 space-y-2 border-t border-[var(--border-subtle)] pt-2.5">
          {segment.evidence.map((ev) => (
            <EvidenceDetailItem key={ev.id} evidence={ev} desktopRuntime={desktopRuntime} />
          ))}
        </div>
      ) : null}
    </li>
  );
}

function EvidenceDetailItem({
  evidence,
  desktopRuntime,
}: {
  evidence: MatchEvidence;
  desktopRuntime: boolean;
}) {
  const queryUrl = evidence.query_frame_id
    ? buildFrameImageUrl(evidence.query_frame_id, desktopRuntime)
    : null;
  const refUrl = evidence.reference_frame_id
    ? buildFrameImageUrl(evidence.reference_frame_id, desktopRuntime)
    : null;

  return (
    <div className="rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2.5 text-[11px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-[var(--text-primary)]">
          {formatEvidenceCategory(evidence.evidence_category)} ·{" "}
          <span className="font-mono-data font-normal text-[var(--text-secondary)]">
            {evidence.detection_method}
          </span>
        </span>
        <span className="font-mono-data text-[var(--text-muted)]">
          {evidence.metric_name}: {evidence.metric_value.toFixed(3)} · {evidence.algorithm_version}
        </span>
      </div>

      <p className="mt-1 leading-relaxed text-[var(--text-secondary)]">{evidence.explanation}</p>

      {queryUrl && refUrl ? (
        <div className="mt-2 grid grid-cols-2 gap-2 max-w-sm">
          <div>
            <div className="font-mono-data mb-1 text-[10px] text-[var(--text-muted)]">
              Draft{" "}
              {evidence.query_timestamp_sec != null
                ? formatPreciseTimecode(evidence.query_timestamp_sec)
                : ""}
            </div>
            <img
              src={queryUrl}
              alt="Query keyframe preview"
              className="aspect-video w-full rounded border border-[var(--border-subtle)] object-cover bg-black"
            />
          </div>
          <div>
            <div className="font-mono-data mb-1 text-[10px] text-[var(--text-muted)]">
              Reference{" "}
              {evidence.reference_timestamp_sec != null
                ? formatPreciseTimecode(evidence.reference_timestamp_sec)
                : ""}
            </div>
            <img
              src={refUrl}
              alt="Reference keyframe preview"
              className="aspect-video w-full rounded border border-[var(--border-subtle)] object-cover bg-black"
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}
