import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const tagVariants = cva(
  "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium tabular-nums whitespace-nowrap select-none",
  {
    variants: {
      variant: {
        neutral: "bg-[var(--bg-muted)] text-[var(--text-secondary)]",
        accent: "bg-[var(--status-info-bg)] text-[var(--status-info)]",
        ok: "bg-[var(--status-ok-bg)] text-[var(--status-ok)]",
        warn: "bg-[var(--status-warn-bg)] text-[var(--status-warn)]",
        error: "bg-[var(--status-error-bg)] text-[var(--status-error)]",
      },
    },
    defaultVariants: {
      variant: "neutral",
    },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof tagVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(tagVariants({ variant }), className)} {...props} />;
}

const DOT_COLORS = {
  neutral: "bg-[var(--text-muted)]",
  ok: "bg-[var(--status-ok-dot)]",
  warn: "bg-[var(--status-warn-dot)]",
  error: "bg-[var(--status-error-dot)]",
  info: "bg-[var(--status-info-dot)]",
} as const;

const TEXT_COLORS = {
  neutral: "text-[var(--text-secondary)]",
  ok: "text-[var(--status-ok)]",
  warn: "text-[var(--status-warn)]",
  error: "text-[var(--status-error)]",
  info: "text-[var(--status-info)]",
} as const;

export type StatusTone = keyof typeof DOT_COLORS;

export function StatusDot({
  tone = "neutral",
  label,
  className,
}: {
  tone?: StatusTone;
  label: string;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 text-xs font-medium whitespace-nowrap",
        TEXT_COLORS[tone],
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cn("h-1.5 w-1.5 shrink-0 rounded-full", DOT_COLORS[tone])}
      />
      <span>{label}</span>
    </span>
  );
}
