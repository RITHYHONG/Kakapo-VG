import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ChevronDown, ChevronRight, RefreshCw, RotateCcw, StopCircle } from "lucide-react";
import { formatJobStatusLabel, JobStatusBadge } from "@/components/layout/JobStatusBadge";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { ProgressBar } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { cn, formatTimestamp } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";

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
];

export function HistoryView() {
  const queryClient = useQueryClient();
  const selectedJobId = useAppStore((s) => s.selectedJobId);
  const selectJob = useAppStore((s) => s.selectJob);
  const selectVideo = useAppStore((s) => s.selectVideo);
  const statusFilter = useAppStore((s) => s.historyStatusFilter);
  const setStatusFilter = useAppStore((s) => s.setHistoryStatusFilter);

  const [techOpen, setTechOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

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

  const activeJobId = selectedJobId ?? jobsQuery.data?.items[0]?.id ?? null;

  const jobDetailQuery = useQuery({
    queryKey: ["job-detail", activeJobId],
    queryFn: () => getBridge().getJob(activeJobId!),
    enabled: Boolean(activeJobId),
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

  const jobs = jobsQuery.data?.items ?? [];
  const detail = jobDetailQuery.data;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="w-48">
          <SelectField
            ariaLabel="Filter history by status"
            value={statusFilter}
            onValueChange={setStatusFilter}
            options={STATUS_FILTER_OPTIONS}
          />
        </div>
        <Button variant="secondary" size="sm" onClick={() => void jobsQuery.refetch()}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Refresh
        </Button>
      </div>

      {actionError ? <ErrorBanner title="Operation failed" message={actionError} /> : null}

      {jobsQuery.isError ? (
        <ErrorBanner
          title="Unable to load scan history"
          message={(jobsQuery.error as IpcClientError).message}
          onRetry={() => void jobsQuery.refetch()}
        />
      ) : jobs.length === 0 ? (
        <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-12 text-center">
          <h2 className="text-sm font-medium text-[var(--text-primary)]">No activity recorded</h2>
          <p className="mx-auto mt-1 max-w-md text-xs text-[var(--text-secondary)]">
            Every local video inspection, completion status, and retry attempt will be logged here.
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
                          {job.video_name ?? "Video inspection"}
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
                      {detail.video_name ?? "Video inspection"}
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
      )}
    </div>
  );
}
