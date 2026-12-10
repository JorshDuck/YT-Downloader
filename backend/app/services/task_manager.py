import asyncio
import logging
import shutil
import threading
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.postprocessor import FFmpegPostProcessor
from yt_dlp.utils import DownloadCancelled as YtDlpDownloadCancelled

logger = logging.getLogger(__name__)


@dataclass
class DownloadFile:
    filename: str
    title: str | None = None
    channel: str | None = None
    webpage_url: str | None = None


def _collect_files(
    info: dict[str, Any],
    ydl: Any,
    audio: bool = False,
) -> list[DownloadFile]:
    if info.get("_type") in {"playlist", "multi_video"}:
        files: list[DownloadFile] = []
        for entry in info.get("entries") or []:
            if entry:
                files.extend(_collect_files(entry, ydl, audio))
        return files

    requested = info.get("requested_downloads") or []
    paths = [entry["filepath"] for entry in requested if entry.get("filepath")]
    if not paths:
        filepath = info.get("filepath") or ydl.prepare_filename(info)
        if audio:
            filepath = str(Path(filepath).with_suffix(".mp3"))
        if not Path(filepath).is_file():
            return []
        paths = [filepath]

    title = info.get("title")
    channel = info.get("channel") or info.get("uploader")
    webpage_url = info.get("webpage_url")
    if not webpage_url and info.get("id"):
        webpage_url = f"https://www.youtube.com/watch?v={info['id']}"

    return [
        DownloadFile(
            filename=path,
            title=title,
            channel=channel,
            webpage_url=webpage_url,
        )
        for path in paths
    ]


def _collect_filepaths(
    info: dict[str, Any],
    ydl: Any,
    audio: bool = False,
) -> list[str]:
    return [file.filename for file in _collect_files(info, ydl, audio)]


def _unique_path(path: Path) -> Path:
    taken = {item.stem for item in path.parent.iterdir()}
    stem = path.stem
    if stem not in taken:
        return path
    counter = 2
    while f"{stem}{counter}" in taken:
        counter += 1
    return path.with_name(f"{stem}{counter}{path.suffix}")


def _playlist_items(
    scope: str,
    start: int | None,
    end: int | None,
) -> str | None:
    if scope != "playlist":
        return "1"
    if start in (None, 1) and end is None:
        return None
    return f"{start or 1}:{end or ''}"


class DownloadCancelled(YtDlpDownloadCancelled):
    pass


@dataclass
class DownloadTask:
    id: str
    url: str
    mode: str
    format_id: str | None
    title: str | None = None
    channel: str | None = None
    scope: str = "single"
    playlist_start: int | None = None
    playlist_end: int | None = None
    playlist_position: int | None = None
    playlist_total: int | None = None
    status: str = "queued"
    progress: float = 0.0
    filename: str | None = None
    filenames: list[str] = field(default_factory=list)
    files: list[DownloadFile] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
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
        playlist_start: int | None = None,
        playlist_end: int | None = None,
    ) -> DownloadTask:
        task = DownloadTask(
            id=str(uuid.uuid4()),
            url=url,
            mode=mode,
            format_id=format_id,
            scope=scope,
            playlist_start=playlist_start,
            playlist_end=playlist_end,
        )
        with self._lock:
            self._tasks[task.id] = task
        running = asyncio.create_task(self._run(task))
        with self._lock:
            self._running[task.id] = running

        def _finished(_: asyncio.Task) -> None:
            with self._lock:
                self._running.pop(task.id, None)

        running.add_done_callback(_finished)
        return task

    def get(self, task_id: str) -> DownloadTask | None:
        return self._tasks.get(task_id)

    def list(self) -> list[DownloadTask]:
        return list(self._tasks.values())

    def clear_finished(self) -> int:
        with self._lock:
            finished = [
                task_id
                for task_id, task in self._tasks.items()
                if task.status in {"completed", "failed", "cancelled"}
                and task_id not in self._running
            ]
            for task_id in finished:
                self._tasks.pop(task_id, None)
        for task_id in finished:
            shutil.rmtree(self.download_dir / task_id, ignore_errors=True)
        return len(finished)

    def cancel(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        with self._lock:
            if task.status in {"completed", "failed", "cancelled"}:
                return False
            task.cancel_event.set()
            task.status = "cancelled"
        return True

    def _prune_missing_files(self, task: DownloadTask) -> None:
        with self._lock:
            existing = [
                file
                for file in task.files
                if (self.download_dir / file.filename).is_file()
            ]
            task.files = existing
            task.filenames = [file.filename for file in existing]
            task.filename = task.filenames[0] if task.filenames else None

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
                self._prune_missing_files(task)
            except Exception as exc:
                with self._lock:
                    if task.cancel_event.is_set():
                        task.status = "cancelled"
                    else:
                        logger.exception("Fallo al descargar %s", task.id)
                        task.status = "failed"
                        task.error = str(exc)
                        if task.error not in task.failures:
                            task.failures.append(task.error)
                self._prune_missing_files(task)
            else:
                with self._lock:
                    if task.cancel_event.is_set():
                        task.status = "cancelled"
                    else:
                        task.filenames = filenames
                        task.filename = filenames[0] if filenames else None
                        if not task.files:
                            task.files = [
                                DownloadFile(
                                    filename=filename,
                                    title=task.title,
                                    channel=task.channel,
                                )
                                for filename in filenames
                            ]
                        task.progress = 100.0
                        task.status = "completed"

    def _on_progress(self, task: DownloadTask, data: dict[str, Any]) -> None:
        if task.cancel_event.is_set():
            raise DownloadCancelled()
        info = data.get("info_dict") or {}
        title = info.get("title")
        channel = info.get("channel") or info.get("uploader")
        position = info.get("playlist_autonumber") or info.get("playlist_index")
        total_items = info.get("n_entries") or info.get("playlist_count")
        if title or channel or (
            task.scope == "playlist" and (position or total_items)
        ):
            with self._lock:
                if title:
                    task.title = title
                if channel:
                    task.channel = channel
                if task.scope == "playlist":
                    if isinstance(position, int) and position > 0:
                        task.playlist_position = position
                    if isinstance(total_items, int) and total_items > 0:
                        task.playlist_total = total_items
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
        with self._lock:
            task.files = []
            task.filenames = []
            task.filename = None
            task.failures = []

        metadata_by_id: dict[str, dict[str, Any]] = {}
        completed_paths: set[str] = set()
        renamed_paths: dict[str, Path] = {}
        failure_lock = self._lock

        class YtDlpLogger:
            def debug(self, message: str) -> None:
                pass

            def info(self, message: str) -> None:
                pass

            def warning(self, message: str) -> None:
                pass

            def error(self, message: str) -> None:
                reason = str(message).strip()
                if reason.startswith("ERROR:"):
                    reason = reason.removeprefix("ERROR:").strip()
                if not reason:
                    return
                with failure_lock:
                    if reason not in task.failures:
                        task.failures.append(reason)

        def remember_metadata(info_dict: dict[str, Any]) -> None:
            video_id = info_dict.get("id")
            if not video_id:
                return
            metadata_by_id[str(video_id)] = {
                "title": info_dict.get("title"),
                "channel": info_dict.get("channel") or info_dict.get("uploader"),
                "webpage_url": info_dict.get("webpage_url"),
            }

        def on_progress(data: dict[str, Any]) -> None:
            self._on_progress(task, data)
            remember_metadata(data.get("info_dict") or {})

        def on_post_hook(filepath: str) -> None:
            original = Path(filepath).resolve()
            try:
                original.relative_to(self.download_dir)
            except ValueError:
                return

            stem = original.stem
            video_id = None
            fallback_title = stem
            bracket = stem.rfind("[")
            if bracket != -1 and stem.endswith("]"):
                candidate = stem[bracket + 1 : -1]
                if candidate:
                    video_id = candidate
                    fallback_title = stem[:bracket].strip() or stem

            target = original.with_name(f"{fallback_title}{original.suffix}")
            if target != original:
                try:
                    target = _unique_path(target)
                    original.rename(target)
                except OSError:
                    target = original

            if not target.is_file():
                return

            renamed_paths[str(original)] = target

            try:
                relative = target.relative_to(self.download_dir).as_posix()
            except ValueError:
                return
            if relative in completed_paths:
                return
            completed_paths.add(relative)

            metadata = metadata_by_id.get(video_id or "", {})
            file = DownloadFile(
                filename=relative,
                title=metadata.get("title") or fallback_title,
                channel=metadata.get("channel"),
                webpage_url=metadata.get("webpage_url"),
            )
            with self._lock:
                if any(existing.filename == relative for existing in task.files):
                    return
                task.files.append(file)
                task.filenames = [item.filename for item in task.files]
                task.filename = task.filenames[0]

        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "overwrites": True,
            "logger": YtDlpLogger(),
            "outtmpl": str(task_dir / "%(title)s [%(id)s].%(ext)s"),
            "progress_hooks": [on_progress],
            "post_hooks": [on_post_hook],
        }
        options["noplaylist"] = task.scope != "playlist"
        playlist_items = _playlist_items(
            task.scope, task.playlist_start, task.playlist_end
        )
        if playlist_items:
            options["playlist_items"] = playlist_items
        if task.scope == "playlist":
            options["ignoreerrors"] = True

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
            if info.get("_type") not in {"playlist", "multi_video"}:
                with self._lock:
                    if info.get("title"):
                        task.title = info["title"]
                    channel = info.get("channel") or info.get("uploader")
                    if channel:
                        task.channel = channel
            files = _collect_files(info, ydl, task.mode == "audio")
            if not files and not any(
                (self.download_dir / file.filename).is_file()
                for file in task.files
            ):
                raise RuntimeError("yt-dlp no generó ningún archivo")

        relative_files: list[DownloadFile] = []
        for file in files:
            original = Path(file.filename).resolve()
            final = renamed_paths.get(str(original), original)
            if not final.is_file():
                continue
            try:
                relative = final.relative_to(self.download_dir).as_posix()
            except ValueError:
                continue
            relative_files.append(replace(file, filename=relative))
        with self._lock:
            current_files = [
                file
                for file in task.files
                if (self.download_dir / file.filename).is_file()
            ]
            current_by_name = {file.filename: file for file in current_files}
            merged_files = []
            for file in relative_files:
                current = current_by_name.get(file.filename)
                if current:
                    file = replace(
                        file,
                        title=file.title or current.title,
                        channel=file.channel or current.channel,
                        webpage_url=file.webpage_url or current.webpage_url,
                    )
                merged_files.append(file)
            known = {file.filename for file in merged_files}
            merged_files.extend(
                file for file in current_files if file.filename not in known
            )
            task.files = merged_files
            task.filenames = [file.filename for file in merged_files]
            task.filename = task.filenames[0] if task.filenames else None
            filenames = list(task.filenames)
        return filenames
