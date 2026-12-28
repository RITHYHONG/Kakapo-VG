import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, Copy, Film, ShieldAlert } from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/input";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatBitrate, formatBytes, formatDuration, formatTimestamp } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";

export function ResultsView() {
  const selectedVideoId = useAppStore((s) => s.selectedVideoId);
  const selectVideo = useAppStore((s) => s.selectVideo);
  const setActiveSection = useAppStore((s) => s.setActiveSection);
  const [copiedField, setCopiedField] = useState<"sha" | "path" | null>(null);

  const videosQuery = useQuery({
    queryKey: ["videos", "all"],
    queryFn: () => getBridge().listVideos(),
    retry: false,
  });

  const activeId = selectedVideoId ?? videosQuery.data?.items[0]?.id ?? null;

  const videoDetailQuery = useQuery({
    queryKey: ["video-detail", activeId],
    queryFn: () => getBridge().getVideo(activeId!),
    enabled: Boolean(activeId),
    retry: false,
  });

  const handleCopy = async (field: "sha" | "path", value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedField(field);
      setTimeout(() => setCopiedField(null), 1800);
    } catch {
      // Clipboard unavailable in headless environments.
    }
  };

  if (videosQuery.isError) {
    return (
      <ErrorBanner
        title="Unable to load inspection results"
        message={(videosQuery.error as IpcClientError).message}
        onRetry={() => void videosQuery.refetch()}
      />
    );
  }

  const allVideos = videosQuery.data?.items ?? [];
  const video = videoDetailQuery.data;

  const matchingDuplicates = video
    ? allVideos.filter(
        (candidate) =>
          candidate.id !== video.id && candidate.sha256_checksum === video.sha256_checksum,
      )
    : [];

  return (
    <div className="space-y-6">
      {/* Selector Row */}
      {allVideos.length > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="w-full max-w-sm">
            <SelectField
              ariaLabel="Select inspected video"
              value={activeId ?? ""}
              onValueChange={(val) => selectVideo(val || null)}
              options={allVideos.map((item) => ({
                value: item.id,
                label: `${item.display_name} (${item.role === "reference" ? "Reference" : "Draft"})`,
              }))}
            />
          </div>
          <Button variant="secondary" size="sm" onClick={() => setActiveSection("scanner")}>
            Check Another Video
          </Button>
        </div>
      ) : null}

      {videoDetailQuery.isError ? (
        <ErrorBanner
          title="Unable to load video details"
          message={(videoDetailQuery.error as IpcClientError).message}
          onRetry={() => void videoDetailQuery.refetch()}
        />
      ) : !video ? (
        <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-6 py-12 text-center">
          <Film className="mx-auto h-6 w-6 text-[var(--text-muted)]" aria-hidden="true" />
          <h2 className="mt-3 text-sm font-medium text-[var(--text-primary)]">
            No video selected
          </h2>
          <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-[var(--text-secondary)]">
            Inspect a local video in Video Scanner to review its media details, file fingerprint,
            and comparison signals here.
          </p>
          <div className="mt-4">
            <Button size="sm" onClick={() => setActiveSection("scanner")}>
              Open Video Scanner
            </Button>
          </div>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
          {/* Primary Media Specification Column */}
          <section className="space-y-6 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5 lg:col-span-2">
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
              <div className="min-w-0">
                <h2 className="text-base font-semibold tracking-tight text-[var(--text-primary)]">
                  {video.display_name}
                </h2>
                <div className="mt-1 flex items-center gap-2">
                  <span className="font-mono-data truncate text-xs text-[var(--text-muted)]" title={video.source_path}>
                    {video.source_path}
                  </span>
                  <button
                    type="button"
                    aria-label="Copy file path"
                    onClick={() => void handleCopy("path", video.source_path)}
                    className="shrink-0 rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    {copiedField === "path" ? (
                      <Check className="h-3.5 w-3.5 text-[var(--status-ok)]" aria-hidden="true" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>

              <span className="text-xs font-medium text-[var(--text-secondary)]">
                {video.role === "reference" ? "Reference Clip" : "Draft Video"}
              </span>
            </div>

            {/* Chunked Technical Groups (<= 4 items per group) */}
            <div className="space-y-5">
              <div>
                <h3 className="text-xs font-semibold text-[var(--text-secondary)]">Video Stream</h3>
                <dl className="mt-2.5 grid grid-cols-2 gap-x-6 gap-y-3 text-xs sm:grid-cols-4">
                  <SpecItem
                    label="Resolution"
                    value={
                      video.metadata?.width && video.metadata?.height
                        ? `${video.metadata.width} × ${video.metadata.height}`
                        : "—"
                    }
                  />
                  <SpecItem label="Duration" value={formatDuration(video.metadata?.duration_seconds)} />
                  <SpecItem
                    label="Frame Rate"
                    value={video.metadata?.fps ? `${video.metadata.fps} fps` : "—"}
                  />
                  <SpecItem label="Codec" value={video.metadata?.video_codec ?? "—"} />
                </dl>
              </div>

              <div className="border-t border-[var(--border-subtle)] pt-4">
                <h3 className="text-xs font-semibold text-[var(--text-secondary)]">Audio Stream</h3>
                <dl className="mt-2.5 grid grid-cols-2 gap-x-6 gap-y-3 text-xs sm:grid-cols-4">
                  <SpecItem
                    label="Track"
                    value={video.metadata?.has_audio ? "Present" : "No audio"}
                  />
                  <SpecItem label="Codec" value={video.metadata?.audio_codec ?? "—"} />
                  <SpecItem
                    label="Channels"
                    value={
                      video.metadata?.audio_channels != null
                        ? String(video.metadata.audio_channels)
                        : "—"
                    }
                  />
                  <SpecItem
                    label="Sample Rate"
                    value={
                      video.metadata?.audio_sample_rate
                        ? `${video.metadata.audio_sample_rate} Hz`
                        : "—"
                    }
                  />
                </dl>
              </div>

              <div className="border-t border-[var(--border-subtle)] pt-4">
                <h3 className="text-xs font-semibold text-[var(--text-secondary)]">
                  File &amp; Fingerprint
                </h3>
                <dl className="mt-2.5 grid grid-cols-2 gap-x-6 gap-y-3 text-xs sm:grid-cols-4">
                  <SpecItem label="File Size" value={formatBytes(video.file_size_bytes)} />
                  <SpecItem label="Bitrate" value={formatBitrate(video.metadata?.bitrate_bps)} />
                  <SpecItem label="Container" value={video.container_format ?? "—"} />
                  <SpecItem label="Checked" value={formatTimestamp(video.created_at)} />
                </dl>

                <div className="mt-4">
                  <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                    <span>File SHA-256</span>
                    <button
                      type="button"
                      onClick={() => void handleCopy("sha", video.sha256_checksum)}
                      className="inline-flex items-center gap-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      {copiedField === "sha" ? (
                        <>
                          <Check className="h-3 w-3 text-[var(--status-ok)]" aria-hidden="true" />
                          Copied
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" aria-hidden="true" />
                          Copy
                        </>
                      )}
                    </button>
                  </div>
                  <div className="font-mono-data mt-1.5 break-all rounded-md bg-[var(--bg-elevated)] px-3 py-2 text-xs text-[var(--text-primary)]">
                    {video.sha256_checksum}
                  </div>
                </div>
              </div>

              {video.notes ? (
                <div className="border-t border-[var(--border-subtle)] pt-4">
                  <h3 className="text-xs font-semibold text-[var(--text-secondary)]">Notes</h3>
                  <p className="mt-1.5 whitespace-pre-wrap text-xs leading-relaxed text-[var(--text-primary)]">
                    {video.notes}
                  </p>
                </div>
              ) : null}
            </div>
          </section>

          {/* Assessment & Boundary Column */}
          <aside className="space-y-4">
            <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                Verification Signals
              </h3>

              <div className="mt-3">
                {video.duplicate_count > 0 ? (
                  <StatusDot
                    tone="warn"
                    label={`Exact file match (${video.duplicate_count} ${
                      video.duplicate_count === 1 ? "clip" : "clips"
                    })`}
                  />
                ) : (
                  <StatusDot tone="neutral" label="Unique file — checksum check only" />
                )}
              </div>

              {matchingDuplicates.length > 0 ? (
                <div className="mt-3 border-t border-[var(--border-subtle)] pt-3">
                  <div className="text-xs font-medium text-[var(--text-secondary)]">
                    Matching Local Records
                  </div>
                  <ul className="mt-2 space-y-1.5 text-xs">
                    {matchingDuplicates.map((dup) => (
                      <li key={dup.id}>
                        <button
                          type="button"
                          onClick={() => selectVideo(dup.id)}
                          className="truncate text-left text-[var(--text-primary)] underline hover:opacity-80 cursor-pointer"
                        >
                          {dup.display_name} ({dup.role === "reference" ? "Reference" : "Draft"})
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              <dl className="mt-4 divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] text-xs">
                <div className="flex items-center justify-between py-2.5">
                  <dt className="text-[var(--text-secondary)]">Exact file checksum</dt>
                  <dd>
                    <StatusDot
                      tone={video.duplicate_count > 0 ? "warn" : "ok"}
                      label={video.duplicate_count > 0 ? "Match found" : "Checked"}
                    />
                  </dd>
                </div>
                <div className="flex items-center justify-between py-2.5">
                  <dt className="text-[var(--text-secondary)]">Visual scene matching</dt>
                  <dd className="text-[var(--text-muted)]">Not yet enabled</dd>
                </div>
                <div className="flex items-center justify-between py-2.5">
                  <dt className="text-[var(--text-secondary)]">Audio fingerprinting</dt>
                  <dd className="text-[var(--text-muted)]">Not yet enabled</dd>
                </div>
              </dl>
            </section>

            {/* Concise Mandatory Legal Boundary */}
            <section className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs leading-relaxed text-[var(--text-secondary)]">
              <div className="flex items-center gap-2 font-medium text-[var(--text-primary)]">
                <ShieldAlert className="h-3.5 w-3.5 text-[var(--status-warn-dot)]" aria-hidden="true" />
                Scope &amp; Legal Boundary
              </div>
              <p className="mt-1.5">
                Kakapo VG compares footage strictly against your local library. It is not YouTube
                Content ID, Meta Rights Manager, or legal clearance — no match never confirms a
                video is copyright-free.
              </p>
            </section>
          </aside>
        </div>
      )}
    </div>
  );
}

function SpecItem({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[var(--text-muted)]">{label}</dt>
      <dd className="font-mono-data mt-0.5 text-[var(--text-primary)]">{value}</dd>
    </div>
  );
}
