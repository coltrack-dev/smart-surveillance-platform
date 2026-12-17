#!/usr/bin/env python3
"""Expose selected Docker Engine stats using a read-only API proxy."""

import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError
from urllib.request import urlopen


API = os.environ.get("DOCKER_API_URL", "http://docker-api-proxy:2375/v1.44")
LABEL_PROJECT = "com.docker.compose.project"
LABEL_SERVICE = "com.docker.compose.service"
ALLOWED_PROJECTS = frozenset(filter(None, os.environ.get(
    "DOCKER_ALLOWED_PROJECTS", "phase426b-imac18-2,streaming-monitoring").split(",")))
CONTAINER_ID = re.compile(r"[0-9a-f]{64}\Z")


def escaped(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace('"', '\\"')


def numeric(value):
    parsed = float(value)
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError("Docker stats contained an invalid numeric value")
    return parsed


def metric(name, value, labels):
    rendered = ",".join(f'{key}="{escaped(val)}"' for key, val in sorted(labels.items()))
    return f"{name}{{{rendered}}} {value}"


def fetch(path):
    with urlopen(API + path, timeout=8) as response:
        return json.loads(response.read())


def collect():
    lines = [
        "# HELP streaming_container_up Whether a running Docker container was readable.",
        "# TYPE streaming_container_up gauge",
    ]
    try:
        containers = fetch("/containers/json?all=0")
    except (OSError, URLError, TimeoutError, ValueError):
        return lines + ["streaming_docker_api_up 0"]
    lines.append("streaming_docker_api_up 1")
    metrics = {
        "streaming_container_cpu_usage_seconds_total": "counter",
        "streaming_container_memory_working_set_bytes": "gauge",
        "streaming_container_memory_limit_bytes": "gauge",
        "streaming_container_network_receive_bytes_total": "counter",
        "streaming_container_network_transmit_bytes_total": "counter",
        "streaming_container_block_read_bytes_total": "counter",
        "streaming_container_block_write_bytes_total": "counter",
        "streaming_container_processes": "gauge",
        "streaming_container_up": "gauge",
    }
    for name, kind in metrics.items():
        lines.extend((f"# HELP {name} Docker Engine container statistics.", f"# TYPE {name} {kind}"))
    stats_by_id = {}
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(containers)))) as pool:
        futures = {pool.submit(fetch, f"/containers/{item['Id']}/stats?stream=false"): item["Id"]
                   for item in containers if CONTAINER_ID.fullmatch(item.get("Id", ""))
                   and (item.get("Labels") or {}).get(LABEL_PROJECT) in ALLOWED_PROJECTS}
        for future in as_completed(futures):
            try:
                stats_by_id[futures[future]] = future.result()
            except (OSError, URLError, TimeoutError, ValueError):
                stats_by_id[futures[future]] = None
    for container in containers:
        container_id = container.get("Id", "")
        if not CONTAINER_ID.fullmatch(container_id):
            continue
        labels = container.get("Labels") or {}
        project = labels.get(LABEL_PROJECT)
        if project not in ALLOWED_PROJECTS:
            continue
        labels = {
            "id": "/system.slice/docker-" + container_id + ".scope",
            "container_id": container_id,
            "name": f"{project}-{labels.get(LABEL_SERVICE, '')}-{container_id[:12]}",
            "project": project,
            "service": labels.get(LABEL_SERVICE, ""),
        }
        try:
            stats = stats_by_id[container_id]
            if stats is None:
                raise ValueError("Docker stats endpoint unavailable")
            cpu = stats.get("cpu_stats", {})
            previous_cpu = stats.get("precpu_stats", {})
            cpu_ns = numeric(cpu.get("cpu_usage", {}).get("total_usage", 0))
            memory = stats.get("memory_stats", {})
            memory_usage = numeric(memory.get("usage", 0))
            memory_cache = (memory.get("stats", {}).get("inactive_file")
                            or memory.get("stats", {}).get("total_inactive_file", 0))
            networks = (stats.get("networks") or {}).values()
            rx_bytes = sum(numeric(link.get("rx_bytes", 0)) for link in networks)
            tx_bytes = sum(numeric(link.get("tx_bytes", 0)) for link in networks)
            read_bytes = write_bytes = 0
            for entry in stats.get("blkio_stats", {}).get("io_service_bytes_recursive") or []:
                if entry.get("op", "").lower() == "read":
                    read_bytes += numeric(entry.get("value", 0))
                elif entry.get("op", "").lower() == "write":
                    write_bytes += numeric(entry.get("value", 0))
            values = {
                "streaming_container_cpu_usage_seconds_total": cpu_ns / 1_000_000_000,
                "streaming_container_memory_working_set_bytes": max(0, memory_usage - numeric(memory_cache)),
                "streaming_container_memory_limit_bytes": numeric(memory.get("limit", 0)),
                "streaming_container_network_receive_bytes_total": rx_bytes,
                "streaming_container_network_transmit_bytes_total": tx_bytes,
                "streaming_container_block_read_bytes_total": read_bytes,
                "streaming_container_block_write_bytes_total": write_bytes,
                "streaming_container_processes": numeric(stats.get("pids_stats", {}).get("current", 0)),
                "streaming_container_up": 1,
            }
            for name, value in values.items():
                lines.append(metric(name, value, labels))
        except (OSError, URLError, TimeoutError, ValueError, KeyError):
            lines.append(metric("streaming_container_up", 0, labels))
    return lines


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/-/healthy":
            body = b"ok\n"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path != "/metrics":
            self.send_error(404)
            return
        body = ("\n".join(collect()) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            return

    def log_message(self, *_args):
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 9400), Handler).serve_forever(poll_interval=1)
