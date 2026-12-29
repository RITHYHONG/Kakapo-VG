import { create } from "zustand";
import type { NavSection, VideoRole } from "@/types/ipc";

export type ThemeMode = "dark" | "light";
export type LibraryViewMode = "table" | "grid";
export type LibraryTab = "videos" | "audio";
export type HistoryTab = "jobs" | "reports";
export type SettingsTab = "general" | "models" | "privacy" | "engine";

interface AppStoreState {
  activeSection: NavSection;
  theme: ThemeMode;
  selectedVideoId: string | null;
  selectedJobId: string | null;
  libraryTab: LibraryTab;
  historyTab: HistoryTab;
  settingsTab: SettingsTab;
  libraryViewMode: LibraryViewMode;
  librarySearch: string;
  libraryRoleFilter: "all" | VideoRole;
  libraryCollectionFilter: string;
  libraryDuplicatesOnly: boolean;
  historyStatusFilter: string;
  diagnosticsOpen: boolean;
  pendingDroppedPaths: string[];
  setActiveSection: (section: NavSection) => void;
  setTheme: (theme: ThemeMode) => void;
  toggleTheme: () => ThemeMode;
  selectVideo: (videoId: string | null, navigateToResults?: boolean) => void;
  selectJob: (jobId: string | null, navigateToHistory?: boolean) => void;
  setLibraryTab: (tab: LibraryTab) => void;
  setHistoryTab: (tab: HistoryTab) => void;
  setSettingsTab: (tab: SettingsTab) => void;
  setLibraryViewMode: (mode: LibraryViewMode) => void;
  setLibrarySearch: (search: string) => void;
  setLibraryRoleFilter: (role: "all" | VideoRole) => void;
  setLibraryCollectionFilter: (collectionId: string) => void;
  setLibraryDuplicatesOnly: (duplicatesOnly: boolean) => void;
  setHistoryStatusFilter: (status: string) => void;
  setDiagnosticsOpen: (open: boolean) => void;
  queueDroppedPaths: (paths: string[]) => void;
  consumeDroppedPaths: () => string[];
}

function applyThemeToDocument(theme: ThemeMode): void {
  if (typeof document === "undefined") return;
  document.documentElement.classList.toggle("dark", theme === "dark");
}

export const useAppStore = create<AppStoreState>((set, get) => ({
  activeSection: "dashboard",
  theme: "dark",
  selectedVideoId: null,
  selectedJobId: null,
  libraryTab: "videos",
  historyTab: "jobs",
  settingsTab: "general",
  libraryViewMode: "table",
  librarySearch: "",
  libraryRoleFilter: "all",
  libraryCollectionFilter: "all",
  libraryDuplicatesOnly: false,
  historyStatusFilter: "all",
  diagnosticsOpen: false,
  pendingDroppedPaths: [],

  setActiveSection: (activeSection) => set({ activeSection }),

  setTheme: (theme) => {
    applyThemeToDocument(theme);
    set({ theme });
  },

  toggleTheme: () => {
    const next: ThemeMode = get().theme === "dark" ? "light" : "dark";
    applyThemeToDocument(next);
    set({ theme: next });
    return next;
  },

  selectVideo: (selectedVideoId, navigateToResults = false) =>
    set((state) => ({
      selectedVideoId,
      activeSection: navigateToResults ? "results" : state.activeSection,
    })),

  selectJob: (selectedJobId, navigateToHistory = false) =>
    set((state) => ({
      selectedJobId,
      activeSection: navigateToHistory ? "history" : state.activeSection,
    })),

  setLibraryTab: (libraryTab) => set({ libraryTab }),
  setHistoryTab: (historyTab) => set({ historyTab }),
  setSettingsTab: (settingsTab) => set({ settingsTab }),
  setLibraryViewMode: (libraryViewMode) => set({ libraryViewMode }),
  setLibrarySearch: (librarySearch) => set({ librarySearch }),
  setLibraryRoleFilter: (libraryRoleFilter) => set({ libraryRoleFilter }),
  setLibraryCollectionFilter: (libraryCollectionFilter) => set({ libraryCollectionFilter }),
  setLibraryDuplicatesOnly: (libraryDuplicatesOnly) => set({ libraryDuplicatesOnly }),
  setHistoryStatusFilter: (historyStatusFilter) => set({ historyStatusFilter }),
  setDiagnosticsOpen: (diagnosticsOpen) => set({ diagnosticsOpen }),

  queueDroppedPaths: (paths) =>
    set((state) => ({
      pendingDroppedPaths: [...state.pendingDroppedPaths, ...paths],
      activeSection: "scanner",
    })),

  consumeDroppedPaths: () => {
    const queued = get().pendingDroppedPaths;
    if (queued.length > 0) {
      set({ pendingDroppedPaths: [] });
    }
    return queued;
  },
}));
