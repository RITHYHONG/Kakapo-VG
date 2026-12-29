import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Film,
  FolderOpen,
  Loader2,
  Music,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, SelectField } from "@/components/ui/input";
import { Dialog, DialogContent } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatDuration, shortHash } from "@/lib/utils";
import type { AudioAssetRecord, CollectionSummary } from "@/types/ipc";

interface AudioLibraryTabProps {
  collections: CollectionSummary[];
  desktopRuntime: boolean;
  onOpenCollections: () => void;
  onOpenVideo: (videoId: string) => void;
}

const SOURCE_OPTIONS = [
  { value: "all", label: "All Audio" },
  { value: "standalone", label: "Standalone Tracks" },
  { value: "video", label: "Video Soundtracks" },
];

export function formatAudioAlgorithm(algorithm: string | null | undefined): string {
  if (!algorithm) return "Not fingerprinted";
  if (algorithm === "chromaprint_fpcalc_v2") return "Chromaprint";
  if (algorithm === "chroma_subfp_v1") return "PCM Chroma";
  return algorithm;
}

export function AudioLibraryTab({
  collections,
  desktopRuntime,
  onOpenCollections,
  onOpenVideo,
}: AudioLibraryTabProps) {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [sourceFilter, setSourceFilter] = useState<"all" | "standalone" | "video">("all");
  const [collectionFilter, setCollectionFilter] = useState("all");
  const [importing, setImporting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<AudioAssetRecord | null>(null);
  const [assignTarget, setAssignTarget] = useState<AudioAssetRecord | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  const audioQuery = useQuery({
    queryKey: ["audio-assets", sourceFilter, collectionFilter, debouncedSearch],
    queryFn: () =>
      getBridge().listAudioAssets({
        source_kind: sourceFilter,
        collection_id: collectionFilter === "all" ? undefined : collectionFilter,
        search: debouncedSearch.trim() || undefined,
      }),
    retry: false,
  });

  const deleteMutation = useMutation({
    mutationFn: (audioAssetId: string) => getBridge().deleteAudioAsset(audioAssetId),
    onSuccess: () => {
      setActionError(null);
      setActionNotice("Removed audio reference record (original file preserved on disk).");
      setPendingDelete(null);
      void queryClient.invalidateQueries({ queryKey: ["audio-assets"] });
      void queryClient.invalidateQueries({ queryKey: ["collections"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
      setPendingDelete(null);
    },
  });

  const toggleCollectionMutation = useMutation({
    mutationFn: ({
      collectionId,
      audioAssetId,
      isMember,
    }: {
      collectionId: string;
      audioAssetId: string;
      isMember: boolean;
    }) =>
      isMember
        ? getBridge().removeAudioFromCollection(collectionId, audioAssetId)
        : getBridge().addAudioToCollection(collectionId, audioAssetId),
    onSuccess: (_res, vars) => {
      setActionError(null);
      setAssignTarget((prev) => {
        if (!prev || prev.id !== vars.audioAssetId) return prev;
        const col = collections.find((c) => c.id === vars.collectionId);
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
      void queryClient.invalidateQueries({ queryKey: ["audio-assets"] });
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
      void queryClient.invalidateQueries({ queryKey: ["collections"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const handleImportAudio = async () => {
    setActionError(null);
    setActionNotice(null);
    try {
      const paths = await getBridge().pickAudioFiles();
      if (paths.length === 0) return;
      setImporting(true);
      let importedCount = 0;
      const targetCollection = collectionFilter !== "all" ? collectionFilter : undefined;
      for (const filePath of paths) {
        await getBridge().importAudioReference({
          source_path: filePath,
          collection_id: targetCollection,
        });
        importedCount += 1;
      }
      setActionNotice(
        `Indexed ${importedCount} local audio ${importedCount === 1 ? "track" : "tracks"} offline.`,
      );
      void queryClient.invalidateQueries({ queryKey: ["audio-assets"] });
      void queryClient.invalidateQueries({ queryKey: ["collections"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    } catch (err) {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    } finally {
      setImporting(false);
    }
  };

  const data = audioQuery.data;
  const items = data?.items ?? [];

  const collectionOptions = [
    { value: "all", label: "All Collections" },
    ...collections.map((col) => ({
      value: col.id,
      label: `${col.name} (${col.audio_count + col.video_count})`,
    })),
  ];

  return (
    <div className="space-y-5">
      {/* Compact Local Audio Engine Strip */}
      <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
          <StatusDot
            tone={data?.fpcalc_available ? "ok" : "info"}
            label={
              data?.fpcalc_available
                ? "Audio Engine: Chromaprint (fpcalc)"
                : "Audio Engine: FFmpeg PCM Chromagram Fallback"
            }
          />
          <span className="font-mono-data text-[var(--text-secondary)]">
            {data?.standalone_count ?? 0}{" "}
            {(data?.standalone_count ?? 0) === 1 ? "standalone track" : "standalone tracks"} ·{" "}
            {data?.video_audio_count ?? 0}{" "}
            {(data?.video_audio_count ?? 0) === 1 ? "video soundtrack" : "video soundtracks"}
          </span>
        </div>

        <Button
          type="button"
          size="sm"
          disabled={!desktopRuntime || importing}
          onClick={() => void handleImportAudio()}
        >
          {importing ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : (
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          {importing ? "Indexing Audio…" : "Import Audio Track"}
        </Button>
      </section>

      {/* Inline Filter Bar */}
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="relative min-w-[200px] flex-1 max-w-xs">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]"
            aria-hidden="true"
          />
          <Input
            aria-label="Search indexed audio tracks"
            placeholder="Search track name, path, or SHA-256…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-8"
          />
        </div>

        <div className="w-44">
          <SelectField
            ariaLabel="Filter audio by source"
            value={sourceFilter}
            onValueChange={(v) => setSourceFilter(v as "all" | "standalone" | "video")}
            options={SOURCE_OPTIONS}
          />
        </div>

        <div className="w-44">
          <SelectField
            ariaLabel="Filter audio by collection"
            value={collectionFilter}
            onValueChange={setCollectionFilter}
            options={collectionOptions}
          />
        </div>

        <Button type="button" variant="secondary" size="sm" onClick={onOpenCollections}>
          <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
          Manage Collections
        </Button>
      </div>

      {actionError ? <ErrorBanner title="Audio library action failed" message={actionError} /> : null}
      {actionNotice ? (
        <div aria-live="polite" className="text-xs">
          <StatusDot tone="ok" label={actionNotice} />
        </div>
      ) : null}

      {audioQuery.isError ? (
        <ErrorBanner
          title="Unable to load audio library"
          message={(audioQuery.error as IpcClientError).message}
          onRetry={() => void audioQuery.refetch()}
        />
      ) : audioQuery.isLoading ? (
        <div className="h-44 animate-pulse rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]" />
      ) : items.length === 0 ? (
        <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-12 text-center">
          <Music className="mx-auto h-6 w-6 text-[var(--text-muted)]" aria-hidden="true" />
          <h2 className="mt-3 text-sm font-medium text-[var(--text-primary)]">
            {search.trim() || sourceFilter !== "all" || collectionFilter !== "all"
              ? "No audio tracks match your current filter"
              : "No indexed reference audio yet"}
          </h2>
          <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-[var(--text-secondary)]">
            Import standalone reference audio tracks (MP3, WAV, FLAC, M4A, OGG, AAC) or analyze
            reference videos with audio streams to compare draft soundtracks locally offline.
          </p>
          <div className="mt-4">
            <Button
              size="sm"
              disabled={!desktopRuntime || importing}
              onClick={() => void handleImportAudio()}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              Import Audio Track
            </Button>
          </div>
        </section>
      ) : (
        <section className="overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-[var(--border-subtle)] text-xs text-[var(--text-muted)]">
                  <th className="px-4 py-2.5 font-medium">Track</th>
                  <th className="px-4 py-2.5 font-medium">Source</th>
                  <th className="px-4 py-2.5 font-medium">Audio Spec</th>
                  <th className="px-4 py-2.5 font-medium">Fingerprint</th>
                  <th className="px-4 py-2.5 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {items.map((audio) => (
                  <tr
                    key={audio.id}
                    className="transition-colors hover:bg-[var(--bg-elevated)]"
                  >
                    <td className="px-4 py-3">
                      <div className="flex items-start gap-2.5">
                        <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-muted)]">
                          {audio.source_kind === "video" ? (
                            <Film className="h-3.5 w-3.5" aria-hidden="true" />
                          ) : (
                            <Music className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                        </div>
                        <div className="min-w-0">
                          {audio.video_id ? (
                            <button
                              type="button"
                              onClick={() => onOpenVideo(audio.video_id!)}
                              className="block max-w-[260px] truncate text-left font-medium text-[var(--text-primary)] hover:underline cursor-pointer"
                              title={audio.display_name}
                            >
                              {audio.display_name}
                            </button>
                          ) : (
                            <div
                              className="max-w-[260px] truncate font-medium text-[var(--text-primary)]"
                              title={audio.display_name}
                            >
                              {audio.display_name}
                            </div>
                          )}
                          <div
                            className="font-mono-data mt-0.5 max-w-[260px] truncate text-xs text-[var(--text-muted)]"
                            title={audio.source_path}
                          >
                            {shortHash(audio.sha256_checksum)} · {audio.source_path}
                          </div>
                          {audio.collections.length > 0 ? (
                            <div className="mt-1 flex flex-wrap gap-1">
                              {audio.collections.map((col) => (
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
                    <td className="px-4 py-3 text-xs text-[var(--text-secondary)]">
                      <div>{audio.source_kind === "video" ? "Video soundtrack" : "Standalone"}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {audio.role === "reference" ? "Reference" : "Draft"}
                      </div>
                    </td>
                    <td className="font-mono-data px-4 py-3 text-xs text-[var(--text-secondary)]">
                      <div>{formatDuration(audio.duration_seconds)}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {audio.sample_rate.toLocaleString()} Hz · {audio.channels === 1 ? "mono" : `${audio.channels}ch`}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="space-y-0.5">
                        <StatusDot
                          tone={audio.subfingerprint_count > 0 ? "ok" : "neutral"}
                          label={formatAudioAlgorithm(audio.algorithm)}
                        />
                        {audio.subfingerprint_count > 0 ? (
                          <div className="font-mono-data text-[11px] text-[var(--text-muted)]">
                            {audio.subfingerprint_count.toLocaleString()} sub-fps
                          </div>
                        ) : null}
                        {audio.duplicate_count > 0 ? (
                          <div className="text-[11px] text-[var(--status-warn)]">
                            {audio.duplicate_count}{" "}
                            {audio.duplicate_count === 1 ? "exact duplicate" : "exact duplicates"}
                          </div>
                        ) : null}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center justify-end gap-1">
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={`Collections for ${audio.display_name}`}
                          onClick={() => setAssignTarget(audio)}
                        >
                          <FolderOpen
                            className="h-3.5 w-3.5 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                            aria-hidden="true"
                          />
                        </Button>
                        {audio.source_kind === "standalone" ? (
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={`Remove ${audio.display_name} from audio library`}
                            onClick={() => setPendingDelete(audio)}
                          >
                            <Trash2
                              className="h-3.5 w-3.5 text-[var(--text-muted)] hover:text-[var(--status-error)]"
                              aria-hidden="true"
                            />
                          </Button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Assign Audio Track to Reference Collections */}
      <Dialog open={Boolean(assignTarget)} onOpenChange={(open) => !open && setAssignTarget(null)}>
        <DialogContent
          title="Assign Audio Collections"
          description={
            assignTarget
              ? `Choose collections for "${assignTarget.display_name}".`
              : undefined
          }
        >
          {collections.length === 0 ? (
            <div className="space-y-3 text-xs text-[var(--text-secondary)]">
              <p>No collections have been created yet.</p>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setAssignTarget(null);
                  onOpenCollections();
                }}
              >
                Create a Collection
              </Button>
            </div>
          ) : (
            <ul className="max-h-64 divide-y divide-[var(--border-subtle)] overflow-y-auto border-y border-[var(--border-subtle)]">
              {collections.map((col) => {
                const isMember = Boolean(
                  assignTarget?.collections.some((c) => c.id === col.id),
                );
                return (
                  <li key={col.id} className="flex items-center justify-between gap-3 py-2.5 text-xs">
                    <div className="min-w-0">
                      <div className="truncate font-medium text-[var(--text-primary)]">
                        {col.name}
                      </div>
                      {col.description ? (
                        <div className="truncate text-[11px] text-[var(--text-muted)]">
                          {col.description}
                        </div>
                      ) : null}
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant={isMember ? "default" : "secondary"}
                      disabled={toggleCollectionMutation.isPending}
                      onClick={() =>
                        assignTarget &&
                        toggleCollectionMutation.mutate({
                          collectionId: col.id,
                          audioAssetId: assignTarget.id,
                          isMember,
                        })
                      }
                    >
                      {isMember ? (
                        <>
                          <Check className="h-3.5 w-3.5" aria-hidden="true" />
                          In Collection
                        </>
                      ) : (
                        "Add"
                      )}
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </DialogContent>
      </Dialog>

      {/* Safe Remove Standalone Audio Confirmation */}
      <Dialog
        open={Boolean(pendingDelete)}
        onOpenChange={(open) => !open && setPendingDelete(null)}
      >
        <DialogContent
          title="Remove audio reference from library?"
          description="This removes the fingerprint and catalog entry from Kakapo VG. Your original audio file on disk is never modified or deleted."
        >
          {pendingDelete ? (
            <div className="space-y-4">
              <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-xs">
                <div className="font-medium text-[var(--text-primary)]">
                  {pendingDelete.display_name}
                </div>
                <div className="font-mono-data mt-0.5 truncate text-[var(--text-muted)]">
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
