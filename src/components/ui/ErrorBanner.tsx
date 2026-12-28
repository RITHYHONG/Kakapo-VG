import { AlertCircle, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";

export function ErrorBanner({
  title = "Unable to reach the local engine",
  message,
  onRetry,
  retryLabel = "Retry",
  secondaryAction,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
  secondaryAction?: { label: string; onClick: () => void; disabled?: boolean };
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-start justify-between gap-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3.5"
    >
      <div className="flex items-start gap-3">
        <AlertCircle
          className="mt-0.5 h-4 w-4 shrink-0 text-[var(--status-error)]"
          aria-hidden="true"
        />
        <div className="space-y-0.5">
          <div className="text-sm font-medium text-[var(--text-primary)]">{title}</div>
          <p className="max-w-2xl text-xs leading-relaxed text-[var(--text-secondary)]">
            {message}
          </p>
        </div>
      </div>

      {onRetry || secondaryAction ? (
        <div className="flex items-center gap-2">
          {secondaryAction ? (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={secondaryAction.disabled}
              onClick={secondaryAction.onClick}
            >
              {secondaryAction.label}
            </Button>
          ) : null}
          {onRetry ? (
            <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {retryLabel}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
