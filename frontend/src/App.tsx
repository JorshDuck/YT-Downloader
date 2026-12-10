import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";

import { api } from "./api";
import type {
  DownloadFile,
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

function taskFileEntries(task: DownloadTask): DownloadFile[] {
  const files = task.files ?? [];
  if (files.length > 0) return files;
  return taskFiles(task).map((filename) => ({
    filename,
    title: task.title,
    channel: task.channel,
    webpage_url: null,
  }));
}

function startBrowserDownload(taskId: string, index: number) {
  const anchor = document.createElement("a");
  anchor.href = api.fileUrl(taskId, index);
  anchor.download = "";
  anchor.rel = "noopener";
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

interface HistoryEntry {
  key: string;
  task: DownloadTask;
  file: DownloadFile | null;
  fileIndex: number | null;
}

function historyEntries(task: DownloadTask): HistoryEntry[] {
  const files = taskFileEntries(task);
  if (files.length > 0) {
    const entries = files.map((file, index) => ({
      key: `${task.id}:${index}`,
      task,
      file,
      fileIndex: index,
    }));
    entries.reverse();
    if (
      task.status === "queued" ||
      task.status === "downloading" ||
      task.status === "failed" ||
      task.status === "cancelled"
    ) {
      return [{ key: task.id, task, file: null, fileIndex: null }, ...entries];
    }
    return entries;
  }
  return [{ key: task.id, task, file: null, fileIndex: null }];
}

function historySummaryTitle(task: DownloadTask): string | null {
  if (task.files.length === 0) return null;
  if (task.status === "failed") {
    return task.scope === "playlist" ? "Playlist incompleta" : "Descarga fallida";
  }
  if (task.status === "cancelled") {
    return task.scope === "playlist" ? "Playlist cancelada" : "Descarga cancelada";
  }
  return null;
}

function DownloadIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 3v12" />
      <path d="m7 10 5 5 5-5" />
      <path d="M5 21h14" />
    </svg>
  );
}

function YouTubeIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="2.5" y="5.5" width="19" height="13" rx="4" />
      <path d="m10 9 5 3-5 3V9Z" fill="currentColor" stroke="none" />
    </svg>
  );
}

function audioContextConstructor(): typeof AudioContext | null {
  return (
    window.AudioContext ??
    (window as Window & { webkitAudioContext?: typeof AudioContext })
      .webkitAudioContext ??
    null
  );
}

function playCompletionSound(context: AudioContext) {
  const now = context.currentTime;
  const notes = [
    { frequency: 659.25, start: 0, duration: 0.12 },
    { frequency: 830.61, start: 0.14, duration: 0.12 },
    { frequency: 987.77, start: 0.28, duration: 0.24 },
  ];

  for (const note of notes) {
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    const start = now + note.start;
    const end = start + note.duration;

    oscillator.type = "sine";
    oscillator.frequency.value = note.frequency;
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.exponentialRampToValueAtTime(0.16, start + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, end);

    oscillator.connect(gain);
    gain.connect(context.destination);
    oscillator.start(start);
    oscillator.stop(end + 0.02);
  }
}

function playErrorSound(context: AudioContext) {
  const now = context.currentTime;
  const notes = [
    { frequency: 392, start: 0, duration: 0.16 },
    { frequency: 261.63, start: 0.18, duration: 0.3 },
  ];

  for (const note of notes) {
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    const start = now + note.start;
    const end = start + note.duration;

    oscillator.type = "triangle";
    oscillator.frequency.value = note.frequency;
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.exponentialRampToValueAtTime(0.14, start + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, end);

    oscillator.connect(gain);
    gain.connect(context.destination);
    oscillator.start(start);
    oscillator.stop(end + 0.02);
  }
}

function parsePlaylistIndex(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (!/^\d+$/.test(trimmed)) return null;
  const index = Number(trimmed);
  return index >= 1 ? index : null;
}

export default function App() {
  const [url, setUrl] = useState("");
  const [info, setInfo] = useState<VideoInfo | null>(null);
  const [mode, setMode] = useState<DownloadMode>("audio");
  const [formatId, setFormatId] = useState<string | null>(null);
  const [scope, setScope] = useState<DownloadScope>("single");
  const [rangeStart, setRangeStart] = useState("");
  const [rangeEnd, setRangeEnd] = useState("");
  const [tasks, setTasks] = useState<DownloadTask[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loadingInfo, setLoadingInfo] = useState(false);
  const [starting, setStarting] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [clearing, setClearing] = useState(false);
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false);
  const [online, setOnline] = useState<boolean | null>(null);
  const refreshSequence = useRef(0);
  const infoSequence = useRef(0);
  const autoDownloadedRef = useRef<Set<string>>(new Set());
  const tasksLoadedRef = useRef(false);
  const downloadTimersRef = useRef<number[]>([]);
  const clearMenuRef = useRef<HTMLDivElement>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const taskStatusRef = useRef<Map<string, DownloadStatus>>(new Map());
  const failureCountRef = useRef<Map<string, number>>(new Map());

  const refreshTasks = useCallback(async () => {
    const sequence = ++refreshSequence.current;
    try {
      const data = await api.listDownloads();
      if (sequence !== refreshSequence.current) return;

      const wasLoaded = tasksLoadedRef.current;
      const nextTaskStatuses = new Map<string, DownloadStatus>();
      const nextFailureCounts = new Map<string, number>();
      let playlistFinished = false;
      let taskFailed = false;
      for (const task of data) {
        const previous = taskStatusRef.current.get(task.id);
        const previousFailures = failureCountRef.current.get(task.id) ?? 0;
        const failureCount = task.failures?.length ?? 0;
        if (
          wasLoaded &&
          task.scope === "playlist" &&
          task.status === "completed" &&
          previous !== "completed"
        ) {
          playlistFinished = true;
        }
        if (
          wasLoaded &&
          ((task.status === "failed" && previous !== "failed") ||
            failureCount > previousFailures)
        ) {
          taskFailed = true;
        }
        nextTaskStatuses.set(task.id, task.status);
        nextFailureCounts.set(task.id, failureCount);
      }
      taskStatusRef.current = nextTaskStatuses;
      failureCountRef.current = nextFailureCounts;

      if (audioContextRef.current && taskFailed) {
        const context = audioContextRef.current;
        void context
          .resume()
          .then(() => playErrorSound(context))
          .catch(() => undefined);
      } else if (audioContextRef.current && playlistFinished) {
        const context = audioContextRef.current;
        void context
          .resume()
          .then(() => playCompletionSound(context))
          .catch(() => undefined);
      }

      let queuedDownloads = 0;
      for (const task of data) {
        taskFileEntries(task).forEach((_, index) => {
          const key = `${task.id}:${index}`;
          if (wasLoaded && !autoDownloadedRef.current.has(key)) {
            autoDownloadedRef.current.add(key);
            const timer = window.setTimeout(
              () => startBrowserDownload(task.id, index),
              queuedDownloads++ * 250,
            );
            downloadTimersRef.current.push(timer);
          } else {
            autoDownloadedRef.current.add(key);
          }
        });
      }
      tasksLoadedRef.current = true;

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

  useEffect(
    () => () => {
      downloadTimersRef.current.forEach((timer) => window.clearTimeout(timer));
      void audioContextRef.current?.close();
    },
    [],
  );

  useEffect(() => {
    if (!clearConfirmOpen) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setClearConfirmOpen(false);
    };
    const handlePointer = (event: MouseEvent) => {
      if (
        clearMenuRef.current &&
        !clearMenuRef.current.contains(event.target as Node)
      ) {
        setClearConfirmOpen(false);
      }
    };
    document.addEventListener("mousedown", handlePointer);
    window.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handlePointer);
      window.removeEventListener("keydown", handleKey);
    };
  }, [clearConfirmOpen]);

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
    const sequence = ++infoSequence.current;
    setError(null);
    setFormatId(null);
    setLoadingInfo(true);
    try {
      const data = await api.getInfo(url.trim());
      if (sequence !== infoSequence.current) return;
      setInfo(data);
    } catch (cause) {
      if (sequence !== infoSequence.current) return;
      setInfo(null);
      setError(cause instanceof Error ? cause.message : "No se pudo obtener info");
    } finally {
      if (sequence === infoSequence.current) setLoadingInfo(false);
    }
  }

  async function handleStart() {
    if (!url.trim()) {
      setError("Pega una URL de YouTube");
      return;
    }
    setError(null);
    let playlistStart: number | null = null;
    let playlistEnd: number | null = null;
    if (scope === "playlist") {
      if (rangeStart.trim()) {
        playlistStart = parsePlaylistIndex(rangeStart);
        if (playlistStart === null) {
          setError("El inicio debe ser un número entero mayor o igual a 1");
          return;
        }
      }
      if (rangeEnd.trim()) {
        playlistEnd = parsePlaylistIndex(rangeEnd);
        if (playlistEnd === null) {
          setError("El final debe ser un número entero mayor o igual a 1");
          return;
        }
      }
      const count = info?.playlist?.count ?? 0;
      if (count > 0 && playlistStart !== null && playlistStart > count) {
        setError(`El inicio no puede ser mayor que ${count}`);
        return;
      }
      if (count > 0 && playlistEnd !== null && playlistEnd > count) {
        setError(`El final no puede ser mayor que ${count}`);
        return;
      }
      if (playlistEnd !== null && playlistEnd < (playlistStart ?? 1)) {
        setError("El final debe ser mayor o igual que el inicio");
        return;
      }
    }
    setStarting(true);
    const AudioContextClass = audioContextConstructor();
    if (AudioContextClass) {
      if (
        !audioContextRef.current ||
        audioContextRef.current.state === "closed"
      ) {
        audioContextRef.current = new AudioContextClass();
      }
      if (audioContextRef.current.state === "suspended") {
        void audioContextRef.current.resume();
      }
    }
    try {
      await api.createDownload(
        url.trim(),
        mode,
        formatId,
        scope,
        playlistStart,
        playlistEnd,
      );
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

  async function handleClearHistory() {
    setError(null);
    setClearing(true);
    try {
      await api.clearHistory();
      await refreshTasks();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "No se pudo limpiar el historial",
      );
    } finally {
      setClearing(false);
    }
  }

  const orderedTasks = [...tasks].reverse();
  const activeHistory = orderedTasks
    .filter((task) => task.status !== "failed")
    .flatMap(historyEntries);
  const failedTasks = orderedTasks.filter((task) => task.status === "failed");
  const failedHistory = failedTasks.flatMap(historyEntries);
  const taskFailures = orderedTasks
    .filter((task) => task.status !== "failed")
    .flatMap((task) =>
      (task.failures ?? []).map((reason, index) => ({
        key: `${task.id}:failure:${index}`,
        task,
        reason,
      })),
    );
  const hasFinished = tasks.some(
    (task) =>
      task.status === "completed" ||
      task.status === "failed" ||
      task.status === "cancelled",
  );
  const playlistCount = info?.playlist?.count ?? null;

  const renderHistoryEntry = ({ key, task, file, fileIndex }: HistoryEntry) => {
    const title = file
      ? file.title ?? file.filename
      : historySummaryTitle(task) ??
        task.title ??
        (task.status === "queued" || task.status === "downloading"
          ? task.scope === "playlist"
            ? "Preparando playlist…"
            : "Obteniendo información…"
          : "Sin título");
    const channel = file
      ? file.channel ?? task.channel ?? "Canal desconocido"
      : task.channel;
    const playlistProgress =
      !file && task.scope === "playlist" && task.playlist_position
        ? task.playlist_total
          ? `${task.playlist_position} de ${task.playlist_total}`
          : `#${task.playlist_position}`
        : null;

    return (
      <li key={key} className="task">
        <div className="task-head">
          <span
            className={`badge ${
              file && task.status !== "completed" ? "completed" : task.status
            }`}
          >
            {file && task.status !== "completed"
              ? "Lista"
              : STATUS_LABELS[task.status]}
          </span>
          <code>{task.id.slice(0, 8)}</code>
          {file && task.scope === "playlist" && (
            <span className="task-scope">Playlist</span>
          )}
        </div>
        <p className="task-title">{title}</p>
        {channel && <p className="task-channel">{channel}</p>}
        {!file &&
          (task.status === "queued" || task.status === "downloading") && (
            <div className="progress-line">
              <div
                className="progress"
                role="progressbar"
                aria-label={
                  playlistProgress
                    ? `Progreso de la descarga ${playlistProgress}`
                    : `Progreso de ${task.title ?? "la descarga"}`
                }
                aria-valuenow={Math.min(100, Math.max(0, Math.round(task.progress)))}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <div style={{ width: `${task.progress}%` }} />
              </div>
              {playlistProgress && (
                <span className="progress-count">
                  Descargando {playlistProgress}
                </span>
              )}
            </div>
          )}
        {task.error && !file && (
          <p className="task-error">Motivo: {task.error}</p>
        )}
        <div className="task-actions">
          {file && fileIndex !== null && (
            <>
              <a
                className="icon-link"
                href={api.fileUrl(task.id, fileIndex)}
                download
                aria-label="Descargar de nuevo"
                title="Descargar de nuevo"
              >
                <DownloadIcon />
              </a>
              {file.webpage_url && (
                <a
                  className="icon-link youtube-link"
                  href={file.webpage_url}
                  target="_blank"
                  rel="noreferrer"
                  aria-label="Ver en YouTube"
                  title="Ver en YouTube"
                >
                  <YouTubeIcon />
                </a>
              )}
            </>
          )}
          {!file &&
            (task.status === "queued" || task.status === "downloading") && (
              <button
                type="button"
                aria-label={`Cancelar descarga ${task.id}`}
                disabled={cancellingId === task.id}
                onClick={() => void handleCancel(task.id)}
              >
                {cancellingId === task.id ? "Cancelando…" : "Cancelar"}
              </button>
            )}
        </div>
      </li>
    );
  };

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
        <div className="playlist-choice">
          <div>
            <strong>¿Qué quieres descargar?</strong>
            <p>
              {info?.playlist
                ? `${info.playlist.title ?? "Playlist"} · ${info.playlist.count} vídeos`
                : info
                  ? "Este enlace no tiene playlist; se descargará ese vídeo"
                  : "Elige una sola canción o una playlist completa"}
            </p>
          </div>
          <div className="playlist-options" role="group" aria-label="Alcance de la descarga">
            <button
              type="button"
              className={scope === "single" ? "active" : ""}
              aria-pressed={scope === "single"}
              onClick={() => setScope("single")}
            >
              Una sola canción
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
              Playlist
            </button>
          </div>
        </div>

        {scope === "playlist" && (
          <div className="playlist-range">
            <label htmlFor="range-start">
              Desde
              <input
                id="range-start"
                type="number"
                min={1}
                max={playlistCount ?? undefined}
                placeholder="1"
                value={rangeStart}
                onChange={(event) => setRangeStart(event.target.value)}
              />
            </label>
            <label htmlFor="range-end">
              Hasta
              <input
                id="range-end"
                type="number"
                min={1}
                max={playlistCount ?? undefined}
                placeholder={playlistCount ? String(playlistCount) : "final"}
                value={rangeEnd}
                onChange={(event) => setRangeEnd(event.target.value)}
              />
            </label>
            <span>Vacío = hasta el final</span>
          </div>
        )}

        <form id="url-form" onSubmit={handleGetInfo} className="url-form">
          <label htmlFor="url">URL de YouTube</label>
          <div className="url-row">
            <input
              id="url"
              type="url"
              placeholder="https://www.youtube.com/watch?v=…"
              value={url}
              onChange={(event) => {
                infoSequence.current += 1;
                setLoadingInfo(false);
                setUrl(event.target.value);
                setInfo(null);
                setFormatId(null);
              }}
              required
            />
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

          <div className="format-field">
            <select
              id="format"
              className="format-select"
              aria-label="Selección de calidad"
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
          </div>

          <div className="download-actions">
            <button
              type="submit"
              form="url-form"
              disabled={loadingInfo || !url.trim()}
            >
              {loadingInfo ? "Buscando…" : "Obtener info"}
            </button>
            <button
              type="button"
              className="primary"
              onClick={() => void handleStart()}
              disabled={starting || !url.trim()}
            >
              {starting ? "Iniciando…" : "Descargar"}
            </button>
          </div>
        </div>
      </section>

      <section className="card downloads-card">
        <div className="section-head">
          <h2>Descargas</h2>
          <div className="history-menu" ref={clearMenuRef}>
            <button
              type="button"
              onClick={() => setClearConfirmOpen((open) => !open)}
              disabled={clearing || !hasFinished}
              aria-haspopup="dialog"
              aria-expanded={clearConfirmOpen}
              aria-controls="clear-history-menu"
              title="Elimina las descargas terminadas y sus archivos"
            >
              {clearing ? "Limpiando…" : "Limpiar historial"}
            </button>
            {clearConfirmOpen && (
              <div
                id="clear-history-menu"
                className="history-dropdown"
                role="dialog"
                aria-labelledby="clear-history-title"
                aria-describedby="clear-history-description"
              >
                <h3 id="clear-history-title">¿Limpiar historial?</h3>
                <p id="clear-history-description">
                  Se eliminarán las descargas terminadas, fallidas o canceladas
                  y sus archivos del servidor. Las descargas activas no se tocan.
                </p>
                <div className="history-dropdown-actions">
                  <button
                    type="button"
                    onClick={() => setClearConfirmOpen(false)}
                  >
                    Cancelar
                  </button>
                  <button
                    type="button"
                    className="danger"
                    onClick={() => {
                      setClearConfirmOpen(false);
                      void handleClearHistory();
                    }}
                  >
                    Limpiar historial
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
        <p className="section-note">
          Los archivos se descargan automáticamente al completarse. Si tu
          navegador pide permiso para varias descargas, acéptalo.
        </p>
        <ul className="task-list">
          {activeHistory.length === 0 &&
            failedHistory.length === 0 &&
            taskFailures.length === 0 && (
              <li className="empty">Sin descargas todavía</li>
            )}
          {activeHistory.map(renderHistoryEntry)}
        </ul>
        {(failedHistory.length > 0 || taskFailures.length > 0) && (
          <div className="failed-history">
            <div className="section-head">
              <h3>Descargas fallidas</h3>
              <span className="failed-count">
                {failedTasks.length + taskFailures.length}
              </span>
            </div>
            <ul className="task-list">
              {failedHistory.map(renderHistoryEntry)}
            </ul>
            {taskFailures.length > 0 && (
              <ul className="failure-list">
                {taskFailures.map(({ key, task, reason }) => (
                  <li key={key} className="failure-item">
                    <p className="failure-title">
                      {task.scope === "playlist"
                        ? "Playlist"
                        : task.title ?? "Descarga"}
                    </p>
                    <p className="failure-reason">Motivo: {reason}</p>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>
    </main>
  );
}
