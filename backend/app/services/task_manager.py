import asyncio
import logging
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.postprocessor import FFmpegPostProcessor

logger = logging.getLogger(__name__)


def _collect_filepaths(
    info: dict[str, Any],
    ydl: Any,
    audio: bool = False,
) -> list[str]:
    if info.get("_type") in {"playlist", "multi_video"}:
        paths: list[str] = []
        for entry in info.get("entries") or []:
            if entry:
                paths.extend(_collect_filepaths(entry, ydl, audio))
        return paths

    requested = info.get("requested_downloads") or []
    paths = [entry["filepath"] for entry in requested if entry.get("filepath")]
    if paths:
        return paths

    filepath = info.get("filepath") or ydl.prepare_filename(info)
    if audio:
        filepath = str(Path(filepath).with_suffix(".mp3"))
    return [filepath]


class DownloadCancelled(Exception):
    pass


@dataclass
class DownloadTask:
    id: str
    url: str
    mode: str
    format_id: str | None
    scope: str = "single"
    status: str = "queued"
    progress: float = 0.0
    filename: str | None = None
    filenames: list[str] = field(default_factory=list)
    error: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)


class TaskManager:
    def __init__(self, download_dir: Path, max_concurrent: int = 3):
        self.download_dir = download_dir.resolve()
        self._max_concurrent = max(1, max_concurrent)
        self._tasks: dict[str, DownloadTask] = {}
        self._running: dict[str, asyncio.Task] = {}
        self._lock = threading.Lock()
        self._semaphore: asyncio.Semaphore | None = None

    def _get_semaphore(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self._max_concurrent)
        return self._semaphore

    def create(
        self,
        url: str,
        mode: str,
        format_id: str | None,
        scope: str = "single",
    ) -> DownloadTask:
        task = DownloadTask(
            id=str(uuid.uuid4()),
            url=url,
            mode=mode,
            format_id=format_id,
            scope=scope,
        )
        with self._lock:
            self._tasks[task.id] = task
        running = asyncio.create_task(self._run(task))
        with self._lock:
            self._running[task.id] = running
        running.add_done_callback(lambda _: self._running.pop(task.id, None))
        return task

    def get(self, task_id: str) -> DownloadTask | None:
        return self._tasks.get(task_id)

    def list(self) -> list[DownloadTask]:
        return list(self._tasks.values())

    def cancel(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        with self._lock:
            if task.status in {"completed", "failed", "cancelled"}:
                return False
            task.cancel_event.set()
            task.status = "cancelled"
            task.filename = None
            task.filenames = []
        return True

    async def shutdown(self) -> None:
        with self._lock:
            tasks = list(self._running.values())
            for task in self._tasks.values():
                task.cancel_event.set()
        if not tasks:
            return
        done, pending = await asyncio.wait(tasks, timeout=5)
        for task in pending:
            task.cancel()

    async def _run(self, task: DownloadTask) -> None:
        async with self._get_semaphore():
            with self._lock:
                if task.cancel_event.is_set():
                    return
                task.status = "downloading"
            try:
                filenames = await asyncio.to_thread(self._download, task)
            except DownloadCancelled:
                with self._lock:
                    task.status = "cancelled"
                    task.filename = None
                    task.filenames = []
            except Exception as exc:
                with self._lock:
                    if task.cancel_event.is_set():
                        task.status = "cancelled"
                    else:
                        logger.exception("Fallo al descargar %s", task.id)
                        task.status = "failed"
                        task.error = str(exc)
                    task.filename = None
                    task.filenames = []
            else:
                with self._lock:
                    if task.cancel_event.is_set():
                        task.status = "cancelled"
                        task.filename = None
                        task.filenames = []
                    else:
                        task.filenames = filenames
                        task.filename = filenames[0] if filenames else None
                        task.progress = 100.0
                        task.status = "completed"

    def _on_progress(self, task: DownloadTask, data: dict[str, Any]) -> None:
        if task.cancel_event.is_set():
            raise DownloadCancelled()
        if data.get("status") != "downloading":
            return
        downloaded = data.get("downloaded_bytes") or 0
        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        with self._lock:
            task.progress = round(downloaded / total * 100, 1) if total else 0.0

    def _download(self, task: DownloadTask) -> list[str]:
        format_id = None if task.scope == "playlist" else task.format_id
        needs_ffmpeg = task.mode == "audio" or (
            task.mode == "video" and format_id is None
        )
        if needs_ffmpeg and not FFmpegPostProcessor().available:
            raise RuntimeError("FFmpeg no está disponible en PATH")

        task_dir = self.download_dir / task.id
        task_dir.mkdir(parents=True, exist_ok=True)
        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "overwrites": True,
            "outtmpl": str(task_dir / "%(title)s [%(id)s].%(ext)s"),
            "progress_hooks": [lambda data: self._on_progress(task, data)],
        }
        if task.scope == "playlist":
            options["noplaylist"] = False
        else:
            options["noplaylist"] = True
            options["playlist_items"] = "1"

        if task.mode == "audio":
            options["format"] = format_id or "bestaudio/best"
            options["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ]
        else:
            options["format"] = format_id or "bestvideo+bestaudio/best"
            options["merge_output_format"] = "mp4"

        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(task.url, download=True)
            if info is None:
                raise RuntimeError("yt-dlp no devolvió información para esa URL")
            filepaths = _collect_filepaths(info, ydl, task.mode == "audio")
            if not filepaths:
                raise RuntimeError("yt-dlp no generó ningún archivo")

        return [
            Path(filepath).resolve().relative_to(self.download_dir).as_posix()
            for filepath in filepaths
        ]
