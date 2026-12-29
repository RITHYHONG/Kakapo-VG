import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  Download,
  FileText,
  History as HistoryIcon,
  RefreshCw,
  RotateCcw,
  StopCircle,
  Trash2,
} from "lucide-react";
import { formatJobStatusLabel, JobStatusBadge } from "@/components/layout/JobStatusBadge";
import { riskBadgeMeta } from "@/features/results/ReportExportPanel";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { Dialog, DialogContent, ProgressBar } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { cn, formatBytes, formatTimestamp } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import type { ReportRecord, RiskCategory } from "@/types/ipc";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

const STATUS_FILTER_OPTIONS = [
  { value: "all", label: "All Activity" },
  { value: "COMPLETED", label: "Completed" },
  { value: "FAILED", label: "Needs Attention" },
  { value: "CANCELLED", label: "Cancelled" },
  { value: "QUEUED", label: "Queued" },
  { value: "EXTRACTING_METADATA", label: "Inspecting Media" },
  { value: "DETECTING_SCENES", label: "Detecting Scenes" },
  { value: "EXTRACTING_FRAMES", label: "Sampling Frames" },
  { value: "GENERATING_EMBEDDINGS", label: "Analyzing Visuals" },
  { value: "ANALYZING_AUDIO", label: "Analyzing Audio" },
  { value: "SEARCHING_REFERENCES", label: "Searching Library" },
  { value: "MATCHING_SEGMENTS", label: "Aligning Matches" },
  { value: "GENERATING_REPORT", label: "Finalizing Report" },
];

const RISK_FILTER_OPTIONS = [
  { value: "all", label: "All Risk Tiers" },
  { value: "HIGH", label: "High Risk" },
  { value: "MEDIUM", label: "Medium Risk" },
  { value: "REVIEW_REQUIRED", label: "Review Required" },
  { value: "LOW", label: "Low Risk" },
];

function buildSuggestedFilename(videoName: string | null | undefined, format: "pdf" | "markdown"): string {
  const safe = (videoName ?? "investigation")
    .replace(/[^a-zA-Z0-9._-]+/g, "_")
    .replace(/^[._]+|[._]+$/g, "")
    .slice(0, 48);
  return `kakapo-vg-report-${safe || "investigation"}.${format === "pdf" ? "pdf" : "md"}`;
}

export function HistoryView() {
  const queryClient = useQueryClient();
  const historyTab = useAppStore((s) => s.historyTab);
  const setHistoryTab = useAppStore((s) => s.setHistoryTab);
  const selectedJobId = useAppStore((s) => s.selectedJobId);
  const selectJob = useAppStore((s) => s.selectJob);
  const selectVideo = useAppStore((s) => s.selectVideo);
  const statusFilter = useAppStore((s) => s.historyStatusFilter);
  const setStatusFilter = useAppStore((s) => s.setHistoryStatusFilter);

  const [techOpen, setTechOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [riskFilter, setRiskFilter] = useState<string>("all");
  const [selectedReportId, setSelectedReportId] = useState<string | null>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [pendingDeleteReport, setPendingDeleteReport] = useState<ReportRecord | null>(null);

  const desktopRuntime = getBridge().isDesktopRuntime();

  const jobsQuery = useQuery({
    queryKey: ["jobs", statusFilter],
    queryFn: () =>
      getBridge().listJobs({
        status: statusFilter === "all" ? undefined : statusFilter,
      }),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((j) => !TERMINAL_STATES.has(j.status)) ? 1000 : false;
    },
    retry: false,
  });

  const reportsQuery = useQuery({
    queryKey: ["reports", riskFilter],
    queryFn: () =>
      getBridge().listReports({
        risk: riskFilter === "all" ? undefined : (riskFilter as RiskCategory),
      }),
    retry: false,
  });

  const activeJobId = selectedJobId ?? jobsQuery.data?.items[0]?.id ?? null;

  const jobDetailQuery = useQuery({
    queryKey: ["job-detail", activeJobId],
    queryFn: () => getBridge().getJob(activeJobId!),
    enabled: Boolean(activeJobId) && historyTab === "jobs",
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status && !TERMINAL_STATES.has(status) ? 1000 : false;
    },
    retry: false,
  });

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => getBridge().cancelJob(jobId),
    onSuccess: () => {
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["job-detail", activeJobId] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const retryMutation = useMutation({
    mutationFn: (jobId: string) => getBridge().retryJob(jobId),
    onSuccess: (res) => {
      setActionError(null);
      selectJob(res.job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const exportReportMutation = useMutation({
    mutationFn: async ({
      report,
      format,
    }: {
      report: ReportRecord;
      format: "pdf" | "markdown";
    }) => {
      const dest = await getBridge().pickSaveReportPath(
        buildSuggestedFilename(report.video_name, format),
        format,
      );
      if (!dest) return null;
      return getBridge().exportReportFile({
        report_id: report.id,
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

  const deleteReportMutation = useMutation({
    mutationFn: (reportId: string) => getBridge().deleteReport(reportId),
    onSuccess: (res) => {
      setActionError(null);
      setPendingDeleteReport(null);
      if (selectedReportId === res.deleted_report_id) {
        setSelectedReportId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["reports"] });
      void queryClient.invalidateQueries({ queryKey: ["video-reports"] });
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
      void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const jobs = jobsQuery.data?.items ?? [];
  const detail = jobDetailQuery.data;
  const reports = reportsQuery.data?.items ?? [];
  const activeReport =
    reports.find((r) => r.id === selectedReportId) ?? reports[0] ?? null;

  return (
    <div className="space-y-5">
      {/* Top Tab Bar: Scan Jobs | Generated Reports */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-3">
        <div
          role="tablist"
          aria-label="History view tabs"
          className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={historyTab === "jobs"}
            onClick={() => setHistoryTab("jobs")}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
              historyTab === "jobs"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            <HistoryIcon className="h-3.5 w-3.5" aria-hidden="true" />
            Scan Jobs ({jobsQuery.data?.total ?? 0})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={historyTab === "reports"}
            onClick={() => setHistoryTab("reports")}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
              historyTab === "reports"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
            )}
          >
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            Generated Reports ({reportsQuery.data?.total ?? 0})
          </button>
        </div>

        <div className="flex items-center gap-2.5">
          {historyTab === "jobs" ? (
            <div className="w-48">
              <SelectField
                ariaLabel="Filter history by status"
                value={statusFilter}
                onValueChange={setStatusFilter}
                options={STATUS_FILTER_OPTIONS}
              />
            </div>
          ) : (
            <div className="w-44">
              <SelectField
                ariaLabel="Filter reports by risk tier"
                value={riskFilter}
                onValueChange={setRiskFilter}
                options={RISK_FILTER_OPTIONS}
              />
            </div>
          )}

          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              if (historyTab === "jobs") {
                void jobsQuery.refetch();
              } else {
                void reportsQuery.refetch();
              }
            }}
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Refresh
          </Button>
        </div>
      </div>

      {actionError ? <ErrorBanner title="Operation failed" message={actionError} /> : null}

      {exportNotice ? (
        <div className="flex items-center gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2 text-xs text-[var(--text-primary)]">
          <Check className="h-3.5 w-3.5 shrink-0 text-[var(--status-ok)]" aria-hidden="true" />
          <span className="truncate" title={exportNotice}>
            {exportNotice}
          </span>
        </div>
      ) : null}

      {historyTab === "jobs" ? (
        jobsQuery.isError ? (
          <ErrorBanner
            title="Unable to load scan history"
            message={(jobsQuery.error as IpcClientError).message}
            onRetry={() => void jobsQuery.refetch()}
          />
        ) : jobs.length === 0 ? (
          <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-12 text-center">
            <h2 className="text-sm font-medium text-[var(--text-primary)]">No activity recorded</h2>
            <p className="mx-auto mt-1 max-w-md text-xs text-[var(--text-secondary)]">
              Every local video inspection, batch scan, completion status, and retry attempt will be
              logged here.
            </p>
          </section>
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
            {/* Keyboard-Accessible Activity List */}
            <section
              aria-label="Scan history list"
              className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] lg:col-span-3"
            >
              <ul className="divide-y divide-[var(--border-subtle)]">
                {jobs.map((job) => {
                  const isSelected = job.id === activeJobId;
                  const title =
                    job.job_type === "batch_analyze"
                      ? `Batch Investigation${job.video_name ? ` (${job.video_name})` : ""}`
                      : (job.video_name ?? "Video inspection");
                  return (
                    <li key={job.id}>
                      <button
                        type="button"
                        aria-current={isSelected ? "true" : undefined}
                        onClick={() => selectJob(job.id)}
                        className={cn(
                          "flex w-full items-center justify-between gap-4 px-4 py-3 text-left transition-colors cursor-pointer",
                          isSelected
                            ? "bg-[var(--nav-active-bg)]"
                            : "hover:bg-[var(--bg-elevated)]",
                        )}
                      >
                        <div className="min-w-0">
                          <div className="truncate text-sm font-medium text-[var(--text-primary)]">
                            {title}
                          </div>
                          <div className="mt-0.5 text-xs capitalize text-[var(--text-muted)]">
                            {job.profile} profile · {formatTimestamp(job.updated_at)}
                          </div>
                        </div>
                        <JobStatusBadge status={job.status} />
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>

            {/* Activity Detail Inspector */}
            <section
              aria-label="Activity details"
              className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5 lg:col-span-2"
            >
              {jobDetailQuery.isError ? (
                <ErrorBanner
                  title="Could not load details"
                  message={(jobDetailQuery.error as IpcClientError).message}
                  onRetry={() => void jobDetailQuery.refetch()}
                />
              ) : !detail ? (
                <p className="text-xs text-[var(--text-muted)]">
                  Select an entry to inspect its timeline and recovery actions.
                </p>
              ) : (
                <div className="space-y-4">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h2 className="truncate text-sm font-semibold text-[var(--text-primary)]">
                        {detail.job_type === "batch_analyze"
                          ? "Batch Investigation Scan"
                          : (detail.video_name ?? "Video inspection")}
                      </h2>
                      <div className="mt-0.5 text-xs capitalize text-[var(--text-muted)]">
                        {detail.profile} profile
                      </div>
                    </div>
                    <JobStatusBadge status={detail.status} />
                  </div>

                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-[var(--text-muted)]">Progress</span>
                      <span className="font-mono-data text-[var(--text-secondary)]">
                        {Math.round(detail.progress_percent)}%
                      </span>
                    </div>
                    <ProgressBar
                      value={detail.progress_percent}
                      label={`Progress for ${detail.video_name ?? "video inspection"}`}
                    />
                  </div>

                  {detail.error_message ? (
                    <div
                      role="alert"
                      className="rounded-md bg-[var(--status-error-bg)] p-3 text-xs text-[var(--status-error)]"
                    >
                      {detail.error_message}
                    </div>
                  ) : null}

                  <div className="flex flex-wrap gap-2">
                    {!TERMINAL_STATES.has(detail.status) ? (
                      <Button
                        variant="destructive"
                        size="sm"
                        disabled={cancelMutation.isPending}
                        onClick={() => cancelMutation.mutate(detail.id)}
                      >
                        <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                        Cancel
                      </Button>
                    ) : null}

                    {detail.status === "FAILED" || detail.status === "CANCELLED" ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={retryMutation.isPending}
                        onClick={() => retryMutation.mutate(detail.id)}
                      >
                        <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                        Retry Inspection
                      </Button>
                    ) : null}

                    {detail.video_id ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => selectVideo(detail.video_id!, true)}
                      >
                        Open Video
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                    ) : null}
                  </div>

                  <div className="border-t border-[var(--border-subtle)] pt-4">
                    <h3 className="text-xs font-semibold text-[var(--text-secondary)]">
                      Timeline ({detail.events.length})
                    </h3>
                    <ol className="mt-3 divide-y divide-[var(--border-subtle)]">
                      {detail.events.map((ev) => (
                        <li key={ev.id} className="py-2.5 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-[var(--text-primary)]">
                              {formatJobStatusLabel(ev.to_status)}
                            </span>
                            <span className="font-mono-data text-[11px] text-[var(--text-muted)]">
                              {formatTimestamp(ev.created_at)}
                            </span>
                          </div>
                          <p className="mt-0.5 text-[var(--text-secondary)]">{ev.message}</p>
                        </li>
                      ))}
                    </ol>
                  </div>

                  <div className="border-t border-[var(--border-subtle)] pt-3">
                    <button
                      type="button"
                      aria-expanded={techOpen}
                      onClick={() => setTechOpen((v) => !v)}
                      className="flex items-center gap-1.5 text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      {techOpen ? (
                        <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      Technical details
                    </button>
                    {techOpen ? (
                      <dl className="mt-2 space-y-1 text-[11px] text-[var(--text-muted)]">
                        <div className="flex justify-between gap-3">
                          <dt>Job ID</dt>
                          <dd className="font-mono-data truncate">{detail.id}</dd>
                        </div>
                        <div className="flex justify-between gap-3">
                          <dt>Correlation</dt>
                          <dd className="font-mono-data truncate">{detail.correlation_id}</dd>
                        </div>
                        {detail.error_code ? (
                          <div className="flex justify-between gap-3">
                            <dt>Error code</dt>
                            <dd className="font-mono-data">{detail.error_code}</dd>
                          </div>
                        ) : null}
                      </dl>
                    ) : null}
                  </div>
                </div>
              )}
            </section>
          </div>
        )
      ) : reportsQuery.isError ? (
        <ErrorBanner
          title="Unable to load generated reports"
          message={(reportsQuery.error as IpcClientError).message}
          onRetry={() => void reportsQuery.refetch()}
        />
      ) : reports.length === 0 ? (
        <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-12 text-center">
          <FileText className="mx-auto h-6 w-6 text-[var(--text-muted)]" aria-hidden="true" />
          <h2 className="mt-3 text-sm font-medium text-[var(--text-primary)]">
            No generated reports yet
          </h2>
          <p className="mx-auto mt-1 max-w-md text-xs text-[var(--text-secondary)]">
            Generate an investigation report in Analysis Results or run a Full Investigation Batch
            Scan from Video Scanner to archive PDF &amp; Markdown reports here.
          </p>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
          {/* Generated Reports List */}
          <section
            aria-label="Generated reports list"
            className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] lg:col-span-2"
          >
            <ul className="divide-y divide-[var(--border-subtle)]">
              {reports.map((rep) => {
                const isSelected = activeReport?.id === rep.id;
                const badge = riskBadgeMeta(rep.overall_risk);
                return (
                  <li key={rep.id}>
                    <button
                      type="button"
                      aria-current={isSelected ? "true" : undefined}
                      onClick={() => setSelectedReportId(rep.id)}
                      className={cn(
                        "flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition-colors cursor-pointer",
                        isSelected
                          ? "bg-[var(--nav-active-bg)]"
                          : "hover:bg-[var(--bg-elevated)]",
                      )}
                    >
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium text-[var(--text-primary)]">
                          {rep.video_name ?? "Inspected Video"}
                        </div>
                        <div className="mt-0.5 font-mono-data text-[11px] text-[var(--text-muted)]">
                          {rep.matched_segment_count}{" "}
                          {rep.matched_segment_count === 1 ? "segment" : "segments"} ·{" "}
                          {formatTimestamp(rep.created_at)}
                        </div>
                      </div>
                      <StatusDot tone={badge.tone} label={badge.label} />
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>

          {/* Report Inspector */}
          <section
            aria-label="Report details"
            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5 lg:col-span-3"
          >
            {activeReport ? (
              <div className="space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h2 className="truncate text-sm font-semibold text-[var(--text-primary)]">
                      {activeReport.video_name ?? "Investigation Report"}
                    </h2>
                    <div className="mt-0.5 font-mono-data text-[11px] text-[var(--text-muted)]">
                      {formatTimestamp(activeReport.created_at)} · Scope: {activeReport.scan_scope} ·{" "}
                      {activeReport.references_searched_count} refs searched
                    </div>
                  </div>
                  <StatusDot
                    tone={riskBadgeMeta(activeReport.overall_risk).tone}
                    label={riskBadgeMeta(activeReport.overall_risk).label}
                  />
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    disabled={
                      !desktopRuntime ||
                      !activeReport.has_pdf ||
                      exportReportMutation.isPending
                    }
                    onClick={() =>
                      exportReportMutation.mutate({ report: activeReport, format: "pdf" })
                    }
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    Export PDF
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={!desktopRuntime || exportReportMutation.isPending}
                    onClick={() =>
                      exportReportMutation.mutate({
                        report: activeReport,
                        format: "markdown",
                      })
                    }
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    Export Markdown
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => selectVideo(activeReport.video_id, true)}
                  >
                    Open Video
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="ml-auto text-xs text-[var(--status-error)]"
                    onClick={() => setPendingDeleteReport(activeReport)}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Delete
                  </Button>
                </div>

                <pre className="font-mono-data max-h-96 overflow-auto whitespace-pre-wrap rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 text-[11px] leading-relaxed text-[var(--text-primary)]">
                  {activeReport.summary_markdown}
                </pre>
              </div>
            ) : null}
          </section>
        </div>
      )}

      {/* Safe Report Delete Confirmation */}
      <Dialog
        open={Boolean(pendingDeleteReport)}
        onOpenChange={(open) => {
          if (!open) setPendingDeleteReport(null);
        }}
      >
        <DialogContent
          title="Delete generated report?"
          description="Removes this archived report record and its cached PDF artifact. Your videos, reference library, and original media files on disk are never modified."
        >
          <div className="mt-4 flex justify-end gap-2">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setPendingDeleteReport(null)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              variant="destructive"
              disabled={deleteReportMutation.isPending}
              onClick={() => {
                if (pendingDeleteReport) {
                  deleteReportMutation.mutate(pendingDeleteReport.id);
                }
              }}
            >
              Delete Report
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
