#!/usr/bin/env python3
"""Classify a customer deployment before admitting it past backup policy."""

import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any


BACKUP_OPERATIONS = {
    "same-release-reconfiguration-or-repair",
    "upgrade",
    "rollback",
    "database-migration",
    "interrupted-deployment-recovery",
    "uncertain",
}


def classify(evidence: dict[str, Any]) -> dict[str, Any]:
    """Return a fail-closed operation and whether a fresh backup is required.

    A same-release no-op is admitted only when release, manifest, configuration,
    migration, image and live Compose evidence is present and agrees exactly.
    """
    if not isinstance(evidence, dict):
        return result("uncertain", "evidence is not an object")

    status = evidence.get("status")
    target = evidence.get("target")
    pending = evidence.get("pending")
    project_present = evidence.get("projectPresent")
    rollback = evidence.get("rollback") is True
    recover = evidence.get("recover") is True

    if pending is not True and pending is not False:
        return result("uncertain", "pending journal state was not inspected", backup=True)

    if pending is True:
        if not recover or not isinstance(target, dict):
            return result("interrupted-deployment-recovery", "pending journal requires explicit recovery", backup=True)
        journal = evidence.get("pendingJournal")
        if not isinstance(journal, dict) or not exact_release(journal, target):
            return result("uncertain", "pending journal does not bind the exact target", backup=True)
        first_install_journal = (
            journal.get("fromRelease") == "none"
            and journal.get("fromSourceRevision") == "none"
        )
        first_install_status = status is None or (
            exact_release(status, target)
            and status.get("knownGood") is False
            and status.get("playbackSmoke") == "PENDING"
        )
        retrying_unaccepted_first_install = (
            exact_release(status, target)
            and status.get("knownGood") is False
            and status.get("playbackSmoke") == "PENDING"
            and journal.get("fromRelease") == target.get("releaseVersion")
            and journal.get("fromSourceRevision") == target.get("sourceRevision")
        )
        if (first_install_journal and first_install_status) or retrying_unaccepted_first_install:
            return result("interrupted-first-install-recovery",
                          "exact pending first install has no prior release to back up", backup=False)
        return result("interrupted-deployment-recovery", "exact pending release recovery", backup=True)

    if project_present is False and status is None and pending is False:
        if rollback or recover:
            return result("uncertain", "fresh installation conflicts with recovery or rollback flags", backup=True)
        return result("fresh-install", "no project containers, release status, or pending journal", backup=False)

    if not isinstance(status, dict) or not isinstance(target, dict) or project_present is not True:
        return result("uncertain", "existing deployment evidence is incomplete", backup=True)

    if rollback:
        return result("rollback", "rollback is always backup-gated", backup=True)

    if recover:
        return result("uncertain", "recovery requested without an exact pending journal", backup=True)

    if not exact_release(status, target):
        operations = ["upgrade"]
        current_migrations = status.get("databaseMigrationInventorySha256")
        target_migrations = target.get("databaseMigrationInventorySha256")
        if not valid_digest(current_migrations) or not valid_digest(target_migrations):
            return result("uncertain", "release transition migration identity is incomplete", backup=True)
        if current_migrations != target_migrations:
            operations.append("database-migration")
        primary = "database-migration" if "database-migration" in operations else "upgrade"
        return result(primary, "release identity changes", backup=True, operations=operations)

    current_migrations = status.get("databaseMigrationInventorySha256")
    target_migrations = target.get("databaseMigrationInventorySha256")
    if not valid_digest(current_migrations) or not valid_digest(target_migrations):
        return result("uncertain", "migration state is not positively recorded", backup=True)
    if current_migrations != target_migrations:
        return result("database-migration", "database migration inventory differs", backup=True)
    if status.get("databaseMigrationState") != "verified":
        return result("uncertain", "applied database migration state is not positively verified", backup=True)
    stored_migration_state = status.get("databaseMigrationStateSnapshot")
    live_migration_state = evidence.get("databaseMigrationStateSnapshot")
    if not valid_migration_snapshot(stored_migration_state) or not valid_migration_snapshot(live_migration_state):
        return result("uncertain", "live database migration history is not positively recorded", backup=True)
    if stored_migration_state != live_migration_state:
        return result("database-migration", "live database migration history differs from accepted status", backup=True)

    target_manifest_sha = evidence.get("targetManifestSha256")
    installed_manifest_sha = evidence.get("installedManifestSha256")
    config_fingerprint = evidence.get("configurationFingerprint")
    target_images = manifest_images(target)
    runtime_images, runtime_compose_hashes, healthy = parse_running_containers(
        evidence.get("runtimeContainerInspection")
    )
    target_compose_hashes = parse_compose_hashes(evidence.get("targetComposeHashesRaw"))
    if (
        not valid_digest(target_manifest_sha)
        or not valid_digest(installed_manifest_sha)
        or not valid_digest(config_fingerprint)
        or not valid_digest(status.get("manifestSha256"))
        or not valid_digest(status.get("deploymentConfigurationSha256"))
        or not isinstance(evidence.get("manifestArtifactsVerified"), bool)
        or runtime_images is None
        or target_images is None
        or runtime_compose_hashes is None
        or target_compose_hashes is None
    ):
        return result("uncertain", "same-release verification evidence is incomplete", backup=True)
    exact_checks = (
        target_manifest_sha == installed_manifest_sha == status.get("manifestSha256")
        and evidence.get("manifestArtifactsVerified") is True
        and config_fingerprint == status.get("deploymentConfigurationSha256")
        and runtime_images == target_images
        and runtime_compose_hashes == target_compose_hashes
        and status.get("databaseMigrationInventorySha256") == target_migrations
        and status.get("databaseMigrationState") == "verified"
        and healthy
        and status.get("playbackSmoke") == "PASS"
        and status.get("knownGood") is True
    )
    if exact_checks:
        return result("verified-same-release-no-op", "all immutable and live-state fingerprints match", backup=False)

    checks = (
        target_manifest_sha == installed_manifest_sha == status.get("manifestSha256"),
        evidence.get("manifestArtifactsVerified") is True,
        config_fingerprint == status.get("deploymentConfigurationSha256"),
        runtime_images == target_images,
        runtime_compose_hashes == target_compose_hashes,
        healthy,
    )
    if any(check is False for check in checks):
        return result("same-release-reconfiguration-or-repair", "same release has verified drift", backup=True)

    return result("uncertain", "same-release no-op evidence is incomplete", backup=True)


def exact_release(record: Any, target: Any) -> bool:
    return (
        isinstance(record, dict)
        and isinstance(target, dict)
        and record.get("releaseVersion") == target.get("releaseVersion")
        and record.get("sourceRevision") == target.get("sourceRevision")
        and isinstance(record.get("releaseVersion"), str)
        and isinstance(record.get("sourceRevision"), str)
    )


def valid_digest(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def manifest_images(target: Any) -> dict[str, str] | None:
    if not isinstance(target, dict):
        return None
    app_services = {
        "camera-service": "camera-service",
        "stream-service": "stream-service",
        "identity-service": "identity-service",
        "websocket-service": "websocket-service",
        "camera-gateway": "camera-gateway",
        "video-ingest-agent": "video-ingest-agent",
        "broadcast-player": "broadcast-player",
    }
    third_party_services = {
        "postgres": ("streaming-postgres", "keycloak-postgres"),
        "keycloak": ("keycloak",),
        "kafka": ("kafka",),
        "rate-limiter": ("playback-rate-limiter",),
        "mediamtx": ("mediamtx",),
    }
    images: dict[str, str] = {}
    records = target.get("images")
    dependencies = target.get("thirdPartyImages")
    if not isinstance(records, list) or not isinstance(dependencies, list):
        return None
    by_name = {item.get("name"): item for item in records + dependencies if isinstance(item, dict)}
    for name, service in app_services.items():
        item = by_name.get(name)
        if not isinstance(item, dict) or not valid_image_id(item.get("imageId")):
            return None
        images[service] = item["imageId"]
    for name, services in third_party_services.items():
        item = by_name.get(name)
        if not isinstance(item, dict) or not valid_image_id(item.get("imageId")):
            return None
        for service in services:
            images[service] = item["imageId"]
    return images


def valid_image_id(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("sha256:") and valid_digest(value[7:])


def valid_migration_snapshot(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != {"identity", "camera", "stream"}:
        return False
    for service_rows in value.values():
        if not isinstance(service_rows, list) or not service_rows:
            return False
        for row in service_rows:
            if (
                not isinstance(row, list)
                or len(row) != 3
                or not isinstance(row[0], str)
                or not row[0]
                or (row[1] is not None and not isinstance(row[1], int))
                or row[2] is not True
            ):
                return False
    return True


def parse_running_containers(raw: Any) -> tuple[dict[str, str] | None, dict[str, str] | None, bool]:
    if not isinstance(raw, str) or not raw.strip():
        return None, None, False
    images: dict[str, str] = {}
    hashes: dict[str, str] = {}
    healthy = True
    try:
        for line in raw.splitlines():
            service, image_id, config_hash, state, health = line.split("|", 4)
            if not service or service in images or not valid_image_id(image_id):
                return None, None, False
            if not config_hash or state != "running" or health not in {"healthy", "none"}:
                healthy = False
            images[service] = image_id
            hashes[service] = config_hash
    except ValueError:
        return None, None, False
    return images, hashes, healthy


def parse_compose_hashes(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    hashes: dict[str, str] = {}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) != 2 or parts[0] in hashes:
            return None
        hashes[parts[0]] = parts[1]
    return hashes or None


def result(operation: str, reason: str, *, backup: bool | None = None,
           operations: list[str] | None = None) -> dict[str, Any]:
    requires_backup = operation in BACKUP_OPERATIONS if backup is None else backup
    return {
        "operation": operation,
        "operations": operations or [operation],
        "backupRequired": requires_backup,
        "reason": reason,
    }


def configuration_fingerprint(paths: list[str]) -> str:
    """Hash protected deployment inputs without emitting paths or contents."""
    entries: dict[str, str] = {}
    pending = list(paths)
    for raw_path in paths:
        path = Path(raw_path)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink():
            raise ValueError("configuration input is not a regular non-symlink file")
        content = path.read_bytes()
        entries[str(path.resolve())] = file_fingerprint(content, info)
        if path.name.endswith(".env"):
            for line in content.decode("utf-8").splitlines():
                value = line.strip()
                if not value or value.startswith("#"):
                    continue
                key, separator, item = value.partition("=")
                if separator and key.endswith("_FILE") and item:
                    referenced = Path(item)
                    if not referenced.is_absolute():
                        raise ValueError("referenced configuration file path is not absolute")
                    if str(referenced) not in pending:
                        pending.append(str(referenced))
    for raw_path in pending[len(paths):]:
        path = Path(raw_path)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink():
            raise ValueError("referenced configuration input is not a regular non-symlink file")
        entries[str(path.resolve())] = file_fingerprint(path.read_bytes(), info)
    payload = "".join(f"{path}\0{digest}\n" for path, digest in sorted(entries.items()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def file_fingerprint(content: bytes, info: os.stat_result) -> str:
    metadata = f"{stat.S_IMODE(info.st_mode):04o}:{info.st_uid}:{info.st_gid}".encode("ascii")
    return hashlib.sha256(content + b"\0" + metadata).hexdigest()


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "classify"
    try:
        if mode == "fingerprint":
            print(json.dumps({"sha256": configuration_fingerprint(sys.argv[2:])}, sort_keys=True))
            return 0
        if mode == "classify-base64":
            import base64
            evidence = json.loads(base64.b64decode(sys.argv[2], validate=True))
            print(json.dumps(classify(evidence), sort_keys=True))
            return 0
        evidence = json.load(sys.stdin)
        print(json.dumps(classify(evidence), sort_keys=True))
        return 0
    except (IndexError, OSError, json.JSONDecodeError, UnicodeError, TypeError, ValueError):
        if mode == "fingerprint":
            print(json.dumps({"error": "configuration fingerprint could not be verified"}, sort_keys=True))
            return 1
        print(json.dumps(result("uncertain", "deployment evidence could not be parsed", backup=True), sort_keys=True))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
