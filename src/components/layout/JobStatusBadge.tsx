import { StatusDot, type StatusTone } from "@/components/ui/badge";
import type { JobStatus } from "@/types/ipc";

const STATUS_MAP: Record<JobStatus, { label: string; tone: StatusTone }> = {
  QUEUED: { label: "Queued", tone: "neutral" },
  INITIALIZING: { label: "Preparing", tone: "info" },
  EXTRACTING_METADATA: { label: "Inspecting media", tone: "info" },
  EXTRACTING_FRAMES: { label: "Sampling frames", tone: "info" },
  DETECTING_SCENES: { label: "Detecting scenes", tone: "info" },
  GENERATING_EMBEDDINGS: { label: "Analyzing visuals", tone: "info" },
  ANALYZING_AUDIO: { label: "Analyzing audio", tone: "info" },
  SEARCHING_REFERENCES: { label: "Searching library", tone: "info" },
  MATCHING_SEGMENTS: { label: "Aligning matches", tone: "info" },
  GENERATING_REPORT: { label: "Finalizing report", tone: "info" },
  COMPLETED: { label: "Completed", tone: "ok" },
  FAILED: { label: "Needs attention", tone: "error" },
  CANCELLED: { label: "Cancelled", tone: "warn" },
};

export function JobStatusBadge({ status }: { status: JobStatus }) {
  const cfg = STATUS_MAP[status] ?? { label: status, tone: "neutral" as const };
  return <StatusDot tone={cfg.tone} label={cfg.label} />;
}

export function formatJobStatusLabel(status: string): string {
  const entry = STATUS_MAP[status as JobStatus];
  return entry ? entry.label : status;
}
