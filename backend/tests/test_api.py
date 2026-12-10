import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.task_manager import (
    DownloadCancelled,
    DownloadFile,
    DownloadTask,
    TaskManager,
    _collect_filepaths,
    _collect_files,
    _playlist_items,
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

    def test_collect_files_includes_title_and_channel(self):
        info = {
            "_type": "playlist",
            "entries": [
                {
                    "title": "Canción A",
                    "channel": "Canal A",
                    "webpage_url": "https://www.youtube.com/watch?v=a",
                    "requested_downloads": [
                        {"filepath": str(self.downloads / "a.mp3")}
                    ],
                },
                {
                    "_type": "playlist",
                    "entries": [
                        {
                            "title": "Canción B",
                            "uploader": "Canal B",
                            "id": "b",
                            "requested_downloads": [
                                {"filepath": str(self.downloads / "b.mp3")}
                            ],
                        }
                    ],
                },
            ],
        }

        files = _collect_files(info, MagicMock(), audio=True)

        self.assertEqual(
            [file.filename for file in files],
            [str(self.downloads / "a.mp3"), str(self.downloads / "b.mp3")],
        )
        self.assertEqual(files[0].title, "Canción A")
        self.assertEqual(files[0].channel, "Canal A")
        self.assertEqual(
            files[0].webpage_url, "https://www.youtube.com/watch?v=a"
        )
        self.assertEqual(files[1].title, "Canción B")
        self.assertEqual(files[1].channel, "Canal B")
        self.assertEqual(
            files[1].webpage_url, "https://www.youtube.com/watch?v=b"
        )

    def test_collect_files_ignores_missing_fallback_file(self):
        ydl = MagicMock()
        ydl.prepare_filename.return_value = str(self.downloads / "missing.mp3")

        files = _collect_files({"id": "x", "title": "Fantasma"}, ydl, audio=True)

        self.assertEqual(files, [])

    def test_download_publishes_files_incrementally(self):
        manager = TaskManager(self.downloads)
        task = DownloadTask(
            id="incremental-task",
            url=DOWNLOAD_URL,
            mode="video",
            format_id="18",
            scope="playlist",
        )
        entries: list[dict] = []
        published: list[int] = []

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download):
                task_dir = Path(self.options["outtmpl"]).parent
                for video_id, title, channel in (
                    ("id1", "Summer", "Canal 1"),
                    ("id2", "Summer", "Canal 2"),
                ):
                    info = {
                        "id": video_id,
                        "title": title,
                        "channel": channel,
                        "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
                    }
                    self.options["progress_hooks"][0](
                        {
                            "status": "downloading",
                            "info_dict": info,
                            "downloaded_bytes": 1,
                            "total_bytes": 2,
                        }
                    )
                    path = task_dir / f"{title} [{video_id}].mp4"
                    path.write_bytes(video_id.encode())
                    entries.append(
                        {
                            **info,
                            "requested_downloads": [{"filepath": str(path)}],
                        }
                    )
                    self.options["post_hooks"][0](str(path))
                    published.append(len(task.files))
                return {"_type": "playlist", "entries": entries}

        with patch(
            "app.services.task_manager.yt_dlp.YoutubeDL", FakeYoutubeDL
        ):
            filenames = manager._download(task)

        self.assertEqual(published, [1, 2])
        self.assertEqual(
            [file.filename for file in task.files],
            [
                "incremental-task/Summer.mp4",
                "incremental-task/Summer2.mp4",
            ],
        )
        self.assertEqual(
            [file.title for file in task.files], ["Summer", "Summer"]
        )
        self.assertEqual(
            [file.channel for file in task.files], ["Canal 1", "Canal 2"]
        )
        self.assertEqual(task.filename, "incremental-task/Summer.mp4")
        self.assertEqual(filenames, [file.filename for file in task.files])
        self.assertTrue((self.downloads / "incremental-task" / "Summer.mp4").is_file())
        self.assertTrue(
            (self.downloads / "incremental-task" / "Summer2.mp4").is_file()
        )

    def test_download_records_ignored_playlist_errors(self):
        manager = TaskManager(self.downloads)
        task = DownloadTask(
            id="errors-task",
            url=DOWNLOAD_URL,
            mode="video",
            format_id="18",
            scope="playlist",
        )

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download):
                task_dir = Path(self.options["outtmpl"]).parent
                self.options["logger"].error(
                    "ERROR: [youtube] VAzm6Wo738E: Video unavailable"
                )
                path = task_dir / "ok [ok].mp4"
                path.write_bytes(b"ok")
                self.options["post_hooks"][0](str(path))
                return {
                    "_type": "playlist",
                    "entries": [
                        {
                            "id": "ok",
                            "title": "ok",
                            "requested_downloads": [{"filepath": str(path)}],
                        }
                    ],
                }

        with patch("app.services.task_manager.yt_dlp.YoutubeDL", FakeYoutubeDL):
            manager._download(task)

        self.assertEqual(
            task.failures, ["[youtube] VAzm6Wo738E: Video unavailable"]
        )

    def test_download_lifecycle_exposes_file_metadata(self):
        def fake_download(manager, task):
            task.title = "Canción de prueba"
            task.channel = "Canal de prueba"
            task.files = [
                DownloadFile(
                    filename="video.mp4",
                    title="Canción de prueba",
                    channel="Canal de prueba",
                    webpage_url="https://www.youtube.com/watch?v=abc123",
                )
            ]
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
        task_id = response.json()["id"]
        data = self.wait_for_status(task_id, "completed")

        self.assertEqual(data["channel"], "Canal de prueba")
        self.assertEqual(data["files"][0]["filename"], "video.mp4")
        self.assertEqual(data["files"][0]["title"], "Canción de prueba")
        self.assertEqual(data["files"][0]["channel"], "Canal de prueba")
        self.assertEqual(
            data["files"][0]["webpage_url"],
            "https://www.youtube.com/watch?v=abc123",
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
            task.title = "Video de prueba"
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
        self.assertEqual(data["title"], "Video de prueba")

        listing = self.client.get("/api/downloads").json()
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0]["id"], task_id)

        self.assertEqual(data["filenames"], ["video.mp4"])
        file_response = self.client.get(f"/api/downloads/{task_id}/file")
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(file_response.content, b"contenido")

    def test_file_available_while_downloading(self):
        started = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def fake_download(manager, task):
            task_dir = manager.download_dir / task.id
            task_dir.mkdir()
            (task_dir / "video.mp4").write_bytes(b"parcial")
            filename = f"{task.id}/video.mp4"
            with manager._lock:
                task.title = "Video parcial"
                task.files = [
                    DownloadFile(filename=filename, title="Video parcial")
                ]
                task.filenames = [filename]
                task.filename = filename
            started.set()
            release.wait(timeout=3)
            return [filename]

        patcher = patch.object(TaskManager, "_download", fake_download)
        patcher.start()
        self.addCleanup(patcher.stop)
        response = self.client.post(
            "/api/downloads",
            json={"url": DOWNLOAD_URL, "mode": "video", "format_id": "18"},
        )
        task_id = response.json()["id"]
        self.assertTrue(started.wait(timeout=2))

        data = self.client.get(f"/api/downloads/{task_id}").json()
        self.assertEqual(data["status"], "downloading")
        file_response = self.client.get(f"/api/downloads/{task_id}/file")
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(file_response.content, b"parcial")

        release.set()
        self.wait_for_status(task_id, "completed")

    def test_failed_download_keeps_partial_files(self):
        def fake_download(manager, task):
            task_dir = manager.download_dir / task.id
            task_dir.mkdir()
            filename = f"{task.id}/primera.mp3"
            (task_dir / "primera.mp3").write_bytes(b"parcial")
            with manager._lock:
                missing = f"{task.id}/fantasma.mp3"
                task.files = [
                    DownloadFile(filename=filename, title="Primera canción"),
                    DownloadFile(filename=missing, title="Fantasma"),
                ]
                task.filenames = [filename, missing]
                task.filename = filename
            raise RuntimeError("[youtube] VAzm6Wo738E: Video unavailable")

        patcher = patch.object(TaskManager, "_download", fake_download)
        patcher.start()
        self.addCleanup(patcher.stop)
        response = self.client.post(
            "/api/downloads", json={"url": DOWNLOAD_URL, "mode": "audio"}
        )
        task_id = response.json()["id"]
        data = self.wait_for_status(task_id, "failed")

        self.assertEqual(data["status"], "failed")
        self.assertIn("Video unavailable", data["error"])
        self.assertIn("Video unavailable", data["failures"][0])
        self.assertEqual(data["filenames"], [f"{task_id}/primera.mp3"])
        self.assertEqual(len(data["files"]), 1)
        self.assertEqual(data["files"][0]["title"], "Primera canción")
        file_response = self.client.get(f"/api/downloads/{task_id}/file")
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(file_response.content, b"parcial")

    def test_playlist_download_ignores_unavailable_entries(self):
        manager = TaskManager(self.downloads)
        task = DownloadTask(
            id="playlist-task",
            url=DOWNLOAD_URL,
            mode="video",
            format_id="18",
            scope="playlist",
        )
        captured: dict = {}

        class FakeYoutubeDL:
            def __init__(self, options):
                captured.update(options)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download):
                return {"_type": "playlist", "entries": []}

        with patch("app.services.task_manager.yt_dlp.YoutubeDL", FakeYoutubeDL):
            with self.assertRaises(RuntimeError):
                manager._download(task)

        self.assertTrue(captured.get("ignoreerrors"))

    def test_clear_finished_history(self):
        def fake_download(manager, task):
            task_dir = manager.download_dir / task.id
            task_dir.mkdir()
            path = task_dir / "video.mp4"
            path.write_bytes(b"contenido")
            task.title = "Canción de prueba"
            return [f"{task.id}/video.mp4"]

        patcher = patch.object(TaskManager, "_download", fake_download)
        patcher.start()
        self.addCleanup(patcher.stop)
        response = self.client.post(
            "/api/downloads", json={"url": DOWNLOAD_URL, "mode": "video"}
        )
        task_id = response.json()["id"]
        self.wait_for_status(task_id, "completed")
        self.wait_until_finished(task_id)
        path = self.downloads / task_id / "video.mp4"
        self.assertTrue(path.exists())

        cleared = self.client.delete("/api/downloads")
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()["deleted"], 1)
        self.assertEqual(self.client.get("/api/downloads").json(), [])
        self.assertFalse(path.exists())

    def test_playlist_scope_downloads_selected_range(self):
        def fake_download(manager, task):
            self.assertEqual(task.scope, "playlist")
            self.assertEqual(task.playlist_start, 2)
            self.assertEqual(task.playlist_end, 4)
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
            json={
                "url": DOWNLOAD_URL,
                "mode": "audio",
                "scope": "playlist",
                "playlist_start": 2,
                "playlist_end": 4,
            },
        )
        self.assertEqual(response.status_code, 202)
        task_id = response.json()["id"]
        data = self.wait_for_status(task_id, "completed")
        self.assertEqual(data["scope"], "playlist")
        self.assertEqual(data["playlist_start"], 2)
        self.assertEqual(data["playlist_end"], 4)
        self.assertEqual(data["filenames"], ["video-0.mp4", "video-1.mp4"])
        second = self.client.get(f"/api/downloads/{task_id}/file?index=1")
        self.assertEqual(second.content, b"contenido-1")
        self.assertEqual(
            self.client.get(f"/api/downloads/{task_id}/file?index=2").status_code, 404
        )

    def test_playlist_range_validation(self):
        response = self.client.post(
            "/api/downloads",
            json={
                "url": DOWNLOAD_URL,
                "scope": "playlist",
                "playlist_start": 5,
                "playlist_end": 2,
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_playlist_items_range_format(self):
        self.assertEqual(_playlist_items("playlist", 3, 7), "3:7")
        self.assertEqual(_playlist_items("playlist", 3, None), "3:")
        self.assertEqual(_playlist_items("playlist", None, 7), "1:7")
        self.assertIsNone(_playlist_items("playlist", None, None))
        self.assertEqual(_playlist_items("single", 3, 7), "1")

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

    def test_progress_hook_sets_current_title(self):
        manager = TaskManager(self.downloads)
        task = DownloadTask(
            id="tarea", url=DOWNLOAD_URL, mode="video", format_id=None
        )
        manager._on_progress(
            task,
            {
                "status": "downloading",
                "downloaded_bytes": 50,
                "total_bytes": 100,
                "info_dict": {
                    "title": "Canción actual",
                    "channel": "Canal actual",
                },
            },
        )
        self.assertEqual(task.title, "Canción actual")
        self.assertEqual(task.channel, "Canal actual")
        self.assertEqual(task.progress, 50.0)

    def test_progress_hook_sets_playlist_position(self):
        manager = TaskManager(self.downloads)
        task = DownloadTask(
            id="playlist",
            url=DOWNLOAD_URL,
            mode="audio",
            format_id=None,
            scope="playlist",
        )
        manager._on_progress(
            task,
            {
                "status": "downloading",
                "downloaded_bytes": 1,
                "total_bytes": 2,
                "info_dict": {
                    "title": "Canción 3",
                    "playlist_autonumber": 3,
                    "n_entries": 8,
                },
            },
        )
        self.assertEqual(task.playlist_position, 3)
        self.assertEqual(task.playlist_total, 8)


if __name__ == "__main__":
    unittest.main()
