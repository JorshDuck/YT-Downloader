from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, model_validator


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
    playlist_start: int | None = Field(default=None, ge=1)
    playlist_end: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _validate_playlist_range(self) -> "DownloadRequest":
        if self.scope != "playlist":
            self.playlist_start = None
            self.playlist_end = None
            return self
        if self.playlist_end is not None:
            start = self.playlist_start or 1
            if self.playlist_end < start:
                raise ValueError(
                    "playlist_end debe ser mayor o igual que playlist_start"
                )
        return self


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


class ClearHistoryResponse(BaseModel):
    deleted: int


class DownloadFileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    filename: str
    title: str | None = None
    channel: str | None = None
    webpage_url: str | None = None


class DownloadResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    url: str
    title: str | None = None
    channel: str | None = None
    mode: Mode
    format_id: str | None = None
    scope: Scope = "single"
    playlist_start: int | None = None
    playlist_end: int | None = None
    playlist_position: int | None = None
    playlist_total: int | None = None
    status: TaskStatus
    progress: float = 0.0
    filename: str | None = None
    filenames: list[str] = []
    files: list[DownloadFileResponse] = []
    failures: list[str] = []
    error: str | None = None
