import json
import logging
import mimetypes
import os
import shutil
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config import Settings
from downloader import DownloadError, DownloadManager, extract_metadata, validate_youtube_url

logging.basicConfig(level=os.getenv("YT_DOWNLOADER_LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
settings = Settings()
settings.temp_root.mkdir(parents=True, exist_ok=True)
manager = DownloadManager(settings)


def json_response(handler, status, payload):
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


class AppHandler(BaseHTTPRequestHandler):
    server_version = "YTDownloader/1.0"

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._serve_static("index.html")
        elif parsed.path.startswith("/static/"):
            self._serve_static(parsed.path.removeprefix("/static/"))
        elif parsed.path == "/api/health":
            json_response(self, HTTPStatus.OK, {"status": "ok"})
        elif parsed.path.startswith("/api/progress/"):
            self._progress(parsed.path.rsplit("/", 1)[-1])
        elif parsed.path.startswith("/api/download/"):
            self._download(parsed.path.rsplit("/", 1)[-1])
        else:
            json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 65536:
                raise ValueError("Request is too large.")
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            json_response(self, HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON request."})
            return

        if parsed.path == "/api/info":
            try:
                url = validate_youtube_url(payload.get("url", ""))
                metadata = extract_metadata(url)
                json_response(self, HTTPStatus.OK, metadata)
            except (ValueError, DownloadError) as exc:
                json_response(self, HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        elif parsed.path == "/api/jobs":
            try:
                url = validate_youtube_url(payload.get("url", ""))
                format_id = str(payload.get("format_id", ""))
                if not format_id:
                    raise ValueError("Select a format.")
                job_id = manager.create_job(url, format_id)
                json_response(self, HTTPStatus.ACCEPTED, {"job_id": job_id})
            except ValueError as exc:
                json_response(self, HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        else:
            json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def _serve_static(self, name):
        candidate = (STATIC / name).resolve()
        if candidate != STATIC.resolve() and STATIC.resolve() not in candidate.parents:
            json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        if not candidate.is_file():
            json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        content_type = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
        body = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _progress(self, job_id):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        last = None
        try:
            while True:
                job = manager.get_job(job_id)
                if not job:
                    self.wfile.write(b"event: error\ndata: {\"error\":\"Job not found\"}\n\n")
                    break
                snapshot = json.dumps({
                    "status": job["status"], "progress": job["progress"],
                    "downloaded": job["downloaded"], "total": job["total"],
                    "speed": job["speed"], "eta": job["eta"], "error": job["error"],
                }, separators=(",", ":"))
                if snapshot != last:
                    self.wfile.write(f"data: {snapshot}\n\n".encode())
                    self.wfile.flush()
                    last = snapshot
                if job["status"] in {"complete", "failed"}:
                    break
                time.sleep(0.5)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _download(self, job_id):
        path = None
        filename = None
        try:
            job = manager.get_job(job_id)
            if not job:
                raise DownloadError("Download job not found.")
            if job["status"] == "complete" and job["result"]:
                path = Path(job["result"])
                filename = path.name
            else:
                path, filename = manager.prepare_download(job_id)
            size = path.stat().st_size
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename)}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with path.open("rb") as source:
                while chunk := source.read(1024 * 1024):
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (DownloadError, OSError) as exc:
            if not self.headers_sent:
                json_response(self, HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            else:
                logger.warning("Streaming failed for job %s", job_id)
        finally:
            if path:
                shutil.rmtree(path.parent, ignore_errors=True)

    def log_message(self, format, *args):
        logger.info("%s - %s", self.address_string(), format % args)

from urllib.parse import quote


def run():
    server = ThreadingHTTPServer((settings.host, settings.port), AppHandler)
    logger.info("Starting downloader at http://%s:%d", settings.host, settings.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run()
