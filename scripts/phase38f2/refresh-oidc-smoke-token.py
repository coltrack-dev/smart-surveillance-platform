#!/usr/bin/env python3
"""Refresh a browser-acquired PKCE smoke token immediately before playback."""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import socket
import ssl
import tempfile
import time
import urllib.parse
from pathlib import Path
from urllib.parse import urlsplit


class ConnectAddressHTTPSConnection(http.client.HTTPSConnection):
    """Connect to a selected address while retaining canonical TLS SNI/host checks."""

    def __init__(self, host: str, port: int, *, connect_address: str, connect_port: int, context: ssl.SSLContext):
        super().__init__(host, port, timeout=10, context=context)
        self.connect_address = connect_address
        self.connect_port = connect_port

    def connect(self) -> None:
        raw = socket.create_connection((self.connect_address, self.connect_port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def decode_claims(token: str) -> dict:
    import base64

    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("access token is not a JWT")
    encoded = parts[1]
    encoded += "=" * (-len(encoded) % 4)
    claims = json.loads(base64.urlsafe_b64decode(encoded))
    if not isinstance(claims, dict):
        raise ValueError("access token claims are malformed")
    return claims


def atomic_write(path: Path, contents: dict) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".oidc-smoke-token-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(contents, output)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--token-url", required=True)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--ca-file", required=True, type=Path)
    parser.add_argument("--connect-address", required=True)
    parser.add_argument("--connect-port", type=int)
    parser.add_argument("--minimum-validity-seconds", type=int, default=120)
    args = parser.parse_args()

    try:
        parsed = urlsplit(args.token_url)
        endpoint_port = parsed.port or 443
    except ValueError:
        parser.error("token endpoint URL is malformed")
    expected_path = "/realms/streaming/protocol/openid-connect/token"
    if parsed.scheme != "https" or parsed.hostname != "browser.phase426b.test" or parsed.path != expected_path:
        parser.error("token endpoint must be the canonical staging HTTPS endpoint")
    if endpoint_port != 443:
        parser.error("token endpoint must use the canonical HTTPS port")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        parser.error("token endpoint must not include userinfo, query, or fragment")
    if args.minimum_validity_seconds < 60:
        parser.error("minimum validity must be at least 60 seconds")
    try:
        connect_address = str(ipaddress.ip_address(args.connect_address))
    except ValueError:
        parser.error("connect address must be an IP literal")
    if connect_address not in {"127.0.0.1", "192.168.50.39"}:
        parser.error("connect address is outside the approved staging ingress boundary")
    for path in (args.token_file, args.ca_file):
        if path.is_symlink() or not path.is_file():
            parser.error("token and CA paths must be existing regular files, not symlinks")
    if args.token_file.stat().st_mode & 0o777 != 0o600:
        parser.error("PKCE token state must have mode 0600")

    try:
        state = json.loads(args.token_file.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or state.get("issuer") != args.issuer or state.get("client_id") != args.client_id
                or not isinstance(state.get("refresh_token"), str) or not state["refresh_token"]):
            raise ValueError
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        parser.error("protected token state must contain the PKCE issuer, client, and refresh token")

    context = ssl.create_default_context(cafile=str(args.ca_file))
    connect_port = args.connect_port or endpoint_port
    if not 1 <= connect_port <= 65535:
        parser.error("connect port is outside the TCP port range")
    connection = ConnectAddressHTTPSConnection(parsed.hostname, endpoint_port,
                                                connect_address=args.connect_address,
                                                connect_port=connect_port, context=context)
    form = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "client_id": args.client_id,
        "refresh_token": state["refresh_token"],
        "scope": "openid",
    })
    try:
        connection.request("POST", parsed.path, body=form, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "Host": parsed.hostname,
        })
        response = connection.getresponse()
        body = response.read()
        if response.status != 200:
            parser.error("canonical OIDC refresh request failed; response body suppressed")
        tokens = json.loads(body)
    except (OSError, ssl.SSLError, http.client.HTTPException, ValueError, json.JSONDecodeError):
        parser.error("canonical OIDC refresh request failed; response body suppressed")
    finally:
        connection.close()

    if not isinstance(tokens, dict):
        parser.error("OIDC refresh response is malformed")
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token") or state["refresh_token"]
    if not isinstance(access_token, str) or not access_token or not isinstance(refresh_token, str):
        parser.error("OIDC refresh response omitted required token material")
    try:
        claims = decode_claims(access_token)
        audience = claims.get("aud", [])
        audience = audience if isinstance(audience, list) else [audience]
        expires_at = int(claims["exp"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        parser.error("OIDC refresh response contains malformed access-token claims")
    if claims.get("iss") != args.issuer or "streaming-api" not in audience:
        parser.error("refreshed token issuer or audience does not match staging")
    remaining = expires_at - int(time.time())
    if remaining < args.minimum_validity_seconds:
        parser.error("refreshed access token does not meet the minimum validity window")

    atomic_write(args.token_file, {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "client_id": args.client_id,
        "issuer": args.issuer,
        "expires_at": expires_at,
    })
    print(json.dumps({"result": "PASS", "flow": "PKCE refresh_token grant",
                      "tokenFileMode": "0600", "expiresInSeconds": remaining}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
