"""Check that the browser can stream only verified, supported videos."""

import http.client
import threading
from http.server import ThreadingHTTPServer

from staticdrive.server import Handler


def test_video_range_and_download(tmp_path):
    clip = tmp_path / "recovered.MP4"
    clip.write_bytes(bytes(range(128)))
    other = tmp_path / "notes.html"
    other.write_bytes(b"<html>")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.outputs = {"/clip": (clip, False), "/file": (other, False)}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection(*server.server_address, timeout=5)
            conn.request("GET", "/clip/preview", headers={"Range": "bytes=120-"})
            preview = conn.getresponse()
            assert preview.status == 206
            assert preview.getheader("Content-Type") == "video/mp4"
            assert preview.getheader("Content-Range") == "bytes 120-127/128"
            assert preview.read() == bytes(range(120, 128))
            conn.request("GET", "/clip")
            download = conn.getresponse()
            assert download.getheader("Content-Disposition").startswith("attachment")
            assert download.read() == clip.read_bytes()
            for url in ("/file/preview", "/missing/preview"):
                conn.request("GET", url)
                response = conn.getresponse()
                assert response.status == 404
                response.read()
            conn.close()
        finally:
            server.shutdown()
            thread.join()
