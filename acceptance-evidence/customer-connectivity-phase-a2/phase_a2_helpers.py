"""Shared validation helpers for the isolated Phase A.2 operator harness."""
from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path

FPS = 15
FRAME_COUNT = 180
GOP_FRAMES = 30
BITRATE_MIN_KBIT_S = 360.0
BITRATE_MAX_KBIT_S = 440.0
FIXTURE_DURATION_SECONDS = 12.0


def parse_docker_prefix(value: str | None) -> list[str]:
    """Accept only direct Docker CLI execution, without a privilege wrapper."""
    raw = "docker" if value is None else value
    try:
        tokens = shlex.split(raw)
    except ValueError as error:
        raise ValueError("A2_DOCKER_PREFIX must be exactly 'docker'") from error
    if tokens != ["docker"]:
        raise ValueError("A2_DOCKER_PREFIX must be exactly 'docker'")
    return tokens


def _ffprobe(path: Path, entries: str, *, show: str) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", show,
         "-show_entries", entries, "-of", "json", str(path)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if result.returncode:
        raise RuntimeError("ffprobe could not inspect the synthetic H.264 fixture")
    return json.loads(result.stdout)


def generate_fixture(path: Path) -> None:
    """Encode one 12-second synthetic H.264 source in timestamped MPEG-TS."""
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
         f"testsrc2=size=640x360:rate={FPS}", "-t", str(int(FIXTURE_DURATION_SECONDS)),
         "-an", "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
         "-b:v", "400k", "-minrate", "400k", "-maxrate", "400k", "-bufsize", "800k",
         "-x264-params", "nal-hrd=cbr:force-cfr=1", "-g", str(GOP_FRAMES),
         "-keyint_min", str(GOP_FRAMES), "-sc_threshold", "0", "-pix_fmt", "yuv420p",
         "-f", "mpegts", str(path)],
        capture_output=True, timeout=60, check=False,
    )
    if result.returncode:
        raise RuntimeError("ffmpeg could not generate the synthetic H.264 fixture")


def inspect_fixture(path: Path) -> dict:
    """Return measured stream/frame/packet properties without retaining media or logs."""
    stream_data = _ffprobe(path, "stream=codec_name,width,height,r_frame_rate,avg_frame_rate,duration", show="-show_streams")
    frame_data = _ffprobe(path, "frame=key_frame,best_effort_timestamp_time,pkt_duration_time", show="-show_frames")
    packet_data = _ffprobe(path, "packet=size", show="-show_packets")
    streams = stream_data.get("streams", [])
    frames = frame_data.get("frames", [])
    packets = packet_data.get("packets", [])
    if not streams:
        raise RuntimeError("ffprobe returned no video stream for the synthetic fixture")
    stream = streams[0]
    keyframes = [index for index, row in enumerate(frames) if int(row.get("key_frame", 0)) == 1]
    gop_intervals = [right - left for left, right in zip(keyframes, keyframes[1:])]
    packet_bytes = sum(int(row.get("size", 0)) for row in packets)
    try:
        duration = float(stream.get("duration") or FIXTURE_DURATION_SECONDS)
    except (TypeError, ValueError):
        duration = FIXTURE_DURATION_SECONDS
    frame_times = [float(row["best_effort_timestamp_time"]) for row in frames
                   if row.get("best_effort_timestamp_time") not in (None, "N/A")]
    frame_intervals = [right - left for left, right in zip(frame_times, frame_times[1:])]
    payload_bitrate = packet_bytes * 8 / duration / 1000 if duration > 0 else 0
    actual = {
        "container": "mpegts",
        "codec": stream.get("codec_name"),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "r_frame_rate": stream.get("r_frame_rate"),
        "avg_frame_rate": stream.get("avg_frame_rate"),
        "duration_seconds": round(duration, 6),
        "frame_count": len(frames),
        "keyframe_indices": keyframes,
        "gop_intervals_frames": gop_intervals,
        "max_frame_interval_seconds": round(max(frame_intervals, default=0), 6),
        "h264_packet_payload_bytes": packet_bytes,
        "h264_payload_bitrate_kbit_s": round(payload_bitrate, 3),
        "fixture_file_bytes": path.stat().st_size,
        "transport_stream_bitrate_kbit_s": round(path.stat().st_size * 8 / duration / 1000, 3) if duration > 0 else 0,
    }
    expected_keyframes = list(range(0, FRAME_COUNT, GOP_FRAMES))
    checks = {
        "codec": actual["codec"] == "h264",
        "resolution": actual["width"] == 640 and actual["height"] == 360,
        "frame_rate_timestamps": actual["r_frame_rate"] == "15/1" and actual["avg_frame_rate"] == "15/1",
        "duration": abs(actual["duration_seconds"] - FIXTURE_DURATION_SECONDS) <= 0.1,
        "frame_count": actual["frame_count"] == FRAME_COUNT,
        "gop_positions": actual["keyframe_indices"] == expected_keyframes,
        "gop_intervals": bool(gop_intervals) and all(value == GOP_FRAMES for value in gop_intervals),
        "payload_bitrate": BITRATE_MIN_KBIT_S <= payload_bitrate <= BITRATE_MAX_KBIT_S,
        "frame_cadence": bool(frame_intervals) and max(frame_intervals) <= (1 / FPS) + 0.001,
    }
    return {
        "expected": {"codec": "h264", "container": "mpegts", "width": 640, "height": 360,
                     "fps": FPS, "duration_seconds": FIXTURE_DURATION_SECONDS,
                     "frame_count": FRAME_COUNT, "gop_frames": GOP_FRAMES,
                     "payload_bitrate_kbit_s_range": [BITRATE_MIN_KBIT_S, BITRATE_MAX_KBIT_S]},
        "actual": actual,
        "checks": checks,
        "status": "PASS" if all(checks.values()) else "FAIL",
        "diagnostic": "Raw Annex-B H.264 has no timestamps; MPEG-TS preserves timestamps so ffprobe can verify 15 fps.",
    }
