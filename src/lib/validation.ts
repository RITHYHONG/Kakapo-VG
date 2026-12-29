import { z } from "zod";

export const ImportFormSchema = z.object({
  source_path: z
    .string()
    .trim()
    .min(1, "Select a local video file to import.")
    .refine(
      (val) => val.startsWith("/") || /^[a-zA-Z]:[\\/]/.test(val),
      "Path must be an absolute local filesystem path.",
    ),
  role: z.enum(["query", "reference"]),
  display_name: z.string().trim().max(255).optional(),
  notes: z.string().trim().max(2000).optional(),
  profile: z.enum(["eco", "balanced", "performance"]),
});

export type ImportFormValues = z.infer<typeof ImportFormSchema>;

export const SettingsFormSchema = z.object({
  profile: z.enum(["eco", "balanced", "performance"]),
  extractionMode: z.enum(["scene", "adaptive", "fixed", "high_accuracy"]),
  sceneDetector: z.enum(["adaptive", "content"]),
  sceneSensitivity: z.enum(["low", "default", "high"]),
  maxMemoryMb: z.coerce.number().int().min(512).max(32768),
  maxCpuThreads: z.coerce.number().int().min(1).max(64),
  hardwareAcceleration: z.enum(["auto", "cpu", "coreml", "directml"]),
  frameIntervalSeconds: z.coerce.number().min(0.5).max(30),
  copyImportedVideos: z.boolean(),
  autoCleanTemp: z.boolean(),
  onlineDiscoveryEnabled: z.boolean(),
  youtubeApiEnabled: z.boolean(),
  acoustIdEnabled: z.boolean(),
  telemetryEnabled: z.boolean(),
  theme: z.enum(["dark", "light"]),
});

export type SettingsFormValues = z.infer<typeof SettingsFormSchema>;
