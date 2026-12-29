import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Copy,
  Database,
  Film,
  FolderOpen,
  LayoutGrid,
  List,
  Music,
  RefreshCw,
  Search,
  Trash2,
} from "lucide-react";
import { AudioLibraryTab } from "@/features/library/AudioLibraryTab";
import { CollectionsDialog } from "@/features/library/CollectionsDialog";
import { IndexHealthBar } from "@/features/library/IndexHealthBar";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot, type StatusTone } from "@/components/ui/badge";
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

function renderVideoStatus(video: VideoRecord): { tone: StatusTone; label: string } {
  if (video.role === "reference") {
    if (video.indexing_status === "indexed") {
      return {
        tone: "ok",
        label:
          video.embedding_count > 0
            ? `Indexed (${video.embedding_count})`
            : "Indexed",
      };
    }
    if (video.indexing_status === "stale") {
      return { tone: "warn", label: "Stale index" };
    }
    if (video.indexing_status === "indexing") {
      return { tone: "info", label: "Indexing…" };
    }
    if (video.indexing_status === "failed") {
      return { tone: "error", label: "Index failed" };
    }
  }
  if (video.duplicate_count > 0) {
    return {
      tone: "warn",
      label: `${video.duplicate_count} ${
        video.duplicate_count === 1 ? "duplicate" : "duplicates"
      }`,
    };
  }
  if (video.extracted_frame_count > 0) {
    return {
      tone: "ok",
      label: `${video.extracted_frame_count} ${
        video.extracted_frame_count === 1 ? "frame" : "frames"
      }`,
    };
  }
  return { tone: "neutral", label: "Saved" };
}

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
  const libraryTab = useAppStore((s) => s.libraryTab);
  const setLibraryTab = useAppStore((s) => s.setLibraryTab);
  const viewMode = useAppStore((s) => s.libraryViewMode);
  const setViewMode = useAppStore((s) => s.setLibraryViewMode);
  const search = useAppStore((s) => s.librarySearch);
  const setSearch = useAppStore((s) => s.setLibrarySearch);
  const roleFilter = useAppStore((s) => s.libraryRoleFilter);
  const setRoleFilter = useAppStore((s) => s.setLibraryRoleFilter);
  const collectionFilter = useAppStore((s) => s.libraryCollectionFilter);
  const setCollectionFilter = useAppStore((s) => s.setLibraryCollectionFilter);
  const duplicatesOnly = useAppStore((s) => s.libraryDuplicatesOnly);
  const setDuplicatesOnly = useAppStore((s) => s.setLibraryDuplicatesOnly);

  const [debouncedSearch, setDebouncedSearch] = useState(search);
  const [pendingDelete, setPendingDelete] = useState<VideoRecord | null>(null);
  const [assignTarget, setAssignTarget] = useState<VideoRecord | null>(null);
  const [collectionsOpen, setCollectionsOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  const collectionsQuery = useQuery({
    queryKey: ["collections"],
    queryFn: () => getBridge().listCollections(),
    retry: false,
  });

  const videosQuery = useQuery({
    queryKey: ["videos", roleFilter, collectionFilter, duplicatesOnly, debouncedSearch],
    queryFn: () =>
      getBridge().listVideos({
        role: roleFilter === "all" ? undefined : roleFilter,
        collection_id: collectionFilter === "all" ? undefined : collectionFilter,
        duplicates_only: duplicatesOnly ? true : undefined,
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
      void queryClient.invalidateQueries({ queryKey: ["collections"] });
      void queryClient.invalidateQueries({ queryKey: ["index-status"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
      void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
      setPendingDelete(null);
    },
  });

  const indexVideoMutation = useMutation({
    mutationFn: ({ videoId, force }: { videoId: string; force: boolean }) =>
      getBridge().indexReferenceVideo({ video_id: videoId, force }),
    onSuccess: (job) => {
      setActionError(null);
      setActionNotice(job.current_step_message ?? "Queued reference indexing.");
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["index-status"] });
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const toggleCollectionMutation = useMutation({
    mutationFn: ({
      collectionId,
      videoId,
      isMember,
    }: {
      collectionId: string;
      videoId: string;
      isMember: boolean;
    }) =>
      isMember
        ? getBridge().removeVideoFromCollection(collectionId, videoId)
        : getBridge().addVideoToCollection(collectionId, videoId),
    onSuccess: (_res, vars) => {
      setActionError(null);
      setAssignTarget((prev) => {
        if (!prev || prev.id !== vars.videoId) return prev;
        const col = (collectionsQuery.data?.items ?? []).find((c) => c.id === vars.collectionId);
        if (vars.isMember) {
          return {
            ...prev,
            collections: prev.collections.filter((c) => c.id !== vars.collectionId),
          };
        }
        return col
          ? { ...prev, collections: [...prev.collections, { id: col.id, name: col.name }] }
          : prev;
      });
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
      void queryClient.invalidateQueries({ queryKey: ["collections"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const collections = collectionsQuery.data?.items ?? [];
  const items = videosQuery.data?.items ?? [];

  const collectionOptions = [
    { value: "all", label: "All Collections" },
    ...collections.map((col) => ({
      value: col.id,
      label: `${col.name} (${col.video_count})`,
    })),
  ];

  return (
    <div className="space-y-5">
      {/* Videos | Audio Tracks Tab Switcher */}
      <div
        role="tablist"
        aria-label="Reference library media type"
        className="inline-flex items-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5 select-none"
      >
        <button
          type="button"
          role="tab"
          aria-selected={libraryTab === "videos"}
          onClick={() => setLibraryTab("videos")}
          className={cn(
            "inline-flex items-center gap-1.5 rounded px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
            libraryTab === "videos"
              ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
              : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
          )}
        >
          <Film className="h-3.5 w-3.5" aria-hidden="true" />
          Videos
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={libraryTab === "audio"}
          onClick={() => setLibraryTab("audio")}
          className={cn(
            "inline-flex items-center gap-1.5 rounded px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer",
            libraryTab === "audio"
              ? "bg-[var(--nav-active-bg)] text-[var(--text-primary)]"
              : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
          )}
        >
          <Music className="h-3.5 w-3.5" aria-hidden="true" />
          Audio Tracks
        </button>
      </div>

      {libraryTab === "audio" ? (
        <AudioLibraryTab
          collections={collections}
          desktopRuntime={desktopRuntime}
          onOpenCollections={() => setCollectionsOpen(true)}
          onOpenVideo={(vid) => selectVideo(vid, true)}
        />
      ) : (
        <>
          <IndexHealthBar onOpenModelSettings={() => setActiveSection("settings")} />

      {/* Flat Inline Filter Bar */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-1 flex-wrap items-center gap-2.5">
          <div className="relative min-w-[200px] flex-1 max-w-xs">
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

          <div className="w-40">
            <SelectField
              ariaLabel="Filter videos by type"
              value={roleFilter}
              onValueChange={(v) => setRoleFilter(v as "all" | VideoRole)}
              options={ROLE_OPTIONS}
            />
          </div>

          <div className="w-44">
            <SelectField
              ariaLabel="Filter videos by collection"
              value={collectionFilter}
              onValueChange={setCollectionFilter}
              options={collectionOptions}
            />
          </div>

          <Button
            type="button"
            variant={duplicatesOnly ? "default" : "secondary"}
            size="sm"
            aria-pressed={duplicatesOnly}
            onClick={() => setDuplicatesOnly(!duplicatesOnly)}
          >
            <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            Duplicates
          </Button>

          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => setCollectionsOpen(true)}
          >
            <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
            Manage Collections
          </Button>
        </div>

        <div
          role="group"
          aria-label="Layout view"
          className="inline-flex shrink-0 items-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5 select-none"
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
      {actionNotice ? (
        <div aria-live="polite" className="text-xs">
          <StatusDot tone="info" label={actionNotice} />
        </div>
      ) : null}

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
            {search.trim() || roleFilter !== "all" || collectionFilter !== "all" || duplicatesOnly
              ? "No clips match your current filter"
              : "Your local library is empty"}
          </h2>
          <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-[var(--text-secondary)]">
            Add reference videos you own or draft clips to organize collections, index visual
            vectors offline, and detect exact duplicates. Removing a record never deletes the file
            on disk.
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
                  <th className="px-2.5 py-2.5 font-medium xl:px-4">Clip</th>
                  <th className="px-2.5 py-2.5 font-medium xl:px-4">Type</th>
                  <th className="px-2.5 py-2.5 font-medium xl:px-4">Format</th>
                  <th className="px-2.5 py-2.5 font-medium xl:px-4">Size</th>
                  <th className="px-2.5 py-2.5 font-medium xl:px-4">Status</th>
                  <th className="px-2.5 py-2.5 text-right font-medium xl:px-4">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {items.map((video) => {
                  const st = renderVideoStatus(video);
                  return (
                    <tr
                      key={video.id}
                      className="transition-colors hover:bg-[var(--bg-elevated)]"
                    >
                      <td className="px-2.5 py-3 xl:px-4">
                        <div className="flex items-center gap-2.5 xl:gap-3">
                          <ClipThumbnail
                            video={video}
                            desktopRuntime={desktopRuntime}
                            size="row"
                          />
                          <div className="min-w-0">
                            <button
                              type="button"
                              onClick={() => selectVideo(video.id, true)}
                              className="block max-w-[155px] truncate text-left font-medium text-[var(--text-primary)] hover:underline cursor-pointer xl:max-w-[240px]"
                              title={video.display_name}
                            >
                              {video.display_name}
                            </button>
                            <div
                              className="font-mono-data mt-0.5 max-w-[155px] truncate text-xs text-[var(--text-muted)] xl:max-w-[240px]"
                              title={video.original_filename}
                            >
                              {video.original_filename}
                            </div>
                            {video.collections.length > 0 ? (
                              <div className="mt-1 flex flex-wrap gap-1">
                                {video.collections.map((col) => (
                                  <span
                                    key={col.id}
                                    className="rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]"
                                  >
                                    {col.name}
                                  </span>
                                ))}
                              </div>
                            ) : null}
                          </div>
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-2.5 py-3 text-xs text-[var(--text-secondary)] xl:px-4">
                        {video.role === "reference" ? "Reference" : "Draft"}
                      </td>
                      <td className="font-mono-data px-2.5 py-3 text-xs text-[var(--text-secondary)] xl:px-4">
                        <div className="whitespace-nowrap">
                          {video.metadata?.width && video.metadata?.height
                            ? `${video.metadata.width}×${video.metadata.height}`
                            : "—"}{" "}
                          · {formatDuration(video.metadata?.duration_seconds)}
                        </div>
                        <div className="whitespace-nowrap text-[var(--text-muted)]">
                          {video.metadata?.video_codec ?? "—"}
                          {video.metadata?.audio_codec ? ` / ${video.metadata.audio_codec}` : ""}
                        </div>
                      </td>
                      <td className="font-mono-data whitespace-nowrap px-2.5 py-3 text-xs text-[var(--text-secondary)] xl:px-4">
                        {formatBytes(video.file_size_bytes)}
                      </td>
                      <td className="whitespace-nowrap px-2.5 py-3 xl:px-4">
                        <div className="space-y-1">
                          <StatusDot tone={st.tone} label={st.label} />
                          {video.extracted_frame_count > 0 && video.role === "reference" ? (
                            <div className="font-mono-data text-[11px] text-[var(--text-muted)]">
                              {video.extracted_frame_count}{" "}
                              {video.extracted_frame_count === 1 ? "frame" : "frames"}
                            </div>
                          ) : null}
                          {video.duplicate_count > 0 && video.role === "reference" ? (
                            <div className="text-[11px] text-[var(--status-warn)]">
                              {video.duplicate_count}{" "}
                              {video.duplicate_count === 1 ? "duplicate" : "duplicates"}
                            </div>
                          ) : null}
                        </div>
                      </td>
                      <td className="px-2.5 py-3 text-right xl:px-4">
                        <div className="inline-flex items-center justify-end gap-1">
                          {video.role === "reference" ? (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              aria-label={
                                video.indexing_status === "indexed"
                                  ? `Reindex ${video.display_name}`
                                  : `Index ${video.display_name}`
                              }
                              disabled={!desktopRuntime || indexVideoMutation.isPending}
                              onClick={() =>
                                indexVideoMutation.mutate({
                                  videoId: video.id,
                                  force: video.indexing_status === "indexed",
                                })
                              }
                            >
                              {video.indexing_status === "indexed" ? (
                                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                              ) : (
                                <Database className="h-3.5 w-3.5" aria-hidden="true" />
                              )}
                              {video.indexing_status === "indexed" ? "Reindex" : "Index"}
                            </Button>
                          ) : null}
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={`Collections for ${video.display_name}`}
                            onClick={() => setAssignTarget(video)}
                          >
                            <FolderOpen
                              className="h-3.5 w-3.5 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                              aria-hidden="true"
                            />
                          </Button>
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
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((video) => {
            const st = renderVideoStatus(video);
            return (
              <div
                key={video.id}
                className="flex flex-col justify-between rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5"
              >
                <div>
                  <button
                    type="button"
                    onClick={() => selectVideo(video.id, true)}
                    className="block w-full rounded-md text-left cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)]"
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
                  <div className="mt-2">
                    <StatusDot tone={st.tone} label={st.label} />
                  </div>
                  {video.collections.length > 0 ? (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {video.collections.map((col) => (
                        <span
                          key={col.id}
                          className="rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]"
                        >
                          {col.name}
                        </span>
                      ))}
                    </div>
                  ) : null}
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
                  <div className="flex items-center gap-3 text-xs">
                    <button
                      type="button"
                      onClick={() => setAssignTarget(video)}
                      className="text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      Collections
                    </button>
                    <button
                      type="button"
                      onClick={() => setPendingDelete(video)}
                      className="text-[var(--text-muted)] hover:text-[var(--status-error)] cursor-pointer"
                    >
                      Remove
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
        </>
      )}

      {/* Collections Manager Dialog */}
      <CollectionsDialog
        open={collectionsOpen}
        onOpenChange={setCollectionsOpen}
        collections={collections}
      />

      {/* Per-Clip Collection Assignment Dialog */}
      <Dialog
        open={Boolean(assignTarget)}
        onOpenChange={(open) => !open && setAssignTarget(null)}
      >
        <DialogContent
          title={assignTarget ? `Collections · ${assignTarget.display_name}` : "Assign Collections"}
          description="Select which reference collections include this clip."
        >
          {assignTarget ? (
            collections.length === 0 ? (
              <div className="space-y-3 text-xs text-[var(--text-secondary)]">
                <p>No reference collections exist yet.</p>
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    setAssignTarget(null);
                    setCollectionsOpen(true);
                  }}
                >
                  Create a Collection
                </Button>
              </div>
            ) : (
              <ul className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
                {collections.map((col) => {
                  const isMember = assignTarget.collections.some((c) => c.id === col.id);
                  return (
                    <li key={col.id} className="flex items-center justify-between py-2.5 text-xs">
                      <span className="truncate font-medium text-[var(--text-primary)]">
                        {col.name}
                      </span>
                      <Button
                        type="button"
                        size="sm"
                        variant={isMember ? "default" : "secondary"}
                        disabled={toggleCollectionMutation.isPending}
                        onClick={() =>
                          toggleCollectionMutation.mutate({
                            collectionId: col.id,
                            videoId: assignTarget.id,
                            isMember,
                          })
                        }
                      >
                        {isMember ? (
                          <>
                            <Check className="h-3.5 w-3.5" aria-hidden="true" />
                            Added
                          </>
                        ) : (
                          "Add"
                        )}
                      </Button>
                    </li>
                  );
                })}
              </ul>
            )
          ) : null}
        </DialogContent>
      </Dialog>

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
