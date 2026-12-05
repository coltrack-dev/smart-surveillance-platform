#!/usr/bin/env python3
"""Refresh an isolated staging smoke token directly from its protected realm fixture."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--realm-file", required=True, type=Path)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--token-url", required=True)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--host-header", required=True)
    args = parser.parse_args()

    parsed = urlsplit(args.token_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("staging token endpoint must use loopback HTTP")
    for path in (args.realm_file, args.token_file):
        if path.is_symlink() or not path.is_file():
            parser.error("realm and token paths must be existing regular files, not symlinks")
    if args.realm_file.stat().st_mode & 0o077:
        parser.error("synthetic realm file must be protected from group/other access")

    try:
        realm = json.loads(args.realm_file.read_text())
        user = next(user for user in realm["users"] if user.get("enabled", True))
        credential = next(
            credential for credential in user["credentials"]
            if credential.get("type") == "password" and credential.get("value")
        )
        username = user["username"]
        password = credential["value"]
    except (OSError, ValueError, KeyError, TypeError, StopIteration, json.JSONDecodeError):
        parser.error("synthetic realm fixture lacks an enabled password identity")

    form = urllib.parse.urlencode({
        "client_id": args.client_id,
        "grant_type": "password",
        "username": username,
        "password": password,
        "scope": "openid",
    }).encode()
    request = urllib.request.Request(
        args.token_url,
        data=form,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Host": args.host_header,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            tokens = json.loads(response.read())
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError):
        parser.error("synthetic OIDC token request failed; response body suppressed")
    if not isinstance(tokens.get("access_token"), str) or not tokens["access_token"]:
        parser.error("synthetic OIDC token endpoint did not return an access token")

    tokens = {
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token"),
        "expires_at": time.time() + int(tokens.get("expires_in", 0)),
    }
    parent = args.token_file.parent
    fd, temporary = tempfile.mkstemp(prefix=".phase38f2-token-", dir=parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(tokens, output)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, args.token_file)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

    print(json.dumps({"result": "PASS", "tokenFileMode": "0600",
                      "expiresInSeconds": int(tokens["expires_at"] - time.time())}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
