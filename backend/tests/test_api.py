import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.task_manager import (
    DownloadCancelled,
    DownloadTask,
    TaskManager,
    _collect_filepaths,
)
from app.services.ytdlp_service import VideoInfoError, get_video_info

SAMPLE_INFO = {
    "id": "abc123",
    "title": "Video de prueba",
    "description": None,
    "duration": 120,
    "uploader": "Canal",
    "upload_date": "20260101",
    "thumbnail": "https://example.com/thumb.jpg",
    "webpage_url": "https://www.youtube.com/watch?v=abc123",
    "extractor": "youtube",
    "view_count": 10,
    "like_count": 2,
    "playlist": None,
    "formats": {
        "video_with_audio": [
            {
                "format_id": "18",
                "ext": "mp4",
                "resolution": "360p",
                "height": 360,
                "fps": 30,
                "vcodec": "avc1",
                "acodec": "mp4a",
                "abr": 96,
                "vbr": 500,
                "filesize": 1000,
                "note": "360p",
            }
        ],
        "video_only": [],
        "audio_only": [
            {
                "format_id": "140",
                "ext": "m4a",
                "resolution": None,
                "height": None,
                "fps": None,
                "vcodec": "none",
                "acodec": "mp4a",
                "abr": 128,
                "vbr": None,
                "filesize": 500,
                "note": "audio",
            }
        ],
    },
}

DOWNLOAD_URL = "https://www.youtube.com/watch?v=abc123"
PLAYLIST_URL = "https://www.youtube.com/watch?v=abc123&list=PL123"


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.downloads = Path(self.tmp.name)
        self.client = TestClient(app)
        self.client.__enter__()
        app.state.task_manager = TaskManager(self.downloads, 3)

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def wait_for_status(self, task_id: str, expected: str) -> dict:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            data = self.client.get(f"/api/downloads/{task_id}").json()
            if data["status"] in {expected, "failed"}:
                return data
            time.sleep(0.01)
        self.fail(f"La descarga {task_id} no alcanzó el estado {expected}")

    def wait_until_finished(self, task_id: str) -> None:
        deadline = time.monotonic() + 10
        manager = app.state.task_manager
        while time.monotonic() < deadline:
            if task_id not in manager._running:
                return
            time.sleep(0.01)
        self.fail(f"La tarea {task_id} sigue corriendo")

    def test_health(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "healthy")

    def test_info_endpoint(self):
        with patch("app.routes.info.get_video_info", return_value=SAMPLE_INFO):
            response = self.client.post("/api/info", json={"url": DOWNLOAD_URL})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["title"], "Video de prueba")
        self.assertEqual(data["formats"]["audio_only"][0]["format_id"], "140")
        self.assertIsNone(data["playlist"])

    def test_info_detects_playlist(self):
        info = {
            **SAMPLE_INFO,
            "playlist": {
                "id": "PL123",
                "title": "Playlist de prueba",
                "count": 12,
                "webpage_url": "https://www.youtube.com/playlist?list=PL123",
            },
        }
        with patch("app.routes.info.get_video_info", return_value=info):
            response = self.client.post("/api/info", json={"url": DOWNLOAD_URL})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["playlist"]["count"], 12)

    def test_get_video_info_picks_matching_video_from_playlist(self):
        flat = {
            "_type": "playlist",
            "id": "PL123",
            "title": "Playlist de prueba",
            "_playlist_count": 12,
            "entries": [
                {"id": "otro", "_url": "https://www.youtube.com/watch?v=otro"},
                {"id": "abc123", "_url": "https://www.youtube.com/watch?v=abc123"},
            ],
        }
        video = {"id": "abc123", "title": "Canción correcta", "formats": []}
        ydl = MagicMock()
        ydl.__enter__.return_value = ydl
        ydl.extract_info.side_effect = [flat, video]
        with patch("app.services.ytdlp_service.yt_dlp.YoutubeDL", return_value=ydl):
            result = get_video_info(PLAYLIST_URL)
        self.assertEqual(result["playlist"]["count"], 12)
        self.assertEqual(result["id"], "abc123")
        preview_url = ydl.extract_info.call_args_list[1].args[0]
        self.assertEqual(preview_url, "https://www.youtube.com/watch?v=abc123")

    def test_collect_filepaths_from_nested_playlist(self):
        info = {
            "_type": "playlist",
            "entries": [
                {
                    "requested_downloads": [
                        {"filepath": str(self.downloads / "a.mp4")}
                    ]
                },
                {
                    "_type": "playlist",
                    "entries": [
                        {
                            "requested_downloads": [
                                {"filepath": str(self.downloads / "b.mp4")}
                            ]
                        }
                    ],
                },
            ],
        }
        paths = _collect_filepaths(info, MagicMock())
        self.assertEqual(
            paths,
            [str(self.downloads / "a.mp4"), str(self.downloads / "b.mp4")],
        )

    def test_info_error(self):
        with patch(
            "app.routes.info.get_video_info",
            side_effect=VideoInfoError("No se pudo obtener info"),
        ):
            response = self.client.post("/api/info", json={"url": DOWNLOAD_URL})
        self.assertEqual(response.status_code, 400)
        self.assertIn("No se pudo obtener info", response.json()["detail"])

    def test_info_invalid_url(self):
        response = self.client.post("/api/info", json={"url": "no-es-una-url"})
        self.assertEqual(response.status_code, 422)

    def test_info_rejects_other_hosts(self):
        response = self.client.post("/api/info", json={"url": "https://example.com/v"})
        self.assertEqual(response.status_code, 422)

    def test_download_lifecycle(self):
        def fake_download(manager, task):
            path = manager.download_dir / "video.mp4"
            path.write_bytes(b"contenido")
            return [path.name]

        patcher = patch.object(TaskManager, "_download", fake_download)
        patcher.start()
        self.addCleanup(patcher.stop)
        response = self.client.post(
            "/api/downloads",
            json={"url": DOWNLOAD_URL, "mode": "video", "format_id": "18"},
        )
        self.assertEqual(response.status_code, 202)
        task_id = response.json()["id"]
        data = self.wait_for_status(task_id, "completed")
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["progress"], 100.0)

        listing = self.client.get("/api/downloads").json()
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0]["id"], task_id)

        self.assertEqual(data["filenames"], ["video.mp4"])
        file_response = self.client.get(f"/api/downloads/{task_id}/file")
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(file_response.content, b"contenido")

    def test_playlist_scope_downloads_all_files(self):
        def fake_download(manager, task):
            self.assertEqual(task.scope, "playlist")
            names = []
            for index in range(2):
                path = manager.download_dir / f"video-{index}.mp4"
                path.write_bytes(f"contenido-{index}".encode())
                names.append(path.name)
            return names

        patcher = patch.object(TaskManager, "_download", fake_download)
        patcher.start()
        self.addCleanup(patcher.stop)
        response = self.client.post(
            "/api/downloads",
            json={"url": DOWNLOAD_URL, "mode": "audio", "scope": "playlist"},
        )
        self.assertEqual(response.status_code, 202)
        task_id = response.json()["id"]
        data = self.wait_for_status(task_id, "completed")
        self.assertEqual(data["scope"], "playlist")
        self.assertEqual(data["filenames"], ["video-0.mp4", "video-1.mp4"])
        second = self.client.get(f"/api/downloads/{task_id}/file?index=1")
        self.assertEqual(second.content, b"contenido-1")
        self.assertEqual(
            self.client.get(f"/api/downloads/{task_id}/file?index=2").status_code, 404
        )

    def test_cancel_download(self):
        def fake_download(manager, task):
            task.cancel_event.wait(timeout=2)
            raise RuntimeError("fallo posterior a la cancelación")

        patcher = patch.object(TaskManager, "_download", fake_download)
        patcher.start()
        self.addCleanup(patcher.stop)
        response = self.client.post(
            "/api/downloads", json={"url": DOWNLOAD_URL, "mode": "audio"}
        )
        task_id = response.json()["id"]
        cancelled = self.client.delete(f"/api/downloads/{task_id}")
        self.assertEqual(cancelled.status_code, 200)
        self.wait_until_finished(task_id)
        final = self.client.get(f"/api/downloads/{task_id}").json()
        self.assertEqual(final["status"], "cancelled")
        self.assertIsNone(final["filename"])
        self.assertEqual(
            self.client.delete(f"/api/downloads/{task_id}").status_code, 409
        )

    def test_missing_task(self):
        self.assertEqual(self.client.get("/api/downloads/no-existe").status_code, 404)

    def test_progress_hook_cancels(self):
        manager = TaskManager(self.downloads)
        task = DownloadTask(
            id="tarea", url=DOWNLOAD_URL, mode="video", format_id=None
        )
        task.cancel_event.set()
        with self.assertRaises(DownloadCancelled):
            manager._on_progress(task, {"status": "downloading"})


if __name__ == "__main__":
    unittest.main()
