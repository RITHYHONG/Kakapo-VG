import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, FolderPlus, Pencil, Trash2, X } from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import type { CollectionSummary } from "@/types/ipc";

interface CollectionsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  collections: CollectionSummary[];
}

export function CollectionsDialog({ open, onOpenChange, collections }: CollectionsDialogProps) {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["collections"] });
    void queryClient.invalidateQueries({ queryKey: ["videos"] });
    void queryClient.invalidateQueries({ queryKey: ["audio-assets"] });
  };

  const createMutation = useMutation({
    mutationFn: () =>
      getBridge().createCollection({
        name: name.trim(),
        description: description.trim() || undefined,
      }),
    onSuccess: () => {
      setName("");
      setDescription("");
      setErrorMsg(null);
      invalidate();
    },
    onError: (err) => {
      setErrorMsg(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const renameMutation = useMutation({
    mutationFn: (payload: { collection_id: string; name: string }) =>
      getBridge().updateCollection(payload),
    onSuccess: () => {
      setEditingId(null);
      setEditName("");
      setErrorMsg(null);
      invalidate();
    },
    onError: (err) => {
      setErrorMsg(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (collectionId: string) => getBridge().deleteCollection(collectionId),
    onSuccess: () => {
      setErrorMsg(null);
      invalidate();
    },
    onError: (err) => {
      setErrorMsg(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Reference Collections"
        description="Group owned or authorized reference clips into reusable folders. Deleting a collection never removes videos or files on disk."
      >
        <div className="space-y-4">
          <form
            className="space-y-2.5"
            onSubmit={(e) => {
              e.preventDefault();
              if (!name.trim()) return;
              createMutation.mutate();
            }}
          >
            <div className="flex gap-2">
              <Input
                aria-label="New collection name"
                placeholder="e.g. Client B-Roll 2026"
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={120}
              />
              <Button
                type="submit"
                size="sm"
                disabled={!name.trim() || createMutation.isPending}
              >
                <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                Create
              </Button>
            </div>
            <Input
              aria-label="Collection description (optional)"
              placeholder="Optional description or licensing scope…"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              maxLength={1000}
            />
          </form>

          {errorMsg ? <ErrorBanner title="Collection action failed" message={errorMsg} /> : null}

          {collections.length === 0 ? (
            <p className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-6 text-center text-xs text-[var(--text-muted)]">
              No collections yet. Create one above to organize reference clips and scope library
              searches.
            </p>
          ) : (
            <ul className="max-h-64 divide-y divide-[var(--border-subtle)] overflow-y-auto border-y border-[var(--border-subtle)]">
              {collections.map((col) => {
                const isEditing = editingId === col.id;
                return (
                  <li key={col.id} className="flex items-center justify-between gap-3 py-2.5 text-xs">
                    {isEditing ? (
                      <div className="flex flex-1 items-center gap-1.5">
                        <Input
                          aria-label={`Rename ${col.name}`}
                          value={editName}
                          onChange={(e) => setEditName(e.target.value)}
                          className="h-8 text-xs"
                        />
                        <Button
                          type="button"
                          size="icon"
                          variant="secondary"
                          aria-label="Save collection name"
                          disabled={!editName.trim() || renameMutation.isPending}
                          onClick={() =>
                            renameMutation.mutate({
                              collection_id: col.id,
                              name: editName.trim(),
                            })
                          }
                        >
                          <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label="Cancel rename"
                          onClick={() => setEditingId(null)}
                        >
                          <X className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    ) : (
                      <>
                        <div className="min-w-0 flex-1">
                          <div className="truncate font-medium text-[var(--text-primary)]">
                            {col.name}
                          </div>
                          <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                            {col.video_count} {col.video_count === 1 ? "clip" : "clips"}
                            {col.audio_count > 0
                              ? ` · ${col.audio_count} ${col.audio_count === 1 ? "audio" : "audio tracks"}`
                              : ""}
                            {col.description ? ` · ${col.description}` : ""}
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-1">
                          <Button
                            type="button"
                            size="icon"
                            variant="ghost"
                            aria-label={`Rename ${col.name}`}
                            onClick={() => {
                              setEditingId(col.id);
                              setEditName(col.name);
                              setErrorMsg(null);
                            }}
                          >
                            <Pencil className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
                          </Button>
                          <Button
                            type="button"
                            size="icon"
                            variant="ghost"
                            aria-label={`Delete ${col.name}`}
                            disabled={deleteMutation.isPending}
                            onClick={() => deleteMutation.mutate(col.id)}
                          >
                            <Trash2
                              className="h-3.5 w-3.5 text-[var(--text-muted)] hover:text-[var(--status-error)]"
                              aria-hidden="true"
                            />
                          </Button>
                        </div>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
