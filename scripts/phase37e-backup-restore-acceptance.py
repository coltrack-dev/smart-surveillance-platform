#!/usr/bin/env python3
"""One-shot isolated PostgreSQL dump/encryption/restore acceptance.

Requires local PostgreSQL 16.13 binaries, GPG, and Python cryptography. All
cluster state is created under a unique /tmp directory and bound to loopback.
The runner deliberately refuses to reuse an existing directory or port.
"""

import base64
import hashlib
import json
import os
import socket
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


ROOT = Path("/tmp/phase37e-backup-restore-20261203")
PORT = 55873
PG_BIN = Path("/usr/local/pgsql/bin")
EVIDENCE = Path("acceptance-evidence/phase37e-20261203/evidence.jsonl")


def run(args, **kwargs):
    result = subprocess.run(args, check=True, text=True, capture_output=True, **kwargs)
    return result.stdout


def psql(socket_dir, db, sql, output=False):
    args = [str(PG_BIN / "psql"), "-X", "-h", "127.0.0.1", "-p", str(PORT), "-U", "postgres",
            "-d", db, "-v", "ON_ERROR_STOP=1", "-At" if output else "-q", "-c", sql]
    return run(args)


def main():
    if os.geteuid() == 0:
        raise SystemExit("run as an unprivileged user; initdb refuses root")
    if ROOT.exists():
        raise SystemExit(f"refusing to reuse existing acceptance directory: {ROOT}")
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit("acceptance port is already in use")
    for tool in ("initdb", "pg_ctl", "pg_dump", "pg_restore", "psql"):
        if not (PG_BIN / tool).exists():
            raise SystemExit(f"required PostgreSQL tool unavailable: {tool}")

    data = ROOT / "pgdata"
    ROOT.mkdir(mode=0o700, parents=True)
    sockdir = ROOT / "socket"
    sockdir.mkdir(mode=0o700)
    log = ROOT / "postgres.log"
    pg_started = False
    result = {
        "phase": "3.7E",
        "scenario": "isolated-encrypted-postgresql-backup-restore",
        "recordedAt": datetime.now(timezone.utc).isoformat(),
        "postgresVersion": run([str(PG_BIN / "postgres"), "--version"]).strip(),
        "result": "FAIL",
    }
    try:
        run([str(PG_BIN / "initdb"), "-D", str(data), "--username=postgres", "--auth-local=trust",
             "--auth-host=trust", "--no-sync"])
        run([str(PG_BIN / "pg_ctl"), "-D", str(data), "-l", str(log), "-o",
             f"-h 127.0.0.1 -p {PORT} -k {sockdir}", "-w", "start"])
        pg_started = True
        psql(sockdir, "postgres", "CREATE DATABASE streaming")
        psql(sockdir, "postgres", "CREATE DATABASE restored")

        tenant, camera, broadcast, lease, credential = [
            "d95a59d2-12b2-4e38-9f81-8e1a3b0c9101",
            "16b52a3f-d0c8-4a6a-a2a9-ced2ba6ce102",
            "4aa1dc8e-5b4c-4e18-ae1e-bbec81246103",
            "5f3d4913-fb57-4ff6-a1e0-38cc1d1ea104",
            "4ea68a64-8d95-4d82-9a54-14c62fbcd105",
        ]
        key = os.urandom(32)
        raw_secret = os.urandom(32)
        secret = base64.urlsafe_b64encode(raw_secret).decode().rstrip("=")
        nonce = os.urandom(12)
        aad = f"{credential}:{camera}:{tenant}:PUBLISH:1".encode("ascii")
        ciphertext = AESGCM(key).encrypt(nonce, secret.encode("ascii"), aad)
        secret_hash = hashlib.sha256(raw_secret).digest()
        values = [
            f"CREATE TABLE cameras(camera_id uuid PRIMARY KEY, tenant_id uuid NOT NULL, owner_user_id uuid NOT NULL, status text NOT NULL);",
            f"CREATE TABLE broadcasts(broadcast_id uuid PRIMARY KEY, camera_id uuid NOT NULL, tenant_id uuid NOT NULL, visibility text NOT NULL, enabled boolean NOT NULL);",
            f"CREATE TABLE stream_leases(lease_id uuid PRIMARY KEY, tenant_id uuid NOT NULL, camera_id uuid NOT NULL, state text NOT NULL);",
            "CREATE TABLE media_credentials(credential_id uuid PRIMARY KEY, camera_id uuid NOT NULL, tenant_id uuid NOT NULL, action text NOT NULL, generation integer NOT NULL, secret_hash bytea NOT NULL, secret_nonce bytea NOT NULL, secret_ciphertext bytea NOT NULL, state text NOT NULL);",
            f"INSERT INTO cameras VALUES ('{camera}', '{tenant}', 'ec74b6ad-4e89-4216-899b-0258bc2e9101', 'ACTIVE');",
            f"INSERT INTO broadcasts VALUES ('{broadcast}', '{camera}', '{tenant}', 'PRIVATE', true);",
            f"INSERT INTO stream_leases VALUES ('{lease}', '{tenant}', '{camera}', 'ACTIVE');",
            f"INSERT INTO media_credentials VALUES ('{credential}', '{camera}', '{tenant}', 'PUBLISH', 1, decode('{secret_hash.hex()}', 'hex'), decode('{nonce.hex()}', 'hex'), decode('{ciphertext.hex()}', 'hex'), 'ACTIVE');",
        ]
        psql(sockdir, "streaming", " ".join(values))

        key_file = ROOT / "media-credential-key.synthetic"
        key_file.write_bytes(base64.b64encode(key))
        key_file.chmod(0o600)
        gpg_passphrase = ROOT / "gpg-passphrase.synthetic"
        gpg_passphrase.write_text("acceptance-only-key", encoding="utf-8")
        gpg_passphrase.chmod(0o600)
        dump = ROOT / "streaming.dump"
        run([str(PG_BIN / "pg_dump"), "-h", "127.0.0.1", "-p", str(PORT), "-U", "postgres",
             "-d", "streaming", "-Fc", "-f", str(dump)])
        run([str(PG_BIN / "pg_restore"), "--list", str(dump)])
        archive = ROOT / "backup.tar.gz"
        with tarfile.open(archive, "w:gz") as package:
            package.add(dump, arcname="streaming-db.dump")
            package.add(key_file, arcname="media-credential-key.base64")
        run(["gpg", "--batch", "--symmetric", "--cipher-algo", "AES256", "--passphrase-file", str(gpg_passphrase),
             "--output", str(ROOT / "backup.tar.gz.gpg"), str(archive)])
        encrypted = ROOT / "backup.tar.gz.gpg"
        encrypted.chmod(0o600)
        recovered_archive = ROOT / "recovered.tar.gz"
        run(["gpg", "--batch", "--decrypt", "--passphrase-file", str(gpg_passphrase), "--output",
             str(recovered_archive), str(encrypted)])
        if hashlib.sha256(archive.read_bytes()).digest() != hashlib.sha256(recovered_archive.read_bytes()).digest():
            raise AssertionError("encrypted backup integrity mismatch")
        recovery_dir = ROOT / "recovery"
        recovery_dir.mkdir(mode=0o700)
        with tarfile.open(recovered_archive, "r:gz") as package:
            members = {member.name: member for member in package.getmembers()}
            if set(members) != {"streaming-db.dump", "media-credential-key.base64"}:
                raise AssertionError("unexpected recovery archive members")
            for name, member in members.items():
                stream = package.extractfile(member)
                if stream is None:
                    raise AssertionError("recovery archive member is unreadable")
                (recovery_dir / name).write_bytes(stream.read())
        recovered_dump = recovery_dir / "streaming-db.dump"
        recovered_key = base64.b64decode((recovery_dir / "media-credential-key.base64").read_bytes())
        if recovered_key != key:
            raise AssertionError("preserved encryption key bytes changed in backup")
        run([str(PG_BIN / "pg_restore"), "--exit-on-error", "-h", "127.0.0.1", "-p", str(PORT),
             "-U", "postgres", "-d", "restored", str(recovered_dump)])

        record = psql(sockdir, "restored",
                      "SELECT credential_id, camera_id, tenant_id, action, generation, encode(secret_hash,'hex'), encode(secret_nonce,'hex'), encode(secret_ciphertext,'hex'), state FROM media_credentials",
                      output=True).strip().split("|")
        if len(record) != 9:
            raise AssertionError("restored credential row count mismatch")
        check_aad = f"{record[0]}:{record[1]}:{record[2]}:{record[3]}:{record[4]}".encode("ascii")
        recovered_secret = AESGCM(recovered_key).decrypt(bytes.fromhex(record[6]), bytes.fromhex(record[7]), check_aad).decode("ascii")
        if hashlib.sha256(base64.urlsafe_b64decode(recovered_secret + "=")).hexdigest() != record[5]:
            raise AssertionError("restored encrypted credential did not verify with preserved key")
        try:
            AESGCM(os.urandom(32)).decrypt(bytes.fromhex(record[6]), bytes.fromhex(record[7]), check_aad)
        except Exception:
            wrong_key_rejected = True
        else:
            wrong_key_rejected = False
        if not wrong_key_rejected:
            raise AssertionError("a different encryption key unexpectedly decrypted the record")
        counts = psql(sockdir, "restored",
                      "SELECT (SELECT count(*) FROM cameras)||':'||(SELECT count(*) FROM broadcasts)||':'||(SELECT count(*) FROM stream_leases)||':'||(SELECT count(*) FROM media_credentials)",
                      output=True).strip()
        owner = psql(sockdir, "restored", "SELECT tenant_id||':'||owner_user_id FROM cameras", output=True).strip()
        broadcast_state = psql(sockdir, "restored", "SELECT tenant_id||':'||visibility||':'||enabled FROM broadcasts", output=True).strip()
        lease_state = psql(sockdir, "restored", "SELECT tenant_id||':'||camera_id||':'||state FROM stream_leases", output=True).strip()
        if (counts != "1:1:1:1" or owner != f"{tenant}:ec74b6ad-4e89-4216-899b-0258bc2e9101"
                or broadcast_state != f"{tenant}:PRIVATE:true" or lease_state != f"{tenant}:{camera}:ACTIVE"):
            raise AssertionError("restored application state did not match its pre-backup values")
        archive_mode = oct(encrypted.stat().st_mode & 0o777)
        result.update({
            "result": "PASS",
            "databaseCounts": counts,
            "ownershipPreserved": owner == f"{tenant}:ec74b6ad-4e89-4216-899b-0258bc2e9101",
            "broadcastStatePreserved": broadcast_state == f"{tenant}:PRIVATE:t",
            "leaseStatePreserved": lease_state == f"{tenant}:{camera}:ACTIVE",
            "encryptedCredentialRecovered": True,
            "wrongKeyRejected": wrong_key_rejected,
            "backupIntegrityVerified": True,
            "backupFileMode": archive_mode,
            "secretValuesRecorded": False,
            "binding": "127.0.0.1 only",
        })
    finally:
        if pg_started:
            subprocess.run([str(PG_BIN / "pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"],
                           check=False, capture_output=True, text=True)
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.touch(mode=0o600, exist_ok=True)
    os.chmod(EVIDENCE, 0o600)
    with EVIDENCE.open("a", encoding="utf-8") as evidence:
        evidence.write(json.dumps(result, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
