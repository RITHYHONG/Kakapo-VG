import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Copy,
  DatabaseBackup,
  FileText,
  KeyRound,
  RefreshCw,
  Save,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { Controller, useForm } from "react-hook-form";
import { EXTRACTION_MODE_OPTIONS } from "@/components/media/FrameFilmstrip";
import {
  SCENE_DETECTOR_OPTIONS,
  SCENE_SENSITIVITY_OPTIONS,
} from "@/components/media/SceneTimeline";
import { ModelManagerSection } from "@/features/settings/ModelManagerSection";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, SelectField } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/primitives";
import { getBridge, IpcClientError, type DiscoveryCredentialProvider } from "@/lib/ipc-client";
import { formatBytes } from "@/lib/utils";
import { SettingsFormSchema, type SettingsFormValues } from "@/lib/validation";
import { useAppStore, type SettingsTab } from "@/stores/app-store";

const PROFILE_OPTIONS = [
  { value: "eco", label: "Eco — Low memory usage" },
  { value: "balanced", label: "Balanced — Recommended for 8 GB RAM" },
  { value: "performance", label: "Performance — Deeper analysis" },
];

const ACCEL_OPTIONS = [
  { value: "auto", label: "Auto (Hardware with CPU fallback)" },
  { value: "cpu", label: "CPU Only" },
  { value: "coreml", label: "Apple CoreML" },
  { value: "directml", label: "Windows DirectML" },
];

const THEME_OPTIONS = [
  { value: "dark", label: "Dark (Studio Charcoal)" },
  { value: "light", label: "Light (Studio Daylight)" },
];

export function SettingsView() {
  const queryClient = useQueryClient();
  const currentTheme = useAppStore((s) => s.theme);
  const setTheme = useAppStore((s) => s.setTheme);
  const settingsTab = useAppStore((s) => s.settingsTab);
  const setSettingsTab = useAppStore((s) => s.setSettingsTab);

  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [cleanupNotice, setCleanupNotice] = useState<string | null>(null);
  const [ytKeyDraft, setYtKeyDraft] = useState("");
  const [acoustIdKeyDraft, setAcoustIdKeyDraft] = useState("");
  const [credentialNotice, setCredentialNotice] = useState<string | null>(null);
  const [credentialError, setCredentialError] = useState<string | null>(null);
  const [backupResult, setBackupResult] = useState<{
    path: string;
    size: number;
    ok: boolean;
  } | null>(null);
  const [copiedBackup, setCopiedBackup] = useState(false);
  const [noticesOpen, setNoticesOpen] = useState(false);

  const noticesQuery = useQuery({
    queryKey: ["release-notices"],
    queryFn: () => getBridge().getReleaseNotices(),
    retry: false,
  });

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

  const diagnosticsQuery = useQuery({
    queryKey: ["diagnostics"],
    queryFn: () => getBridge().getDiagnostics(),
    retry: false,
  });

  const storageQuery = useQuery({
    queryKey: ["storage-summary"],
    queryFn: () => getBridge().getStorageSummary(),
    retry: false,
  });

  const form = useForm<SettingsFormValues>({
    resolver: zodResolver(SettingsFormSchema),
    defaultValues: {
      profile: "balanced",
      extractionMode: "scene",
      sceneDetector: "adaptive",
      sceneSensitivity: "default",
      maxMemoryMb: 2560,
      maxCpuThreads: 4,
      hardwareAcceleration: "auto",
      frameIntervalSeconds: 2.5,
      copyImportedVideos: false,
      autoCleanTemp: true,
      onlineDiscoveryEnabled: false,
      youtubeApiEnabled: false,
      acoustIdEnabled: false,
      telemetryEnabled: false,
      theme: currentTheme,
    },
  });

  // Hydrate form from persisted backend settings
  useEffect(() => {
    const s = settingsQuery.data?.settings;
    if (!s) return;
    form.reset({
      profile: (s["processing.profile"] as SettingsFormValues["profile"]) ?? "balanced",
      extractionMode:
        (s["processing.extraction_mode"] as SettingsFormValues["extractionMode"]) ?? "scene",
      sceneDetector:
        (s["processing.scene_detector"] as SettingsFormValues["sceneDetector"]) ?? "adaptive",
      sceneSensitivity:
        (s["processing.scene_sensitivity"] as SettingsFormValues["sceneSensitivity"]) ?? "default",
      maxMemoryMb: Number(s["processing.max_memory_mb"] ?? 2560),
      maxCpuThreads: Number(s["processing.max_cpu_threads"] ?? 4),
      hardwareAcceleration:
        (s["processing.hardware_acceleration"] as SettingsFormValues["hardwareAcceleration"]) ??
        "auto",
      frameIntervalSeconds: Number(s["processing.frame_interval_seconds"] ?? 2.5),
      copyImportedVideos: Boolean(s["storage.copy_imported_videos"] ?? false),
      autoCleanTemp: Boolean(s["storage.auto_clean_temp"] ?? true),
      onlineDiscoveryEnabled: Boolean(s["privacy.online_discovery_enabled"] ?? false),
      youtubeApiEnabled: Boolean(s["discovery.youtube_api_enabled"] ?? false),
      acoustIdEnabled: Boolean(s["discovery.acoustid_enabled"] ?? false),
      telemetryEnabled: Boolean(s["privacy.telemetry_enabled"] ?? false),
      theme: (s["ui.theme"] as SettingsFormValues["theme"]) ?? currentTheme,
    });
  }, [settingsQuery.data, form, currentTheme]);

  // Keep Settings theme field synchronized if toggled from the top bar
  useEffect(() => {
    if (form.getValues("theme") !== currentTheme) {
      form.setValue("theme", currentTheme, { shouldDirty: false });
    }
  }, [currentTheme, form]);

  // Clear saved banner as soon as the user edits another field
  useEffect(() => {
    if (form.formState.isDirty && savedNotice) {
      setSavedNotice(null);
    }
  }, [form.formState.isDirty, savedNotice]);

  const saveMutation = useMutation({
    mutationFn: (values: SettingsFormValues) =>
      getBridge().updateSettings({
        "processing.profile": values.profile,
        "processing.extraction_mode": values.extractionMode,
        "processing.scene_detector": values.sceneDetector,
        "processing.scene_sensitivity": values.sceneSensitivity,
        "processing.max_memory_mb": values.maxMemoryMb,
        "processing.max_cpu_threads": values.maxCpuThreads,
        "processing.hardware_acceleration": values.hardwareAcceleration,
        "processing.frame_interval_seconds": values.frameIntervalSeconds,
        "storage.copy_imported_videos": values.copyImportedVideos,
        "storage.auto_clean_temp": values.autoCleanTemp,
        "privacy.online_discovery_enabled": values.onlineDiscoveryEnabled,
        "discovery.youtube_api_enabled": values.onlineDiscoveryEnabled && values.youtubeApiEnabled,
        "discovery.acoustid_enabled": values.onlineDiscoveryEnabled && values.acoustIdEnabled,
        "privacy.telemetry_enabled": values.telemetryEnabled,
        "ui.theme": values.theme,
      }),
    onSuccess: (_data, values) => {
      setTheme(values.theme);
      form.reset(values);
      setSavedNotice("Preferences saved.");
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const cleanupMutation = useMutation({
    mutationFn: (opts: { clean_temp: boolean; clean_previews: boolean; clean_orphan_artifacts?: boolean }) =>
      getBridge().cleanupStorage(opts),
    onSuccess: (res) => {
      setCleanupNotice(
        res.removed_files > 0
          ? `Freed ${formatBytes(res.freed_bytes)} (${res.removed_files} ${
              res.removed_files === 1 ? "file" : "files"
            } removed).`
          : "No cached files needed cleanup.",
      );
      void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
      void queryClient.invalidateQueries({ queryKey: ["videos"] });
      void queryClient.invalidateQueries({ queryKey: ["video-detail"] });
    },
  });

  const backupMutation = useMutation({
    mutationFn: () => getBridge().backupDatabase(),
    onSuccess: (res) => {
      setBackupResult({
        path: res.backup_path,
        size: res.size_bytes,
        ok: res.integrity_check === "ok",
      });
    },
  });

  const restartMutation = useMutation({
    mutationFn: () => getBridge().restartSidecar(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["sidecar-status"] });
      void queryClient.invalidateQueries({ queryKey: ["diagnostics"] });
    },
  });

  const saveCredentialMutation = useMutation({
    mutationFn: (vars: { provider: DiscoveryCredentialProvider; apiKey: string }) =>
      getBridge().setDiscoveryCredential(vars.provider, vars.apiKey),
    onSuccess: (_status, vars) => {
      setCredentialError(null);
      if (vars.provider === "youtube_data_api") {
        setYtKeyDraft("");
        setCredentialNotice("Saved YouTube Data API v3 key to OS Keychain.");
      } else {
        setAcoustIdKeyDraft("");
        setCredentialNotice("Saved AcoustID API key to OS Keychain.");
      }
      void queryClient.invalidateQueries({ queryKey: ["discovery-credentials"] });
    },
    onError: (err) => {
      setCredentialNotice(null);
      setCredentialError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const deleteCredentialMutation = useMutation({
    mutationFn: (provider: DiscoveryCredentialProvider) =>
      getBridge().deleteDiscoveryCredential(provider),
    onSuccess: (_status, provider) => {
      setCredentialError(null);
      setCredentialNotice(
        provider === "youtube_data_api"
          ? "Removed YouTube Data API v3 key from OS Keychain."
          : "Removed AcoustID API key from OS Keychain.",
      );
      void queryClient.invalidateQueries({ queryKey: ["discovery-credentials"] });
    },
    onError: (err) => {
      setCredentialNotice(null);
      setCredentialError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const handleCopyBackupPath = async () => {
    if (!backupResult) return;
    try {
      await navigator.clipboard.writeText(backupResult.path);
      setCopiedBackup(true);
      setTimeout(() => setCopiedBackup(false), 1800);
    } catch {
      // Ignore headless clipboard failure.
    }
  };

  const diag = diagnosticsQuery.data;
  const storage = storageQuery.data;
  const creds = credentialsQuery.data;
  const onlineDiscoveryWatched = form.watch("onlineDiscoveryEnabled");
  const errors = form.formState.errors;

  return (
    <div className="mx-auto max-w-3xl">
      <Tabs
        value={settingsTab}
        onValueChange={(val) => setSettingsTab(val as SettingsTab)}
      >
        <TabsList>
          <TabsTrigger value="general">General</TabsTrigger>
          <TabsTrigger value="models">Models</TabsTrigger>
          <TabsTrigger value="privacy">Storage &amp; Privacy</TabsTrigger>
          <TabsTrigger value="engine">Engine &amp; Backup</TabsTrigger>
        </TabsList>

        <form onSubmit={form.handleSubmit((values) => saveMutation.mutate(values))}>
          {saveMutation.isError ? (
            <div className="mt-5">
              <ErrorBanner
                title="Could not save preferences"
                message={(saveMutation.error as IpcClientError).message}
              />
            </div>
          ) : null}

          {/* TAB 1: GENERAL */}
          <TabsContent value="general" className="space-y-8">
            <section className="space-y-4">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Appearance</h2>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label
                    id="setting-theme-label"
                    htmlFor="setting-theme"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Theme
                  </label>
                  <Controller
                    control={form.control}
                    name="theme"
                    render={({ field }) => (
                      <SelectField
                        id="setting-theme"
                        ariaLabelledBy="setting-theme-label"
                        value={field.value}
                        onValueChange={(val) => {
                          field.onChange(val);
                          setTheme(val as SettingsFormValues["theme"]);
                        }}
                        options={THEME_OPTIONS}
                      />
                    )}
                  />
                </div>
              </div>
            </section>

            <section className="space-y-4 border-t border-[var(--border-subtle)] pt-6">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Processing &amp; Resource Limits
              </h2>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label
                    id="setting-profile-label"
                    htmlFor="setting-profile"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Default Profile
                  </label>
                  <Controller
                    control={form.control}
                    name="profile"
                    render={({ field }) => (
                      <SelectField
                        id="setting-profile"
                        ariaLabelledBy="setting-profile-label"
                        value={field.value}
                        onValueChange={field.onChange}
                        options={PROFILE_OPTIONS}
                      />
                    )}
                  />
                </div>

                <div>
                  <label
                    id="setting-hardware-accel-label"
                    htmlFor="setting-hardware-accel"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Hardware Acceleration
                  </label>
                  <Controller
                    control={form.control}
                    name="hardwareAcceleration"
                    render={({ field }) => (
                      <SelectField
                        id="setting-hardware-accel"
                        ariaLabelledBy="setting-hardware-accel-label"
                        value={field.value}
                        onValueChange={field.onChange}
                        options={ACCEL_OPTIONS}
                      />
                    )}
                  />
                </div>

                <div>
                  <label
                    htmlFor="setting-max-memory"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Memory Limit (MB)
                  </label>
                  <Input
                    id="setting-max-memory"
                    type="number"
                    aria-invalid={Boolean(errors.maxMemoryMb)}
                    aria-describedby={errors.maxMemoryMb ? "setting-max-memory-err" : undefined}
                    className="font-mono-data"
                    {...form.register("maxMemoryMb")}
                  />
                  {errors.maxMemoryMb ? (
                    <p
                      id="setting-max-memory-err"
                      role="alert"
                      className="mt-1 text-xs text-[var(--status-error)]"
                    >
                      {errors.maxMemoryMb.message}
                    </p>
                  ) : null}
                </div>

                <div>
                  <label
                    htmlFor="setting-max-threads"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Max CPU Threads
                  </label>
                  <Input
                    id="setting-max-threads"
                    type="number"
                    aria-invalid={Boolean(errors.maxCpuThreads)}
                    aria-describedby={errors.maxCpuThreads ? "setting-max-threads-err" : undefined}
                    className="font-mono-data"
                    {...form.register("maxCpuThreads")}
                  />
                  {errors.maxCpuThreads ? (
                    <p
                      id="setting-max-threads-err"
                      role="alert"
                      className="mt-1 text-xs text-[var(--status-error)]"
                    >
                      {errors.maxCpuThreads.message}
                    </p>
                  ) : null}
                </div>

                <div>
                  <label
                    id="setting-extraction-mode-label"
                    htmlFor="setting-extraction-mode"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Default Frame Extraction Mode
                  </label>
                  <Controller
                    control={form.control}
                    name="extractionMode"
                    render={({ field }) => (
                      <SelectField
                        id="setting-extraction-mode"
                        ariaLabelledBy="setting-extraction-mode-label"
                        value={field.value}
                        onValueChange={field.onChange}
                        options={EXTRACTION_MODE_OPTIONS}
                      />
                    )}
                  />
                </div>

                <div>
                  <label
                    id="setting-scene-detector-label"
                    htmlFor="setting-scene-detector"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Scene Detector
                  </label>
                  <Controller
                    control={form.control}
                    name="sceneDetector"
                    render={({ field }) => (
                      <SelectField
                        id="setting-scene-detector"
                        ariaLabelledBy="setting-scene-detector-label"
                        value={field.value}
                        onValueChange={field.onChange}
                        options={SCENE_DETECTOR_OPTIONS}
                      />
                    )}
                  />
                </div>

                <div>
                  <label
                    id="setting-scene-sensitivity-label"
                    htmlFor="setting-scene-sensitivity"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Scene Sensitivity
                  </label>
                  <Controller
                    control={form.control}
                    name="sceneSensitivity"
                    render={({ field }) => (
                      <SelectField
                        id="setting-scene-sensitivity"
                        ariaLabelledBy="setting-scene-sensitivity-label"
                        value={field.value}
                        onValueChange={field.onChange}
                        options={SCENE_SENSITIVITY_OPTIONS}
                      />
                    )}
                  />
                </div>

                <div>
                  <label
                    htmlFor="setting-frame-interval"
                    className="mb-1.5 block text-xs font-medium text-[var(--text-secondary)]"
                  >
                    Frame Sampling Interval (seconds)
                  </label>
                  <Input
                    id="setting-frame-interval"
                    type="number"
                    step="0.5"
                    aria-invalid={Boolean(errors.frameIntervalSeconds)}
                    aria-describedby={
                      errors.frameIntervalSeconds ? "setting-frame-interval-err" : undefined
                    }
                    className="font-mono-data"
                    {...form.register("frameIntervalSeconds")}
                  />
                  {errors.frameIntervalSeconds ? (
                    <p
                      id="setting-frame-interval-err"
                      role="alert"
                      className="mt-1 text-xs text-[var(--status-error)]"
                    >
                      {errors.frameIntervalSeconds.message}
                    </p>
                  ) : null}
                </div>
              </div>
            </section>

            <SaveBar
              savedNotice={savedNotice}
              isSaving={saveMutation.isPending}
              disabled={!getBridge().isDesktopRuntime()}
            />
          </TabsContent>

          {/* TAB 2: STORAGE & PRIVACY (Hairline macOS Preference List — zero nested boxes) */}
          <TabsContent value="privacy" className="space-y-8">
            <section>
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Files &amp; Offline Privacy
              </h2>
              <div className="mt-3 divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
                <Controller
                  control={form.control}
                  name="copyImportedVideos"
                  render={({ field }) => (
                    <PreferenceRow
                      title="Copy videos into managed storage"
                      description="Off by default. Imported clips remain in their original folder."
                      checked={field.value}
                      onCheckedChange={field.onChange}
                    />
                  )}
                />
                <Controller
                  control={form.control}
                  name="autoCleanTemp"
                  render={({ field }) => (
                    <PreferenceRow
                      title="Clean temporary scratch files automatically"
                      description="Deletes ephemeral working files as soon as an inspection completes."
                      checked={field.value}
                      onCheckedChange={field.onChange}
                    />
                  )}
                />
                <Controller
                  control={form.control}
                  name="onlineDiscoveryEnabled"
                  render={({ field }) => (
                    <PreferenceRow
                      title="Allow optional online source lookup"
                      description="Off by default. Core analysis runs strictly offline without uploading video files."
                      checked={field.value}
                      onCheckedChange={field.onChange}
                    />
                  )}
                />
                {onlineDiscoveryWatched ? (
                  <>
                    <Controller
                      control={form.control}
                      name="youtubeApiEnabled"
                      render={({ field }) => (
                        <PreferenceRow
                          title="Enable YouTube Data API v3 metadata search"
                          description="Off by default. Uses your own Google API key for explicit public keyword searches (~100 quota units per search; never accesses Content ID)."
                          checked={field.value}
                          onCheckedChange={field.onChange}
                        />
                      )}
                    />
                    <Controller
                      control={form.control}
                      name="acoustIdEnabled"
                      render={({ field }) => (
                        <PreferenceRow
                          title="Enable optional AcoustID audio lookup"
                          description="Off by default. Sends only a compact Chromaprint fingerprint (never raw audio). Public tier is free for non-commercial use only."
                          checked={field.value}
                          onCheckedChange={field.onChange}
                        />
                      )}
                    />
                  </>
                ) : null}
                <Controller
                  control={form.control}
                  name="telemetryEnabled"
                  render={({ field }) => (
                    <PreferenceRow
                      title="Diagnostic analytics"
                      description="Off by default. Kakapo VG collects no background telemetry."
                      checked={field.value}
                      onCheckedChange={field.onChange}
                    />
                  )}
                />
              </div>
            </section>

            <SaveBar
              savedNotice={savedNotice}
              isSaving={saveMutation.isPending}
              disabled={!getBridge().isDesktopRuntime()}
            />

            <section className="space-y-4 border-t border-[var(--border-subtle)] pt-6">
              <div>
                <h2 className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                  <KeyRound className="h-4 w-4 text-[var(--text-secondary)]" aria-hidden="true" />
                  Discovery API Keys (OS Keychain)
                </h2>
                <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                  Optional user-supplied keys are stored exclusively in macOS Keychain or Windows
                  Credential Manager — never in SQLite, logs, or plain files, and never read back
                  into the UI.
                </p>
              </div>

              {credentialError ? (
                <ErrorBanner title="Credential update failed" message={credentialError} />
              ) : null}

              {credentialNotice ? (
                <div aria-live="polite" className="text-xs">
                  <StatusDot tone="ok" label={credentialNotice} />
                </div>
              ) : null}

              <div className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
                {/* YouTube Data API v3 Key */}
                <div className="space-y-2.5 py-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-sm font-medium text-[var(--text-primary)]">
                        YouTube Data API v3 Key
                      </div>
                      <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                        Default project quota: 10,000 units/day (search.list = 100 units,
                        videos.list = 1 unit). Not required for keyless YouTube/Vimeo oEmbed links.
                      </p>
                    </div>
                    <StatusDot
                      tone={creds?.youtube_configured ? "ok" : "neutral"}
                      label={
                        creds?.youtube_configured ? "Configured in OS Keychain" : "Not configured"
                      }
                    />
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Input
                      id="setting-youtube-api-key"
                      aria-label="YouTube Data API v3 key"
                      type="password"
                      autoComplete="off"
                      spellCheck={false}
                      placeholder={
                        creds?.youtube_configured
                          ? "Enter new key to replace stored YouTube key…"
                          : "Paste your Google YouTube Data API v3 key…"
                      }
                      value={ytKeyDraft}
                      onChange={(e) => setYtKeyDraft(e.target.value)}
                      className="font-mono-data flex-1 text-xs"
                    />
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={
                        !getBridge().isDesktopRuntime() ||
                        ytKeyDraft.trim().length < 8 ||
                        saveCredentialMutation.isPending
                      }
                      onClick={() =>
                        saveCredentialMutation.mutate({
                          provider: "youtube_data_api",
                          apiKey: ytKeyDraft.trim(),
                        })
                      }
                    >
                      Save Key
                    </Button>
                    {creds?.youtube_configured ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={
                          !getBridge().isDesktopRuntime() || deleteCredentialMutation.isPending
                        }
                        onClick={() => deleteCredentialMutation.mutate("youtube_data_api")}
                      >
                        Remove
                      </Button>
                    ) : null}
                  </div>
                </div>

                {/* AcoustID API v2 Key */}
                <div className="space-y-2.5 py-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-sm font-medium text-[var(--text-primary)]">
                        AcoustID Application API Key
                      </div>
                      <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                        Rate limit: 3 requests/second. Requires local Chromaprint fpcalc; local
                        offline audio matching does not need this key.
                      </p>
                    </div>
                    <StatusDot
                      tone={creds?.acoustid_configured ? "ok" : "neutral"}
                      label={
                        creds?.acoustid_configured ? "Configured in OS Keychain" : "Not configured"
                      }
                    />
                  </div>
                  <div className="flex items-start gap-2 text-[11px] text-[var(--text-secondary)]">
                    <ShieldAlert
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--status-warn-dot)]"
                      aria-hidden="true"
                    />
                    <span>
                      AcoustID public web service is free for non-commercial use only. Commercial
                      applications require a commercial license from AcoustID OÜ.
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Input
                      id="setting-acoustid-api-key"
                      aria-label="AcoustID API key"
                      type="password"
                      autoComplete="off"
                      spellCheck={false}
                      placeholder={
                        creds?.acoustid_configured
                          ? "Enter new key to replace stored AcoustID key…"
                          : "Paste your AcoustID application key…"
                      }
                      value={acoustIdKeyDraft}
                      onChange={(e) => setAcoustIdKeyDraft(e.target.value)}
                      className="font-mono-data flex-1 text-xs"
                    />
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={
                        !getBridge().isDesktopRuntime() ||
                        acoustIdKeyDraft.trim().length < 8 ||
                        saveCredentialMutation.isPending
                      }
                      onClick={() =>
                        saveCredentialMutation.mutate({
                          provider: "acoustid",
                          apiKey: acoustIdKeyDraft.trim(),
                        })
                      }
                    >
                      Save Key
                    </Button>
                    {creds?.acoustid_configured ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={
                          !getBridge().isDesktopRuntime() || deleteCredentialMutation.isPending
                        }
                        onClick={() => deleteCredentialMutation.mutate("acoustid")}
                      >
                        Remove
                      </Button>
                    ) : null}
                  </div>
                </div>
              </div>
            </section>

            <section className="space-y-4 border-t border-[var(--border-subtle)] pt-6">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                    Local Storage &amp; Cache
                  </h2>
                  <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                    Managed thumbnails, extracted keyframes, preview copies, and scratch files.
                    Cleanup never touches your original video files.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={cleanupMutation.isPending || !getBridge().isDesktopRuntime()}
                    onClick={() =>
                      cleanupMutation.mutate({
                        clean_temp: true,
                        clean_previews: false,
                        clean_orphan_artifacts: true,
                      })
                    }
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Clean Temp Files
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={cleanupMutation.isPending || !getBridge().isDesktopRuntime()}
                    onClick={() =>
                      cleanupMutation.mutate({
                        clean_temp: false,
                        clean_previews: true,
                      })
                    }
                  >
                    Clear Preview Copies
                  </Button>
                </div>
              </div>

              {cleanupMutation.isError ? (
                <ErrorBanner
                  title="Cleanup failed"
                  message={(cleanupMutation.error as IpcClientError).message}
                />
              ) : null}

              {cleanupNotice ? (
                <div aria-live="polite" className="text-xs">
                  <StatusDot tone="ok" label={cleanupNotice} />
                </div>
              ) : null}

              {storage ? (
                <dl className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)] text-xs">
                  <InfoRow label="Database & Backups" value={formatBytes(storage.db_bytes)} />
                  <InfoRow
                    label={`Poster Thumbnails (${storage.thumbnail_count})`}
                    value={formatBytes(storage.thumbnails_bytes)}
                  />
                  <InfoRow
                    label={`Extracted Keyframes (${storage.extracted_frame_count})`}
                    value={formatBytes(storage.frames_bytes)}
                  />
                  <InfoRow
                    label={`Visual Embeddings (${storage.embedding_count})`}
                    value={formatBytes(storage.embeddings_bytes)}
                  />
                  <InfoRow
                    label={`Vector Indexes (${storage.indexed_vector_count} vectors)`}
                    value={formatBytes(storage.indexes_bytes)}
                  />
                  <InfoRow
                    label="Visual AI Models"
                    value={formatBytes(storage.models_bytes)}
                  />
                  <InfoRow
                    label={`Local Preview Copies (${storage.preview_proxy_count})`}
                    value={formatBytes(storage.previews_bytes)}
                  />
                  <InfoRow
                    label={`Temporary Scratch (${storage.temp_entry_count})`}
                    value={formatBytes(storage.temp_bytes)}
                  />
                  <InfoRow label="Total Managed Storage" value={formatBytes(storage.total_bytes)} />
                </dl>
              ) : (
                <p className="text-xs text-[var(--text-muted)]">
                  Storage telemetry appears when running inside the Kakapo VG desktop application.
                </p>
              )}
            </section>
          </TabsContent>
        </form>

        {/* TAB 2: MODELS */}
        <TabsContent value="models" className="space-y-6">
          <ModelManagerSection />
        </TabsContent>

        {/* TAB 4: ENGINE & BACKUP */}
        <TabsContent value="engine" className="space-y-8">
          <section className="space-y-4">
            <div className="flex items-center justify-between gap-4">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Local Engine &amp; Hardware
              </h2>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={restartMutation.isPending || !getBridge().isDesktopRuntime()}
                onClick={() => restartMutation.mutate()}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Restart Local Engine
              </Button>
            </div>

            {restartMutation.isError ? (
              <ErrorBanner
                title="Engine restart failed"
                message={(restartMutation.error as IpcClientError).message}
              />
            ) : null}

            {diag ? (
              <dl className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)] text-xs">
                <InfoRow
                  label="Platform"
                  value={`${diag.hardware.os} (${diag.hardware.architecture})`}
                />
                <InfoRow
                  label="CPU Cores"
                  value={`${diag.hardware.cpu_physical_cores} physical / ${diag.hardware.cpu_logical_cores} logical`}
                />
                <InfoRow
                  label="Available Memory"
                  value={`${diag.hardware.available_ram_mb} / ${diag.hardware.total_ram_mb} MB`}
                />
                <InfoRow
                  label="Engine Version"
                  value={`v${diag.engine_version}${diag.hardware.bundled_mode ? " (Bundled)" : " (Dev)"}`}
                />
                <InfoRow
                  label="Media Toolchain (FFmpeg / FFprobe)"
                  value={formatMediaToolchainSummary(diag.hardware.ffmpeg, diag.hardware.ffprobe)}
                />
                <InfoRow
                  label="Audio Fingerprinter"
                  value={
                    diag.hardware.fpcalc.available
                      ? `Chromaprint (fpcalc${formatBinarySourceSuffix(diag.hardware.fpcalc.source)})`
                      : "PCM Chromagram fallback"
                  }
                />
                <InfoRow
                  label="ONNX Providers"
                  value={
                    diag.hardware.onnxruntime_installed
                      ? diag.hardware.available_execution_providers.join(", ")
                      : "Unavailable"
                  }
                />
                <InfoRow label="Local Database Size" value={formatBytes(diag.db_size_bytes)} />
                <InfoRow label="Schema Revision" value={diag.schema_revision} />
              </dl>
            ) : (
              <p className="text-xs text-[var(--text-muted)]">
                Hardware diagnostics appear when running inside the Kakapo VG desktop application.
              </p>
            )}
          </section>

          <section className="space-y-3 border-t border-[var(--border-subtle)] pt-6">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  Library Backup
                </h2>
                <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                  Creates a verified local snapshot of your library catalog, metadata, and history.
                </p>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={backupMutation.isPending || !getBridge().isDesktopRuntime()}
                onClick={() => backupMutation.mutate()}
              >
                <DatabaseBackup className="h-3.5 w-3.5" aria-hidden="true" />
                Create Backup
              </Button>
            </div>

            {backupMutation.isError ? (
              <ErrorBanner
                title="Backup failed"
                message={(backupMutation.error as IpcClientError).message}
              />
            ) : null}

            {backupResult ? (
              <div
                aria-live="polite"
                className="flex flex-wrap items-center justify-between gap-3 rounded-md bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs border border-[var(--border-subtle)]"
              >
                <div className="min-w-0 space-y-0.5">
                  <StatusDot
                    tone={backupResult.ok ? "ok" : "warn"}
                    label={`Backup verified (${formatBytes(backupResult.size)})`}
                  />
                  <div className="font-mono-data truncate text-[11px] text-[var(--text-muted)]">
                    {backupResult.path}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => void handleCopyBackupPath()}
                  className="inline-flex shrink-0 items-center gap-1 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  {copiedBackup ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-[var(--status-ok)]" aria-hidden="true" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                      Copy Path
                    </>
                  )}
                </button>
              </div>
            ) : null}
          </section>

          <section className="space-y-3 border-t border-[var(--border-subtle)] pt-6">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  About &amp; Third-Party Notices
                </h2>
                <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                  Kakapo VG v{noticesQuery.data?.app_version ?? "1.0.0"} ·{" "}
                  {noticesQuery.data?.license ?? "Apache-2.0"} · Local-first, offline-first video
                  investigation.
                </p>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setNoticesOpen(true)}
              >
                <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                View Third-Party Notices
              </Button>
            </div>
            <p className="text-xs leading-relaxed text-[var(--text-muted)]">
              FFmpeg, FFprobe, and Chromaprint (<span className="font-mono-data">fpcalc</span>) are
              invoked strictly as isolated LGPLv2.1+ external CLI processes. Override any bundled
              tool via{" "}
              <span className="font-mono-data text-[var(--text-secondary)]">
                KAKAPO_VG_FFMPEG_BIN
              </span>
              ,{" "}
              <span className="font-mono-data text-[var(--text-secondary)]">
                KAKAPO_VG_FFPROBE_BIN
              </span>
              , or{" "}
              <span className="font-mono-data text-[var(--text-secondary)]">
                KAKAPO_VG_FPCALC_BIN
              </span>
              .
            </p>
          </section>
        </TabsContent>
      </Tabs>

      <Dialog open={noticesOpen} onOpenChange={setNoticesOpen}>
        <DialogContent
          className="max-w-2xl"
          title={`Kakapo VG v${noticesQuery.data?.app_version ?? "1.0.0"} — Third-Party Notices`}
          description={`License: ${noticesQuery.data?.license ?? "Apache-2.0"}${
            noticesQuery.data?.sbom_available ? " · CycloneDX SBOM bundled" : ""
          }`}
        >
          <div className="max-h-[60vh] overflow-y-auto rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5">
            <pre className="font-mono-data whitespace-pre-wrap break-words text-[11px] leading-relaxed text-[var(--text-primary)]">
              {noticesQuery.data?.notices_text ??
                "Loading third-party software notices and LGPLv2.1+ source links…"}
            </pre>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function formatBinarySourceSuffix(source?: string | null): string {
  if (!source) return "";
  if (source === "bundled") return " · Bundled";
  if (source === "user_override") return " · User override";
  if (source === "system_path") return " · System PATH";
  return "";
}

function formatMediaToolchainSummary(
  ffmpeg: { available: boolean; gpl_enabled?: boolean | null; lgpl_compliant?: boolean | null; source?: string | null },
  ffprobe: { available: boolean; gpl_enabled?: boolean | null; lgpl_compliant?: boolean | null; source?: string | null },
): string {
  if (!ffmpeg.available || !ffprobe.available) {
    return "Unavailable";
  }
  const sourceSuffix = formatBinarySourceSuffix(ffmpeg.source ?? ffprobe.source);
  if (ffmpeg.lgpl_compliant && ffprobe.lgpl_compliant) {
    return `Ready · LGPLv2.1+ verified${sourceSuffix}`;
  }
  if (ffmpeg.gpl_enabled || ffprobe.gpl_enabled) {
    return `Ready · Dev GPL build${sourceSuffix}`;
  }
  return `Ready${sourceSuffix}`;
}

function SaveBar({
  savedNotice,
  isSaving,
  disabled,
}: {
  savedNotice: string | null;
  isSaving: boolean;
  disabled: boolean;
}) {
  return (
    <div className="flex items-center justify-between border-t border-[var(--border-subtle)] pt-4">
      <div aria-live="polite" className="text-xs">
        {savedNotice ? <StatusDot tone="ok" label={savedNotice} /> : null}
      </div>
      <Button type="submit" size="sm" disabled={isSaving || disabled}>
        <Save className="h-3.5 w-3.5" aria-hidden="true" />
        Save Preferences
      </Button>
    </div>
  );
}

function PreferenceRow({
  title,
  description,
  checked,
  onCheckedChange,
}: {
  title: string;
  description: string;
  checked: boolean;
  onCheckedChange: (val: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-6 py-3.5">
      <div>
        <div className="text-sm font-medium text-[var(--text-primary)]">{title}</div>
        <div className="mt-0.5 text-xs text-[var(--text-muted)]">{description}</div>
      </div>
      <Switch checked={checked} onCheckedChange={onCheckedChange} aria-label={title} />
    </div>
  );
}

function InfoRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-4 py-2.5">
      <dt className="text-[var(--text-muted)]">{label}</dt>
      <dd className="font-mono-data text-right text-[var(--text-primary)]">{value}</dd>
    </div>
  );
}
