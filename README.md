# Personal YouTube Downloader

A small local web application for downloading media you own or are authorized to use.

## Requirements

- Python 3.10+
- FFmpeg (`brew install ffmpeg` on macOS, or install via your OS package manager)
- `yt-dlp`

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:8080`.

## Configuration

Environment variables:

- `YT_DOWNLOADER_HOST` (default `127.0.0.1`)
- `YT_DOWNLOADER_PORT` (default `8080`)
- `YT_DOWNLOADER_MAX_CONCURRENT` (default `2`)
- `YT_DOWNLOADER_TIMEOUT` (default `1800`)
- `YT_DOWNLOADER_TEMP_DIR` (default `/tmp/yt-downloader`)
- `YT_DOWNLOADER_METADATA_TIMEOUT` (default `60`)
- `YT_DOWNLOADER_LOG_LEVEL` (default `INFO`)

Only YouTube URLs are accepted. The app uses temporary files for yt-dlp/FFmpeg processing, streams the completed file to the browser, and removes temporary files after transfer or failure.

## Tests

```bash
python -m unittest discover -s tests -v
```
