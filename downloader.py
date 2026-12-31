import logging
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

import yt_dlp

from config import Settings

logger = logging.getLogger(__name__)

ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


class DownloadError(RuntimeError):
    pass


def validate_youtube_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("URL must be a valid YouTube link.")
    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError("Only YouTube URLs are supported.")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in URLs are not allowed.")
    return url


def format_options(info: dict) -> list[dict]:
    options = []
    for fmt in info.get("formats") or []:
        format_id = fmt.get("format_id")
        if not format_id:
            continue
        height = fmt.get("height")
        abr = fmt.get("abr")
        options.append({
            "format_id": str(format_id),
            "label": (
                f"{height}p" if height else ("Audio" if fmt.get("acodec") != "none" else "Media")
            ),
            "resolution": f"{fmt.get('width') or '?'}x{height}" if height else None,
            "height": height,
            "codec": fmt.get("vcodec") if fmt.get("vcodec") != "none" else fmt.get("acodec"),
            "extension": fmt.get("ext"),
            "has_video": fmt.get("vcodec") not in (None, "none"),
            "has_audio": fmt.get("acodec") not in (None, "none"),
            "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
            "bitrate": abr,
        })

    # Add sensible combined choices without leaking duplicate format IDs.
    seen = {item["format_id"] for item in options}
    combined = []
    for fmt in info.get("formats") or []:
        if fmt.get("vcodec") in (None, "none") or fmt.get("acodec") in (None, "none"):
            continue
        format_id = str(fmt.get("format_id"))
        if format_id not in seen:
            combined.append(format_id)
    for format_id in combined:
        fmt = next(f for f in info["formats"] if str(f.get("format_id")) == format_id)
        options.append({
            "format_id": format_id,
            "label": f"{fmt.get('height') or 'Combined'}p",
            "resolution": f"{fmt.get('width') or '?'}x{fmt.get('height')}",
            "height": fmt.get("height"),
            "codec": fmt.get("vcodec"),
            "extension": fmt.get("ext"),
            "has_video": True,
            "has_audio": True,
            "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
            "bitrate": fmt.get("abr"),
        })
    options.sort(key=lambda item: (item["has_audio"], item["height"] or 0), reverse=True)
    return options


def select_format_id(info: dict, requested_format: str) -> str:
    available = {str(fmt.get("format_id")) for fmt in info.get("formats") or []}
    if requested_format not in available:
        raise ValueError("The requested format is no longer available.")
    return requested_format


def extract_metadata(url: str, timeout: float = Settings.metadata_timeout_seconds) -> dict:
    url = validate_youtube_url(url)
    options = {
        "quiet": True,
        "skip_download": True,
        "socket_timeout": timeout,
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(_friendly_error(exc)) from exc
    except Exception as exc:
        logger.exception("Metadata extraction failed")
        raise DownloadError("Unable to retrieve video information.") from exc

    return {
        "id": info.get("id"),
        "title": info.get("title"),
        "thumbnail": info.get("thumbnail"),
        "duration": info.get("duration"),
        "webpage_url": info.get("webpage_url"),
        "formats": format_options(info),
    }


def _friendly_error(exc: Exception) -> str:
    message = str(exc)
    lowered = message.lower()
    if "private" in lowered:
        return "This video is private."
    if "age" in lowered or "sign in" in lowered:
        return "This video requires authorization and cannot be downloaded."
    if "not available" in lowered or "unavailable" in lowered:
        return "This video is unavailable."
    return "Unable to process this video."


class DownloadManager:
    def __init__(self, settings: Settings = Settings()):
        self.settings = settings
        self._lock = threading.Lock()
        self._active = 0
        self._jobs: dict[str, dict] = {}

    def create_job(self, url: str, format_id: str) -> str:
        url = validate_youtube_url(url)
        job_id = os.urandom(12).hex()
        with self._lock:
            self._jobs[job_id] = {
                "id": job_id,
                "url": url,
                "format_id": format_id,
                "status": "queued",
                "progress": 0,
                "downloaded": 0,
                "total": None,
                "speed": None,
                "eta": None,
                "error": None,
                "result": None,
            }
        return job_id

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def acquire(self) -> bool:
        with self._lock:
            if self._active >= self.settings.max_concurrent_downloads:
                return False
            self._active += 1
            return True

    def release(self):
        with self._lock:
            self._active = max(0, self._active - 1)

    def _update(self, job_id: str, **values):
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.update(values)

    def prepare_download(self, job_id: str) -> tuple[Path, str]:
        job = self.get_job(job_id)
        if not job:
            raise DownloadError("Download job not found.")
        if job["status"] != "queued":
            raise DownloadError("Download job is not queued.")
        if not self.acquire():
            raise DownloadError("Too many concurrent downloads. Please try again.")

        self._update(job_id, status="downloading")
        temp_dir = None
        try:
            temp_dir = Path(tempfile.mkdtemp(prefix=f"{job_id}-", dir=self.settings.temp_root))
            output_template = str(temp_dir / "%(title)s [%(id)s].%(ext)s")
            progress_lock = threading.Lock()

            def progress_hook(progress):
                if progress.get("status") == "downloading":
                    downloaded = progress.get("downloaded_bytes") or 0
                    total = progress.get("total_bytes") or progress.get("total_bytes_estimate")
                    percentage = progress.get("_percent_str", "").strip().replace("%", "")
                    try:
                        progress_value = float(percentage)
                    except (TypeError, ValueError):
                        progress_value = round(downloaded / total * 100, 1) if total else 0
                    with progress_lock:
                        self._update(
                            job_id,
                            progress=max(0, min(99.9, progress_value)),
                            downloaded=downloaded,
                            total=total,
                            speed=progress.get("speed"),
                            eta=progress.get("eta"),
                        )

            options = {
                "format": job["format_id"],
                "outtmpl": {"default": output_template},
                "quiet": True,
                "noplaylist": True,
                "merge_output_format": "mp4",
                "progress_hooks": [progress_hook],
                "socket_timeout": self.settings.download_timeout_seconds,
                "continuedl": True,
            }
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(job["url"], download=True)
                filename = ydl.prepare_filename(info)
                if not Path(filename).exists():
                    candidates = list(temp_dir.iterdir())
                    if not candidates:
                        raise DownloadError("yt-dlp did not create an output file.")
                    filename = str(candidates[0])

            path = Path(filename)
            if not path.is_file():
                raise DownloadError("Downloaded output is missing.")
            self._update(job_id, status="complete", progress=100, result=str(path))
            return path, safe_filename(info.get("title") or path.stem, path.suffix)
        except Exception as exc:
            logger.exception("Download failed for job %s", job_id)
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
            self._update(job_id, status="failed", error=_friendly_error(exc))
            raise DownloadError(_friendly_error(exc)) from exc
        finally:
            self.release()


def safe_filename(title: str, suffix: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip()
    name = re.sub(r"\s+", " ", name)[:180] or "download"
    return f"{name}{suffix}"

