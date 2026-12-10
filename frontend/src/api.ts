import type {
  DownloadMode,
  DownloadScope,
  DownloadTask,
  VideoInfo,
} from "./types";

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";

function errorMessage(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) =>
        typeof item === "object" && item !== null && "msg" in item
          ? String(item.msg)
          : String(item),
      )
      .join("; ");
  }
  return `Error del servidor (${status})`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body != null && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(`${BASE_URL}${path}`, { ...init, headers });
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const detail =
      typeof body === "object" && body !== null && "detail" in body
        ? body.detail
        : null;
    throw new Error(errorMessage(detail, response.status));
  }
  return response.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string }>("/api/health"),
  getInfo: (url: string) =>
    request<VideoInfo>("/api/info", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  createDownload: (
    url: string,
    mode: DownloadMode,
    formatId: string | null,
    scope: DownloadScope,
    playlistStart: number | null,
    playlistEnd: number | null,
  ) =>
    request<DownloadTask>("/api/downloads", {
      method: "POST",
      body: JSON.stringify({
        url,
        mode,
        format_id: formatId,
        scope,
        playlist_start: playlistStart,
        playlist_end: playlistEnd,
      }),
    }),
  listDownloads: () => request<DownloadTask[]>("/api/downloads"),
  clearHistory: () =>
    request<{ deleted: number }>("/api/downloads", { method: "DELETE" }),
  cancelDownload: (id: string) =>
    request<DownloadTask>(`/api/downloads/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  fileUrl: (id: string, index = 0) =>
    `${BASE_URL}/api/downloads/${encodeURIComponent(id)}/file?index=${index}`,
};
