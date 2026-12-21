"""Regression tests for authenticated MediaMTX-style HLS playlist handling."""
from __future__ import annotations

import base64
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlsplit

from phase_a2_helpers import generate_fixture
from run_phase_a2_acceptance import HlsViewer, parse_hls_playlist


class MockHlsHandler(BaseHTTPRequestHandler):
    server_version = "PhaseA2Mock/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *_args):
        pass

    def do_GET(self):
        expected = "Basic " + base64.b64encode(b"synthetic-user:synthetic-password").decode()
        self.server.seen.append({"path": urlsplit(self.path).path,
                                 "auth": self.headers.get("Authorization") == expected})
        path = urlsplit(self.path).path
        if self.headers.get("Authorization") != expected:
            self.send_response(401)
            payload = b"unauthorized"
        elif path == "/tenant-a/camera-1/index.m3u8":
            self.send_response(200)
            payload = (b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-STREAM-INF:BANDWIDTH=427000\n"
                       b"variants/stream.m3u8?session=synthetic\n")
        elif path == "/tenant-a/camera-1/variants/stream.m3u8":
            self.send_response(200)
            payload = (b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:12\n"
                       b"#EXT-X-MEDIA-SEQUENCE:7\n#EXTINF:12.000,\n../../media/source.ts?session=synthetic\n")
        elif path == "/tenant-a/media/source.ts":
            self.send_response(200)
            payload = self.server.fixture_bytes
        elif path == "/tenant-a/media/denied.ts":
            self.send_response(401)
            payload = b"unauthorized"
        else:
            self.send_response(404)
            payload = b"not found"
        self.send_header("Content-Type", "application/vnd.apple.mpegurl" if path.endswith(".m3u8") else "video/mp2t")
        self.send_header("Content-Length", str(len(payload)))
        self.send_connection_close()
        self.end_headers()
        self.wfile.write(payload)

    def send_connection_close(self):
        self.send_header("Connection", "close")


class PhaseA2HlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="phase-a2-hls-")
        fixture = Path(cls.temp.name) / "source.ts"
        generate_fixture(fixture)
        cls.fixture_bytes = fixture.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockHlsHandler)
        self.server.seen = []
        self.server.fixture_bytes = self.fixture_bytes
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)

    def make_viewer(self, path="/tenant-a/camera-1/index.m3u8"):
        runner = SimpleNamespace(credentials={1: {"viewer_user": "synthetic-user",
                                                   "viewer_password": "synthetic-password"}})
        return HlsViewer(runner, 1, "mock", base_url=f"http://127.0.0.1:{self.server.server_port}{path}")

    def test_master_and_relative_media_playlist_download_and_decode_with_auth(self):
        viewer = self.make_viewer()
        thread = threading.Thread(target=viewer.run, daemon=True)
        viewer.thread = thread
        thread.start()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and viewer.segments_downloaded < 1:
            time.sleep(0.05)
        viewer.stop.set()
        thread.join(timeout=3)
        viewer.close_decoder()

        self.assertEqual(viewer.segments_downloaded, 1)
        self.assertGreater(viewer.bytes_total, 188)
        self.assertGreater(viewer.frames, 0)
        self.assertIsNotNone(viewer.first_frame_latency_seconds())
        self.assertEqual(viewer.playlist_types["master"], 1)
        self.assertGreaterEqual(viewer.playlist_types["media"], 1)
        self.assertGreaterEqual(viewer.request_diagnostics["playlist"]["status_codes"].get("200", 0), 2)
        self.assertEqual(viewer.request_diagnostics["segment"]["status_codes"].get("200"), 1)
        self.assertEqual(viewer.request_diagnostics["segment"]["outcomes"], {"http_2xx": 1})
        self.assertEqual(viewer.request_diagnostics["segment"]["failure_categories"], {})
        self.assertTrue(all(row["auth"] for row in self.server.seen))
        self.assertEqual([row["path"] for row in self.server.seen[:3]], [
            "/tenant-a/camera-1/index.m3u8",
            "/tenant-a/camera-1/variants/stream.m3u8",
            "/tenant-a/media/source.ts",
        ])

    def test_playlist_parser_handles_master_init_map_and_ll_hls_parts(self):
        master = parse_hls_playlist("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=400000\nvariants/stream.m3u8?x=1\n")
        self.assertEqual(master, {"kind": "master", "variants": ["variants/stream.m3u8?x=1"]})
        media = parse_hls_playlist(
            '#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:8\n#EXT-X-MAP:URI="init.mp4"\n'
            '#EXT-X-PART:DURATION=0.2,URI="part0.m4s"\n#EXTINF:1.0,\nsegment.m4s\n')
        self.assertEqual(media["kind"], "media")
        self.assertEqual(media["init_uri"], "init.mp4")
        self.assertEqual(media["partial_segments"], 1)
        self.assertEqual(media["segments"], [{"uri": "segment.m4s", "duration": 1.0}])

    def test_http_status_and_failure_category_are_sanitized(self):
        viewer = self.make_viewer("/tenant-a/media/denied.ts")
        with self.assertRaises(HTTPError):
            viewer.request(viewer.url, "segment")
        row = viewer.request_diagnostics["segment"]
        self.assertEqual(row["status_codes"], {"401": 1})
        self.assertEqual(row["failure_categories"], {"http_401": 1})

        playlist_url = f"http://127.0.0.1:{self.server.server_port}/tenant-a/camera-1/missing.m3u8"
        with self.assertRaises(HTTPError):
            viewer.request(playlist_url, "playlist")
        playlist_row = viewer.request_diagnostics["playlist"]
        self.assertEqual(playlist_row["status_codes"], {"404": 1})
        self.assertEqual(playlist_row["failure_categories"], {"http_404": 1})

    def test_first_frame_latency_is_unknown_until_a_frame_is_observed(self):
        viewer = self.make_viewer()
        self.assertIsNone(viewer.first_frame_latency_seconds())
        viewer.first_frame_at = viewer.started_at + 0.25
        self.assertEqual(viewer.first_frame_latency_seconds(), 0.25)


if __name__ == "__main__":
    unittest.main()
