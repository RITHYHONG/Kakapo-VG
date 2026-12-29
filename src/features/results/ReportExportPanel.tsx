import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Download,
  FileText,
  Loader2,
  ShieldAlert,
  StopCircle,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot, type StatusTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ProgressBar } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatBytes, formatTimestamp } from "@/lib/utils";
import type { JobRecord, RiskCategory, VideoRecord } from "@/types/ipc";

interface ReportExportPanelProps {
  queryVideo: VideoRecord;
  activeJob: JobRecord | null;
  onJobStarted: (jobId: string) => void;
  onCancelJob: (jobId: string) => void;
}

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

export function riskBadgeMeta(risk: RiskCategory): { label: string; tone: StatusTone } {
  switch (risk) {
    case "HIGH":
      return { label: "High Risk", tone: "error" };
    case "MEDIUM":
      return { label: "Medium Risk", tone: "warn" };
    case "REVIEW_REQUIRED":
      return { label: "Review Required", tone: "info" };
    default:
      return { label: "Low Risk", tone: "ok" };
  }
}

function buildSuggestedFilename(videoName: string, format: "pdf" | "markdown"): string {
  const safe = videoName
    .replace(/[^a-zA-Z0-9._-]+/g, "_")
    .replace(/^[._]+|[._]+$/g, "")
    .slice(0, 48);
  const ext = format === "pdf" ? "pdf" : "md";
  return `kakapo-vg-report-${safe || "investigation"}.${ext}`;
}

export function ReportExportPanel({
  queryVideo,
  activeJob,
  onJobStarted,
  onCancelJob,
}: ReportExportPanelProps) {
  const queryClient = useQueryClient();
  const desktopRuntime = getBridge().isDesktopRuntime();

  const [licensingVerified, setLicensingVerified] = useState(false);
  const [licensingNote, setLicensingNote] = useState("");
  const [previewOpen, setPreviewOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);

  useEffect(() => {
    setLicensingVerified(false);
    setLicensingNote("");
    setPreviewOpen(false);
    setActionError(null);
    setExportNotice(null);
  }, [queryVideo.id]);

  const reportsQuery = useQuery({
    queryKey: ["video-reports", queryVideo.id],
    queryFn: () => getBridge().listReports({ video_id: queryVideo.id }),
    retry: false,
  });

  const generateMutation = useMutation({
    mutationFn: () =>
      getBridge().generateVideoReport({
        video_id: queryVideo.id,
        include_pdf: true,
        licensing_verified: licensingVerified,
        licensing_note: licensingVerified && licensingNote.trim() ? licensingNote.trim() : undefined,
      }),
    onSuccess: (job) => {
      setActionError(null);
      setExportNotice(null);
      onJobStarted(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const exportMutation = useMutation({
    mutationFn: async ({
      reportId,
      format,
    }: {
      reportId: string;
      format: "pdf" | "markdown";
    }) => {
      const dest = await getBridge().pickSaveReportPath(
        buildSuggestedFilename(queryVideo.display_name, format),
        format,
      );
      if (!dest) return null;
      return getBridge().exportReportFile({
        report_id: reportId,
        format,
        destination_path: dest,
      });
    },
    onSuccess: (res) => {
      setActionError(null);
      if (res) {
        setExportNotice(
          `Saved ${res.format.toUpperCase()} (${formatBytes(res.size_bytes)}) to ${res.exported_path}`,
        );
      }
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const jobRunning = Boolean(activeJob && !TERMINAL_STATES.has(activeJob.status));
  const isGenerating = Boolean(
    jobRunning &&
      activeJob &&
      (activeJob.status === "GENERATING_REPORT" ||
        activeJob.status === "QUEUED" ||
        activeJob.status === "INITIALIZING"),
  );

  const reports = reportsQuery.data?.items ?? [];
  const latest = reports[0] ?? null;
  const latestMeta = latest ? riskBadgeMeta(latest.overall_risk) : null;

  return (
    <section className="space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">
            Investigation Report &amp; Export
          </h2>
        </div>

        <div className="flex items-center gap-3 text-xs">
          {latestMeta ? (
            <StatusDot tone={latestMeta.tone} label={latestMeta.label} />
          ) : (
            <StatusDot tone="neutral" label="No report generated" />
          )}
        </div>
      </div>

      {/* Generation Controls & Optional Self-Reported Licensing Attestation */}
      <div className="space-y-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer select-none">
            <input
              type="checkbox"
              checked={licensingVerified}
              onChange={(e) => setLicensingVerified(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-[var(--border-strong)] accent-[var(--text-primary)]"
            />
            <span>I have verified ownership or licensing for matched footage</span>
          </label>

          <Button
            type="button"
            size="sm"
            disabled={!desktopRuntime || generateMutation.isPending || jobRunning}
            onClick={() => generateMutation.mutate()}
          >
            {generateMutation.isPending || isGenerating ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {latest ? "Regenerate Report" : "Generate Report"}
          </Button>
        </div>

        {licensingVerified ? (
          <Input
            aria-label="Licensing or ownership reference note"
            placeholder="Optional license ID, studio clearance, or receipt note…"
            className="text-xs"
            value={licensingNote}
            onChange={(e) => setLicensingNote(e.target.value)}
          />
        ) : null}
      </div>

      {/* Active Report Job Progress */}
      {isGenerating && activeJob ? (
        <div className="space-y-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3">
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="text-[var(--text-primary)]">
              {activeJob.current_step_message ?? "Generating PDF and Markdown report…"}
            </span>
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

      {actionError ? <ErrorBanner title="Report operation failed" message={actionError} /> : null}

      {exportNotice ? (
        <div className="flex items-center gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-xs text-[var(--text-primary)]">
          <Check className="h-3.5 w-3.5 shrink-0 text-[var(--status-ok)]" aria-hidden="true" />
          <span className="truncate" title={exportNotice}>
            {exportNotice}
          </span>
        </div>
      ) : null}

      {/* Latest Report Summary & Export Actions */}
      {latest ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3 border-y border-[var(--border-subtle)] py-2.5 text-xs">
            <div className="flex flex-wrap items-center gap-3 text-[var(--text-secondary)]">
              <span className="font-mono-data">
                Scope: {latest.scan_scope === "local_and_online" ? "Local + Online" : "Local only"}
              </span>
              <span>·</span>
              <span className="font-mono-data">
                Refs searched: {latest.references_searched_count}
              </span>
              <span>·</span>
              <span>Audio: {latest.audio_checked ? "Checked" : "Not checked"}</span>
              <span>·</span>
              <span>
                Licensing: {latest.licensing_verified ? "User-attested" : "Unverified"}
              </span>
              {latest.source_candidate_count > 0 ? (
                <>
                  <span>·</span>
                  <span className="font-mono-data">
                    External sources: {latest.source_candidate_count}
                  </span>
                </>
              ) : null}
              <span>·</span>
              <span className="font-mono-data text-[var(--text-muted)]">
                {formatTimestamp(latest.created_at)}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={!desktopRuntime || !latest.has_pdf || exportMutation.isPending}
                onClick={() => exportMutation.mutate({ reportId: latest.id, format: "pdf" })}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                Export PDF
                {latest.pdf_size_bytes > 0 ? (
                  <span className="font-mono-data text-[10px] text-[var(--text-muted)]">
                    ({formatBytes(latest.pdf_size_bytes)})
                  </span>
                ) : null}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={!desktopRuntime || exportMutation.isPending}
                onClick={() => exportMutation.mutate({ reportId: latest.id, format: "markdown" })}
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                Export Markdown
              </Button>
            </div>
          </div>

          <div>
            <button
              type="button"
              aria-expanded={previewOpen}
              onClick={() => setPreviewOpen((v) => !v)}
              className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              {previewOpen ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              Preview report summary ({reports.length}{" "}
              {reports.length === 1 ? "saved revision" : "saved revisions"})
            </button>
            {previewOpen ? (
              <pre className="font-mono-data mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 text-[11px] leading-relaxed text-[var(--text-primary)]">
                {latest.summary_markdown}
              </pre>
            ) : null}
          </div>

          {latest.limitations.length > 0 ? (
            <div className="flex items-start gap-2 text-[11px] leading-relaxed text-[var(--text-muted)]">
              <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <p>{latest.limitations.join(" ")}</p>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="text-xs leading-relaxed text-[var(--text-muted)]">
          Generate a local PDF &amp; Markdown investigation report combining detected visual/audio
          matches, manual review notes, model versions, and mandatory scope disclosures.
        </p>
      )}
    </section>
  );
}
