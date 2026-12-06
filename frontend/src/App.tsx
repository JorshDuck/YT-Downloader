import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";

import { api } from "./api";
import type {
  DownloadMode,
  DownloadScope,
  DownloadStatus,
  DownloadTask,
  VideoFormat,
  VideoInfo,
} from "./types";

const STATUS_LABELS: Record<DownloadStatus, string> = {
  queued: "En cola",
  downloading: "Descargando",
  completed: "Completada",
  failed: "Fallida",
  cancelled: "Cancelada",
};

function formatDuration(seconds: number | null): string {
  if (seconds === null) return "";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = Math.floor(seconds % 60);
  return [hours, minutes, rest]
    .map((value) => String(value).padStart(2, "0"))
    .slice(hours > 0 ? 0 : 1)
    .join(":");
}

function formatSize(bytes: number | null): string {
  if (!bytes) return "";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  );
  return `${(bytes / 1024 ** index).toFixed(1)} ${units[index]}`;
}

function describeFormat(format: VideoFormat): string {
  return [
    format.resolution ?? (format.height ? `${format.height}p` : null),
    format.ext,
    format.abr ? `${format.abr} kbps` : null,
    formatSize(format.filesize),
  ]
    .filter(Boolean)
    .join(" · ");
}

function taskFiles(task: DownloadTask): string[] {
  if (task.filenames.length > 0) return task.filenames;
  return task.filename ? [task.filename] : [];
}

export default function App() {
  const [url, setUrl] = useState("");
  const [info, setInfo] = useState<VideoInfo | null>(null);
  const [mode, setMode] = useState<DownloadMode>("video");
  const [formatId, setFormatId] = useState<string | null>(null);
  const [scope, setScope] = useState<DownloadScope>("single");
  const [tasks, setTasks] = useState<DownloadTask[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loadingInfo, setLoadingInfo] = useState(false);
  const [starting, setStarting] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [online, setOnline] = useState<boolean | null>(null);
  const refreshSequence = useRef(0);

  const refreshTasks = useCallback(async () => {
    const sequence = ++refreshSequence.current;
    try {
      const data = await api.listDownloads();
      if (sequence !== refreshSequence.current) return;
      setTasks(data);
      setOnline(true);
    } catch {
      if (sequence === refreshSequence.current) setOnline(false);
    }
  }, []);

  useEffect(() => {
    api.health()
      .then(() => setOnline(true))
      .catch(() => setOnline(false));
    void refreshTasks();
    const timer = window.setInterval(() => void refreshTasks(), 1000);
    return () => window.clearInterval(timer);
  }, [refreshTasks]);

  const formats = useMemo(() => {
    if (!info) return [];
    const groups = mode === "video"
      ? (["video_with_audio", "video_only"] as const)
      : (["audio_only"] as const);
    return groups.flatMap((group) =>
      (info.formats[group] ?? []).map((format) => ({ format, group })),
    );
  }, [info, mode]);

  async function handleGetInfo(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setFormatId(null);
    setScope("single");
    setLoadingInfo(true);
    try {
      setInfo(await api.getInfo(url.trim()));
    } catch (cause) {
      setInfo(null);
      setError(cause instanceof Error ? cause.message : "No se pudo obtener info");
    } finally {
      setLoadingInfo(false);
    }
  }

  async function handleStart() {
    if (!url.trim()) {
      setError("Pega una URL de YouTube");
      return;
    }
    setError(null);
    setStarting(true);
    try {
      await api.createDownload(url.trim(), mode, formatId, scope);
      await refreshTasks();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "No se pudo iniciar");
    } finally {
      setStarting(false);
    }
  }

  async function handleCancel(id: string) {
    setError(null);
    setCancellingId(id);
    try {
      await api.cancelDownload(id);
      await refreshTasks();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "No se pudo cancelar");
    } finally {
      setCancellingId(null);
    }
  }

  return (
    <main className="app">
      <header className="header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <div>
            <h1>YT Downloader</h1>
            <p>Descarga videos y audio de YouTube con yt-dlp</p>
          </div>
        </div>
        <span className={online ? "status online" : "status offline"}>
          {online === null ? "Conectando…" : online ? "API online" : "API offline"}
        </span>
      </header>

      <section className="card">
        <form onSubmit={handleGetInfo} className="url-form">
          <label htmlFor="url">URL de YouTube</label>
          <div className="url-row">
            <input
              id="url"
              type="url"
              placeholder="https://www.youtube.com/watch?v=…"
              value={url}
              onChange={(event) => {
                setUrl(event.target.value);
                setInfo(null);
                setFormatId(null);
                setScope("single");
              }}
              required
            />
            <button type="submit" disabled={loadingInfo || !url.trim()}>
              {loadingInfo ? "Buscando…" : "Obtener info"}
            </button>
          </div>
        </form>

        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}

        {info && (
          <div className="video-preview">
            {info.thumbnail && (
              <img src={info.thumbnail} alt="" width={160} height={90} />
            )}
            <div>
              <h2>{info.title}</h2>
              <p>
                {info.uploader ?? "Canal desconocido"}
                {info.duration !== null && ` · ${formatDuration(info.duration)}`}
              </p>
            </div>
          </div>
        )}

        {info?.playlist && info.playlist.count > 1 && (
          <div className="playlist-choice">
            <div>
              <strong>Este vídeo pertenece a una playlist</strong>
              <p>
                {info.playlist.title ?? "Playlist"} · {info.playlist.count} vídeos
              </p>
            </div>
            <div className="playlist-options" role="group" aria-label="Alcance de la descarga">
              <button
                type="button"
                className={scope === "single" ? "active" : ""}
                aria-pressed={scope === "single"}
                onClick={() => setScope("single")}
              >
                Solo esta canción
              </button>
              <button
                type="button"
                className={scope === "playlist" ? "active" : ""}
                aria-pressed={scope === "playlist"}
                onClick={() => {
                  setScope("playlist");
                  setFormatId(null);
                }}
              >
                Playlist completa
              </button>
            </div>
          </div>
        )}

        <div className="download-controls">
          <div className="mode-switch" role="group" aria-label="Tipo de descarga">
            <button
              type="button"
              className={mode === "video" ? "active" : ""}
              aria-pressed={mode === "video"}
              onClick={() => {
                setMode("video");
                setFormatId(null);
              }}
            >
              Video
            </button>
            <button
              type="button"
              className={mode === "audio" ? "active" : ""}
              aria-pressed={mode === "audio"}
              onClick={() => {
                setMode("audio");
                setFormatId(null);
              }}
            >
              Audio (MP3)
            </button>
          </div>

          <label htmlFor="format">Formato</label>
          <select
            id="format"
            value={formatId ?? ""}
            onChange={(event) => setFormatId(event.target.value || null)}
          >
            <option value="">
              {mode === "audio" ? "Mejor audio (MP3)" : "Mejor video con audio"}
            </option>
            {formats
              .filter(({ format }) => format.format_id)
              .map(({ format, group }) => (
                <option key={format.format_id} value={format.format_id ?? ""}>
                  {describeFormat(format)}
                  {group === "video_only" ? " · sin audio" : ""}
                </option>
              ))}
          </select>

          <button
            type="button"
            className="primary"
            onClick={() => void handleStart()}
            disabled={starting || !url.trim()}
          >
            {starting ? "Iniciando…" : "Descargar"}
          </button>
        </div>
      </section>

      <section className="card">
        <h2>Descargas</h2>
        <ul className="task-list">
          {tasks.length === 0 && <li className="empty">Sin descargas todavía</li>}
          {tasks.map((task) => (
            <li key={task.id} className="task">
              <div className="task-head">
                <span className={`badge ${task.status}`}>
                  {STATUS_LABELS[task.status]}
                </span>
                <code>{task.id.slice(0, 8)}</code>
              </div>
              <p className="task-url">{task.url}</p>
              {(task.status === "queued" || task.status === "downloading") && (
                <div
                  className="progress"
                  role="progressbar"
                  aria-label={`Progreso de ${task.filename ?? task.url}`}
                  aria-valuenow={Math.min(100, Math.max(0, Math.round(task.progress)))}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div style={{ width: `${task.progress}%` }} />
                </div>
              )}
              <div className="task-actions">
                {task.status === "completed" &&
                  taskFiles(task).map((filename, index) => (
                    <a
                      key={`${task.id}-${index}`}
                      href={api.fileUrl(task.id, index)}
                      download
                    >
                      {taskFiles(task).length > 1
                        ? `Descargar archivo ${index + 1}`
                        : `Descargar ${filename}`}
                    </a>
                  ))}
                {(task.status === "queued" || task.status === "downloading") && (
                  <button
                    type="button"
                    aria-label={`Cancelar descarga ${task.id}`}
                    disabled={cancellingId === task.id}
                    onClick={() => void handleCancel(task.id)}
                  >
                    {cancellingId === task.id ? "Cancelando…" : "Cancelar"}
                  </button>
                )}
                {task.error && <span className="error-text">{task.error}</span>}
              </div>
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
