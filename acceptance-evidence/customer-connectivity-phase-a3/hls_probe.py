#!/usr/bin/env python3
"""Fetch and decode authenticated HLS without putting credentials in argv/env."""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

request_data = json.load(sys.stdin)
host = request_data["host"]
port = request_data["port"]
path = request_data["path"]
user = request_data["user"]
secret = request_data["secret"]
headers = {"Authorization": "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode(),
           "Cache-Control": "no-cache"}
opener = urllib.request.build_opener()
statuses: dict[str, int] = {}


def fetch(url: str) -> tuple[bytes, str]:
    request = urllib.request.Request(url, headers=headers)
    with opener.open(request, timeout=6) as response:
        statuses[str(response.status)] = statuses.get(str(response.status), 0) + 1
        return response.read(), response.geturl()


def playlist_uris(content: str) -> tuple[str | None, list[str]]:
    init_uri = None
    variants: list[str] = []
    want_variant = False
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-MAP:"):
            match = re.search(r'URI="([^"]+)"', line)
            if match:
                init_uri = match.group(1)
        elif line.startswith("#EXT-X-STREAM-INF:"):
            want_variant = True
        elif line and not line.startswith("#"):
            variants.append(line)
            want_variant = False
    return init_uri, variants


started = time.monotonic()
master_url = f"http://{host}:{port}/{path}/index.m3u8"
try:
    deadline = time.monotonic() + 20
    media_url = None
    media_lines: list[str] = []
    init_uri = None
    segment_uris: list[str] = []
    while time.monotonic() < deadline:
        master_bytes, master_base = fetch(master_url)
        master_text = master_bytes.decode("utf-8")
        _, variants = playlist_uris(master_text)
        media_url = urllib.parse.urljoin(master_base, variants[0]) if variants else master_base
        media_bytes, media_base = fetch(media_url)
        media_text = media_bytes.decode("utf-8")
        init_uri, listed = playlist_uris(media_text)
        media_lines = media_text.splitlines()
        segment_uris = [line.strip() for line in media_lines
                        if line.strip() and not line.lstrip().startswith("#")]
        if segment_uris:
            break
        time.sleep(0.25)
    if not segment_uris or media_url is None:
        raise RuntimeError("no_media_segments")

    decode_started = time.monotonic()
    with tempfile.NamedTemporaryFile(prefix="cc-a3-hls-", suffix=".mp4") as media_file:
        if init_uri:
            init_data, media_base = fetch(urllib.parse.urljoin(media_url, init_uri))
            media_file.write(init_data)
        media_segments = []
        for segment_uri in segment_uris[:3]:
            segment, media_base = fetch(urllib.parse.urljoin(media_url, segment_uri))
            media_file.write(segment)
            media_segments.append(segment)
        media_file.flush()
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
             "-show_entries", "stream=codec_name,width,height,avg_frame_rate,nb_read_frames",
             "-of", "json", media_file.name], capture_output=True, text=True,
            timeout=12, check=False,
        )
        decode = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats", "-i", media_file.name,
             "-an", "-f", "null", "-"], capture_output=True, timeout=12, check=False,
        )
    details = json.loads(probe.stdout) if probe.returncode == 0 else {}
    streams = details.get("streams", [])
    stream = streams[0] if streams else {}
    frames = int(stream.get("nb_read_frames", "0") or 0)
    result = {
        "status": "PASS" if decode.returncode == 0 and frames > 0 else "FAIL",
        "http_status_counts": statuses,
        "playlist_count": 2,
        "segments_downloaded": len(media_segments),
        "segment_bytes": sum(len(segment) for segment in media_segments),
        "init_segment_bytes": len(init_data) if init_uri else 0,
        "decode_return_code": decode.returncode,
        "decoded_frames": frames,
        "first_frame_seconds": round(time.monotonic() - decode_started, 3) if frames else None,
        "codec": stream.get("codec_name"),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "average_frame_rate": stream.get("avg_frame_rate"),
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    print(json.dumps(result, sort_keys=True))
    sys.exit(0 if result["status"] == "PASS" else 1)
except Exception as error:
    status = error.code if isinstance(error, urllib.error.HTTPError) else None
    print(json.dumps({"status": "FAIL", "http_status_counts": statuses,
                      "failure_type": type(error).__name__, "http_status": status}, sort_keys=True))
    sys.exit(1)
