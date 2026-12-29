import { useState } from "react";
import { Layers } from "lucide-react";
import { cn, formatPreciseTimecode } from "@/lib/utils";
import type { MatchSegment, PersistedMatch } from "@/types/ipc";

interface ComparisonTimelineProps {
  durationSec: number;
  matches: PersistedMatch[];
  selectedSegmentId: string | null;
  onSelectSegment: (matchId: string, segment: MatchSegment) => void;
}

interface TimelineEntry {
  matchId: string;
  refName: string;
  segment: MatchSegment;
}

const TRACK_CONFIG = [
  {
    key: "multimodal",
    label: "Multimodal",
    barClass: "bg-[var(--status-error-dot)]/85 hover:bg-[var(--status-error-dot)]",
    dotClass: "bg-[var(--status-error-dot)]",
  },
  {
    key: "visual",
    label: "Visual",
    barClass: "bg-[var(--status-warn-dot)]/85 hover:bg-[var(--status-warn-dot)]",
    dotClass: "bg-[var(--status-warn-dot)]",
  },
  {
    key: "audio",
    label: "Audio",
    barClass: "bg-[var(--status-info-dot)]/85 hover:bg-[var(--status-info-dot)]",
    dotClass: "bg-[var(--status-info-dot)]",
  },
] as const;

export function ComparisonTimeline({
  durationSec,
  matches,
  selectedSegmentId,
  onSelectSegment,
}: ComparisonTimelineProps) {
  const [hovered, setHovered] = useState<TimelineEntry | null>(null);

  const entries: TimelineEntry[] = matches.flatMap((m) => {
    const refName = m.reference_video_name ?? m.reference_audio_name ?? "Local reference";
    return m.segments.map((segment) => ({ matchId: m.id, refName, segment }));
  });

  if (entries.length === 0) {
    return null;
  }

  const maxSegEnd = entries.reduce((acc, item) => Math.max(acc, item.segment.query_end_sec), 0);
  const safeDuration = Math.max(1, durationSec > 0 ? durationSec : maxSegEnd);

  const activeTracks = TRACK_CONFIG.filter((t) =>
    entries.some((e) => e.segment.modality === t.key),
  );

  const ticks = [0, 0.25, 0.5, 0.75, 1.0].map((frac) => ({
    frac,
    sec: safeDuration * frac,
  }));

  return (
    <section
      aria-label="Comparison timeline"
      className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Layers className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">
            Comparison Timeline
          </h2>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-secondary)]">
          {activeTracks.map((t) => (
            <span key={t.key} className="inline-flex items-center gap-1.5">
              <span className={cn("h-2 w-2 rounded-full", t.dotClass)} aria-hidden="true" />
              {t.label}
            </span>
          ))}
        </div>
      </div>

      {/* Time Ruler */}
      <div className="space-y-2">
        <div className="flex items-center justify-between pl-20 font-mono-data text-[10px] text-[var(--text-muted)]">
          {ticks.map((tick) => (
            <span key={tick.frac}>{formatPreciseTimecode(tick.sec)}</span>
          ))}
        </div>

        {/* Stacked Modality Tracks */}
        <div className="space-y-2">
          {activeTracks.map((track) => {
            const trackItems = entries.filter((e) => e.segment.modality === track.key);
            return (
              <div key={track.key} className="flex items-center gap-3">
                <div className="w-17 shrink-0 text-[11px] font-medium text-[var(--text-secondary)]">
                  {track.label}
                </div>
                <div className="relative h-6 flex-1 overflow-hidden rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)]">
                  {trackItems.map((item) => {
                    const leftPct = Math.max(
                      0,
                      Math.min(100, (item.segment.query_start_sec / safeDuration) * 100),
                    );
                    const widthPct = Math.max(
                      2.2,
                      Math.min(
                        100 - leftPct,
                        ((item.segment.query_end_sec - item.segment.query_start_sec) /
                          safeDuration) *
                          100,
                      ),
                    );
                    const isSelected = selectedSegmentId === item.segment.id;
                    const label = `${item.refName}: Draft ${formatPreciseTimecode(
                      item.segment.query_start_sec,
                    )}–${formatPreciseTimecode(item.segment.query_end_sec)} vs Ref ${formatPreciseTimecode(
                      item.segment.ref_start_sec,
                    )}–${formatPreciseTimecode(item.segment.ref_end_sec)}`;

                    return (
                      <button
                        key={item.segment.id}
                        type="button"
                        aria-label={label}
                        title={label}
                        onClick={() => onSelectSegment(item.matchId, item.segment)}
                        onMouseEnter={() => setHovered(item)}
                        onMouseLeave={() => setHovered(null)}
                        onFocus={() => setHovered(item)}
                        onBlur={() => setHovered(null)}
                        style={{
                          left: `${leftPct}%`,
                          width: `${widthPct}%`,
                        }}
                        className={cn(
                          "absolute top-1 bottom-1 rounded-sm transition-all cursor-pointer",
                          track.barClass,
                          isSelected
                            ? "ring-2 ring-[var(--text-primary)] ring-offset-1 ring-offset-[var(--bg-elevated)]"
                            : "",
                        )}
                      />
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Interactive Status Footer */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2.5 text-xs">
        {hovered ? (
          <>
            <span className="truncate font-medium text-[var(--text-primary)]">
              {hovered.refName}
            </span>
            <span className="font-mono-data text-[11px] text-[var(--text-secondary)]">
              Draft {formatPreciseTimecode(hovered.segment.query_start_sec)}–
              {formatPreciseTimecode(hovered.segment.query_end_sec)} ↔ Ref{" "}
              {formatPreciseTimecode(hovered.segment.ref_start_sec)}–
              {formatPreciseTimecode(hovered.segment.ref_end_sec)} ·{" "}
              {Math.round(hovered.segment.confidence_score * 100)}%
            </span>
          </>
        ) : (
          <span className="text-[11px] text-[var(--text-muted)]">
            Click any highlighted segment bar to seek the preview and inspect matching frame
            evidence below.
          </span>
        )}
      </div>
    </section>
  );
}
