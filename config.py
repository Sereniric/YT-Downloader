import os
from pathlib import Path


class Settings:
    host = os.getenv("YT_DOWNLOADER_HOST", "127.0.0.1")
    port = int(os.getenv("YT_DOWNLOADER_PORT", "8080"))
    max_concurrent_downloads = max(1, int(os.getenv("YT_DOWNLOADER_MAX_CONCURRENT", "2")))
    download_timeout_seconds = max(30, int(os.getenv("YT_DOWNLOADER_TIMEOUT", "1800")))
    temp_root = Path(os.getenv("YT_DOWNLOADER_TEMP_DIR", "/tmp/yt-downloader")).resolve()
    metadata_timeout_seconds = max(10, int(os.getenv("YT_DOWNLOADER_METADATA_TIMEOUT", "60")))

