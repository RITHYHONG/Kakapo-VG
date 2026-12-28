import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Cpu,
  Download,
  FolderOpen,
  Loader2,
  StopCircle,
  Trash2,
} from "lucide-react";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ProgressBar } from "@/components/ui/primitives";
import { getBridge, IpcClientError } from "@/lib/ipc-client";
import { formatBytes, shortHash } from "@/lib/utils";
import type { ModelVersion } from "@/types/ipc";

function formatPrecision(fmt: string): string {
  switch (fmt) {
    case "onnx_int8":
      return "INT8";
    case "onnx_fp16":
      return "FP16";
    case "onnx_fp32":
      return "FP32";
    default:
      return fmt.toUpperCase();
  }
}

function formatProviderName(provider: string): string {
  switch (provider) {
    case "CoreMLExecutionProvider":
      return "Apple CoreML";
    case "DmlExecutionProvider":
      return "Windows DirectML";
    case "CUDAExecutionProvider":
      return "CUDA";
    case "CPUExecutionProvider":
      return "CPU";
    default:
      return provider;
  }
}

export function ModelManagerSection() {
  const queryClient = useQueryClient();
  const desktopRuntime = getBridge().isDesktopRuntime();
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [importingId, setImportingId] = useState<string | null>(null);

  const modelsQuery = useQuery({
    queryKey: ["models"],
    queryFn: () => getBridge().listModels(),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some(
        (m) =>
          m.install_status === "downloading" ||
          m.download_progress?.status === "downloading" ||
          m.download_progress?.status === "verifying",
      )
        ? 1000
        : false;
    },
    retry: false,
  });

  const downloadMutation = useMutation({
    mutationFn: (modelVersionId: string) => getBridge().downloadModel(modelVersionId),
    onSuccess: () => {
      setActionError(null);
      setActionNotice(null);
      void queryClient.invalidateQueries({ queryKey: ["models"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (modelVersionId: string) => getBridge().cancelModelDownload(modelVersionId),
    onSuccess: () => {
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["models"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const activateMutation = useMutation({
    mutationFn: (modelVersionId: string) => getBridge().activateModel(modelVersionId),
    onSuccess: () => {
      setActionError(null);
      setActionNotice("Active visual AI model updated.");
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (modelVersionId: string) => getBridge().deleteModel(modelVersionId),
    onSuccess: (res) => {
      setActionError(null);
      setActionNotice(
        res.freed_bytes > 0
          ? `Removed local model weights (${formatBytes(res.freed_bytes)} freed).`
          : "Removed local model weights.",
      );
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
    },
    onError: (err) => {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    },
  });

  const handleImportLocal = async (model: ModelVersion) => {
    setActionError(null);
    setActionNotice(null);
    const filePath = await getBridge().pickModelFile();
    if (!filePath) return;

    setImportingId(model.id);
    try {
      await getBridge().importModelFile(model.id, filePath);
      setActionNotice(
        `Verified SHA-256 and imported ${model.display_name} (${formatPrecision(model.format)}).`,
      );
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      void queryClient.invalidateQueries({ queryKey: ["storage-summary"] });
    } catch (err) {
      setActionError(err instanceof IpcClientError ? err.message : String(err));
    } finally {
      setImportingId(null);
    }
  };

  if (modelsQuery.isError) {
    return (
      <ErrorBanner
        title="Unable to load visual model catalog"
        message={(modelsQuery.error as IpcClientError).message}
        onRetry={() => void modelsQuery.refetch()}
      />
    );
  }

  const data = modelsQuery.data;
  const models = data?.items ?? [];
  const providers = data?.available_execution_providers ?? ["CPUExecutionProvider"];

  return (
    <section className="space-y-5" aria-labelledby="models-heading">
      <div className="space-y-1">
        <h2 id="models-heading" className="text-sm font-semibold text-[var(--text-primary)]">
          Visual AI Models
        </h2>
        <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
          Weights are never downloaded automatically. Explicitly download a SHA-256 verified ONNX
          vision model below, or import an `.onnx` file offline for air-gapped workflows.
        </p>
      </div>

      {/* Hardware Execution Provider Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs">
        <div className="flex items-center gap-2 text-[var(--text-secondary)]">
          <Cpu className="h-3.5 w-3.5 text-[var(--text-muted)]" aria-hidden="true" />
          <span>ONNX Execution Providers</span>
        </div>
        <div className="font-mono-data text-[var(--text-primary)]">
          {providers.map(formatProviderName).join(" · ")}
        </div>
      </div>

      {actionError ? <ErrorBanner title="Model operation failed" message={actionError} /> : null}

      {actionNotice ? (
        <div aria-live="polite" className="text-xs">
          <StatusDot tone="ok" label={actionNotice} />
        </div>
      ) : null}

      {!desktopRuntime && models.length === 0 ? (
        <p className="text-xs text-[var(--text-muted)]">
          Local model management appears when running inside the Kakapo VG desktop application.
        </p>
      ) : (
        <ul className="divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)]">
          {models.map((model) => {
            const isDownloading =
              model.install_status === "downloading" ||
              model.download_progress?.status === "downloading" ||
              model.download_progress?.status === "verifying";
            const isInstalled = model.install_status === "installed";
            const isImporting = importingId === model.id;
            const dlError =
              !isDownloading &&
              model.download_progress?.status === "failed" &&
              model.download_progress.error_message;

            return (
              <li key={model.id} className="space-y-3 py-4">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium text-[var(--text-primary)]">
                        {model.display_name}
                      </span>
                      <span className="font-mono-data rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[11px] text-[var(--text-secondary)]">
                        {formatPrecision(model.format)}
                      </span>
                      {model.recommended ? (
                        <span className="text-[11px] font-medium text-[var(--status-ok)]">
                          Recommended for 8 GB RAM
                        </span>
                      ) : null}
                    </div>
                    <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                      {model.description}
                    </p>
                    <div className="font-mono-data flex flex-wrap items-center gap-x-3 gap-y-1 pt-0.5 text-[11px] text-[var(--text-muted)]">
                      <span>{model.license_spdx}</span>
                      {model.embedding_dim ? <span>{model.embedding_dim}-dim</span> : null}
                      {model.file_size_bytes ? (
                        <span>{formatBytes(model.file_size_bytes)}</span>
                      ) : null}
                      <span title={`Expected SHA-256: ${model.expected_sha256}`}>
                        SHA-256: {shortHash(model.expected_sha256)}
                      </span>
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-col items-end gap-2">
                    {model.is_active ? (
                      <StatusDot tone="ok" label="Active" />
                    ) : isInstalled ? (
                      <StatusDot tone="ok" label="Installed" />
                    ) : isDownloading ? (
                      <StatusDot
                        tone="info"
                        label={
                          model.download_progress?.status === "verifying"
                            ? "Verifying SHA-256…"
                            : "Downloading…"
                        }
                      />
                    ) : model.install_status === "corrupted" ? (
                      <StatusDot tone="error" label="Checksum failed" />
                    ) : (
                      <StatusDot tone="neutral" label="Not installed" />
                    )}

                    <div className="flex flex-wrap items-center gap-2">
                      {isDownloading ? (
                        <Button
                          type="button"
                          variant="destructive"
                          size="sm"
                          disabled={cancelMutation.isPending}
                          onClick={() => cancelMutation.mutate(model.id)}
                        >
                          <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          Cancel
                        </Button>
                      ) : isInstalled ? (
                        <>
                          {!model.is_active ? (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              disabled={!desktopRuntime || activateMutation.isPending}
                              onClick={() => activateMutation.mutate(model.id)}
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                              Set Active
                            </Button>
                          ) : null}
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            aria-label={`Remove ${model.display_name} ${formatPrecision(model.format)}`}
                            disabled={!desktopRuntime || deleteMutation.isPending}
                            onClick={() => deleteMutation.mutate(model.id)}
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                            Remove
                          </Button>
                        </>
                      ) : (
                        <>
                          <Button
                            type="button"
                            size="sm"
                            disabled={
                              !desktopRuntime || downloadMutation.isPending || isImporting
                            }
                            onClick={() => downloadMutation.mutate(model.id)}
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                            Download
                          </Button>
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            disabled={
                              !desktopRuntime || downloadMutation.isPending || isImporting
                            }
                            onClick={() => void handleImportLocal(model)}
                          >
                            {isImporting ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                            ) : (
                              <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                            Import .onnx
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                </div>

                {isDownloading && model.download_progress ? (
                  <div className="space-y-1.5 rounded-md bg-[var(--bg-elevated)] px-3 py-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--text-secondary)]">
                        {model.download_progress.status === "verifying"
                          ? "Verifying SHA-256 digest before activation…"
                          : `${formatBytes(model.download_progress.bytes_downloaded)} / ${formatBytes(
                              model.download_progress.total_bytes || model.file_size_bytes || 0,
                            )}`}
                      </span>
                      <span className="font-mono-data text-[var(--text-primary)]">
                        {Math.round(model.download_progress.progress_percent)}%
                      </span>
                    </div>
                    <ProgressBar
                      value={model.download_progress.progress_percent}
                      label={`Download progress for ${model.display_name}`}
                    />
                  </div>
                ) : null}

                {dlError ? (
                  <p role="alert" className="text-xs text-[var(--status-error)]">
                    {dlError}
                  </p>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
