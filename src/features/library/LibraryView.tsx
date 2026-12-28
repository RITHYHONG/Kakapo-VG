import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Film, LayoutGrid, List, Search, Trash2 } from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, SelectField } from "@/components/ui/input";
import { Dialog, DialogContent } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { buildThumbnailUrl } from "@/lib/media-url";
import { cn, formatBytes, formatDuration, shortHash } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import type { VideoRecord, VideoRole } from "@/types/ipc";

const ROLE_OPTIONS = [
  { value: "all", label: "All Clips" },
  { value: "reference", label: "Reference Library" },
  { value: "query", label: "Draft Videos" },
];

function ClipThumbnail({
  video,
  desktopRuntime,
  size,
}: {
  video: VideoRecord;
  desktopRuntime: boolean;
  size: "row" | "card";
}) {
  const [imgFailed, setImgFailed] = useState(false);
  const thumbUrl = video.has_thumbnail
    ? buildThumbnailUrl(video.id, desktopRuntime, video.updated_at)
    : null;

  if (size === "row") {
    return (
      <div className="flex h-9 w-16 shrink-0 items-center justify-center overflow-hidden rounded border border-[var(--border-subtle)] bg-black">
        {thumbUrl && !imgFailed ? (
          <img
            src={thumbUrl}
            alt=""
            loading="lazy"
            decoding="async"
            onError={() => setImgFailed(true)}
            className="h-full w-full object-cover"
          />
        ) : (
          <Film className="h-3.5 w-3.5 text-zinc-500" aria-hidden="true" />
        )}
      </div>
    );
  }

  return (
    <div className="relative aspect-video w-full overflow-hidden rounded-md border border-[var(--border-subtle)] bg-black">
      {thumbUrl && !imgFailed ? (
        <img
          src={thumbUrl}
          alt={`Poster frame for ${video.display_name}`}
          loading="lazy"
          decoding="async"
          onError={() => setImgFailed(true)}
          className="h-full w-full object-cover"
        />
      ) : (
        <div className="flex h-full w-full items-center justify-center">
          <Film className="h-5 w-5 text-zinc-500" aria-hidden="true" />
        </div>
      )}
      {video.metadata?.duration_seconds != null ? (
        <span className="font-mono-data pointer-events-none absolute bottom-1.5 right-1.5 rounded bg-black/80 px-1.5 py-0.5 text-[11px] text-white">
          {formatDuration(video.metadata.duration_seconds)}
        </span>
      ) : null}
    </div>
  );
}

export function LibraryView() {
  const queryClient = useQueryClient();
  const desktopRuntime = getBridge().isDesktopRuntime();
  const setActiveSection = useAppStore((s) => s.setActiveSection);
  const selectVideo = useAppStore((s) => s.selectVideo);
  const viewMode = useAppStore((s) => s.libraryViewMode);
  const setViewMode = useAppStore((s) => s.setLibraryViewMode);
  const search = useAppStore((s) => s.librarySearch);
  const setSearch = useAppStore((s) => s.setLibrarySearch);
  const roleFilter = useAppStore((s) => s.libraryRoleFilter);
  const setRoleFilter = useAppStore((s) => s.setLibraryRoleFilter);

  const [debouncedSearch, setDebouncedSearch] = useState(search);
  const [pendingDelete, setPendingDelete] = useState<VideoRecord | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  const videosQuery = useQuery({
    queryKey: ["videos", roleFilter, debouncedSearch],
    queryFn: () =>
      getBridge().listVideos({
        role: roleFilter === "all" ? undefined : roleFilter,
        search: debouncedSearch.trim() || undefined,
      }),
    retry: false,
  });

  const deleteMutation = useMutation({
    mutationFn: (videoId: string) => getBridge().deleteVideo(videoId),
    onSuccess: () => {
      setActionError(null);
      setPendingDelete(null);
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
      void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
      setPendingDelete(null);
    },
  });

  const items = videosQuery.data?.items ?? [];

  return (
    <div className="space-y-5">
      {/* Flat Inline Filter Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-1 flex-wrap items-center gap-2.5">
          <div className="relative min-w-[220px] flex-1 max-w-sm">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]"
              aria-hidden="true"
            />
            <Input
              aria-label="Search imported videos"
              placeholder="Search title, filename, or checksum…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-8"
            />
          </div>

          <div className="w-44">
            <SelectField
              ariaLabel="Filter videos by type"
              value={roleFilter}
              onValueChange={(v) => setRoleFilter(v as "all" | VideoRole)}
              options={ROLE_OPTIONS}
            />
          </div>
        </div>

        <div
          role="group"
          aria-label="Layout view"
          className="inline-flex items-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5 select-none"
        >
          <button
            type="button"
            aria-label="List view"
            aria-pressed={viewMode === "table"}
            onClick={() => setViewMode("table")}
            className={cn(
              "flex h-7 w-8 items-center justify-center rounded transition-colors cursor-pointer",
              viewMode === "table"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-muted)] hover:text-[var(--text-primary)]",
            )}
          >
            <List className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label="Grid view"
            aria-pressed={viewMode === "grid"}
            onClick={() => setViewMode("grid")}
            className={cn(
              "flex h-7 w-8 items-center justify-center rounded transition-colors cursor-pointer",
              viewMode === "grid"
                ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
                : "text-[var(--text-muted)] hover:text-[var(--text-primary)]",
            )}
          >
            <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>

      {actionError ? <ErrorBanner title="Action failed" message={actionError} /> : null}

      {videosQuery.isError ? (
        <ErrorBanner
          title="Unable to load video library"
          message={(videosQuery.error as IpcClientError).message}
          onRetry={() => void videosQuery.refetch()}
        />
      ) : videosQuery.isLoading ? (
        <div className="h-52 animate-pulse rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]" />
      ) : items.length === 0 ? (
        <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-12 text-center">
          <Film className="mx-auto h-6 w-6 text-[var(--text-muted)]" aria-hidden="true" />
          <h2 className="mt-3 text-sm font-medium text-[var(--text-primary)]">
            {search.trim() || roleFilter !== "all"
              ? "No clips match your current filter"
              : "Your local library is empty"}
          </h2>
          <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-[var(--text-secondary)]">
            Add reference videos you own or draft clips to track metadata, extract keyframes, and
            detect exact file duplicates offline. Removing a record never deletes the file on disk.
          </p>
          <div className="mt-4">
            <Button size="sm" onClick={() => setActiveSection("scanner")}>
              Add Video
            </Button>
          </div>
        </section>
      ) : viewMode === "table" ? (
        <section className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-[var(--border-subtle)] text-xs text-[var(--text-muted)]">
                  <th className="px-4 py-2.5 font-medium">Clip</th>
                  <th className="px-4 py-2.5 font-medium">Type</th>
                  <th className="px-4 py-2.5 font-medium">Format</th>
                  <th className="px-4 py-2.5 font-medium">Size</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 text-right font-medium">Remove</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {items.map((video) => (
                  <tr
                    key={video.id}
                    className="transition-colors hover:bg-[var(--bg-elevated)]"
                  >
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-3">
                        <ClipThumbnail
                          video={video}
                          desktopRuntime={desktopRuntime}
                          size="row"
                        />
                        <div className="min-w-0">
                          <button
                            type="button"
                            onClick={() => selectVideo(video.id, true)}
                            className="block max-w-[240px] truncate text-left font-medium text-[var(--text-primary)] hover:underline cursor-pointer"
                            title={video.display_name}
                          >
                            {video.display_name}
                          </button>
                          <div
                            className="font-mono-data mt-0.5 max-w-[240px] truncate text-xs text-[var(--text-muted)]"
                            title={video.original_filename}
                          >
                            {video.original_filename}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-xs text-[var(--text-secondary)]">
                      {video.role === "reference" ? "Reference" : "Draft"}
                    </td>
                    <td className="font-mono-data px-4 py-3 text-xs text-[var(--text-secondary)]">
                      {video.metadata?.width && video.metadata?.height
                        ? `${video.metadata.width}×${video.metadata.height}`
                        : "—"}{" "}
                      · {formatDuration(video.metadata?.duration_seconds)}
                      <div className="text-[var(--text-muted)]">
                        {video.metadata?.video_codec ?? "—"}
                        {video.metadata?.audio_codec ? ` / ${video.metadata.audio_codec}` : ""}
                      </div>
                    </td>
                    <td className="font-mono-data px-4 py-3 text-xs text-[var(--text-secondary)]">
                      {formatBytes(video.file_size_bytes)}
                    </td>
                    <td className="px-4 py-3">
                      {video.duplicate_count > 0 ? (
                        <StatusDot
                          tone="warn"
                          label={`${video.duplicate_count} ${
                            video.duplicate_count === 1 ? "duplicate" : "duplicates"
                          }`}
                        />
                      ) : video.extracted_frame_count > 0 ? (
                        <StatusDot
                          tone="ok"
                          label={`${video.extracted_frame_count} ${
                            video.extracted_frame_count === 1 ? "frame" : "frames"
                          }`}
                        />
                      ) : (
                        <StatusDot
                          tone={video.indexing_status === "indexed" ? "ok" : "neutral"}
                          label={video.indexing_status === "indexed" ? "Indexed" : "Saved"}
                        />
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={`Remove ${video.display_name}`}
                        onClick={() => setPendingDelete(video)}
                      >
                        <Trash2
                          className="h-4 w-4 text-[var(--text-muted)] hover:text-[var(--status-error)]"
                          aria-hidden="true"
                        />
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((video) => (
            <div
              key={video.id}
              className="flex flex-col justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5"
            >
              <div>
                <button
                  type="button"
                  onClick={() => selectVideo(video.id, true)}
                  className="block w-full text-left cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)] rounded-md"
                >
                  <ClipThumbnail video={video} desktopRuntime={desktopRuntime} size="card" />
                </button>
                <div className="mt-3 flex items-start justify-between gap-3">
                  <button
                    type="button"
                    onClick={() => selectVideo(video.id, true)}
                    className="truncate text-left text-sm font-medium text-[var(--text-primary)] hover:underline cursor-pointer"
                    title={video.display_name}
                  >
                    {video.display_name}
                  </button>
                  <span className="shrink-0 text-xs text-[var(--text-muted)]">
                    {video.role === "reference" ? "Reference" : "Draft"}
                  </span>
                </div>
                <p
                  className="font-mono-data mt-1 truncate text-xs text-[var(--text-muted)]"
                  title={video.original_filename}
                >
                  {video.original_filename}
                </p>
                <div className="font-mono-data mt-3 flex items-center justify-between text-xs text-[var(--text-secondary)]">
                  <span>
                    {video.metadata?.width && video.metadata?.height
                      ? `${video.metadata.width}×${video.metadata.height}`
                      : "—"}
                  </span>
                  <span>
                    {video.extracted_frame_count > 0
                      ? `${video.extracted_frame_count} frames`
                      : formatDuration(video.metadata?.duration_seconds)}
                  </span>
                  <span>{formatBytes(video.file_size_bytes)}</span>
                </div>
              </div>
              <div className="mt-3 flex items-center justify-between border-t border-[var(--border-subtle)] pt-3">
                <span className="font-mono-data text-[11px] text-[var(--text-muted)]">
                  {shortHash(video.sha256_checksum)}
                </span>
                <button
                  type="button"
                  onClick={() => setPendingDelete(video)}
                  className="text-xs text-[var(--text-muted)] hover:text-[var(--status-error)] cursor-pointer"
                >
                  Remove
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Non-Destructive Delete Confirmation Dialog */}
      <Dialog
        open={Boolean(pendingDelete)}
        onOpenChange={(open) => !open && setPendingDelete(null)}
      >
        <DialogContent
          title="Remove clip from Kakapo VG?"
          description="Only Kakapo VG's saved record and cached frames will be removed. Your original video file on disk will remain untouched."
        >
          {pendingDelete ? (
            <div className="space-y-4">
              <div className="rounded-md bg-[var(--bg-elevated)] p-3 text-xs">
                <div className="font-medium text-[var(--text-primary)]">
                  {pendingDelete.display_name}
                </div>
                <div className="font-mono-data mt-1 break-all text-[var(--text-muted)]">
                  {pendingDelete.source_path}
                </div>
              </div>
              <div className="flex justify-end gap-2">
                <Button variant="secondary" size="sm" onClick={() => setPendingDelete(null)}>
                  Cancel
                </Button>
                <Button
                  variant="destructive"
                  size="sm"
                  disabled={deleteMutation.isPending}
                  onClick={() => deleteMutation.mutate(pendingDelete.id)}
                >
                  Remove Record
                </Button>
              </div>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}
