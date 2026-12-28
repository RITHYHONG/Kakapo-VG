import { useEffect } from "react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { AppShell } from "@/components/layout/AppShell";
import { TooltipProvider } from "@/components/ui/primitives";
import { DashboardView } from "@/features/dashboard/DashboardView";
import { HistoryView } from "@/features/history/HistoryView";
import { LibraryView } from "@/features/library/LibraryView";
import { ResultsView } from "@/features/results/ResultsView";
import { ScannerView } from "@/features/scanner/ScannerView";
import { SettingsView } from "@/features/settings/SettingsView";
import { getBridge } from "@/lib/ipc-client";
import { useAppStore, type ThemeMode } from "@/stores/app-store";

const defaultQueryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      refetchOnWindowFocus: false,
    },
  },
});

function ThemeHydrator() {
  const setTheme = useAppStore((s) => s.setTheme);
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => getBridge().getSettings(),
    retry: false,
  });

  useEffect(() => {
    const savedTheme = settingsQuery.data?.settings["ui.theme"];
    if (savedTheme === "dark" || savedTheme === "light") {
      setTheme(savedTheme as ThemeMode);
    }
  }, [settingsQuery.data, setTheme]);

  return null;
}

function ActiveWorkspaceView() {
  const activeSection = useAppStore((s) => s.activeSection);

  switch (activeSection) {
    case "dashboard":
      return <DashboardView />;
    case "scanner":
      return <ScannerView />;
    case "results":
      return <ResultsView />;
    case "library":
      return <LibraryView />;
    case "history":
      return <HistoryView />;
    case "settings":
      return <SettingsView />;
  }
}

export function App({ queryClient = defaultQueryClient }: { queryClient?: QueryClient }) {
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <ThemeHydrator />
        <AppShell>
          <ActiveWorkspaceView />
        </AppShell>
      </TooltipProvider>
    </QueryClientProvider>
  );
}

export default App;
