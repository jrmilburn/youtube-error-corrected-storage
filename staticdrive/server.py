"""Local-only companion UI. Videos stay on disk, including during playback."""

import json
import mimetypes
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from .cli import PROFILES
from .codec import Stats, decode, encode, safe_name

WEB = Path(__file__).with_name("web")
LOCK = threading.Lock()
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".ogv": "video/ogg",
}


def copy_bytes(src, out, count):
    while count:
        data = src.read(min(count, 1024 * 1024))
        if not data:
            raise ValueError("Incomplete transfer")
        out.write(data)
        count -= len(data)


class Handler(BaseHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'",
        )
        super().end_headers()

    def reply(self, body, status=200):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.local():
            return self.send_error(403)
        asset = self.path in ("/", "/app.css", "/app.js", "/geist.woff2", "/icon.svg")
        if asset:
            path = WEB / (self.path[1:] or "index.html")
            kind = mimetypes.guess_type(path.name)[0]
        else:
            preview = self.path.endswith("/preview")
            entry = self.server.outputs.get(self.path.removesuffix("/preview"))
            if not entry:
                return self.send_error(404)
            path, video = entry
            kind = "video/mp4" if video else "application/octet-stream"
            if preview:
                kind = VIDEO_TYPES.get(path.suffix.lower())
                if video or not kind:
                    return self.send_error(404)
        size = path.stat().st_size
        start, end = 0, size - 1
        interval = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if interval:
            start = int(interval[1])
            end = min(end, int(interval[2] or end))
            if start > end:
                return self.send_error(416)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        if kind == "application/octet-stream":
            self.send_header(
                "Content-Disposition",
                "attachment; filename*=UTF-8''" + quote(path.name),
            )
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with path.open("rb") as src:
                src.seek(start)
                copy_bytes(src, self.wfile, end - start + 1)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        if (
            not self.local()
            or self.headers.get("Origin") != "http://" + self.headers["Host"]
            or self.path not in ("/encode", "/decode")
            or "X-Filename" not in self.headers
        ):
            return self.send_error(403)
        key = "/" + secrets.token_hex(20)
        folder = Path(tempfile.mkdtemp(dir=self.server.root))
        src = folder / safe_name(unquote(self.headers["X-Filename"]).encode())
        stats = Stats()
        encoding = self.path == "/encode"
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if length < 0:
                raise ValueError("Missing upload length")
            with src.open("xb") as out:
                copy_bytes(self.rfile, out, length)
            # reedsolo may share tables between instances.
            with LOCK:
                dest = folder / "result-files"
                if dest == src:
                    dest = folder / "result"
                dest.mkdir()
                if encoding:
                    profile = PROFILES.get(self.headers.get("X-Profile"))
                    if not profile:
                        raise ValueError("Select a profile")
                    correction = self.headers.get("X-Error-Correction", "on")
                    if correction not in ("on", "off"):
                        raise ValueError("Choose On or Off for error correction")
                    if correction == "off":
                        profile = profile.without_correction()
                    result = dest / (
                        "static-no-ecc.mp4" if correction == "off" else "static.mp4"
                    )
                    info = encode(src, result, profile)
                    digest = info.digest.hex()
                else:
                    result = decode(src, dest, stats)
                    digest = stats.digest
                    print(stats, flush=True)
            self.server.outputs[key] = result, encoding
            self.reply(
                {
                    "url": key,
                    "preview": key + "/preview"
                    if not encoding and result.suffix.lower() in VIDEO_TYPES
                    else None,
                    "name": result.name,
                    "digest": digest,
                    "stats": "" if encoding else str(stats),
                }
            )
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            if not encoding:
                print(stats, flush=True)
            self.server.outputs.pop(key, None)
            shutil.rmtree(folder, ignore_errors=True)
            self.reply(
                {"error": str(exc), "stats": "" if encoding else str(stats)}, 400
            )
        finally:
            src.unlink(missing_ok=True)


def serve(port):
    with (
        tempfile.TemporaryDirectory() as root,
        ThreadingHTTPServer(("127.0.0.1", port), Handler) as server,
    ):
        server.root = root
        server.outputs = {}
        print(
            f"Static Drive  http://127.0.0.1:{server.server_port}  (Ctrl+C to stop)",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
