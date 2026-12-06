from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, HttpUrl


def _validate_youtube_url(value: HttpUrl) -> HttpUrl:
    host = (value.host or "").lower()
    allowed = host in {"youtube.com", "youtu.be"} or host.endswith(".youtube.com")
    if not allowed:
        raise ValueError("Solo se permiten URLs de YouTube")
    return value


YoutubeUrl = Annotated[HttpUrl, AfterValidator(_validate_youtube_url)]

Mode = Literal["video", "audio"]
Scope = Literal["single", "playlist"]
TaskStatus = Literal["queued", "downloading", "completed", "failed", "cancelled"]


class InfoRequest(BaseModel):
    url: YoutubeUrl


class DownloadRequest(BaseModel):
    url: YoutubeUrl
    mode: Mode = "video"
    format_id: str | None = None
    scope: Scope = "single"


class VideoFormat(BaseModel):
    format_id: str | None = None
    ext: str | None = None
    resolution: str | None = None
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    abr: float | None = None
    vbr: float | None = None
    filesize: int | None = None
    note: str | None = None


class PlaylistInfo(BaseModel):
    id: str | None = None
    title: str | None = None
    count: int = 0
    webpage_url: str | None = None


class VideoInfoResponse(BaseModel):
    id: str | None = None
    title: str | None = None
    description: str | None = None
    duration: int | None = None
    uploader: str | None = None
    upload_date: str | None = None
    thumbnail: str | None = None
    webpage_url: str | None = None
    extractor: str | None = None
    view_count: int | None = None
    like_count: int | None = None
    playlist: PlaylistInfo | None = None
    formats: dict[
        Literal["video_with_audio", "video_only", "audio_only"], list[VideoFormat]
    ]


class DownloadResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    url: str
    mode: Mode
    format_id: str | None = None
    scope: Scope = "single"
    status: TaskStatus
    progress: float = 0.0
    filename: str | None = None
    filenames: list[str] = []
    error: str | None = None
