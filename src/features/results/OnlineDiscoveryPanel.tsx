import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookmarkPlus,
  Check,
  ExternalLink,
  FolderOpen,
  Globe,
  Image as ImageIcon,
  Link2,
  Loader2,
  Music2,
  Search,
  Settings,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot, type StatusTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, SelectField } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { buildFrameImageUrl } from "@/lib/media-url";
import { cn, formatPreciseTimecode } from "@/lib/utils";
import type {
  DiscoverySearchHit,
  ExtractedFrame,
  SourceCandidate,
  SourceVerificationStatus,
  VideoRecord,
} from "@/types/ipc";

interface OnlineDiscoveryPanelProps {
  queryVideo: VideoRecord;
  frames: ExtractedFrame[];
  onOpenPrivacySettings: () => void;
}

const REVERSE_IMAGE_ENGINES = [
  { name: "Google Lens", url: "https://lens.google.com/" },
  { name: "TinEye", url: "https://tineye.com/" },
  { name: "Bing Visual Search", url: "https://www.bing.com/visualsearch" },
] as const;

const PROVIDER_LABELS: Record<string, string> = {
  youtube_data_api: "YouTube API",
  youtube_oembed: "YouTube oEmbed",
  vimeo_oembed: "Vimeo oEmbed",
  acoustid: "AcoustID",
  manual_url: "Manual URL",
};

const VERIFICATION_OPTIONS: { value: SourceVerificationStatus; label: string }[] = [
  { value: "unverified", label: "Unverified" },
  { value: "user_confirmed", label: "Confirmed" },
  { value: "dismissed", label: "Dismissed" },
];

function statusTone(status: SourceVerificationStatus): StatusTone {
  switch (status) {
    case "user_confirmed":
      return "ok";
    case "dismissed":
      return "neutral";
    default:
      return "warn";
  }
}

function statusLabel(status: SourceVerificationStatus): string {
  switch (status) {
    case "user_confirmed":
      return "Confirmed";
    case "dismissed":
      return "Dismissed";
    default:
      return "Unverified";
  }
}

export function OnlineDiscoveryPanel({
  queryVideo,
  frames,
  onOpenPrivacySettings,
}: OnlineDiscoveryPanelProps) {
  const queryClient = useQueryClient();
  const desktopRuntime = getBridge().isDesktopRuntime();

  // Form & transient search results state (explicit user clicks only — zero auto-queries)
  const [urlInput, setUrlInput] = useState("");
  const [urlTitle, setUrlTitle] = useState("");
  const [urlNotes, setUrlNotes] = useState("");
  const [fetchMetadata, setFetchMetadata] = useState(false);

  const [ytQuery, setYtQuery] = useState("");
  const [ytMaxResults, setYtMaxResults] = useState("5");
  const [ytHits, setYtHits] = useState<DiscoverySearchHit[]>([]);
  const [ytScanJobId, setYtScanJobId] = useState<string | null>(null);
  const [ytLimitations, setYtLimitations] = useState<string[]>([]);

  const [acoustIdHits, setAcoustIdHits] = useState<DiscoverySearchHit[]>([]);
  const [acoustIdScanJobId, setAcoustIdScanJobId] = useState<string | null>(null);
  const [acoustIdLimitations, setAcoustIdLimitations] = useState<string[]>([]);

  const [selectedFrameId, setSelectedFrameId] = useState<string>("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => getBridge().getSettings(),
    retry: false,
  });

  const credentialsQuery = useQuery({
    queryKey: ["discovery-credentials"],
    queryFn: () => getBridge().getDiscoveryCredentialsStatus(),
    retry: false,
  });

  const candidatesQuery = useQuery({
    queryKey: ["video-source-candidates", queryVideo.id],
    queryFn: () => getBridge().listSourceCandidates(queryVideo.id),
    retry: false,
  });

  const settings = settingsQuery.data?.settings;
  const onlineEnabled = Boolean(settings?.["privacy.online_discovery_enabled"] ?? false);
  const youtubeApiEnabled = Boolean(settings?.["discovery.youtube_api_enabled"] ?? false);
  const acoustIdEnabled = Boolean(settings?.["discovery.acoustid_enabled"] ?? false);
  const ytKeyConfigured = Boolean(credentialsQuery.data?.youtube_configured ?? false);
  const acoustIdKeyConfigured = Boolean(credentialsQuery.data?.acoustid_configured ?? false);

  // Sync default metadata toggle with privacy setting and clear transient search hits on video switch
  useEffect(() => {
    setFetchMetadata(onlineEnabled);
  }, [onlineEnabled]);

  useEffect(() => {
    setUrlInput("");
    setUrlTitle("");
    setUrlNotes("");
    setYtQuery("");
    setYtHits([]);
    setYtScanJobId(null);
    setYtLimitations([]);
    setAcoustIdHits([]);
    setAcoustIdScanJobId(null);
    setAcoustIdLimitations([]);
    setActionError(null);
    setActionNotice(null);
    setSelectedFrameId(frames[0]?.id ?? "");
  }, [queryVideo.id]);

  useEffect(() => {
    if (!selectedFrameId && frames.length > 0) {
      setSelectedFrameId(frames[0].id);
    } else if (selectedFrameId && !frames.some((f) => f.id === selectedFrameId)) {
      setSelectedFrameId(frames[0]?.id ?? "");
    }
  }, [frames, selectedFrameId]);

  const invalidateCandidates = () => {
    void queryClient.invalidateQueries({ queryKey: ["video-source-candidates", queryVideo.id] });
    void queryClient.invalidateQueries({ queryKey: ["video-detail", queryVideo.id] });
    void queryClient.invalidateQueries({ queryKey: ["videos"] });
    void queryClient.invalidateQueries({ queryKey: ["jobs"] });
  };

  const inspectUrlMutation = useMutation({
    mutationFn: () =>
      getBridge().inspectReferenceUrl({
        video_id: queryVideo.id,
        url: urlInput.trim(),
        fetch_metadata: onlineEnabled && fetchMetadata,
        title: urlTitle.trim() || undefined,
        evidence_notes: urlNotes.trim() || undefined,
      }),
    onSuccess: (res) => {
      setActionError(null);
      setActionNotice(
        res.metadata_note ??
          (res.deduplicated
            ? "Updated existing source candidate for this URL."
            : "Saved reference URL candidate."),
      );
      setUrlInput("");
      setUrlTitle("");
      setUrlNotes("");
      invalidateCandidates();
    },
    onError: (err) => {
      setActionNotice(null);
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const youtubeSearchMutation = useMutation({
    mutationFn: () =>
      getBridge().searchYouTubeDiscovery({
        video_id: queryVideo.id,
        query: ytQuery.trim(),
        max_results: Number(ytMaxResults) || 5,
      }),
    onSuccess: (res) => {
      setActionError(null);
      setYtHits(res.items);
      setYtScanJobId(res.scan_job_id);
      setYtLimitations(res.limitations);
      setActionNotice(
        res.items.length > 0
          ? `Found ${res.items.length} public YouTube metadata ${
              res.items.length === 1 ? "result" : "results"
            } (~${res.quota_units_estimated} quota units). Save relevant leads below.`
          : "No public YouTube videos matched that query.",
      );
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setActionNotice(null);
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const acoustIdLookupMutation = useMutation({
    mutationFn: () =>
      getBridge().lookupAcoustIdDiscovery({
        video_id: queryVideo.id,
        min_score: 0.5,
      }),
    onSuccess: (res) => {
      setActionError(null);
      setAcoustIdHits(res.items);
      setAcoustIdScanJobId(res.scan_job_id);
      setAcoustIdLimitations(res.limitations);
      setActionNotice(
        res.items.length > 0
          ? `AcoustID returned ${res.items.length} recording ${
              res.items.length === 1 ? "match" : "matches"
            }. Save relevant leads below.`
          : "No AcoustID public fingerprint matches were found for this audio track.",
      );
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (err) => {
      setActionNotice(null);
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const saveHitMutation = useMutation({
    mutationFn: (vars: { hit: DiscoverySearchHit; scanJobId: string | null }) =>
      getBridge().saveSourceCandidate({
        video_id: queryVideo.id,
        scan_job_id: vars.scanJobId ?? undefined,
        provider: vars.hit.provider,
        source_url: vars.hit.source_url,
        title: vars.hit.title ?? undefined,
        channel_or_author: vars.hit.channel_or_author ?? undefined,
        published_at: vars.hit.published_at ?? undefined,
        evidence_notes: vars.hit.summary ?? undefined,
      }),
    onSuccess: (saved) => {
      setActionError(null);
      setActionNotice(`Saved external source candidate: ${saved.title ?? saved.source_url}`);
      setYtHits((prev) =>
        prev.map((h) => (h.source_url === saved.source_url ? { ...h, already_saved: true } : h)),
      );
      setAcoustIdHits((prev) =>
        prev.map((h) => (h.source_url === saved.source_url ? { ...h, already_saved: true } : h)),
      );
      invalidateCandidates();
    },
    onError: (err) => {
      setActionNotice(null);
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const updateCandidateMutation = useMutation({
    mutationFn: (vars: {
      candidate_id: string;
      verification_status?: SourceVerificationStatus;
      evidence_notes?: string;
    }) => getBridge().updateSourceCandidate(vars),
    onSuccess: () => {
      setActionError(null);
      invalidateCandidates();
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const deleteCandidateMutation = useMutation({
    mutationFn: (candidateId: string) => getBridge().deleteSourceCandidate(candidateId),
    onSuccess: () => {
      setActionError(null);
      setActionNotice("Removed source candidate.");
      invalidateCandidates();
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const openUrlMutation = useMutation({
    mutationFn: (url: string) => getBridge().openExternalUrl(url),
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const revealFrameMutation = useMutation({
    mutationFn: (frameId: string) => getBridge().revealFrameInFolder(frameId),
    onSuccess: () => {
      setActionError(null);
      setActionNotice(
        "Revealed local keyframe file in your file manager. Drag it into a reverse-image search tab manually if needed.",
      );
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const candidates = candidatesQuery.data?.items ?? [];
  const savedUrls = new Set(candidates.map((c) => c.source_url));
  const selectedFrame = frames.find((f) => f.id === selectedFrameId) ?? frames[0] ?? null;

  return (
    <section
      aria-labelledby="online-discovery-heading"
      className="space-y-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Globe className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
          <h2
            id="online-discovery-heading"
            className="text-sm font-semibold text-[var(--text-primary)]"
          >
            Optional Online Source Discovery
          </h2>
        </div>

        <div className="flex items-center gap-3 text-xs">
          <StatusDot
            tone={onlineEnabled ? "info" : "neutral"}
            label={onlineEnabled ? "Opt-in enabled" : "Offline only"}
          />
          {candidates.length > 0 ? (
            <span className="font-mono-data text-[var(--text-muted)]">
              {candidates.length} {candidates.length === 1 ? "source" : "sources"}
            </span>
          ) : null}
        </div>
      </div>

      {!onlineEnabled ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 text-xs">
          <p className="text-[var(--text-secondary)]">
            Online discovery is disabled by default — zero external network calls are made. You can
            still attach manual HTTPS reference URLs offline or reveal local keyframes.
          </p>
          <Button type="button" size="sm" variant="secondary" onClick={onOpenPrivacySettings}>
            <Settings className="h-3.5 w-3.5" aria-hidden="true" />
            Privacy Settings
          </Button>
        </div>
      ) : null}

      {actionError ? <ErrorBanner title="Discovery action failed" message={actionError} /> : null}

      {actionNotice ? (
        <div
          aria-live="polite"
          className="flex items-center gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-xs text-[var(--text-primary)]"
        >
          <Check className="h-3.5 w-3.5 shrink-0 text-[var(--status-ok)]" aria-hidden="true" />
          <span>{actionNotice}</span>
        </div>
      ) : null}

      <Tabs defaultValue="url">
        <TabsList>
          <TabsTrigger value="url">Reference URL</TabsTrigger>
          <TabsTrigger value="youtube">YouTube Search</TabsTrigger>
          <TabsTrigger value="acoustid">AcoustID Audio</TabsTrigger>
          <TabsTrigger value="reverse-image">Reverse-Image</TabsTrigger>
        </TabsList>

        {/* TAB 1: User-Provided Reference URL */}
        <TabsContent value="url" className="space-y-3 pt-3">
          <p className="text-xs text-[var(--text-secondary)]">
            Attach a public HTTPS reference URL. When online discovery is enabled, YouTube and Vimeo
            URLs resolve public title and channel metadata via oEmbed with no API key required —
            Kakapo VG never scrapes arbitrary pages.
          </p>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label
                htmlFor="discovery-ref-url"
                className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Public Reference URL (https://)
              </label>
              <Input
                id="discovery-ref-url"
                type="url"
                placeholder="https://www.youtube.com/watch?v=... or https://vimeo.com/..."
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                className="font-mono-data text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="discovery-ref-title"
                className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Title (optional)
              </label>
              <Input
                id="discovery-ref-title"
                placeholder="Auto-filled for YouTube / Vimeo"
                value={urlTitle}
                onChange={(e) => setUrlTitle(e.target.value)}
                className="text-xs"
              />
            </div>
            <div>
              <label
                htmlFor="discovery-ref-notes"
                className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Investigation Note (optional)
              </label>
              <Input
                id="discovery-ref-notes"
                placeholder="e.g., Matches opening aerial sequence"
                value={urlNotes}
                onChange={(e) => setUrlNotes(e.target.value)}
                className="text-xs"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] select-none cursor-pointer">
              <input
                type="checkbox"
                checked={onlineEnabled && fetchMetadata}
                disabled={!onlineEnabled}
                onChange={(e) => setFetchMetadata(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-[var(--border-strong)] accent-[var(--text-primary)]"
              />
              <span>Fetch public oEmbed metadata (YouTube / Vimeo)</span>
            </label>

            <Button
              type="button"
              size="sm"
              disabled={!desktopRuntime || !urlInput.trim() || inspectUrlMutation.isPending}
              onClick={() => inspectUrlMutation.mutate()}
            >
              {inspectUrlMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {onlineEnabled && fetchMetadata ? "Check & Save URL" : "Attach URL Offline"}
            </Button>
          </div>
        </TabsContent>

        {/* TAB 2: YouTube Data API v3 Public Metadata Search */}
        <TabsContent value="youtube" className="space-y-3 pt-3">
          {!onlineEnabled || !youtubeApiEnabled || !ytKeyConfigured ? (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3 text-xs">
              <div className="space-y-1 text-[var(--text-secondary)]">
                <p className="font-medium text-[var(--text-primary)]">
                  YouTube Data API v3 search is not active
                </p>
                <p>
                  {!onlineEnabled
                    ? "Enable online discovery in Settings → Storage & Privacy."
                    : !youtubeApiEnabled
                      ? "Enable the YouTube Data API v3 toggle in Settings → Storage & Privacy."
                      : "Save your Google YouTube Data API v3 key into OS Keychain in Settings → Storage & Privacy."}
                </p>
              </div>
              <Button type="button" size="sm" variant="secondary" onClick={onOpenPrivacySettings}>
                Open Settings
              </Button>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex flex-wrap items-end gap-2.5">
                <div className="min-w-0 flex-1">
                  <label
                    htmlFor="discovery-yt-query"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Public YouTube Metadata Keywords
                  </label>
                  <Input
                    id="discovery-yt-query"
                    placeholder={`e.g., ${queryVideo.display_name}`}
                    value={ytQuery}
                    onChange={(e) => setYtQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && ytQuery.trim() && !youtubeSearchMutation.isPending) {
                        e.preventDefault();
                        youtubeSearchMutation.mutate();
                      }
                    }}
                    className="text-xs"
                  />
                </div>
                <div className="w-28">
                  <label
                    id="discovery-yt-max-label"
                    htmlFor="discovery-yt-max"
                    className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Results
                  </label>
                  <SelectField
                    id="discovery-yt-max"
                    ariaLabelledBy="discovery-yt-max-label"
                    value={ytMaxResults}
                    onValueChange={setYtMaxResults}
                    options={[
                      { value: "5", label: "Top 5" },
                      { value: "10", label: "Top 10" },
                    ]}
                  />
                </div>
                <Button
                  type="button"
                  size="sm"
                  disabled={!desktopRuntime || !ytQuery.trim() || youtubeSearchMutation.isPending}
                  onClick={() => youtubeSearchMutation.mutate()}
                >
                  {youtubeSearchMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Search className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  Search YouTube
                </Button>
              </div>
              <p className="text-[11px] text-[var(--text-muted)]">
                Each search calls public <span className="font-mono-data">search.list</span> (~100
                units of your 10,000/day default quota). Searches public metadata only — never
                uploads video files and never queries YouTube Content ID.
              </p>

              {ytHits.length > 0 ? (
                <DiscoveryHitsList
                  hits={ytHits}
                  savedUrls={savedUrls}
                  saving={saveHitMutation.isPending}
                  onSave={(hit) => saveHitMutation.mutate({ hit, scanJobId: ytScanJobId })}
                  onOpen={(url) => openUrlMutation.mutate(url)}
                />
              ) : null}

              {ytLimitations.length > 0 ? (
                <p className="text-[11px] text-[var(--text-muted)]">{ytLimitations.join(" ")}</p>
              ) : null}
            </div>
          )}
        </TabsContent>

        {/* TAB 3: Optional AcoustID v2 Audio Lookup */}
        <TabsContent value="acoustid" className="space-y-3 pt-3">
          <div className="flex items-start gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 text-[11px] leading-relaxed text-[var(--text-secondary)]">
            <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--status-warn-dot)]" aria-hidden="true" />
            <p>
              AcoustID public lookup transmits only a compact Chromaprint acoustic fingerprint and
              duration (never raw audio). Free public API access is strictly for{" "}
              <strong className="text-[var(--text-primary)]">non-commercial use</strong>; commercial
              use requires a license from AcoustID OÜ. Core local audio matching works fully offline.
            </p>
          </div>

          {!onlineEnabled || !acoustIdEnabled || !acoustIdKeyConfigured ? (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-3 text-xs">
              <p className="text-[var(--text-secondary)]">
                {!onlineEnabled
                  ? "Enable online discovery in Settings → Storage & Privacy first."
                  : !acoustIdEnabled
                    ? "Enable the optional AcoustID audio lookup toggle in Settings → Storage & Privacy."
                    : "Save your AcoustID API key into OS Keychain in Settings → Storage & Privacy."}
              </p>
              <Button type="button" size="sm" variant="secondary" onClick={onOpenPrivacySettings}>
                Open Settings
              </Button>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <span className="text-xs text-[var(--text-secondary)]">
                  {queryVideo.metadata?.has_audio
                    ? "Audio stream detected — ready for on-demand Chromaprint lookup."
                    : "This clip has no audio stream."}
                </span>
                <Button
                  type="button"
                  size="sm"
                  disabled={
                    !desktopRuntime ||
                    !queryVideo.metadata?.has_audio ||
                    acoustIdLookupMutation.isPending
                  }
                  onClick={() => acoustIdLookupMutation.mutate()}
                >
                  {acoustIdLookupMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Music2 className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  Lookup on AcoustID
                </Button>
              </div>

              {acoustIdHits.length > 0 ? (
                <DiscoveryHitsList
                  hits={acoustIdHits}
                  savedUrls={savedUrls}
                  saving={saveHitMutation.isPending}
                  onSave={(hit) => saveHitMutation.mutate({ hit, scanJobId: acoustIdScanJobId })}
                  onOpen={(url) => openUrlMutation.mutate(url)}
                />
              ) : null}

              {acoustIdLimitations.length > 0 ? (
                <p className="text-[11px] text-[var(--text-muted)]">
                  {acoustIdLimitations.join(" ")}
                </p>
              ) : null}
            </div>
          )}
        </TabsContent>

        {/* TAB 4: Manual Reverse-Image Search Helpers (Zero Automatic Uploads) */}
        <TabsContent value="reverse-image" className="space-y-3 pt-3">
          <p className="text-xs text-[var(--text-secondary)]">
            Kakapo VG <strong className="text-[var(--text-primary)]">never uploads frames</strong>{" "}
            automatically. Reveal a local keyframe file in your file manager, then open a
            reverse-image search engine in your browser and drag the frame in manually.
          </p>

          {frames.length === 0 ? (
            <div className="rounded-md border border-dashed border-[var(--border-subtle)] px-4 py-5 text-center text-xs text-[var(--text-muted)]">
              Extract keyframes above to use manual reverse-image search helpers.
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-[160px_1fr]">
              <div className="aspect-video overflow-hidden rounded-md border border-[var(--border-subtle)] bg-black">
                {selectedFrame && buildFrameImageUrl(selectedFrame.id, desktopRuntime) ? (
                  <img
                    src={buildFrameImageUrl(selectedFrame.id, desktopRuntime)!}
                    alt={`Selected keyframe #${selectedFrame.frame_index + 1}`}
                    className="h-full w-full object-contain"
                  />
                ) : (
                  <div className="flex h-full w-full items-center justify-center text-[11px] text-zinc-400">
                    <ImageIcon className="h-4 w-4" aria-hidden="true" />
                  </div>
                )}
              </div>

              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="min-w-0 flex-1">
                    <SelectField
                      ariaLabel="Select keyframe for manual reverse-image search"
                      value={selectedFrame?.id ?? ""}
                      onValueChange={setSelectedFrameId}
                      options={frames.slice(0, 60).map((f) => ({
                        value: f.id,
                        label: `Keyframe #${f.frame_index + 1} · ${formatPreciseTimecode(f.timestamp_sec)}`,
                      }))}
                    />
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={!desktopRuntime || !selectedFrame || revealFrameMutation.isPending}
                    onClick={() => selectedFrame && revealFrameMutation.mutate(selectedFrame.id)}
                  >
                    <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    Reveal Frame File
                  </Button>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {REVERSE_IMAGE_ENGINES.map((engine) => (
                    <Button
                      key={engine.name}
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!desktopRuntime || openUrlMutation.isPending}
                      onClick={() => openUrlMutation.mutate(engine.url)}
                    >
                      <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                      Open {engine.name}
                    </Button>
                  ))}
                </div>
              </div>
            </div>
          )}
        </TabsContent>
      </Tabs>

      {/* Persisted Source Candidates Ledger */}
      <div className="space-y-2.5 border-t border-[var(--border-subtle)] pt-4">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-[var(--text-primary)]">
            Saved External Source Candidates ({candidates.length})
          </h3>
          {candidates.length > 0 ? (
            <span className="text-[11px] text-[var(--text-muted)]">
              Included in regenerated Markdown &amp; PDF reports
            </span>
          ) : null}
        </div>

        {candidates.length === 0 ? (
          <p className="text-xs text-[var(--text-muted)]">
            No external source candidates recorded for this video yet.
          </p>
        ) : (
          <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
            {candidates.map((cand) => (
              <SavedCandidateRow
                key={cand.id}
                candidate={cand}
                desktopRuntime={desktopRuntime}
                busy={updateCandidateMutation.isPending || deleteCandidateMutation.isPending}
                onOpenUrl={(url) => openUrlMutation.mutate(url)}
                onUpdateStatus={(verification_status) =>
                  updateCandidateMutation.mutate({
                    candidate_id: cand.id,
                    verification_status,
                  })
                }
                onSaveNotes={(evidence_notes) =>
                  updateCandidateMutation.mutate({
                    candidate_id: cand.id,
                    evidence_notes,
                  })
                }
                onDelete={() => deleteCandidateMutation.mutate(cand.id)}
              />
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

function DiscoveryHitsList({
  hits,
  savedUrls,
  saving,
  onSave,
  onOpen,
}: {
  hits: DiscoverySearchHit[];
  savedUrls: Set<string>;
  saving: boolean;
  onSave: (hit: DiscoverySearchHit) => void;
  onOpen: (url: string) => void;
}) {
  return (
    <div className="divide-y divide-[var(--border-subtle)] rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)]">
      {hits.map((hit) => {
        const isSaved = hit.already_saved || savedUrls.has(hit.source_url);
        return (
          <div
            key={hit.source_url}
            className="flex flex-wrap items-start justify-between gap-3 px-3.5 py-2.5 text-xs"
          >
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="font-medium text-[var(--text-primary)]">
                {hit.title ?? hit.source_url}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-muted)]">
                {hit.channel_or_author ? <span>{hit.channel_or_author}</span> : null}
                {hit.published_at ? (
                  <>
                    <span>·</span>
                    <span className="font-mono-data">{hit.published_at.slice(0, 10)}</span>
                  </>
                ) : null}
                {hit.score != null ? (
                  <>
                    <span>·</span>
                    <span className="font-mono-data">
                      Score {(hit.score * 100).toFixed(1)}%
                    </span>
                  </>
                ) : null}
              </div>
              {hit.summary ? (
                <p className="line-clamp-2 text-[11px] text-[var(--text-secondary)]">
                  {hit.summary}
                </p>
              ) : null}
            </div>

            <div className="flex shrink-0 items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => onOpen(hit.source_url)}
              >
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                Open
              </Button>
              <Button
                type="button"
                size="sm"
                variant={isSaved ? "secondary" : "default"}
                disabled={isSaved || saving}
                onClick={() => onSave(hit)}
              >
                {isSaved ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-[var(--status-ok)]" aria-hidden="true" />
                    Saved
                  </>
                ) : (
                  <>
                    <BookmarkPlus className="h-3.5 w-3.5" aria-hidden="true" />
                    Save Candidate
                  </>
                )}
              </Button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function SavedCandidateRow({
  candidate,
  desktopRuntime,
  busy,
  onOpenUrl,
  onUpdateStatus,
  onSaveNotes,
  onDelete,
}: {
  candidate: SourceCandidate;
  desktopRuntime: boolean;
  busy: boolean;
  onOpenUrl: (url: string) => void;
  onUpdateStatus: (status: SourceVerificationStatus) => void;
  onSaveNotes: (notes: string) => void;
  onDelete: () => void;
}) {
  const [notesDraft, setNotesDraft] = useState(candidate.evidence_notes ?? "");
  const notesDirty = notesDraft.trim() !== (candidate.evidence_notes ?? "").trim();

  useEffect(() => {
    setNotesDraft(candidate.evidence_notes ?? "");
  }, [candidate.evidence_notes]);

  return (
    <div className="space-y-2 py-3 text-xs">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-[var(--text-primary)]">
              {candidate.title ?? "External Reference Link"}
            </span>
            <span className="font-mono-data rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
              {PROVIDER_LABELS[candidate.provider] ?? candidate.provider}
            </span>
            <StatusDot
              tone={statusTone(candidate.verification_status)}
              label={statusLabel(candidate.verification_status)}
            />
          </div>

          <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-muted)]">
            {candidate.channel_or_author ? <span>{candidate.channel_or_author}</span> : null}
            {candidate.published_at ? (
              <span className="font-mono-data">{candidate.published_at.slice(0, 10)}</span>
            ) : null}
            <button
              type="button"
              disabled={!desktopRuntime}
              onClick={() => onOpenUrl(candidate.source_url)}
              className="font-mono-data inline-flex max-w-full items-center gap-1 truncate text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:underline cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
              title={candidate.source_url}
            >
              <span className="truncate">{candidate.source_url}</span>
              <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <div className="inline-flex rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5">
            {VERIFICATION_OPTIONS.map((opt) => {
              const active = candidate.verification_status === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  disabled={!desktopRuntime || busy}
                  aria-pressed={active}
                  onClick={() => !active && onUpdateStatus(opt.value)}
                  className={cn(
                    "rounded px-2 py-0.5 text-[11px] transition-colors cursor-pointer",
                    active
                      ? "bg-[var(--bg-surface)] font-medium text-[var(--text-primary)]"
                      : "text-[var(--text-muted)] hover:text-[var(--text-primary)]",
                  )}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            aria-label={`Remove source candidate ${candidate.title ?? candidate.source_url}`}
            disabled={!desktopRuntime || busy}
            onClick={onDelete}
          >
            <Trash2 className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Input
          aria-label={`Reviewer notes for ${candidate.title ?? candidate.source_url}`}
          placeholder="Add manual provenance or license notes…"
          value={notesDraft}
          onChange={(e) => setNotesDraft(e.target.value)}
          className="h-7 flex-1 text-xs"
        />
        {notesDirty ? (
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={!desktopRuntime || busy}
            onClick={() => onSaveNotes(notesDraft)}
          >
            Save Note
          </Button>
        ) : null}
      </div>
    </div>
  );
}
