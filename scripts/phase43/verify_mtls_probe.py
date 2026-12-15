#!/usr/bin/env python3
"""Require explicit TLS client-certificate rejection from an OpenSSL probe."""

from __future__ import annotations

import json
import re
import sys
from typing import Any


VERIFIED_SERVER_MARKERS = (
    re.compile(r"\bverify return:1\b", re.IGNORECASE),
    re.compile(r"\bverification:\s*ok\b", re.IGNORECASE),
    re.compile(r"\bverify return code:\s*0\s*\(ok\)", re.IGNORECASE),
)

CLIENT_CERTIFICATE_ALERT_MARKERS = (
    re.compile(r"\btlsv(?:1\.?)?13 alert certificate required\b", re.IGNORECASE),
    re.compile(r"\bssl alert number\s+116\b", re.IGNORECASE),
    re.compile(r"\bAlert(?:\s*\[[^\]]+\])?,\s*fatal\s+certificate_required\b", re.IGNORECASE),
)

SERVER_VERIFICATION_FAILURE_MARKERS = (
    re.compile(r"\bcertificate verify failed\b", re.IGNORECASE),
    re.compile(r"\bhostname mismatch\b", re.IGNORECASE),
    re.compile(r"\bverify error\b", re.IGNORECASE),
    re.compile(r"\bunable to get local issuer certificate\b", re.IGNORECASE),
)


class ProbeRejected(ValueError):
    """The probe result does not prove required client-certificate rejection."""


def validate_probe_result(result: dict[str, Any]) -> None:
    """Accept only a verified server followed by an explicit TLS cert-required alert."""
    return_code = result.get("rc")
    if not isinstance(return_code, int) or isinstance(return_code, bool):
        raise ProbeRejected("OpenSSL probe has no integer return code")
    if return_code == 0:
        raise ProbeRejected("OpenSSL completed without rejecting the client")

    transcript = "\n".join(
        value for value in (result.get("stdout", ""), result.get("stderr", ""))
        if isinstance(value, str)
    )
    if any(marker.search(transcript) for marker in SERVER_VERIFICATION_FAILURE_MARKERS):
        raise ProbeRejected("OpenSSL could not verify the Gateway server certificate and hostname")
    if not any(marker.search(transcript) for marker in VERIFIED_SERVER_MARKERS):
        raise ProbeRejected("OpenSSL did not confirm successful server certificate verification")
    if not any(marker.search(transcript) for marker in CLIENT_CERTIFICATE_ALERT_MARKERS):
        raise ProbeRejected("OpenSSL did not report the TLS certificate-required alert")


def main() -> int:
    try:
        result = json.load(sys.stdin)
        if not isinstance(result, dict):
            raise ProbeRejected("OpenSSL probe input must be a JSON object")
        validate_probe_result(result)
    except (json.JSONDecodeError, ProbeRejected) as error:
        print(f"mTLS probe rejected: {error}", file=sys.stderr)
        return 1
    print("mTLS probe confirmed: verified server returned TLS certificate-required alert")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
