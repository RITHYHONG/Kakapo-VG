import * as React from "react";
import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FileSearch,
  History,
  LayoutDashboard,
  Library,
  Lock,
  Moon,
  Plus,
  RefreshCw,
  ScanSearch,
  Settings,
  Sun,
} from "lucide-react";
import kakapoLogo from "@/assets/kakapo-vg-logo.png";
import { StatusDot } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, Tooltip } from "@/components/ui/primitives";
import { getBridge } from "@/lib/ipc-client";
import { cn, formatBytes } from "@/lib/utils";
import { useAppStore } from "@/stores/app-store";
import type { NavSection } from "@/types/ipc";

interface NavItem {
  id: NavSection;
  label: string;
  shortcut: string;
  icon: React.ComponentType<{ className?: string }>;
}

const NAV_ITEMS: NavItem[] = [
  { id: "dashboard", label: "Dashboard", shortcut: "1", icon: LayoutDashboard },
  { id: "scanner", label: "Video Scanner", shortcut: "2", icon: ScanSearch },
  { id: "results", label: "Analysis Results", shortcut: "3", icon: FileSearch },
  { id: "library", label: "Reference Library", shortcut: "4", icon: Library },
  { id: "history", label: "Scan History", shortcut: "5", icon: History },
  { id: "settings", label: "Settings", shortcut: "6", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const activeSection = useAppStore((s) => s.activeSection);
  const setActiveSection = useAppStore((s) => s.setActiveSection);
  const theme = useAppStore((s) => s.theme);
  const toggleTheme = useAppStore((s) => s.toggleTheme);
  const diagnosticsOpen = useAppStore((s) => s.diagnosticsOpen);
  const setDiagnosticsOpen = useAppStore((s) => s.setDiagnosticsOpen);
  const queueDroppedPaths = useAppStore((s) => s.queueDroppedPaths);

  const sidecarQuery = useQuery({
    queryKey: ["sidecar-status"],
    queryFn: () => getBridge().getSidecarStatus(),
    refetchInterval: 8000,
    retry: false,
  });

  const diagnosticsQuery = useQuery({
    queryKey: ["diagnostics"],
    queryFn: () => getBridge().getDiagnostics(),
    enabled: diagnosticsOpen,
    retry: false,
  });

  const restartMutation = useMutation({
    mutationFn: () => getBridge().restartSidecar(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["sidecar-status"] });
      void queryClient.invalidateQueries({ queryKey: ["diagnostics"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
  });

  const handleToggleTheme = () => {
    const nextTheme = toggleTheme();
    if (getBridge().isDesktopRuntime()) {
      void getBridge()
        .updateSettings({ "ui.theme": nextTheme })
        .then(() => {
          void queryClient.invalidateQueries({ queryKey: ["settings"] });
        })
        .catch(() => {
          // Keep visual theme applied even if local engine is temporarily offline.
        });
    }
  };

  // Global desktop keyboard shortcuts (Cmd/Ctrl+1..6, Cmd/Ctrl+O, Cmd/Ctrl+,)
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key >= "1" && key <= "6") {
        const idx = Number(key) - 1;
        const target = NAV_ITEMS[idx];
        if (target) {
          event.preventDefault();
          setActiveSection(target.id);
        }
      } else if (key === "o") {
        event.preventDefault();
        setActiveSection("scanner");
      } else if (key === ",") {
        event.preventDefault();
        setActiveSection("settings");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [setActiveSection]);

  // Global drag-and-drop anywhere on the desktop window
  useEffect(() => {
    let active = true;
    let unlisten: (() => void) | undefined;

    void getBridge()
      .subscribeFileDrop({
        onDropPaths: (paths) => {
          if (!active || paths.length === 0) return;
          if (useAppStore.getState().activeSection !== "scanner") {
            queueDroppedPaths(paths);
          }
        },
      })
      .then((fn) => {
        if (active) unlisten = fn;
        else fn();
      });

    return () => {
      active = false;
      unlisten?.();
    };
  }, [queueDroppedPaths]);

  const sidecar = sidecarQuery.data;
  const activeNav = NAV_ITEMS.find((i) => i.id === activeSection) ?? NAV_ITEMS[0];
  const showQuickScanButton = activeSection === "dashboard" || activeSection === "library";

  return (
    <div className="flex h-full w-full overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      {/* Left Sidebar Rail */}
      <aside
        aria-label="Primary navigation"
        className="flex w-[220px] shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-sidebar)] select-none"
      >
        <div className="flex h-[52px] items-center gap-2.5 px-4">
          <img
            src={kakapoLogo}
            alt="Kakapo VG logo"
            width={26}
            height={26}
            draggable={false}
            className="h-[26px] w-[26px] shrink-0 rounded-md border border-[var(--border-subtle)] object-cover"
          />
          <span className="text-[14px] font-semibold tracking-tight text-[var(--text-primary)]">
            Kakapo VG
          </span>
        </div>

        <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 py-2">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = item.id === activeSection;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveSection(item.id)}
                aria-current={isActive ? "page" : undefined}
                className={cn(
                  "group flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-left text-[13px] font-medium transition-colors duration-150 cursor-pointer",
                  isActive
                    ? "bg-[var(--nav-active-bg)] text-[var(--nav-active-fg)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]",
                )}
              >
                <span className="flex items-center gap-2.5">
                  <Icon
                    className={cn(
                      "h-4 w-4 shrink-0",
                      isActive ? "text-[var(--text-primary)]" : "text-[var(--text-muted)]",
                    )}
                    aria-hidden="true"
                  />
                  <span>{item.label}</span>
                </span>
                <kbd className="font-mono-data text-[10px] text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100">
                  ⌘{item.shortcut}
                </kbd>
              </button>
            );
          })}
        </nav>

        {/* Quiet Single-Line Local Engine Footer */}
        <div className="border-t border-[var(--border-subtle)] p-2">
          <button
            type="button"
            onClick={() => setDiagnosticsOpen(true)}
            className="flex w-full items-center justify-between rounded-md px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-elevated)] cursor-pointer"
          >
            <StatusDot
              tone={sidecar?.running ? "ok" : "warn"}
              label={sidecar?.running ? "Local engine ready" : "Engine offline"}
            />
            <Lock className="h-3 w-3 shrink-0 text-[var(--text-muted)]" aria-hidden="true" />
          </button>
        </div>
      </aside>

      {/* Main Desktop Pane */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-[52px] shrink-0 items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-6 select-none">
          <h1 className="text-[15px] font-semibold tracking-tight text-[var(--text-primary)]">
            {activeNav.label}
          </h1>

          <div className="flex items-center gap-2">
            {showQuickScanButton ? (
              <Button size="sm" onClick={() => setActiveSection("scanner")}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                Check Video
              </Button>
            ) : null}

            <Tooltip
              content={theme === "dark" ? "Switch to light appearance" : "Switch to dark appearance"}
            >
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={handleToggleTheme}
                aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              >
                {theme === "dark" ? (
                  <Sun className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Moon className="h-4 w-4" aria-hidden="true" />
                )}
              </Button>
            </Tooltip>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto px-6 py-6">{children}</main>
      </div>

      {/* On-Demand Engine Diagnostics Dialog (keeps technical plumbing off primary screens) */}
      <Dialog open={diagnosticsOpen} onOpenChange={setDiagnosticsOpen}>
        <DialogContent
          title="Local Engine Diagnostics"
          description="Kakapo VG runs all video validation and storage locally on your machine with no background uploads."
        >
          <div className="space-y-4 text-xs">
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
              <StatusDot
                tone={sidecar?.running ? "ok" : "warn"}
                label={sidecar?.running ? "Connected locally" : "Engine offline"}
              />
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={restartMutation.isPending || !getBridge().isDesktopRuntime()}
                onClick={() => restartMutation.mutate()}
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Restart Engine
              </Button>
            </div>

            {diagnosticsQuery.data ? (
              <dl className="divide-y divide-[var(--border-subtle)]">
                <DiagItem
                  label="Endpoint"
                  value={sidecar?.port ? `127.0.0.1:${sidecar.port}` : "—"}
                />
                <DiagItem label="Process ID" value={String(diagnosticsQuery.data.pid)} />
                <DiagItem
                  label="Platform"
                  value={`${diagnosticsQuery.data.hardware.os} (${diagnosticsQuery.data.hardware.architecture})`}
                />
                <DiagItem
                  label="Memory Available"
                  value={`${diagnosticsQuery.data.hardware.available_ram_mb} / ${diagnosticsQuery.data.hardware.total_ram_mb} MB`}
                />
                <DiagItem
                  label="Database Size"
                  value={formatBytes(diagnosticsQuery.data.db_size_bytes)}
                />
                <DiagItem
                  label="Media Inspector"
                  value={diagnosticsQuery.data.hardware.ffprobe.available ? "Ready" : "Missing"}
                />
                <DiagItem
                  label="Schema Version"
                  value={diagnosticsQuery.data.schema_revision}
                />
              </dl>
            ) : (
              <p className="text-[var(--text-secondary)]">
                {sidecar?.last_error ??
                  "Open Kakapo VG via the desktop app to inspect local engine diagnostics."}
              </p>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function DiagItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-4 py-2">
      <dt className="text-[var(--text-muted)]">{label}</dt>
      <dd className="font-mono-data text-right text-[var(--text-primary)]">{value}</dd>
    </div>
  );
}
