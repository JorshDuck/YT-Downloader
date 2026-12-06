"""Extract Video Info"""

from typing import Any
from urllib.parse import parse_qs, urlparse

import yt_dlp
from yt_dlp.utils import DownloadError


class VideoInfoError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


BASE_YDL_OPTS: dict[str, Any] = {
    "quiet": True,           # No logs in stdout
    "no_warnings": True,     # No warnings in stderr
    "skip_download": True,   # No download
    "noplaylist": True,
    "extract_flat": False,   # Complete Info
}

PLAYLIST_DETECTION_OPTS: dict[str, Any] = {
    "quiet": True,
    "no_warnings": True,
    "skip_download": True,
    "noplaylist": False,
    "extract_flat": True,
}


def _normalize_format(fmt: dict[str, Any]) -> dict[str, Any]:
    return {
        "format_id": fmt.get("format_id"),
        "ext": fmt.get("ext"),
        "resolution": fmt.get("resolution") or (
            f"{fmt.get('width')}x{fmt.get('height')}"
            if fmt.get("width") and fmt.get("height")
            else None
        ),
        "height": fmt.get("height"), # Quality
        "fps": fmt.get("fps"),
        "vcodec": fmt.get("vcodec"),
        "acodec": fmt.get("acodec"),
        "abr": fmt.get("abr"),        # audio bitrate (kbps)
        "vbr": fmt.get("vbr"),        # video bitrate (kbps)
        "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
        "note": fmt.get("format_note"),
    }


def _has_video(fmt: dict[str, Any]) -> bool:
    return fmt.get("vcodec") not in (None, "none")


def _has_audio(fmt: dict[str, Any]) -> bool:
    return fmt.get("acodec") not in (None, "none")


def _video_id(url: str) -> str | None:
    parsed = urlparse(url)
    if parsed.hostname and parsed.hostname.endswith("youtu.be"):
        return parsed.path.lstrip("/").split("/")[0] or None
    query_id = parse_qs(parsed.query).get("v", [None])[0]
    if query_id:
        return query_id
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) > 1 and parts[0] in {"shorts", "embed", "live"}:
        return parts[1]
    return None


def _has_playlist(url: str) -> bool:
    return bool(parse_qs(urlparse(url).query).get("list"))


def _entry_url(entry: dict[str, Any]) -> str | None:
    candidate = entry.get("_url") or entry.get("url") or entry.get("webpage_url")
    if not candidate:
        return None
    candidate = str(candidate)
    if not candidate.startswith("http"):
        return f"https://www.youtube.com/watch?v={candidate}"
    return candidate


def _extract(url: str, options: dict[str, Any]) -> dict[str, Any]:
    with yt_dlp.YoutubeDL(options) as ydl:
        raw = ydl.extract_info(url, download=False)
    if raw is None:
        raise VideoInfoError("yt-dlp no devolvió información para esa URL")
    return raw


def _detect_playlist(
    url: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    raw = _extract(url, PLAYLIST_DETECTION_OPTS)
    if raw.get("_type") != "playlist":
        return None, []
    entries = [entry for entry in (raw.get("entries") or []) if entry]
    if not entries:
        raise VideoInfoError("La playlist está vacía")
    playlist = {
        "id": raw.get("id"),
        "title": raw.get("title"),
        "count": raw.get("_playlist_count")
        or raw.get("playlist_count")
        or len(entries),
        "webpage_url": raw.get("webpage_url"),
    }
    return playlist, entries


def get_video_info(url: str) -> dict[str, Any]:
    video_id = _video_id(url)
    playlist = None
    preview_url = url
    try:
        if _has_playlist(url):
            try:
                playlist, entries = _detect_playlist(url)
            except (DownloadError, VideoInfoError):
                playlist, entries = None, []
            if playlist and entries:
                selected = None
                if video_id:
                    selected = next(
                        (
                            entry
                            for entry in entries
                            if entry.get("id") == video_id
                            or video_id in str(entry.get("_url") or entry.get("url") or "")
                        ),
                        None,
                    )
                else:
                    selected = entries[0]
                if selected:
                    preview_url = _entry_url(selected) or url
        raw = _extract(preview_url, BASE_YDL_OPTS)
    except DownloadError as e:
        raise VideoInfoError(f"No se pudo obtener info del video: {e}") from e
    except VideoInfoError:
        raise
    except Exception as e:
        raise VideoInfoError(f"Error inesperado procesando la URL: {e}") from e

    if raw.get("_type") == "playlist":
        entries = [entry for entry in (raw.get("entries") or []) if entry]
        if not entries:
            raise VideoInfoError("La playlist está vacía")
        if playlist is None:
            playlist, _ = _detect_playlist(url)
        selected = entries[0]
        if video_id:
            selected = next(
                (
                    entry
                    for entry in entries
                    if entry.get("id") == video_id
                    or video_id in str(entry.get("webpage_url") or "")
                ),
                entries[0],
            )
        raw = selected

    # Normalizar formatos
    formats = raw.get("formats") or []
    video_with_audio = [
        _normalize_format(f) for f in formats if _has_video(f) and _has_audio(f)
    ]
    video_only = [
        _normalize_format(f) for f in formats if _has_video(f) and not _has_audio(f)
    ]
    audio_only = [
        _normalize_format(f) for f in formats if _has_audio(f) and not _has_video(f)
    ]

    return {
        "id": raw.get("id"),
        "title": raw.get("title"),
        "description": raw.get("description"),
        "duration": raw.get("duration"),          # segundos
        "uploader": raw.get("uploader"),
        "upload_date": raw.get("upload_date"),    # YYYYMMDD
        "thumbnail": raw.get("thumbnail"),
        "webpage_url": raw.get("webpage_url"),
        "extractor": raw.get("extractor"),
        "view_count": raw.get("view_count"),
        "like_count": raw.get("like_count"),
        "playlist": playlist,
        "formats": {
            "video_with_audio": video_with_audio,
            "video_only": video_only,
            "audio_only": audio_only,
        },
    }