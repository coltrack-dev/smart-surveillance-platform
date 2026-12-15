#!/usr/bin/env python3
"""Evaluate Agent tunnel acceptance from live probe and routing evidence."""

from __future__ import annotations

import argparse
import json


def evaluate(*, replaced: bool, fresh_publication: bool, http_status: int,
             expected_installation: str, routed_installation: str,
             response_body: bytes) -> dict[str, object]:
    if replaced and not fresh_publication:
        raise ValueError("replacement has no fresh authenticated tunnel publication")
    if http_status != 200:
        raise ValueError("live tunneled request did not return HTTP 200")
    if not expected_installation or routed_installation != expected_installation:
        raise ValueError("Edge route does not select the expected installation")
    body = response_body.lower()
    if b"<!doctype html" not in body:
        raise ValueError("tunneled response does not match the customer frontend upstream")
    if b"smart surveillance platform" not in body or b'id="app"' not in body:
        raise ValueError("tunneled response lacks the Smart Surveillance Platform frontend markers")
    return {"accepted": True, "tunnelEvidence": "fresh-publication" if replaced else "live-request"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--replaced", action="store_true")
    parser.add_argument("--fresh-publication", action="store_true")
    parser.add_argument("--http-status", type=int, required=True)
    parser.add_argument("--expected-installation", required=True)
    parser.add_argument("--routed-installation", required=True)
    parser.add_argument("--response-file", required=True)
    args = parser.parse_args()
    try:
        result = evaluate(
            replaced=args.replaced, fresh_publication=args.fresh_publication,
            http_status=args.http_status, expected_installation=args.expected_installation,
            routed_installation=args.routed_installation,
            response_body=open(args.response_file, "rb").read(),
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
