#!/usr/bin/env python3
"""Bounded, privacy-safe Prometheus collector for final-edge Nginx delivery events."""

from __future__ import annotations

import argparse
import collections
import http.server
import json
import os
import queue
import re
import signal
import threading
import time
import uuid
from pathlib import Path
from typing import Any

UNATTRIBUTED = "unattributed"
MEDIA_KINDS = {"playlist", "segment", "other"}
METHODS = {"GET", "HEAD", "OPTIONS", "OTHER"}
DROP_REASONS = {"queue_full", "invalid_json", "invalid_event", "entity_limit", "log_read_error"}
UUID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
MAX_EVENT_BYTES = 4096


class DeliveryMetrics:
    def __init__(self, max_entities: int) -> None:
        self.max_entities = max(1, max_entities)
        self.lock = threading.RLock()
        self.requests: collections.Counter[tuple[str, ...]] = collections.Counter()
        self.bytes_sent: collections.Counter[tuple[str, ...]] = collections.Counter()
        self.errors: collections.Counter[tuple[str, ...]] = collections.Counter()
        self.dropped: collections.Counter[str] = collections.Counter()
        self.entities: set[tuple[str, str]] = set()
        self.up = 0

    def drop(self, reason: str) -> None:
        with self.lock:
            self.dropped[reason if reason in DROP_REASONS else "invalid_event"] += 1

    def set_up(self, value: bool) -> None:
        with self.lock:
            self.up = int(value)

    def consume(self, raw: bytes | str) -> None:
        try:
            if isinstance(raw, bytes):
                if len(raw) > MAX_EVENT_BYTES:
                    self.drop("invalid_event")
                    return
                event = json.loads(raw)
            else:
                if len(raw.encode("utf-8")) > MAX_EVENT_BYTES:
                    self.drop("invalid_event")
                    return
                event = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
            self.drop("invalid_json")
            return

        if not isinstance(event, dict):
            self.drop("invalid_event")
            return
        try:
            kind = event["media_kind"]
            method = event["method"]
            status = int(event["status"])
            sent = int(event["body_bytes_sent"])
            complete = event.get("request_completion", "")
            if kind not in MEDIA_KINDS or method not in METHODS or not 100 <= status <= 599 or sent < 0:
                raise ValueError
            if complete not in ("", "OK"):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            self.drop("invalid_event")
            return

        tenant, camera = self._trusted_pair(event.get("tenant_id"), event.get("camera_id"))
        status_class = f"{status // 100}xx"
        labels = (tenant, camera, kind)
        request_labels = (tenant, camera, kind, method, status_class)
        error_labels = (UNATTRIBUTED, UNATTRIBUTED, kind, status_class)
        with self.lock:
            if tenant != UNATTRIBUTED:
                pair = (tenant, camera)
                if pair not in self.entities and len(self.entities) >= self.max_entities:
                    tenant = camera = UNATTRIBUTED
                    labels = (tenant, camera, kind)
                    request_labels = (tenant, camera, kind, method, status_class)
                    self.dropped["entity_limit"] += 1
                else:
                    self.entities.add(pair)
            self.requests[request_labels] += 1
            if status >= 400:
                self.errors[error_labels] += 1
            elif status in (200, 206) and sent > 0:
                self.bytes_sent[labels] += sent

    @staticmethod
    def _trusted_pair(tenant_value: Any, camera_value: Any) -> tuple[str, str]:
        if not isinstance(tenant_value, str) or not isinstance(camera_value, str):
            return UNATTRIBUTED, UNATTRIBUTED
        tenant, camera = tenant_value.lower(), camera_value.lower()
        if UUID_PATTERN.fullmatch(tenant) and UUID_PATTERN.fullmatch(camera):
            try:
                if str(uuid.UUID(tenant)) == tenant and str(uuid.UUID(camera)) == camera:
                    return tenant, camera
            except ValueError:
                pass
        return UNATTRIBUTED, UNATTRIBUTED

    def exposition(self) -> bytes:
        with self.lock:
            lines = [
                "# HELP streaming_playback_delivery_bytes_total Authorized media response body bytes sent by the final HTTP edge.",
                "# TYPE streaming_playback_delivery_bytes_total counter",
            ]
            for labels, value in sorted(self.bytes_sent.items()):
                lines.append(self._sample("streaming_playback_delivery_bytes_total", ("tenant_id", "camera_id", "media_kind"), labels, value))
            lines += [
                "# HELP streaming_playback_edge_requests_total Final edge requests for Streaming media routes.",
                "# TYPE streaming_playback_edge_requests_total counter",
            ]
            for labels, value in sorted(self.requests.items()):
                lines.append(self._sample("streaming_playback_edge_requests_total", ("tenant_id", "camera_id", "media_kind", "method", "status_class"), labels, value))
            lines += [
                "# HELP streaming_playback_edge_errors_total Final edge media responses with HTTP error status.",
                "# TYPE streaming_playback_edge_errors_total counter",
            ]
            for labels, value in sorted(self.errors.items()):
                lines.append(self._sample("streaming_playback_edge_errors_total", ("tenant_id", "camera_id", "media_kind", "status_class"), labels, value))
            lines += [
                "# HELP streaming_edge_delivery_collector_up Whether the final-edge event collector can read its log.",
                "# TYPE streaming_edge_delivery_collector_up gauge",
                f"streaming_edge_delivery_collector_up {self.up}",
                "# HELP streaming_edge_delivery_collector_dropped_events_total Delivery events skipped by the bounded collector.",
                "# TYPE streaming_edge_delivery_collector_dropped_events_total counter",
            ]
            for reason in sorted(DROP_REASONS):
                lines.append(f'streaming_edge_delivery_collector_dropped_events_total{{reason="{reason}"}} {self.dropped[reason]}')
            lines += [
                "# HELP streaming_edge_delivery_collector_entities Current tenant/camera pairs retained by this process.",
                "# TYPE streaming_edge_delivery_collector_entities gauge",
                f"streaming_edge_delivery_collector_entities {len(self.entities)}",
                "",
            ]
            return "\n".join(lines).encode("utf-8")

    @staticmethod
    def _sample(name: str, keys: tuple[str, ...], values: tuple[str, ...], amount: int) -> str:
        labels = ",".join(f'{key}="{value}"' for key, value in zip(keys, values))
        return f"{name}{{{labels}}} {amount}"


class EventTailer(threading.Thread):
    def __init__(self, path: Path, events: queue.Queue[bytes], metrics: DeliveryMetrics, stop: threading.Event) -> None:
        super().__init__(name="streaming-edge-log-tailer", daemon=True)
        self.path, self.events, self.metrics, self.stop_event = path, events, metrics, stop

    def run(self) -> None:
        current = None
        identity = None
        try:
            while not self.stop_event.is_set():
                try:
                    path_stat = self.path.stat()
                    next_identity = (path_stat.st_dev, path_stat.st_ino)
                    if current is None:
                        current = self.path.open("rb")
                        current.seek(0, os.SEEK_END)  # No replay after collector restart.
                        identity = next_identity
                    elif identity != next_identity:
                        line = current.readline()
                        if line:
                            self._enqueue(line)
                            continue
                        current.close()
                        current = self.path.open("rb")
                        identity = next_identity
                    elif path_stat.st_size < current.tell():  # copytruncate: skip old data, never replay.
                        current.seek(0, os.SEEK_END)

                    line = current.readline()
                    if line:
                        self._enqueue(line)
                    else:
                        self.metrics.set_up(True)
                        time.sleep(0.05)
                except OSError:
                    self.metrics.set_up(False)
                    self.metrics.drop("log_read_error")
                    time.sleep(1)
        finally:
            if current is not None:
                current.close()
            self.metrics.set_up(False)

    def _enqueue(self, line: bytes) -> None:
        if len(line) > MAX_EVENT_BYTES:
            self.metrics.drop("invalid_event")
            return
        try:
            self.events.put_nowait(line)
        except queue.Full:
            self.metrics.drop("queue_full")


class MetricsHandler(http.server.BaseHTTPRequestHandler):
    metrics: DeliveryMetrics

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        if self.path == "/healthz":
            body = b"ok\n" if self.metrics.up else b"not ready\n"
            self.send_response(200 if self.metrics.up else 503)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
        elif self.path == "/metrics":
            body = self.metrics.exposition()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        else:
            body = b"not found\n"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-file", required=True, type=Path)
    parser.add_argument("--listen-address", default="127.0.0.1:9127")
    parser.add_argument("--max-entities", default=512, type=int)
    parser.add_argument("--queue-size", default=4096, type=int)
    args = parser.parse_args()
    host, port = args.listen_address.rsplit(":", 1)
    metrics = DeliveryMetrics(args.max_entities)
    events: queue.Queue[bytes] = queue.Queue(maxsize=max(1, args.queue_size))
    stop = threading.Event()

    def consume_events() -> None:
        while not stop.is_set() or not events.empty():
            try:
                item = events.get(timeout=0.2)
            except queue.Empty:
                continue
            metrics.consume(item)
            events.task_done()

    worker = threading.Thread(target=consume_events, name="streaming-edge-event-consumer", daemon=True)
    worker.start()
    tailer = EventTailer(args.log_file, events, metrics, stop)
    tailer.start()
    MetricsHandler.metrics = metrics
    try:
        server = http.server.ThreadingHTTPServer((host, int(port)), MetricsHandler)
    except OSError:
        stop.set()
        return 2
    server.daemon_threads = True

    def shutdown(*_: Any) -> None:
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        stop.set()
        tailer.join(timeout=2)
        worker.join(timeout=2)
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
