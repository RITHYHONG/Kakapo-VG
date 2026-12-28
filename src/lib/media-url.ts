/**
 * Build strictly ID-based local media URLs backed by Rust's `kakapomedia` custom URI scheme.
 *
 * On macOS/Linux WebKit, Tauri 2 serves custom schemes at `kakapomedia://localhost/...`.
 * On Windows WebView2, Tauri 2 maps custom schemes to `http://kakapomedia.localhost/...`.
 * In non-desktop browser preview mode (or jsdom tests), returns `null` cleanly.
 */

function isWindowsWebView(): boolean {
  if (typeof navigator === "undefined") return false;
  return /Windows/i.test(navigator.userAgent);
}

function mediaSchemeBaseUrl(): string {
  return isWindowsWebView() ? "http://kakapomedia.localhost" : "kakapomedia://localhost";
}

function appendVersion(url: string, version?: string | number | null): string {
  if (version === undefined || version === null || version === "") return url;
  return `${url}?v=${encodeURIComponent(String(version))}`;
}

export function buildThumbnailUrl(
  videoId: string,
  desktopRuntime: boolean,
  version?: string | number | null,
): string | null {
  if (!desktopRuntime || !videoId) return null;
  return appendVersion(
    `${mediaSchemeBaseUrl()}/videos/${encodeURIComponent(videoId)}/thumbnail`,
    version,
  );
}

export function buildVideoStreamUrl(
  videoId: string,
  desktopRuntime: boolean,
  version?: string | number | null,
): string | null {
  if (!desktopRuntime || !videoId) return null;
  return appendVersion(
    `${mediaSchemeBaseUrl()}/videos/${encodeURIComponent(videoId)}/stream`,
    version,
  );
}

export function buildFrameImageUrl(
  frameId: string,
  desktopRuntime: boolean,
  version?: string | number | null,
): string | null {
  if (!desktopRuntime || !frameId) return null;
  return appendVersion(
    `${mediaSchemeBaseUrl()}/frames/${encodeURIComponent(frameId)}`,
    version,
  );
}
