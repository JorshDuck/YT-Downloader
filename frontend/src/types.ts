export type FormatGroup = "video_with_audio" | "video_only" | "audio_only";
export type DownloadMode = "video" | "audio";
export type DownloadScope = "single" | "playlist";
export type DownloadStatus =
  | "queued"
  | "downloading"
  | "completed"
  | "failed"
  | "cancelled";

export interface VideoFormat {
  format_id: string | null;
  ext: string | null;
  resolution: string | null;
  height: number | null;
  fps: number | null;
  vcodec: string | null;
  acodec: string | null;
  abr: number | null;
  vbr: number | null;
  filesize: number | null;
  note: string | null;
}

export interface PlaylistInfo {
  id: string | null;
  title: string | null;
  count: number;
  webpage_url: string | null;
}

export interface VideoInfo {
  id: string | null;
  title: string | null;
  description: string | null;
  duration: number | null;
  uploader: string | null;
  upload_date: string | null;
  thumbnail: string | null;
  webpage_url: string | null;
  extractor: string | null;
  view_count: number | null;
  like_count: number | null;
  playlist: PlaylistInfo | null;
  formats: Record<FormatGroup, VideoFormat[]>;
}

export interface DownloadTask {
  id: string;
  url: string;
  mode: DownloadMode;
  format_id: string | null;
  scope: DownloadScope;
  status: DownloadStatus;
  progress: number;
  filename: string | null;
  filenames: string[];
  error: string | null;
}
