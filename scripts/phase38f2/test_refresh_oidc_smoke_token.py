"""Focused regression tests for the browser-derived PKCE token refresher."""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


HELPER = Path(__file__).with_name("refresh-oidc-smoke-token.py")
SPEC = importlib.util.spec_from_file_location("refresh_oidc_smoke_token", HELPER)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

TOKEN_URL = "https://browser.phase426b.test/realms/streaming/protocol/openid-connect/token"
ISSUER = "https://browser.phase426b.test/realms/streaming"
CLIENT_ID = "streaming-vue"


def jwt(claims: dict) -> str:
    encode = lambda value: base64.urlsafe_b64encode(
        json.dumps(value, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    return f"{encode({'alg': 'RS256', 'typ': 'JWT'})}.{encode(claims)}.signature"


class FakeResponse:
    def __init__(self, status: int, body: bytes):
        self.status = status
        self.body = body

    def read(self) -> bytes:
        return self.body


class FakeConnection:
    calls: list[tuple] = []
    response = FakeResponse(200, b"{}")

    def __init__(self, host, port, *, connect_address, connect_port, context):
        self.host = host
        self.port = port
        self.connect_address = connect_address
        self.connect_port = connect_port
        self.context = context

    def request(self, method, path, *, body, headers):
        self.calls.append((method, path, body, headers))

    def getresponse(self):
        return self.response

    def close(self):
        pass


class RefreshOidcSmokeTokenTest(unittest.TestCase):
    def setUp(self):
        FakeConnection.calls = []
        FakeConnection.response = FakeResponse(200, b"{}")

    def run_helper(self, token_path: Path, ca_path: Path, *, url: str = TOKEN_URL,
                   connect_address: str = "192.168.50.39"):
        stdout, stderr = io.StringIO(), io.StringIO()
        args = [
            str(HELPER), "--token-file", str(token_path), "--token-url", url,
            "--client-id", CLIENT_ID, "--issuer", ISSUER,
            "--ca-file", str(ca_path), "--connect-address", connect_address,
        ]
        with patch.object(sys, "argv", args), \
             patch.object(MODULE, "ConnectAddressHTTPSConnection", FakeConnection), \
             patch.object(MODULE.ssl, "create_default_context", return_value=object()), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                result = MODULE.main()
            except SystemExit as error:
                result = error.code
        return result, stdout.getvalue(), stderr.getvalue()

    def make_files(self, directory: str, *, mode: int = 0o600, state: dict | None = None):
        root = Path(directory)
        token_path = root / "token-state.json"
        ca_path = root / "staging-ca.crt"
        ca_path.write_text("public test CA\n")
        token_path.write_text(json.dumps(state or {
            "access_token": "initial-access-secret",
            "refresh_token": "initial-refresh-secret",
            "client_id": CLIENT_ID,
            "issuer": ISSUER,
            "expires_at": 1,
        }))
        token_path.chmod(mode)
        ca_path.chmod(0o644)
        return token_path, ca_path

    def test_refreshes_pkce_token_atomically_without_logging_token_values(self):
        access = jwt({"iss": ISSUER, "aud": ["streaming-api"], "exp": int(MODULE.time.time()) + 300})
        rotated = "rotated-refresh-secret"
        FakeConnection.response = FakeResponse(200, json.dumps({
            "access_token": access,
            "refresh_token": rotated,
        }).encode())
        with tempfile.TemporaryDirectory() as directory:
            token_path, ca_path = self.make_files(directory)
            result, stdout, stderr = self.run_helper(token_path, ca_path)
            self.assertEqual(result, 0)
            self.assertFalse(stderr)
            self.assertNotIn(access, stdout)
            self.assertNotIn(rotated, stdout)
            self.assertNotIn("initial-refresh-secret", stdout)
            self.assertEqual(token_path.stat().st_mode & 0o777, 0o600)
            updated = json.loads(token_path.read_text())
            self.assertEqual(updated["access_token"], access)
            self.assertEqual(updated["refresh_token"], rotated)
            self.assertEqual(updated["issuer"], ISSUER)
            self.assertEqual(updated["client_id"], CLIENT_ID)
            self.assertEqual(FakeConnection.calls[0][0:2], (
                "POST", "/realms/streaming/protocol/openid-connect/token"
            ))
            form = dict(pair.split("=", 1) for pair in FakeConnection.calls[0][2].split("&"))
            self.assertIn("grant_type=refresh_token", FakeConnection.calls[0][2])
            self.assertIn("initial-refresh-secret", FakeConnection.calls[0][2])
            self.assertEqual(form["client_id"], CLIENT_ID)

    def test_suppresses_token_endpoint_error_body(self):
        FakeConnection.response = FakeResponse(400, b"endpoint-secret-response")
        with tempfile.TemporaryDirectory() as directory:
            token_path, ca_path = self.make_files(directory)
            original = token_path.read_bytes()
            result, stdout, stderr = self.run_helper(token_path, ca_path)
            self.assertEqual(result, 2)
            self.assertNotIn("endpoint-secret-response", stderr)
            self.assertNotIn("initial-refresh-secret", stderr + stdout)
            self.assertEqual(token_path.read_bytes(), original)

    def test_rejects_wrong_issuer_audience_and_expiring_access_tokens(self):
        cases = (
            {"iss": "https://wrong.phase426b.test/realms/streaming", "aud": ["streaming-api"], "exp": int(MODULE.time.time()) + 300},
            {"iss": ISSUER, "aud": ["other-api"], "exp": int(MODULE.time.time()) + 300},
            {"iss": ISSUER, "aud": ["streaming-api"], "exp": int(MODULE.time.time()) + 30},
        )
        for claims in cases:
            with self.subTest(claims=claims), tempfile.TemporaryDirectory() as directory:
                token_path, ca_path = self.make_files(directory)
                original = token_path.read_bytes()
                FakeConnection.response = FakeResponse(200, json.dumps({
                    "access_token": jwt(claims),
                    "refresh_token": "rotated-refresh-secret",
                }).encode())
                result, stdout, stderr = self.run_helper(token_path, ca_path)
                self.assertEqual(result, 2)
                self.assertEqual(token_path.read_bytes(), original)
                self.assertNotIn("rotated-refresh-secret", stdout + stderr)

    def test_rejects_noncanonical_or_non_https_token_endpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path, ca_path = self.make_files(directory)
            for url in (
                TOKEN_URL.replace("https://", "http://"),
                TOKEN_URL.replace("browser.phase426b.test", "attacker.example"),
                TOKEN_URL + "?access_token=not-allowed",
            ):
                with self.subTest(url=url):
                    result, _, _ = self.run_helper(token_path, ca_path, url=url)
                    self.assertEqual(result, 2)
            self.assertFalse(FakeConnection.calls)

    def test_rejects_unapproved_or_non_ip_connect_address(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path, ca_path = self.make_files(directory)
            for address in ("attacker.example", "192.168.50.143", "10.0.0.1"):
                with self.subTest(address=address):
                    result, _, _ = self.run_helper(token_path, ca_path, connect_address=address)
                    self.assertEqual(result, 2)
            self.assertFalse(FakeConnection.calls)

    def test_rejects_unprotected_token_file_and_missing_refresh_token(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path, ca_path = self.make_files(directory, mode=0o640)
            result, _, _ = self.run_helper(token_path, ca_path)
            self.assertEqual(result, 2)
            self.assertFalse(FakeConnection.calls)

            token_path.chmod(0o600)
            token_path.write_text(json.dumps({"client_id": CLIENT_ID, "issuer": ISSUER}))
            token_path.chmod(0o600)
            result, _, _ = self.run_helper(token_path, ca_path)
            self.assertEqual(result, 2)
            self.assertFalse(FakeConnection.calls)

            token_path.write_text("[]")
            token_path.chmod(0o600)
            result, _, _ = self.run_helper(token_path, ca_path)
            self.assertEqual(result, 2)
            self.assertFalse(FakeConnection.calls)

    def test_rejects_symlink_token_state(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path, ca_path = self.make_files(directory)
            real_path = Path(directory) / "real-token-state.json"
            token_path.rename(real_path)
            token_path.symlink_to(real_path)
            result, _, _ = self.run_helper(token_path, ca_path)
            self.assertEqual(result, 2)
            self.assertFalse(FakeConnection.calls)


if __name__ == "__main__":
    unittest.main()
