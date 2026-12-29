import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Film } from "lucide-react";
import { JobStatusBadge } from "@/components/layout/JobStatusBadge";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { Button } from "@/components/ui/button";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatBytes, formatDuration, formatTimestamp } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";

export function DashboardView() {
  const queryClient = useQueryClient();
  const setActiveSection = useAppStore((s) => s.setActiveSection);
  const selectVideo = useAppStore((s) => s.selectVideo);
  const selectJob = useAppStore((s) => s.selectJob);

  const statsQuery = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: () => getBridge().getDashboardStats(),
    retry: false,
  });

  const restartMutation = useMutation({
    mutationFn: () => getBridge().restartSidecar(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["sidecar-status"] });
      void statsQuery.refetch();
    },
  });

  if (statsQuery.isLoading) {
    return (
      <div className="space-y-6">
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--border-subtle)] lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="h-24 animate-pulse bg-[var(--bg-surface)]" />
          ))}
        </div>
        <div className="h-56 animate-pulse rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]" />
      </div>
    );
  }

  if (statsQuery.isError) {
    const err = statsQuery.error as IpcClientError;
    return (
      <ErrorBanner
        title="Local engine unavailable"
        message={err.message}
        onRetry={() => void statsQuery.refetch()}
        secondaryAction={
          getBridge().isDesktopRuntime()
            ? {
                label: "Restart Engine",
                onClick: () => restartMutation.mutate(),
                disabled: restartMutation.isPending,
              }
            : undefined
        }
      />
    );
  }

  const stats = statsQuery.data!;

  return (
    <div className="space-y-8">
      {/* Flat Hairline Summary Strip */}
      <section aria-label="Workspace summary">
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--border-subtle)] lg:grid-cols-4">
          <SummaryCell
            label="Draft Videos Checked"
            value={String(stats.total_query_videos)}
            subtext={`${stats.total_videos} total stored locally`}
          />
          <SummaryCell
            label="Reference Clips"
            value={String(stats.total_reference_videos)}
            subtext={
              stats.index_health === "corrupted"
                ? "Index corrupted — rebuild in Library"
                : stats.total_reference_videos === 0 && stats.total_reference_audio === 0
                  ? "Add clips or audio to compare against"
                  : [
                      stats.indexed_reference_count > 0
                        ? `${stats.indexed_reference_count} indexed · ${stats.indexed_vector_count} vectors`
                        : stats.total_reference_videos > 0
                          ? "Ready for local indexing"
                          : null,
                      stats.indexed_audio_count > 0
                        ? `${stats.indexed_audio_count} audio ${stats.indexed_audio_count === 1 ? "ref" : "refs"}`
                        : null,
                    ]
                      .filter(Boolean)
                      .join(" · ")
            }
          />
          <SummaryCell
            label="Potential Matches"
            value={String(stats.potential_matches)}
            subtext={
              stats.videos_requiring_review > 0
                ? `${stats.videos_requiring_review} awaiting review`
                : "No flagged matches"
            }
          />
          <SummaryCell
            label="Completed Checks"
            value={String(stats.completed_jobs)}
            subtext={
              stats.failed_jobs > 0
                ? `${stats.failed_jobs} need attention`
                : `${stats.total_scan_jobs} total recorded`
            }
          />
        </div>
      </section>

      {/* Recent Videos */}
      <section aria-labelledby="dashboard-recent-videos">
        <div className="mb-3 flex items-center justify-between">
          <h2 id="dashboard-recent-videos" className="text-sm font-semibold text-[var(--text-primary)]">
            Recent Videos
          </h2>
          {stats.recent_videos.length > 0 ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setActiveSection("library")}
              className="text-xs"
            >
              View Library
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          ) : null}
        </div>

        {stats.recent_videos.length === 0 ? (
          <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-10 text-center">
            <Film
              className="mx-auto h-6 w-6 text-[var(--text-muted)]"
              aria-hidden="true"
            />
            <h3 className="mt-3 text-sm font-medium text-[var(--text-primary)]">
              No videos checked yet
            </h3>
            <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-[var(--text-secondary)]">
              Drop a video onto this window or open Video Scanner to inspect media properties and
              check for exact duplicates offline. Your original files are never modified.
            </p>
            <div className="mt-4">
              <Button size="sm" onClick={() => setActiveSection("scanner")}>
                Check a Video
              </Button>
            </div>
          </div>
        ) : (
          <div className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-[var(--border-subtle)] text-xs text-[var(--text-muted)]">
                    <th className="px-4 py-2.5 font-medium">Video</th>
                    <th className="px-4 py-2.5 font-medium">Type</th>
                    <th className="px-4 py-2.5 font-medium">Resolution</th>
                    <th className="px-4 py-2.5 font-medium">Duration</th>
                    <th className="px-4 py-2.5 text-right font-medium">Size</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {stats.recent_videos.map((v) => (
                    <tr
                      key={v.id}
                      className="transition-colors hover:bg-[var(--bg-elevated)]"
                    >
                      <td className="px-4 py-2.5">
                        <button
                          type="button"
                          onClick={() => selectVideo(v.id, true)}
                          className="block max-w-[320px] truncate text-left font-medium text-[var(--text-primary)] hover:underline cursor-pointer"
                          title={v.display_name}
                        >
                          {v.display_name}
                        </button>
                      </td>
                      <td className="px-4 py-2.5 text-xs text-[var(--text-secondary)]">
                        {v.role === "reference" ? "Reference" : "Draft"}
                      </td>
                      <td className="font-mono-data px-4 py-2.5 text-xs text-[var(--text-secondary)]">
                        {v.metadata?.width && v.metadata?.height
                          ? `${v.metadata.width}×${v.metadata.height}`
                          : "—"}
                      </td>
                      <td className="font-mono-data px-4 py-2.5 text-xs text-[var(--text-secondary)]">
                        {formatDuration(v.metadata?.duration_seconds)}
                      </td>
                      <td className="font-mono-data px-4 py-2.5 text-right text-xs text-[var(--text-secondary)]">
                        {formatBytes(v.file_size_bytes)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {/* Recent Activity */}
      <section aria-labelledby="dashboard-recent-activity">
        <div className="mb-3 flex items-center justify-between">
          <h2 id="dashboard-recent-activity" className="text-sm font-semibold text-[var(--text-primary)]">
            Recent Activity
          </h2>
          {stats.recent_jobs.length > 0 ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setActiveSection("history")}
              className="text-xs"
            >
              View History
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          ) : null}
        </div>

        {stats.recent_jobs.length === 0 ? (
          <p className="text-xs text-[var(--text-muted)]">
            Activity will appear here once you inspect a local video.
          </p>
        ) : (
          <div className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-[var(--border-subtle)] text-xs text-[var(--text-muted)]">
                    <th className="px-4 py-2.5 font-medium">Video</th>
                    <th className="px-4 py-2.5 font-medium">Status</th>
                    <th className="px-4 py-2.5 font-medium">Profile</th>
                    <th className="px-4 py-2.5 text-right font-medium">Updated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {stats.recent_jobs.map((job) => (
                    <tr
                      key={job.id}
                      className="transition-colors hover:bg-[var(--bg-elevated)]"
                    >
                      <td className="px-4 py-2.5">
                        <button
                          type="button"
                          onClick={() => selectJob(job.id, true)}
                          className="block max-w-[320px] truncate text-left font-medium text-[var(--text-primary)] hover:underline cursor-pointer"
                        >
                          {job.video_name ?? "Video inspection"}
                        </button>
                      </td>
                      <td className="px-4 py-2.5">
                        <JobStatusBadge status={job.status} />
                      </td>
                      <td className="px-4 py-2.5 text-xs capitalize text-[var(--text-secondary)]">
                        {job.profile}
                      </td>
                      <td className="font-mono-data px-4 py-2.5 text-right text-xs text-[var(--text-muted)]">
                        {formatTimestamp(job.updated_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

function SummaryCell({
  label,
  value,
  subtext,
}: {
  label: string;
  value: string;
  subtext: string;
}) {
  return (
    <div className="bg-[var(--bg-surface)] px-4 py-4">
      <div className="text-xs font-medium text-[var(--text-secondary)]">{label}</div>
      <div className="tabular-nums mt-2 text-2xl font-semibold tracking-tight text-[var(--text-primary)]">
        {value}
      </div>
      <div className="mt-1 text-xs text-[var(--text-muted)]">{subtext}</div>
    </div>
  );
}
