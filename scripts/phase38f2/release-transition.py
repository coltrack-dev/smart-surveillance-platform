#!/usr/bin/env python3
"""Fail-closed preflight for the maintained Compose release transition workflow."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable


SCOPES = {
    "external-gateway": {"external-gateway", "external-edge", "gateway-admin"},
    "gateway-agent": {"gateway-agent", "gateway-admin"},
    "customer-platform": {
        "camera-service", "stream-service", "identity-service", "websocket-service",
        "camera-gateway", "video-ingest-agent", "broadcast-player", "postgres",
        "keycloak", "kafka", "rate-limiter", "mediamtx",
    },
}
MIGRATION_CLASSES = {"proven-backward-compatible", "unverified", "incompatible", "destructive"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
SEMVER = re.compile(
    r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_semver(value: str) -> tuple[tuple[int, int, int], tuple[str, ...] | None]:
    match = SEMVER.fullmatch(value)
    if not match:
        raise ValueError(f"release version is not valid SemVer: {value}")
    prerelease = match.group(4).split(".") if match.group(4) else None
    if prerelease and any(part.isdigit() and len(part) > 1 and part.startswith("0") for part in prerelease):
        raise ValueError(f"release version has a leading-zero numeric prerelease identifier: {value}")
    return tuple(map(int, match.group(1, 2, 3))), tuple(prerelease) if prerelease else None


def compare_semver(left: str, right: str) -> int:
    left_core, left_pre = parse_semver(left)
    right_core, right_pre = parse_semver(right)
    if left_core != right_core:
        return (left_core > right_core) - (left_core < right_core)
    if left_pre is None or right_pre is None:
        if left_pre is None and right_pre is None:
            return 0
        return 1 if left_pre is None else -1
    for left_part, right_part in zip(left_pre, right_pre):
        if left_part == right_part:
            continue
        left_numeric, right_numeric = left_part.isdigit(), right_part.isdigit()
        if left_numeric and right_numeric:
            return (int(left_part) > int(right_part)) - (int(left_part) < int(right_part))
        if left_numeric != right_numeric:
            return -1 if left_numeric else 1
        return (left_part > right_part) - (left_part < right_part)
    return (len(left_pre) > len(right_pre)) - (len(left_pre) < len(right_pre))


def validate_release_order(current_version: str, target_version: str, *, rollback: bool) -> None:
    parse_semver(current_version)
    parse_semver(target_version)
    if not rollback and compare_semver(target_version, current_version) <= 0:
        raise ValueError("upgrade target SemVer must be greater than the active release; use explicit reviewed rollback for an older release")


def read_json(path: Path, label: str) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{label} must be a regular non-symlink file")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError(f"{label} is not valid JSON") from None
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return value


def verify_release_artifacts(manifest_path: Path) -> dict[str, Any]:
    manifest = read_json(manifest_path, "target release manifest")
    directory = manifest_path.parent
    sums_path = directory / "SHA256SUMS"
    if sums_path.is_symlink() or not sums_path.is_file():
        raise ValueError("release SHA256SUMS inventory is missing")
    rows: dict[str, str] = {}
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        digest, sep, name = line.partition("  ")
        if not sep or not HEX64.fullmatch(digest) or Path(name).name != name or name in rows:
            raise ValueError("release SHA256SUMS inventory is malformed")
        rows[name] = digest
    required = {manifest_path.name}
    for name in ("streaming-local-images.env", "streaming-production-images.env"):
        if (directory / name).is_file():
            required.add(name)
    if (directory / "player-build-config.env").is_file():
        required.add("player-build-config.env")
    if set(rows) != required:
        raise ValueError("release SHA256SUMS inventory does not match release metadata")
    for name, digest in rows.items():
        artifact = directory / name
        if artifact.is_symlink() or not artifact.is_file() or sha256(artifact) != digest:
            raise ValueError(f"release artifact checksum mismatch: {name}")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9_.-]+)?", manifest.get("releaseVersion", "")):
        raise ValueError("target release version is invalid")
    if not HEX40.fullmatch(manifest.get("sourceRevision", "")):
        raise ValueError("target release source revision is invalid")
    if not HEX64.fullmatch(manifest.get("databaseMigrationInventorySha256", "")):
        raise ValueError("target release migration inventory fingerprint is invalid")
    images = manifest.get("images")
    third_party = manifest.get("thirdPartyImages", [])
    if not isinstance(images, list) or not isinstance(third_party, list) or not images:
        raise ValueError("target release image inventory is incomplete")
    records = images + third_party
    names: set[str] = set()
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str):
            raise ValueError("target release image record is malformed")
        name = record["name"]
        if name in names:
            raise ValueError("target release image names are duplicated")
        names.add(name)
        image_id = record.get("imageId", "")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
            raise ValueError(f"target image identity is invalid: {name}")
        if not record.get("tag") or record.get("reference") not in (None, record.get("tag")):
            raise ValueError(f"target image reference is invalid: {name}")
    return manifest


def classify_migrations(current_fingerprint: str, target_fingerprint: str,
                        review_path: Path | None, current: dict[str, Any], target: dict[str, Any],
                        rollback: bool) -> str:
    if not HEX64.fullmatch(current_fingerprint) or not HEX64.fullmatch(target_fingerprint):
        raise ValueError("active and target migration inventory fingerprints are required")
    if current_fingerprint == target_fingerprint:
        return "no-schema-change"
    if review_path is None:
        raise ValueError("migration inventory changed; a release-pair-bound compatibility review is required")
    review = read_json(review_path, "migration compatibility review")
    expected = {
        "schemaVersion": 1,
        "fromRelease": current.get("releaseVersion"),
        "fromSourceRevision": current.get("sourceRevision"),
        "fromMigrationInventorySha256": current_fingerprint,
        "toRelease": target.get("releaseVersion"),
        "toSourceRevision": target.get("sourceRevision"),
        "toMigrationInventorySha256": target_fingerprint,
    }
    if any(review.get(key) != value for key, value in expected.items()):
        raise ValueError("migration review does not bind this exact release transition")
    if review.get("classification") not in MIGRATION_CLASSES:
        raise ValueError("migration review classification is missing or invalid")
    if not isinstance(review.get("reviewedBy"), str) or not review["reviewedBy"].strip():
        raise ValueError("migration review owner is missing")
    if not isinstance(review.get("evidence"), list) or not review["evidence"] or not all(isinstance(item, str) and item.strip() for item in review["evidence"]):
        raise ValueError("migration review evidence is missing")
    try:
        datetime.fromisoformat(str(review.get("reviewedAt", "")).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("migration review timestamp is invalid") from None
    classification = review["classification"]
    if classification != "proven-backward-compatible":
        raise ValueError(f"migration transition blocked by classification: {classification}")
    if review.get("forwardCompatible") is not True:
        raise ValueError("migration review does not approve target binaries on the migrated schema")
    if rollback and review.get("rollbackCompatible") is not True:
        raise ValueError("rollback is blocked: previous binaries are not proven compatible with the target schema")
    return classification


def validate_peer_compatibility(contract_path: Path | None, scope: str,
                                active_pair: dict[str, str], target_pair: dict[str, str]) -> None:
    if scope not in {"external-gateway", "gateway-agent"}:
        return
    if contract_path is None:
        if active_pair == target_pair:
            return
        raise ValueError("Gateway/Agent version pair changes require an accepted exact-pair compatibility contract")
    contract = read_json(contract_path, "Gateway/Agent compatibility contract")
    pairs = contract.get("acceptedPairs")
    evidence = contract.get("evidence")
    if not isinstance(evidence, list) or not evidence or not all(isinstance(item, str) and item.strip() for item in evidence):
        raise ValueError("Gateway/Agent compatibility contract lacks acceptance evidence")
    gateway_version, agent_version = target_pair.get("gateway"), target_pair.get("agent")
    if not isinstance(pairs, list) or not any(
        isinstance(item, dict)
        and item.get("gateway") == gateway_version
        and item.get("agent") == agent_version
        for item in pairs
    ):
        raise ValueError("target Gateway/Agent versions are not an accepted compatibility pair")


def validate_rollback_review(review_path: Path | None, current: dict[str, Any], target: dict[str, Any]) -> None:
    if review_path is None:
        raise ValueError("rollback requires a release-pair-bound application/state compatibility review")
    review = read_json(review_path, "rollback compatibility review")
    expected = {
        "schemaVersion": 1,
        "fromRelease": current.get("releaseVersion"),
        "fromSourceRevision": current.get("sourceRevision"),
        "toRelease": target.get("releaseVersion"),
        "toSourceRevision": target.get("sourceRevision"),
    }
    if any(review.get(key) != value for key, value in expected.items()):
        raise ValueError("rollback review does not bind this exact release transition")
    if review.get("stateCompatible") is not True:
        raise ValueError("rollback review does not prove application and persisted-state compatibility")
    if not isinstance(review.get("reviewedBy"), str) or not review["reviewedBy"].strip():
        raise ValueError("rollback review owner is missing")
    if not isinstance(review.get("evidence"), list) or not review["evidence"] or not all(isinstance(item, str) and item.strip() for item in review["evidence"]):
        raise ValueError("rollback review evidence is missing")
    try:
        datetime.fromisoformat(str(review.get("reviewedAt", "")).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("rollback review timestamp is invalid") from None


def inspect_local_images(manifest: dict[str, Any], scope: str,
                         runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> list[str]:
    required = SCOPES[scope]
    records = manifest.get("images", []) + manifest.get("thirdPartyImages", [])
    missing: list[str] = []
    for record in records:
        if record.get("name") not in required:
            continue
        result = runner(["docker", "image", "inspect", "--format", "{{json .}}", record["tag"]],
                        capture_output=True, text=True, check=False)
        try:
            image = json.loads(result.stdout) if not result.returncode else {}
        except json.JSONDecodeError:
            image = {}
        valid = not result.returncode and image.get("Id") == record["imageId"]
        if valid and record in manifest.get("images", []):
            labels = ((image.get("Config") or {}).get("Labels") or {})
            valid = labels.get("org.opencontainers.image.revision") == manifest.get("sourceRevision")
        if not valid:
            missing.append(record["name"])
    if missing:
        raise ValueError("required target image missing or mismatched: " + ", ".join(sorted(missing)))
    return sorted(required)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=sorted(SCOPES), required=True)
    parser.add_argument("--target-manifest", type=Path, required=True)
    parser.add_argument("--current-status", type=Path, required=True)
    parser.add_argument("--known-good-history", type=Path)
    parser.add_argument("--migration-review", type=Path)
    parser.add_argument("--rollback-review", type=Path)
    parser.add_argument("--gateway-agent-contract", type=Path)
    parser.add_argument("--active-gateway-version")
    parser.add_argument("--active-agent-version")
    parser.add_argument("--target-gateway-version")
    parser.add_argument("--target-agent-version")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--check-images", action="store_true")
    args = parser.parse_args()
    try:
        target = verify_release_artifacts(args.target_manifest)
        current = read_json(args.current_status, "current deployment status")
        required_current = ("releaseVersion", "sourceRevision")
        if any(not isinstance(current.get(key), str) for key in required_current):
            raise ValueError("current status lacks complete release and migration identity; refresh status through the supported installer")
        same_release = (current["releaseVersion"] == target["releaseVersion"]
                        and current["sourceRevision"] == target["sourceRevision"])
        validate_release_order(current["releaseVersion"], target["releaseVersion"], rollback=args.rollback)
        if not same_release and not args.rollback and compare_semver(target["releaseVersion"], current["releaseVersion"]) == 0:
            raise ValueError("a different source revision cannot reuse the active release SemVer")
        if args.rollback:
            if args.known_good_history is None:
                raise ValueError("rollback requires the preserved known-good release history")
            history = read_json(args.known_good_history, "known-good release history")
            entries = history.get("releases")
            if not isinstance(entries, list) or not any(
                isinstance(item, dict)
                and item.get("releaseVersion") == target["releaseVersion"]
                and item.get("sourceRevision") == target["sourceRevision"]
                and item.get("manifestSha256") == sha256(args.target_manifest)
                and item.get("knownGood") is True for item in entries
            ):
                raise ValueError("rollback target is not present in preserved known-good release history")
            validate_rollback_review(args.rollback_review, current, target)
        current_migrations = current.get("databaseMigrationInventorySha256")
        if not current_migrations and same_release:
            current_migrations = target.get("databaseMigrationInventorySha256")
        classification = (classify_migrations(
            current_migrations or "", target["databaseMigrationInventorySha256"],
            args.migration_review, current, target, args.rollback)
            if args.scope == "customer-platform" else "not-applicable")
        pair = dict(current.get("gatewayAgentVersions", {}))
        if args.active_gateway_version:
            pair["gateway"] = args.active_gateway_version
        if args.active_agent_version:
            pair["agent"] = args.active_agent_version
        if args.scope in {"external-gateway", "gateway-agent"} and not pair and same_release:
            pair = {"gateway": current["releaseVersion"], "agent": current["releaseVersion"]}
        target_pair = dict(target.get("gatewayAgentVersions", pair))
        if args.scope == "external-gateway":
            target_pair.setdefault("gateway", args.target_gateway_version or target["releaseVersion"])
            target_pair.setdefault("agent", args.target_agent_version or pair.get("agent", ""))
        elif args.scope == "gateway-agent":
            target_pair.setdefault("gateway", args.target_gateway_version or pair.get("gateway", ""))
            target_pair.setdefault("agent", args.target_agent_version or target["releaseVersion"])
        if args.target_gateway_version:
            target_pair["gateway"] = args.target_gateway_version
        if args.target_agent_version:
            target_pair["agent"] = args.target_agent_version
        if not isinstance(pair, dict) or not isinstance(target_pair, dict):
            raise ValueError("Gateway/Agent compatibility identity is malformed")
        if args.scope in {"external-gateway", "gateway-agent"} and (
            not pair.get("gateway") or not pair.get("agent")
            or not target_pair.get("gateway") or not target_pair.get("agent")
        ):
            raise ValueError("Gateway/Agent scope transitions require explicit active and target versions")
        validate_peer_compatibility(args.gateway_agent_contract, args.scope, pair, target_pair)
        required_images = sorted(SCOPES[args.scope])
        if args.check_images:
            inspect_local_images(target, args.scope)
        print(json.dumps({
            "result": "PASS",
            "scope": args.scope,
            "transition": "same-release-no-op" if same_release else ("rollback" if args.rollback else "upgrade"),
            "from": {"releaseVersion": current["releaseVersion"], "sourceRevision": current["sourceRevision"]},
            "to": {"releaseVersion": target["releaseVersion"], "sourceRevision": target["sourceRevision"]},
            "migrationClassification": classification,
            "requiredImageNames": required_images,
            "localImagesVerified": args.check_images,
            "preservePriorRelease": True,
        }, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f"release transition preflight failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
