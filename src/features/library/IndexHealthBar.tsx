import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Database,
  HardDriveDownload,
  Loader2,
  RefreshCw,
  ShieldCheck,
  StopCircle,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot, type StatusTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ProgressBar } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatBytes } from "@/lib/utils";
import type { IndexStatus } from "@/types/ipc";

const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

function resolveHealthTone(health: string): { tone: StatusTone; label: string } {
  switch (health) {
    case "healthy":
      return { tone: "ok", label: "Index healthy" };
    case "stale":
      return { tone: "warn", label: "Index stale — rebuild recommended" };
    case "corrupted":
      return { tone: "error", label: "Index corrupted — rebuild required" };
    default:
      return { tone: "neutral", label: "Index uninitialized" };
  }
}

interface IndexHealthBarProps {
  onOpenModelSettings: () => void;
}

export function IndexHealthBar({ onOpenModelSettings }: IndexHealthBarProps) {
  const queryClient = useQueryClient();
  const desktopRuntime = getBridge().isDesktopRuntime();
  const [notice, setNotice] = useState<{ tone: StatusTone; text: string } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [trackedJobId, setTrackedJobId] = useState<string | null>(null);

  const statusQuery = useQuery({
    queryKey: ["index-status"],
    queryFn: () => getBridge().getIndexStatus(),
    retry: false,
  });

  const jobsQuery = useQuery({
    queryKey: ["jobs", "all"],
    queryFn: () => getBridge().listJobs(),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some(
        (j) =>
          !TERMINAL_STATES.has(j.status) &&
          (j.job_type === "reindex_library" || j.job_type === "index_reference"),
      )
        ? 1000
        : false;
    },
    retry: false,
  });

  const activeIndexingJob =
    (jobsQuery.data?.items ?? []).find(
      (j) =>
        !TERMINAL_STATES.has(j.status) &&
        (j.job_type === "reindex_library" || j.job_type === "index_reference"),
    ) ?? null;

  const watchJobId = trackedJobId ?? activeIndexingJob?.id ?? null;

  const watchJobQuery = useQuery({
    queryKey: ["job-detail", watchJobId],
    queryFn: () => getBridge().getJob(watchJobId!),
    enabled: Boolean(watchJobId),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return st && !TERMINAL_STATES.has(st) ? 1000 : false;
    },
    retry: false,
  });

  const watchedStatus = watchJobQuery.data?.status;
  useEffect(() => {
    if (!trackedJobId || !watchedStatus || !TERMINAL_STATES.has(watchedStatus)) return;
    if (watchedStatus === "COMPLETED") {
      setNotice({
        tone: "ok",
        text: watchJobQuery.data?.current_step_message ?? "Reference index updated.",
      });
    } else if (watchedStatus === "FAILED") {
      setActionError(
        watchJobQuery.data?.error_message ?? "Index rebuild failed. Inspect Scan History.",
      );
    }
    setTrackedJobId(null);
    void queryClient.invalidateQueries({ queryKey: ["index-status"] });
    void queryClient.invalidateQueries({ queryKey: ["videos"] });
    void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
  }, [
    trackedJobId,
    watchedStatus,
    watchJobQuery.data?.current_step_message,
    watchJobQuery.data?.error_message,
    queryClient,
  ]);

  const verifyMutation = useMutation({
    mutationFn: () => getBridge().verifyIndex(),
    onSuccess: (res) => {
      setActionError(null);
      if (res.status === "uninitialized") {
        setNotice({
          tone: "neutral",
          text: "No vector index created yet. Add & index a reference video first.",
        });
      } else if (res.healthy) {
        setNotice({
          tone: "ok",
          text: `Integrity verified (${res.actual_vector_count} vectors · SHA-256 match).`,
        });
      } else {
        setNotice({
          tone: "error",
          text: res.issues[0] ?? "Index integrity check detected corruption.",
        });
      }
      void queryClient.invalidateQueries({ queryKey: ["index-status"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const backupMutation = useMutation({
    mutationFn: () => getBridge().backupIndex(),
    onSuccess: (res) => {
      setActionError(null);
      setNotice({
        tone: "ok",
        text: `Index backup verified (${formatBytes(res.size_bytes)} · ${res.entry_count} vectors).`,
      });
      void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const rebuildMutation = useMutation({
    mutationFn: () => getBridge().rebuildIndex({ embed_missing: true }),
    onSuccess: (job) => {
      setActionError(null);
      setNotice(null);
      setTrackedJobId(job.id);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => getBridge().cancelJob(jobId),
    onSuccess: () => {
      setTrackedJobId(null);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["index-status"] });
    },
  });

  if (statusQuery.isError) {
    return (
      <ErrorBanner
        title="Unable to inspect local vector index"
        message={(statusQuery.error as IpcClientError).message}
        onRetry={() => void statusQuery.refetch()}
      />
    );
  }

  const status: IndexStatus | undefined = statusQuery.data;
  const activeJob =
    watchJobQuery.data && !TERMINAL_STATES.has(watchJobQuery.data.status)
      ? watchJobQuery.data
      : activeIndexingJob;

  const badge = resolveHealthTone(status?.health ?? "uninitialized");
  const hasModel = Boolean(status?.active_model_version_id);

  return (
    <section
      aria-label="Vector index health"
      className="space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--text-primary)]">
              <Database className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
              Local Vector Index
            </span>
            <StatusDot tone={badge.tone} label={badge.label} />
          </div>
          <div className="font-mono-data flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-[var(--text-muted)]">
            <span>
              {status
                ? `${status.indexed_reference_videos}/${status.total_reference_videos} references indexed`
                : "Checking index…"}
            </span>
            {status ? <span>{status.total_indexed_vectors} vectors (USearch)</span> : null}
            {status?.active_model_key ? (
              <span>
                {status.active_model_key} ({status.active_model_format})
              </span>
            ) : (
              <button
                type="button"
                onClick={onOpenModelSettings}
                className="font-sans text-[var(--text-secondary)] underline hover:text-[var(--text-primary)] cursor-pointer"
              >
                Install a model in Settings → Models
              </button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={!desktopRuntime || verifyMutation.isPending || Boolean(activeJob)}
            onClick={() => verifyMutation.mutate()}
          >
            {verifyMutation.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Verify
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={
              !desktopRuntime ||
              backupMutation.isPending ||
              Boolean(activeJob) ||
              !status?.active_index
            }
            onClick={() => backupMutation.mutate()}
          >
            {backupMutation.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <HardDriveDownload className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Backup
          </Button>
          {activeJob ? (
            <Button
              type="button"
              variant="destructive"
              size="sm"
              disabled={cancelMutation.isPending}
              onClick={() => cancelMutation.mutate(activeJob.id)}
            >
              <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
              Cancel
            </Button>
          ) : (
            <Button
              type="button"
              variant={status?.health === "corrupted" ? "default" : "secondary"}
              size="sm"
              disabled={!desktopRuntime || rebuildMutation.isPending || !hasModel}
              onClick={() => rebuildMutation.mutate()}
            >
              {rebuildMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              Rebuild Index
            </Button>
          )}
        </div>
      </div>

      {activeJob ? (
        <div className="space-y-1.5 rounded-md bg-[var(--bg-elevated)] px-3 py-2 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="truncate text-[var(--text-primary)]">
              {activeJob.current_step_message ?? "Indexing local reference library…"}
            </span>
            <span className="font-mono-data shrink-0 text-[var(--text-secondary)]">
              {Math.round(activeJob.progress_percent)}%
            </span>
          </div>
          <ProgressBar value={activeJob.progress_percent} label="Reference index progress" />
        </div>
      ) : null}

      {actionError ? <ErrorBanner title="Index action failed" message={actionError} /> : null}

      {notice ? (
        <div aria-live="polite" className="text-xs">
          <StatusDot tone={notice.tone} label={notice.text} />
        </div>
      ) : null}
    </section>
  );
}
