#!/usr/bin/env python3
"""Bounded HLS request load generator; not a glass-to-glass latency test.

Uses the current playback session API in both legacy and OIDC deployments.
For PRIVATE Broadcasts, pass a short-lived OIDC access token through a protected
file and the tenant UUID. Per-viewer credentials stay in process memory.
"""

import argparse
from collections import Counter
import http.client
import ipaddress
import json
import os
import random
import secrets
import ssl
import stat
import statistics
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

LATENCY_SAMPLE_CAPACITY = 50_000


class ConnectAddressHTTPSConnection(http.client.HTTPSConnection):
    """Connect to a fixed IP while preserving URL hostname TLS verification."""

    def __init__(self, host, *, connect_address, **kwargs):
        super().__init__(host, **kwargs)
        self.connect_address = connect_address

    def connect(self):
        sock = socket.create_connection((self.connect_address, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self.sock = sock
            self._tunnel()
            sock = self.sock
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class ConnectAddressHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, *, context, connect_address):
        super().__init__(context=context)
        self.connect_address = connect_address

    def https_open(self, request):
        return self.do_open(
            lambda host, **kwargs: ConnectAddressHTTPSConnection(
                host, connect_address=self.connect_address, **kwargs),
            request, context=self._context)


def fetch(opener, url, timeout=8, data=None, headers=None, method=None):
    started = time.monotonic()
    request_headers = {"Cache-Control": "no-cache", "Referrer": ""}
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read()
    except Exception:
        status, body = 0, b""
    return status, body, time.monotonic() - started


class OidcTokenProvider:
    def __init__(self, path, opener, token_url=None, client_id="streaming-vue", host_header=None):
        self.path = path
        self.opener = opener
        self.token_url = token_url
        self.client_id = client_id
        self.host_header = host_header
        self.lock = threading.Lock()
        info = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("OIDC token file must be a regular file with mode 0600")
        with open(path, "r", encoding="utf-8") as token_file:
            content = token_file.read().strip()
        try:
            value = json.loads(content)
        except json.JSONDecodeError:
            value = {"access_token": content}
        if not isinstance(value, dict) or not isinstance(value.get("access_token"), str) or not value["access_token"]:
            raise ValueError("OIDC token file must contain an access token or token JSON")
        self.value = value
        if value.get("refresh_token") and not token_url:
            raise ValueError("OIDC refresh token requires oidc-token-url")

    def get(self):
        with self.lock:
            expires_at = self.value.get("expires_at")
            if (self.value.get("refresh_token") and isinstance(expires_at, (int, float))
                    and expires_at <= time.time() + 30):
                self.refresh()
            return self.value["access_token"]

    def refresh(self):
        payload = urllib.parse.urlencode({
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "refresh_token": self.value["refresh_token"],
        }).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if self.host_header:
            headers["Host"] = self.host_header
        status, body, _ = fetch(self.opener, self.token_url, timeout=10,
                                data=payload, headers=headers)
        if status != 200:
            raise RuntimeError("OIDC access-token refresh failed")
        try:
            refreshed = json.loads(body)
        except (TypeError, ValueError) as error:
            raise RuntimeError("OIDC token endpoint returned invalid JSON") from error
        if not isinstance(refreshed.get("access_token"), str) or not refreshed["access_token"]:
            raise RuntimeError("OIDC token endpoint omitted an access token")
        self.value.update(refreshed)
        self.value["expires_at"] = time.time() + int(refreshed.get("expires_in", 0))
        directory = os.path.dirname(os.path.abspath(self.path))
        fd, temporary = tempfile.mkstemp(prefix=".oidc-token-", dir=directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump({key: self.value[key] for key in
                           ("access_token", "refresh_token", "expires_at") if key in self.value}, output)
                output.write("\n")
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="https://api.example.invalid")
    parser.add_argument("--public-id", required=True)
    parser.add_argument("--viewers", type=int, default=4)
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--renew-interval", type=int, default=45,
                        help="seconds between session renewals; keep below the configured session TTL")
    parser.add_argument("--oidc-token-file",
                        help="mode-0600 file containing an OIDC access token or access/refresh token JSON")
    parser.add_argument("--oidc-token-url", help="OIDC token endpoint used to refresh a captured browser token")
    parser.add_argument("--oidc-client-id", default="streaming-vue")
    parser.add_argument("--oidc-host-header", help="TLS-edge host header for the OIDC token endpoint")
    parser.add_argument("--tenant-id", help="tenant UUID for PRIVATE Broadcast admission")
    parser.add_argument("--ca-file", help="CA certificate used to verify a private TLS edge")
    parser.add_argument("--connect-address", help="connect to this IP while verifying the URL hostname and TLS SAN")
    parser.add_argument("--forwarded-for", help="synthetic client address for a trusted local proxy")
    parser.add_argument("--host-header", help="explicit TLS-edge virtual host for loopback smoke tests")
    args = parser.parse_args()
    # Qualification profiles top out at the documented stress target. The
    # helper permits the planned 24-hour soak but itself keeps metric memory bounded.
    if not 1 <= args.viewers <= 200 or not 1 <= args.duration <= 86_400:
        parser.error("viewers must be 1..200 and duration must be 1..86400 seconds")
    if args.renew_interval < 1:
        parser.error("renew-interval must be at least one second")
    if args.tenant_id and not args.oidc_token_file:
        parser.error("tenant-id requires oidc-token-file")
    if args.connect_address:
        try:
            args.connect_address = str(ipaddress.ip_address(args.connect_address))
        except ValueError:
            parser.error("connect-address must be an IPv4 or IPv6 address")
    if args.forwarded_for:
        try:
            args.forwarded_for = str(ipaddress.ip_address(args.forwarded_for))
        except ValueError:
            parser.error("forwarded-for must be an IPv4 or IPv6 address")

    tls_context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else ssl.create_default_context()
    https_handler = (ConnectAddressHTTPSHandler(context=tls_context, connect_address=args.connect_address)
                     if args.connect_address else urllib.request.HTTPSHandler(context=tls_context))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), https_handler)
    try:
        token_provider = OidcTokenProvider(args.oidc_token_file, opener, args.oidc_token_url,
                                           args.oidc_client_id, args.oidc_host_header) if args.oidc_token_file else None
    except (OSError, ValueError) as error:
        parser.error(str(error))
    base = args.base_url.rstrip("/")
    public_id = urllib.parse.quote(args.public_id, safe="")
    admission_url = f"{base}/api/playback/{public_id}/session"
    headers = {"Content-Type": "application/json"}
    if args.host_header:
        headers["Host"] = args.host_header
    if args.tenant_id:
        headers["X-Tenant-ID"] = args.tenant_id
    if args.forwarded_for:
        headers["X-Forwarded-For"] = args.forwarded_for

    playback_headers = {"Host": args.host_header} if args.host_header else {}
    if args.forwarded_for:
        playback_headers["X-Forwarded-For"] = args.forwarded_for

    deadline = time.monotonic() + args.duration
    lock = threading.Lock()
    latencies = []
    totals = Counter()
    latency_observations = 0

    def record(kind, status, size, elapsed):
        nonlocal latency_observations
        with lock:
            totals["requests"] += 1
            totals[f"{kind}_requests"] += 1
            totals["failures"] += status < 200 or status >= 300
            totals["bytes"] += size
            latency_observations += 1
            if len(latencies) < LATENCY_SAMPLE_CAPACITY:
                latencies.append(elapsed)
            else:
                index = random.randrange(latency_observations)
                if index < LATENCY_SAMPLE_CAPACITY:
                    latencies[index] = elapsed

    def admission(credential):
        payload = json.dumps({"credential": credential}).encode()
        request_headers = dict(headers)
        if token_provider:
            request_headers["Authorization"] = f"Bearer {token_provider.get()}"
        status, body, elapsed = fetch(opener, admission_url, data=payload, headers=request_headers)
        record("admission_or_renewal", status, len(body), elapsed)
        if status != 200:
            return None
        try:
            value = json.loads(body)
            playlist = urllib.parse.urljoin(base + "/", value["playlistUrl"])
            if not isinstance(value.get("token"), str) or not value["token"]:
                return None
            return playlist
        except (KeyError, TypeError, ValueError):
            return None

    def viewer():
        credential = secrets.token_urlsafe(32)
        playlist_url = admission(credential)
        next_renewal = time.monotonic() + args.renew_interval
        while time.monotonic() < deadline:
            if time.monotonic() >= next_renewal:
                playlist_url = admission(credential)
                next_renewal = time.monotonic() + args.renew_interval
            if playlist_url is None:
                time.sleep(1)
                continue

            status, root_body, elapsed = fetch(opener, playlist_url, headers=playback_headers)
            record("playlist", status, len(root_body), elapsed)
            refs = [line.strip() for line in root_body.decode(errors="replace").splitlines()
                    if line.strip() and not line.startswith("#")] if status == 200 else []
            child_url = next((urllib.parse.urljoin(playlist_url, ref)
                              for ref in reversed(refs)
                              if urllib.parse.urlsplit(ref).path.lower().endswith(".m3u8")), None)
            segment_refs = refs
            if child_url:
                status, child_body, elapsed = fetch(opener, child_url,
                    headers=playback_headers)
                record("playlist", status, len(child_body), elapsed)
                segment_refs = [line.strip() for line in child_body.decode(errors="replace").splitlines()
                                if line.strip() and not line.startswith("#")] if status == 200 else []
                playlist_url_for_segment = child_url
            else:
                playlist_url_for_segment = playlist_url

            segment_ref = next((ref for ref in reversed(segment_refs)
                                if not urllib.parse.urlsplit(ref).path.lower().endswith(".m3u8")), None)
            if segment_ref:
                segment_url = urllib.parse.urljoin(playlist_url_for_segment, segment_ref)
                status, body, elapsed = fetch(opener, segment_url, headers=playback_headers)
                record("segment", status, len(body), elapsed)
            time.sleep(min(2, max(0, deadline - time.monotonic())))

        release_payload = json.dumps({"credential": credential}).encode()
        release_headers = {k: v for k, v in headers.items() if k != "Content-Type"}
        if token_provider:
            release_headers["Authorization"] = f"Bearer {token_provider.get()}"
        release_headers["Content-Type"] = "application/json"
        status, body, elapsed = fetch(opener, admission_url, data=release_payload,
                                      headers=release_headers, method="DELETE")
        record("release", status, len(body), elapsed)

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.viewers) as pool:
        list(pool.map(lambda _: viewer(), range(args.viewers)))
    elapsed = time.monotonic() - started
    ordered = sorted(latencies)
    p50 = statistics.median(ordered) if ordered else 0
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * .95))] if ordered else 0
    result = {
        "viewers": args.viewers,
        "duration_seconds": round(elapsed, 2),
        "requests": totals["requests"],
        "admission_and_renewal_requests": totals["admission_or_renewal_requests"],
        "playlist_requests": totals["playlist_requests"],
        "segment_requests": totals["segment_requests"],
        "session_release_requests": totals["release_requests"],
        "failures": totals["failures"],
        "failure_rate_percent": round(100 * totals["failures"] / max(1, totals["requests"]), 2),
        "request_latency_p50_ms": round(p50 * 1000, 2),
        "request_latency_p95_ms": round(p95 * 1000, 2),
        "latency_observations": latency_observations,
        "latency_sample_size": len(latencies),
        "latency_sample_capacity": LATENCY_SAMPLE_CAPACITY,
        "bytes_received": totals["bytes"],
        "throughput_kib_per_second": round(totals["bytes"] / 1024 / max(elapsed, .001), 2),
        "latency_scope": "HTTP request duration; not glass-to-glass playback latency",
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
