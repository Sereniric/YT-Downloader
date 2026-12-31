import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from config import Settings
from downloader import (
    DownloadError,
    DownloadManager,
    extract_metadata,
    format_options,
    select_format_id,
    validate_youtube_url,
)


class DownloaderTests(unittest.TestCase):
    def test_url_validation(self):
        self.assertEqual(
            validate_youtube_url("https://www.youtube.com/watch?v=abc"),
            "https://www.youtube.com/watch?v=abc",
        )
        for url in ("https://example.com/video", "file:///tmp/video", "javascript:alert(1)"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_youtube_url(url)

    @patch("downloader.yt_dlp.YoutubeDL")
    def test_metadata_extraction(self, youtube_dl):
        context = youtube_dl.return_value.__enter__.return_value
        context.extract_info.return_value = {
            "id": "abc",
            "title": "Test",
            "thumbnail": "https://i.ytimg.com/test.jpg",
            "duration": 42,
            "webpage_url": "https://youtube.com/watch?v=abc",
            "formats": [{
                "format_id": "18", "height": 360, "width": 640, "ext": "mp4",
                "vcodec": "avc1", "acodec": "mp4a", "filesize": 1000,
            }],
        }
        metadata = extract_metadata("https://youtu.be/abc")
        self.assertEqual(metadata["title"], "Test")
        self.assertEqual(metadata["formats"][0]["format_id"], "18")

    def test_format_selection(self):
        info = {"formats": [{"format_id": "18"}, {"format_id": "22"}]}
        self.assertEqual(select_format_id(info, "22"), "22")
        with self.assertRaises(ValueError):
            select_format_id(info, "999")

    def test_concurrency_limit(self):
        settings = Settings()
        settings.max_concurrent_downloads = 1
        manager = DownloadManager(settings)
        self.assertTrue(manager.acquire())
        self.assertFalse(manager.acquire())
        manager.release()

    def test_format_options_include_audio_video_availability(self):
        options = format_options({"formats": [{
            "format_id": "18", "height": 720, "width": 1280, "ext": "mp4",
            "vcodec": "avc1", "acodec": "mp4a",
        }]})
        self.assertTrue(options[0]["has_video"])
        self.assertTrue(options[0]["has_audio"])


class StreamingTests(unittest.TestCase):
    def test_streaming_response_and_temporary_cleanup(self):
        temp_dir = Path(tempfile.mkdtemp())
        media = temp_dir / "test.mp4"
        media.write_bytes(b"streamed-media")

        class FakeManager:
            def get_job(self, _job_id):
                return {"status": "complete", "result": str(media)}

        class FakeHandler:
            headers_sent = False

            def __init__(self):
                self.headers = {}
                self.wfile = io.BytesIO()

            def send_response(self, _status):
                self.headers_sent = True

            def send_header(self, name, value):
                self.headers[name] = value

            def end_headers(self):
                pass

        handler = FakeHandler()
        with patch.object(app, "manager", FakeManager()):
            app.AppHandler._download(handler, "test-job")
        self.assertEqual(handler.wfile.getvalue(), b"streamed-media")
        self.assertEqual(handler.headers["Content-Type"], "video/mp4")
        self.assertIn("attachment", handler.headers["Content-Disposition"])
        self.assertFalse(temp_dir.exists())

    def test_download_failure_is_clean_and_specific(self):
        settings = Settings()
        settings.temp_root = Path(tempfile.mkdtemp())
        manager = DownloadManager(settings)
        job_id = manager.create_job("https://youtube.com/watch?v=abc", "18")

        class FailingYDL:
            def __init__(self, *_args, **_kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
            def extract_info(self, *_args, **_kwargs):
                raise RuntimeError("network failure")

        with patch("downloader.yt_dlp.YoutubeDL", FailingYDL):
            with self.assertRaises(DownloadError):
                manager.prepare_download(job_id)
        self.assertEqual(manager.get_job(job_id)["status"], "failed")
        self.assertEqual(list(settings.temp_root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
