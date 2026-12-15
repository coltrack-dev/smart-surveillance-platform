#!/usr/bin/env python3
"""Atomic per-scope state for the maintained Compose release workflows."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCOPES = {"external-gateway", "gateway-agent", "customer-platform"}
TRANSITIONS = {
    "prepared": {"configured", "failed"},
    "configured": {"replaced", "failed"},
    "replaced": {"accepted", "failed"},
    "accepted": set(),
    "failed": set(),
    "recovering": {"configured"},
}
RELEASE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9_.-]+)?$")
REVISION = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_state(path: Path, label: str) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{label} is missing or is not a regular file")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError(f"{label} is invalid JSON") from None
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


@contextmanager
def scope_lock(scope_dir: Path):
    scope_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(scope_dir, 0o700)
    lock_path = scope_dir / ".transition.lock"
    if lock_path.is_symlink():
        raise ValueError("transition lock cannot be a symlink")
    with lock_path.open("a+") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def scope_paths(root: Path, scope: str) -> tuple[Path, Path, Path]:
    if scope not in SCOPES:
        raise ValueError("unknown release scope")
    scope_dir = root / scope
    return scope_dir, scope_dir / "status.json", scope_dir / "pending.json"


def validate_release(release: dict[str, Any]) -> None:
    if not RELEASE.fullmatch(str(release.get("releaseVersion", ""))):
        raise ValueError("release version is invalid")
    if not REVISION.fullmatch(str(release.get("sourceRevision", ""))):
        raise ValueError("release source revision is invalid")
    if not SHA256.fullmatch(str(release.get("manifestSha256", ""))):
        raise ValueError("manifest SHA-256 is invalid")


def release_from_manifest(path: Path, scope: str) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("release manifest is missing or unsafe")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    records = manifest.get("images", []) + manifest.get("thirdPartyImages", [])
    wanted = {
        "external-gateway": {"external-gateway", "external-edge", "gateway-admin"},
        "gateway-agent": {"gateway-agent", "gateway-admin"},
        "customer-platform": SCOPES,
    }[scope]
    selected = {item["name"]: item["imageId"] for item in records if item.get("name") in wanted}
    release = {
        "releaseVersion": manifest.get("releaseVersion"),
        "sourceRevision": manifest.get("sourceRevision"),
        "manifestSha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "databaseMigrationInventorySha256": manifest.get("databaseMigrationInventorySha256"),
        "imageIds": selected,
    }
    validate_release(release)
    if set(selected) != wanted:
        raise ValueError("release manifest lacks the complete image set required by this scope")
    return release


def adopt(root: Path, scope: str, observed: dict[str, Any], acceptance: list[str]) -> dict[str, Any]:
    scope_dir, status_path, pending_path = scope_paths(root, scope)
    validate_release(observed)
    if not acceptance or any(not isinstance(item, str) or not item.strip() for item in acceptance):
        raise ValueError("scope acceptance evidence is required before adopting a release")
    with scope_lock(scope_dir):
        if pending_path.exists():
            raise ValueError("cannot adopt a scope with a pending transition")
        if status_path.exists():
            existing = read_state(status_path, "scope status")
            if (existing.get("releaseVersion"), existing.get("sourceRevision"), existing.get("manifestSha256")) == (
                observed["releaseVersion"], observed["sourceRevision"], observed["manifestSha256"]
            ):
                return {"result": "NOOP", "scope": scope, "releaseVersion": observed["releaseVersion"]}
            raise ValueError("scope already has a different current release")
        now = datetime.now(timezone.utc).isoformat()
        status = {**observed, "scope": scope, "knownGood": True, "acceptedAt": now,
                  "acceptanceEvidence": acceptance}
        atomic_json(status_path, status)
        history_path = scope_dir / "known-good.json"
        atomic_json(history_path, {"schemaVersion": 1, "releases": [status]})
        return {"result": "ADOPTED", "scope": scope, "releaseVersion": observed["releaseVersion"]}


def begin(root: Path, scope: str, target: dict[str, Any], expected_current: dict[str, Any] | None = None, recover: bool = False) -> dict[str, Any]:
    scope_dir, status_path, pending_path = scope_paths(root, scope)
    validate_release(target)
    with scope_lock(scope_dir):
        current = read_state(status_path, "scope status")
        if expected_current is not None and (current.get("releaseVersion"), current.get("sourceRevision"), current.get("manifestSha256")) != (
            expected_current.get("releaseVersion"), expected_current.get("sourceRevision"), expected_current.get("manifestSha256")
        ):
            raise ValueError("active scope identity changed since preflight")
        if pending_path.exists():
            pending = read_state(pending_path, "pending journal")
            previous = pending.get("from", {})
            if pending.get("phase") == "recovering" and all(
                previous.get(key) == target.get(key)
                for key in ("releaseVersion", "sourceRevision", "manifestSha256")
            ):
                return {"result": "RECOVERY_RESTORE", "scope": scope, "phase": "recovering"}
        if (current.get("releaseVersion"), current.get("sourceRevision"), current.get("manifestSha256")) == (
            target.get("releaseVersion"), target.get("sourceRevision"), target.get("manifestSha256")
        ):
            if pending_path.exists():
                pending = read_state(pending_path, "pending journal")
                if not recover or pending.get("target") != target:
                    raise ValueError("same-release invocation cannot bypass an interrupted transition")
                return {"result": "RECOVERY", "scope": scope, "phase": pending.get("phase")}
            return {"result": "NOOP", "scope": scope, "releaseVersion": target["releaseVersion"]}
        if pending_path.exists():
            pending = read_state(pending_path, "pending journal")
            if not recover or pending.get("target") != target:
                raise ValueError("another transition is pending for this scope")
            if pending.get("phase") in {"failed", "recovering", "recovered"}:
                raise ValueError("failed transition requires reviewed previous-release recovery, not target replay")
            return {"result": "RECOVERY", "scope": scope, "phase": pending.get("phase")}
        known_good_path = scope_dir / "known-good.json"
        history = read_state(known_good_path, "known-good history")
        if not any(item.get("releaseVersion") == current.get("releaseVersion")
                   and item.get("sourceRevision") == current.get("sourceRevision")
                   and item.get("manifestSha256") == current.get("manifestSha256")
                   and item.get("knownGood") is True for item in history.get("releases", [])):
            raise ValueError("active release is not present in the scope known-good history")
        pending = {
            "schemaVersion": 1, "scope": scope, "from": current, "target": target,
            "phase": "prepared", "startedAt": datetime.now(timezone.utc).isoformat(),
            "diagnostic": None,
        }
        atomic_json(pending_path, pending)
        return {"result": "STARTED", "scope": scope, "phase": "prepared"}


def advance(root: Path, scope: str, phase: str, diagnostic: str | None = None) -> dict[str, Any]:
    scope_dir, _, pending_path = scope_paths(root, scope)
    if phase not in TRANSITIONS:
        raise ValueError("unknown transition phase")
    with scope_lock(scope_dir):
        pending = read_state(pending_path, "pending journal")
        current_phase = pending.get("phase")
        if phase == current_phase:
            return {"result": "NOOP", "scope": scope, "phase": phase}
        if phase not in TRANSITIONS.get(current_phase, set()):
            raise ValueError("invalid transition phase change")
        pending["phase"] = phase
        if phase == "failed":
            if diagnostic not in {"invalid-config", "startup-failure", "readiness-timeout", "tls-failure", "tunnel-auth-failure", "interrupted"}:
                raise ValueError("failure diagnostic must use a bounded fixed category")
            pending["diagnostic"] = diagnostic
        atomic_json(pending_path, pending)
        return {"result": "UPDATED", "scope": scope, "phase": phase}


def commit(root: Path, scope: str, acceptance: list[str]) -> dict[str, Any]:
    scope_dir, status_path, pending_path = scope_paths(root, scope)
    if not acceptance or any(not isinstance(item, str) or not item.strip() for item in acceptance):
        raise ValueError("scope acceptance gates are required")
    with scope_lock(scope_dir):
        pending = read_state(pending_path, "pending journal")
        if pending.get("phase") != "accepted":
            raise ValueError("cannot commit before replacement and acceptance")
        target, current = pending["target"], pending["from"]
        status = {**target, "scope": scope, "knownGood": True,
                  "acceptedAt": datetime.now(timezone.utc).isoformat(),
                  "acceptanceEvidence": acceptance}
        history_path = scope_dir / "known-good.json"
        history = read_state(history_path, "known-good history")
        releases = history.get("releases", [])
        if not any(item.get("releaseVersion") == current.get("releaseVersion")
                   and item.get("sourceRevision") == current.get("sourceRevision")
                   and item.get("manifestSha256") == current.get("manifestSha256") for item in releases):
            releases.append(current)
        releases = [item for item in releases if not (
            item.get("releaseVersion") == target["releaseVersion"]
            and item.get("sourceRevision") == target["sourceRevision"]
        )]
        releases.append(status)
        # Status/history are durable before the journal is removed. Repeating commit
        # after a crash is idempotent and cannot mark an unaccepted target successful.
        atomic_json(status_path, status)
        atomic_json(history_path, {"schemaVersion": 1, "releases": releases})
        pending_path.unlink()
        return {"result": "COMMITTED", "scope": scope, "releaseVersion": target["releaseVersion"]}


def authorize_recovery(root: Path, scope: str, rollback_review: dict[str, Any] | None) -> dict[str, Any]:
    scope_dir, _, pending_path = scope_paths(root, scope)
    with scope_lock(scope_dir):
        pending = read_state(pending_path, "pending journal")
        if pending.get("phase") not in {"prepared", "configured", "replaced", "failed"}:
            raise ValueError("only a pending or failed transition can be recovered")
        previous = pending["from"]
        target = pending["target"]
        if rollback_review is None or rollback_review.get("stateCompatible") is not True:
            raise ValueError("automatic recovery is blocked without proven state compatibility")
        if (rollback_review.get("fromRelease"), rollback_review.get("fromSourceRevision"),
            rollback_review.get("fromManifestSha256"), rollback_review.get("toRelease"),
            rollback_review.get("toSourceRevision"), rollback_review.get("toManifestSha256")) != (
            target.get("releaseVersion"), target.get("sourceRevision"), target.get("manifestSha256"),
            previous.get("releaseVersion"), previous.get("sourceRevision"), previous.get("manifestSha256")
        ):
            raise ValueError("recovery review does not bind the pending target and known-good source")
        if (not isinstance(rollback_review.get("reviewedBy"), str)
                or not rollback_review["reviewedBy"].strip()
                or not isinstance(rollback_review.get("evidence"), list)
                or not rollback_review["evidence"]):
            raise ValueError("recovery compatibility evidence is incomplete")
        try:
            datetime.fromisoformat(str(rollback_review.get("reviewedAt", "")).replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("recovery review timestamp is invalid") from None
        history = read_state(scope_dir / "known-good.json", "known-good history")
        if not any(item.get("releaseVersion") == previous.get("releaseVersion")
                   and item.get("sourceRevision") == previous.get("sourceRevision")
                   and item.get("manifestSha256") == previous.get("manifestSha256")
                   and item.get("knownGood") is True for item in history.get("releases", [])):
            raise ValueError("recovery source is no longer a known-good release")
        pending["phase"] = "recovering"
        pending["recoveryStartedAt"] = datetime.now(timezone.utc).isoformat()
        atomic_json(pending_path, pending)
        return {"result": "RESTORE_AUTHORIZED", "scope": scope, "release": previous}


def recovery_commit(root: Path, scope: str, acceptance: list[str]) -> dict[str, Any]:
    scope_dir, status_path, pending_path = scope_paths(root, scope)
    if not acceptance:
        raise ValueError("restored component acceptance gates are required")
    with scope_lock(scope_dir):
        pending = read_state(pending_path, "pending journal")
        if pending.get("phase") != "accepted" or not pending.get("recoveryStartedAt"):
            raise ValueError("recovery was not explicitly authorized")
        restored = {**pending["from"], "scope": scope, "knownGood": True,
                    "acceptedAt": datetime.now(timezone.utc).isoformat(),
                    "acceptanceEvidence": acceptance}
        atomic_json(status_path, restored)
        pending["phase"] = "recovered"
        pending["recoveredAt"] = datetime.now(timezone.utc).isoformat()
        pending["recoveryAcceptance"] = acceptance
        atomic_json(pending_path, pending)
        # Keep recovered journal as diagnostics until an explicit acknowledge.
        return {"result": "RECOVERED", "scope": scope, "releaseVersion": restored["releaseVersion"]}


def acknowledge_recovery(root: Path, scope: str) -> dict[str, Any]:
    scope_dir, _, pending_path = scope_paths(root, scope)
    with scope_lock(scope_dir):
        pending = read_state(pending_path, "pending journal")
        if pending.get("phase") != "recovered":
            raise ValueError("only a verified recovery journal can be acknowledged")
        pending_path.unlink()
        return {"result": "ACKNOWLEDGED", "scope": scope}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["adopt", "begin", "advance", "commit", "authorize-recovery", "recovery-commit", "ack-recovery"])
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--scope", choices=sorted(SCOPES), required=True)
    parser.add_argument("--json-file", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--accept", action="append", default=[])
    parser.add_argument("--phase", choices=sorted(TRANSITIONS))
    parser.add_argument("--diagnostic", choices=["invalid-config", "startup-failure", "readiness-timeout", "tls-failure", "tunnel-auth-failure", "interrupted"])
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    try:
        value = read_state(args.json_file, "input state") if args.json_file else {}
        manifest_release = release_from_manifest(args.manifest, args.scope) if args.manifest else None
        if args.action == "adopt":
            output = adopt(args.state_root, args.scope, manifest_release or value, args.accept)
        elif args.action == "begin":
            target = manifest_release or value["target"]
            current = value.get("current")
            output = begin(args.state_root, args.scope, target, current, args.recover)
        elif args.action == "advance":
            if not args.phase:
                raise ValueError("--phase is required")
            output = advance(args.state_root, args.scope, args.phase, args.diagnostic)
        elif args.action == "commit":
            output = commit(args.state_root, args.scope, args.accept)
        elif args.action == "authorize-recovery":
            output = authorize_recovery(args.state_root, args.scope, value)
        elif args.action == "recovery-commit":
            output = recovery_commit(args.state_root, args.scope, args.accept)
        else:
            output = acknowledge_recovery(args.state_root, args.scope)
        print(json.dumps(output, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"release lifecycle rejected operation: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
