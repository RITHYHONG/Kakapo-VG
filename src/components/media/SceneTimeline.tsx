import { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Clapperboard,
  Loader2,
  SlidersHorizontal,
  StopCircle,
  X,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { ProgressBar } from "@/components/ui/primitives";
import { getBridge } from "@/lib/ipc-client";
import { cn, formatPreciseTimecode } from "@/lib/utils";
import type {
  JobRecord,
  SceneDetectorType,
  SceneRecord,
  SceneSensitivity,
  VideoRecord,
} from "@/types/ipc";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

export const SCENE_DETECTOR_OPTIONS = [
  { value: "adaptive", label: "Adaptive (Recommended)" },
  { value: "content", label: "Content Cuts" },
];

export const SCENE_SENSITIVITY_OPTIONS = [
  { value: "low", label: "Low — Fewer cuts" },
  { value: "default", label: "Default — Balanced" },
  { value: "high", label: "High — More sensitive" },
];

function formatDetectorName(name: string | null | undefined): string {
  if (name === "AdaptiveDetector" || name === "adaptive") return "Adaptive";
  if (name === "ContentDetector" || name === "content") return "Content Cuts";
  return name ?? "";
}

interface SceneTimelineProps {
  video: VideoRecord;
  scenes: SceneRecord[];
  detectorName: string | null;
  totalDurationSec: number | null;
  loading: boolean;
  error: string | null;
  selectedSceneId: string | null;
  onSelectScene: (scene: SceneRecord | null) => void;
  detector: SceneDetectorType;
  onDetectorChange: (detector: SceneDetectorType) => void;
  sensitivity: SceneSensitivity;
  onSensitivityChange: (sensitivity: SceneSensitivity) => void;
  activeJob: JobRecord | null;
  detectPending: boolean;
  actionError?: string | null;
  onDetectScenes: () => void;
  onCancelJob: (jobId: string) => void;
}

export function SceneTimeline({
  video,
  scenes,
  detectorName,
  totalDurationSec,
  loading,
  error,
  selectedSceneId,
  onSelectScene,
  detector,
  onDetectorChange,
  sensitivity,
  onSensitivityChange,
  activeJob,
  detectPending,
  actionError = null,
  onDetectScenes,
  onCancelJob,
}: SceneTimelineProps) {
  const desktopRuntime = getBridge().isDesktopRuntime();
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const [hoveredSceneId, setHoveredSceneId] = useState<string | null>(null);

  const isDetecting = Boolean(
    activeJob &&
      !TERMINAL_STATES.has(activeJob.status) &&
      activeJob.status === "DETECTING_SCENES",
  );

  const computedTotalDuration =
    totalDurationSec && totalDurationSec > 0
      ? totalDurationSec
      : scenes.reduce((sum, s) => sum + Math.max(0.1, s.duration_sec), 0);

  const selectedScene = scenes.find((s) => s.id === selectedSceneId) ?? null;
  const inspectedScene =
    scenes.find((s) => s.id === hoveredSceneId) ?? selectedScene ?? null;

  return (
    <section
      aria-labelledby="scene-timeline-heading"
      className="space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3
            id="scene-timeline-heading"
            className="text-sm font-semibold text-[var(--text-primary)]"
          >
            Scene Timeline
          </h3>
          <p className="mt-0.5 text-xs text-[var(--text-muted)]">
            {scenes.length > 0
              ? `${scenes.length} ${scenes.length === 1 ? "scene" : "scenes"}${
                  detectorName ? ` · ${formatDetectorName(detectorName)}` : ""
                } · Click any shot to jump and filter keyframes`
              : "Detect shot boundaries locally to segment this video into scenes."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-expanded={optionsOpen}
            onClick={() => setOptionsOpen((v) => !v)}
            className="text-xs"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            Detector
          </Button>

          {isDetecting && activeJob ? (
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
              variant={scenes.length > 0 ? "secondary" : "default"}
              size="sm"
              disabled={!desktopRuntime || detectPending}
              onClick={onDetectScenes}
            >
              {detectPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Clapperboard className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {scenes.length > 0 ? "Re-detect" : "Detect Scenes"}
            </Button>
          )}
        </div>
      </div>

      {/* Progressive Disclosure: Detector & Sensitivity Options */}
      {optionsOpen ? (
        <div className="grid grid-cols-1 gap-3 rounded-md bg-[var(--bg-elevated)] p-3.5 sm:grid-cols-2">
          <div>
            <label
              id="timeline-detector-label"
              htmlFor="timeline-detector"
              className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
            >
              Scene Detector
            </label>
            <SelectField
              id="timeline-detector"
              ariaLabelledBy="timeline-detector-label"
              value={detector}
              onValueChange={(v) => onDetectorChange(v as SceneDetectorType)}
              options={SCENE_DETECTOR_OPTIONS}
            />
          </div>
          <div>
            <label
              id="timeline-sensitivity-label"
              htmlFor="timeline-sensitivity"
              className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
            >
              Sensitivity
            </label>
            <SelectField
              id="timeline-sensitivity"
              ariaLabelledBy="timeline-sensitivity-label"
              value={sensitivity}
              onValueChange={(v) => onSensitivityChange(v as SceneSensitivity)}
              options={SCENE_SENSITIVITY_OPTIONS}
            />
          </div>
        </div>
      ) : null}

      {isDetecting && activeJob ? (
        <div className="space-y-1.5 rounded-md bg-[var(--bg-elevated)] px-3.5 py-3">
          <div className="flex items-center justify-between gap-3 text-xs">
            <span className="flex items-center gap-2 text-[var(--text-primary)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              {activeJob.current_step_message ?? "Detecting shot boundaries locally…"}
            </span>
            <span className="font-mono-data text-[var(--text-secondary)]">
              {Math.round(activeJob.progress_percent)}%
            </span>
          </div>
          <ProgressBar
            value={activeJob.progress_percent}
            label={`Scene detection progress for ${video.display_name}`}
          />
        </div>
      ) : null}

      {actionError ? <ErrorBanner title="Scene detection failed" message={actionError} /> : null}
      {error ? <ErrorBanner title="Unable to load scenes" message={error} /> : null}

      {loading ? (
        <div className="h-10 animate-pulse rounded-md bg-[var(--bg-elevated)]" />
      ) : scenes.length === 0 ? (
        <div className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-6 text-center text-xs text-[var(--text-secondary)]">
          No shot boundaries recorded yet. Run Detect Scenes to map cuts and transitions.
        </div>
      ) : (
        <div className="space-y-3">
          {/* Proportional Horizontal Scene Timeline Bar */}
          <div
            role="group"
            aria-label="Proportional scene timeline"
            className="flex h-9 w-full items-stretch gap-px overflow-hidden rounded-md border border-[var(--border-subtle)] bg-[var(--border-subtle)]"
          >
            {scenes.map((scene, idx) => {
              const weight = Math.max(0.1, scene.duration_sec);
              const pct =
                computedTotalDuration > 0
                  ? Math.max(1.5, (weight / computedTotalDuration) * 100)
                  : 100 / scenes.length;
              const isSelected = scene.id === selectedSceneId;
              const tooltip = `Scene #${scene.scene_index + 1} · ${formatPreciseTimecode(
                scene.start_time_sec,
              )} – ${formatPreciseTimecode(scene.end_time_sec)} (${scene.duration_sec.toFixed(
                1,
              )}s) · ${scene.frame_count} ${scene.frame_count === 1 ? "frame" : "frames"}`;

              return (
                <button
                  key={scene.id}
                  type="button"
                  title={tooltip}
                  aria-label={tooltip}
                  aria-pressed={isSelected}
                  style={{ flexGrow: pct, flexBasis: 0 }}
                  onMouseEnter={() => setHoveredSceneId(scene.id)}
                  onMouseLeave={() => setHoveredSceneId(null)}
                  onFocus={() => setHoveredSceneId(scene.id)}
                  onBlur={() => setHoveredSceneId(null)}
                  onClick={() => onSelectScene(isSelected ? null : scene)}
                  className={cn(
                    "relative min-w-[6px] transition-colors duration-150 cursor-pointer focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--focus-ring)]",
                    isSelected
                      ? "bg-[var(--text-primary)] text-[var(--bg-canvas)]"
                      : idx % 2 === 0
                        ? "bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:bg-[var(--nav-active-bg)] hover:text-[var(--text-primary)]"
                        : "bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--nav-active-bg)] hover:text-[var(--text-primary)]",
                  )}
                >
                  {pct >= 7 ? (
                    <span className="font-mono-data block truncate px-1.5 text-[11px] font-medium">
                      {scene.scene_index + 1}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>

          {/* Live Readout + Reset Filter + Collapsible Scene List Toggle */}
          <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex flex-wrap items-center gap-2.5 text-[var(--text-secondary)]">
              {inspectedScene ? (
                <span className="font-mono-data">
                  Scene #{inspectedScene.scene_index + 1} ·{" "}
                  {formatPreciseTimecode(inspectedScene.start_time_sec)} –{" "}
                  {formatPreciseTimecode(inspectedScene.end_time_sec)} (
                  {inspectedScene.duration_sec.toFixed(1)}s) · {inspectedScene.frame_count}{" "}
                  {inspectedScene.frame_count === 1 ? "frame" : "frames"}
                </span>
              ) : (
                <span className="font-mono-data text-[var(--text-muted)]">
                  00:00.0 – {formatPreciseTimecode(computedTotalDuration)}
                </span>
              )}

              {selectedScene ? (
                <button
                  type="button"
                  onClick={() => onSelectScene(null)}
                  className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-primary)] hover:border-[var(--border-strong)] cursor-pointer"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                  All Scenes
                </button>
              ) : null}
            </div>

            <button
              type="button"
              aria-expanded={listOpen}
              onClick={() => setListOpen((v) => !v)}
              className="inline-flex items-center gap-1 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer select-none"
            >
              {listOpen ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              Scene List ({scenes.length})
            </button>
          </div>

          {/* Collapsible Compact Hairline Scene Table */}
          {listOpen ? (
            <div className="max-h-56 overflow-y-auto rounded-md border border-[var(--border-subtle)]">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 bg-[var(--bg-surface)]">
                  <tr className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                    <th className="px-3 py-2 font-medium">Scene</th>
                    <th className="px-3 py-2 font-medium">Time Range</th>
                    <th className="px-3 py-2 font-medium">Duration</th>
                    <th className="px-3 py-2 text-right font-medium">Keyframes</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {scenes.map((scene) => {
                    const isSelected = scene.id === selectedSceneId;
                    return (
                      <tr
                        key={scene.id}
                        className={cn(
                          "transition-colors",
                          isSelected
                            ? "bg-[var(--nav-active-bg)]"
                            : "hover:bg-[var(--bg-elevated)]",
                        )}
                      >
                        <td className="px-3 py-2">
                          <button
                            type="button"
                            onClick={() => onSelectScene(isSelected ? null : scene)}
                            className="font-mono-data font-medium text-[var(--text-primary)] hover:underline cursor-pointer"
                          >
                            Scene #{scene.scene_index + 1}
                          </button>
                        </td>
                        <td className="font-mono-data px-3 py-2 text-[var(--text-secondary)]">
                          {formatPreciseTimecode(scene.start_time_sec)} –{" "}
                          {formatPreciseTimecode(scene.end_time_sec)}
                        </td>
                        <td className="font-mono-data px-3 py-2 text-[var(--text-secondary)]">
                          {scene.duration_sec.toFixed(1)}s
                        </td>
                        <td className="font-mono-data px-3 py-2 text-right text-[var(--text-muted)]">
                          {scene.frame_count}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}
