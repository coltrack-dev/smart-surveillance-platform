#!/usr/bin/env python3
"""Focused E.5 runtime rotation acceptance using the isolated internal driver."""

from __future__ import annotations

import datetime as dt
import base64
import importlib.util
import json
import os
import re
import secrets
import time
import urllib.parse
import uuid

import runtime

E4_PATH = runtime.ROOT / "scripts/phase34-acceptance/phase34e4-rollout.py"
SPEC = importlib.util.spec_from_file_location("phase34e4_rollout", E4_PATH)
E4 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(E4)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise runtime.HarnessError(message)


def record(config: dict, scenario: str, status: str, detail: dict) -> None:
    E4.evidence(config, scenario, status, detail)


def driver(config: dict, user_token: str, path: str, *, method: str = "POST", body: dict | None = None):
    token = config["env_values"]["PHASE34_ROTATION_DRIVER_TOKEN"]
    args = ["exec", "-T", "stream-service", "curl", "--silent", "--show-error", "--max-time", "45",
            "-X", method, "-H", "Authorization: Bearer " + user_token,
            "-H", "X-Acceptance-Rotation-Token: " + token]
    if body is not None:
        args.extend(["-H", "Content-Type: application/json", "--data-binary", json.dumps(body, separators=(",", ":"))])
    args.extend(["-w", "\n%{http_code}", "http://localhost:8094/internal/acceptance/rotation" + path])
    result = runtime.compose(config, *args, timeout=55, check=False)
    if result.returncode:
        raise runtime.HarnessError("acceptance rotation driver transport failed")
    payload, code = result.stdout.rsplit("\n", 1)
    try:
        return int(code), json.loads(payload)
    except (ValueError, json.JSONDecodeError) as error:
        raise runtime.HarnessError("acceptance rotation driver returned invalid response") from error


def app(config: dict, token: str, method: str, path: str, body: dict | None = None,
        tenant: str | None = None):
    url = f"http://127.0.0.1:{config['ports']['gateway']}" + path
    headers = {"X-Tenant-ID": tenant} if tenant else None
    return runtime.host_http(url, token=token, method=method, payload=body, extra_headers=headers)


def snapshot(config: dict, fixture: dict) -> dict:
    return E4.snapshot(config, fixture)


def create_broadcasts(config: dict, fixture_state: dict) -> dict:
    result = {}
    ids = ",".join(f"'{fixture_state['fixture']['cameras'][key]['id']}'" for key in ("A", "B"))
    existing_rows = runtime.compose(config, "exec", "-T", "streaming-postgres", "psql", "-X", "-q", "-A", "-t",
                                    "-U", "streaming_admin", "-d", "streaming", "-c",
                                    "SELECT camera_id::text || '|' || id::text || '|' || public_id::text || '|' || visibility::text || '|' || enabled::text "
                                    f"FROM broadcasts WHERE camera_id IN ({ids}) ORDER BY camera_id")
    existing = {}
    for line in existing_rows.stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) == 5:
            existing[parts[0]] = {"id": parts[1], "publicId": parts[2], "visibility": parts[3],
                                  "enabled": parts[4].lower() == "true"}
    for suffix, visibility in (("A", "PUBLIC"), ("B", "PRIVATE")):
        camera = fixture_state["fixture"]["cameras"][suffix]
        broadcast = existing.get(camera["id"])
        if broadcast is None:
            code, broadcast = app(config, fixture_state["tokens"][suffix], "POST", "/api/v1/broadcasts",
                                  {"cameraId": camera["id"], "visibility": visibility}, camera["tenant_id"])
            require(code in (200, 201) and isinstance(broadcast, dict), f"Broadcast creation failed for {suffix}")
        require(broadcast["visibility"] == visibility, f"existing Broadcast visibility mismatch for {suffix}")
        if not broadcast.get("enabled", True):
            code, _ = app(config, fixture_state["tokens"][suffix], "PUT",
                          f"/api/v1/broadcasts/{broadcast['id']}/enabled", {"enabled": True}, camera["tenant_id"])
            require(code == 200, f"Broadcast enable failed for {suffix}")
        result[suffix] = {"id": broadcast["id"], "publicId": broadcast["publicId"], "visibility": visibility}
    return result


def create_idle_probe_cameras(config: dict, fixture_state: dict) -> dict:
    """Create one inactive, persisted-owner Camera per tenant for isolated RTSP auth probes."""
    result = {}
    base = f"http://127.0.0.1:{config['ports']['camera']}/api/cameras"
    for suffix, owner in (("C", "A"), ("D", "B")):
        tenant_id = fixture_state["fixture"]["tenants"][owner]["id"]
        payload = {"name": f"Phase 3.4E.5 RTSP auth probe {suffix}", "lbsLocationId": None,
                   "categoryId": None, "rtspUrl": "rtsp://camera-source:8554/live", "rtspUsername": None,
                   "rtspPassword": None, "rtspUrlFormat": "STANDARD", "videoProcessingMode": "COPY",
                   "autoStart": False}
        code, camera = runtime.host_http(base, token=fixture_state["tokens"][owner], method="POST", payload=payload,
                                         extra_headers={"X-Tenant-ID": tenant_id,
                                                        "Idempotency-Key": f"phase34e5-probe-camera-{suffix.lower()}"})
        require(code in (200, 201) and isinstance(camera, dict) and camera.get("id"),
                f"synthetic probe Camera registration failed for tenant {owner}: HTTP {code}")
        result[suffix] = {"id": camera["id"], "tenant_id": tenant_id, "owner": owner}
    return result


def provision_idle_probe_cameras(config: dict, fixture_state: dict, cameras: dict, user_token: str) -> None:
    """Use normal StreamManager acquisition, verify actual output, then release each probe lease."""
    for camera in cameras.values():
        owner, camera_id = camera["owner"], camera["id"]
        code, _ = app(config, fixture_state["tokens"][owner], "POST",
                      f"/api/v1/streams/{camera_id}/start", tenant=camera["tenant_id"])
        require(code == 200, f"probe Camera credential provisioning failed: HTTP {code}")
        state_code, rows = driver(config, user_token, f"/camera/{camera_id}?action=READ", method="GET")
        require(state_code == 200, "probe Camera READ credential was not provisioned")
        read_row = next((row for row in rows if row["state"] == "ACTIVE"), None)
        require(read_row is not None, "probe Camera has no active READ credential")
        ready = False
        for _ in range(30):
            code, status = driver(config, user_token, f"/probe-read/{read_row['credentialId']}")
            if code == 200 and status.get("mediaMtxAuthorized"):
                ready = True
                break
            time.sleep(1)
        require(ready, "probe Camera output did not become readable through MediaMTX")
        code, _ = app(config, fixture_state["tokens"][owner], "POST",
                      f"/api/v1/streams/{camera_id}/stop", tenant=camera["tenant_id"])
        require(code == 204, "probe Camera lease release failed")


def hls(config: dict, fixture_state: dict, suffix: str, broadcast: dict, admission: dict) -> dict:
    origin = f"127.0.0.1:{config['ports']['gateway']}"
    playlist = urllib.parse.urlsplit(admission["playlistUrl"])
    master_url = urllib.parse.urlunsplit(("http", origin, playlist.path, playlist.query, ""))

    def resolve(parent: str, ref: str) -> str:
        target = urllib.parse.urlsplit(urllib.parse.urljoin(parent, ref))
        require(target.scheme == "http" and target.netloc == origin,
                "playlist reference escaped the authorized Gateway origin")
        return urllib.parse.urlunsplit((target.scheme, target.netloc, target.path, target.query, ""))

    def parse(data: bytes) -> tuple[str, list[str]]:
        text = data.decode("utf-8", errors="replace")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        refs = [line for line in lines if not line.startswith("#")]
        refs.extend(uri for line in lines for uri in re.findall(r'(?i)URI="([^"]+)"', line))
        return text, refs

    deadline = time.monotonic() + 20
    last_state = "master rendition not ready"
    while time.monotonic() < deadline:
        master_status, master = runtime.http_bytes(master_url)
        if master_status != 200 or not master.startswith(b"#EXTM3U"):
            last_state = f"master HTTP {master_status}"
            time.sleep(1)
            continue
        master_text, master_refs = parse(master)
        variant = next((ref for ref in master_refs
                        if urllib.parse.urlsplit(ref).path.lower().endswith(".m3u8")), None)
        if variant is None:
            last_state = "master had no rendition reference"
            time.sleep(1)
            continue
        media_url = resolve(master_url, variant)
        sample_sizes: list[int] = []
        sample_queries: list[bool] = []
        media_text = ""
        for _ in range(3):
            media_status, media = runtime.http_bytes(media_url)
            if media_status != 200 or not media.startswith(b"#EXTM3U"):
                last_state = f"media playlist HTTP {media_status}"
                break
            media_text, media_refs = parse(media)
            segments = [ref for ref in media_refs if urllib.parse.urlsplit(ref).path.lower().endswith(
                        (".ts", ".m4s", ".mp4", ".aac", ".mp3"))]
            if not segments:
                last_state = "media playlist had no segment reference"
                break
            # Select the newest live-window segment. Older entries can expire
            # between the media-playlist response and the segment request.
            segment = segments[-1]
            segment_status, data = runtime.http_bytes(resolve(media_url, segment))
            if segment_status != 200 or not data:
                last_state = f"newest segment HTTP {segment_status}"
                break
            sample_sizes.append(len(data))
            sample_queries.append(bool(urllib.parse.urlsplit(segment).query))
            time.sleep(1)
        if len(sample_sizes) < 3:
            time.sleep(1)
            continue
        require(b"rtsp://" not in master.lower() + media.lower(), "HLS playlist exposed RTSP data")
        return {"masterStatus": master_status, "mediaPlaylistStatus": 200, "segmentStatus": 200,
                "segmentBytes": sample_sizes, "samples": len(sample_sizes),
                "masterHasStreamInf": "#EXT-X-STREAM-INF" in master_text,
                "mediaHasExtinf": "#EXTINF" in media_text,
                "variantQueryPresent": bool(urllib.parse.urlsplit(variant).query),
                "segmentQueryPresent": sample_queries}
    raise runtime.HarnessError(f"authorized {suffix} HLS master/media/segment readiness timed out: {last_state}")


def main() -> int:
    config = runtime.load_config()
    require(config["project"].startswith("phase34e5-"), "refusing non-E.5 project")
    fixture_state = runtime.ensure_identity_fixtures(config)
    fixture = fixture_state["fixture"]
    tokens = fixture_state["tokens"]
    gateway = config["ports"]["gateway"]
    require(runtime.verify_fixture_tokens(config, fixture_state)["token_count"] == 2,
            "authenticated tenant fixtures are unavailable")

    # Make the Cameras read the isolated synthetic RTSP source through normal Camera Service APIs.
    for suffix in ("A", "B"):
        cam = fixture["cameras"][suffix]
        body = {"name": f"Phase 3.4E.5 Camera {suffix}", "lbsLocationId": None,
                "categoryId": None, "rtspUrl": "rtsp://camera-source:8554/live", "rtspUsername": None,
                "rtspPassword": None, "rtspUrlFormat": "STANDARD", "videoProcessingMode": "COPY",
                "autoStart": False}
        code, _ = runtime.host_http(f"http://127.0.0.1:{config['ports']['camera']}/api/cameras/{cam['id']}",
                                    token=tokens[suffix], method="PUT", payload=body,
                                    extra_headers={"X-Tenant-ID": cam["tenant_id"]})
        require(code == 200, f"authenticated Camera source update failed for {suffix}")

    source_id = runtime.compose(config, "ps", "-q", "source-publisher").stdout.strip()
    require(bool(source_id), "synthetic source publisher is missing")
    source_ready = False
    for _ in range(30):
        probe = runtime.run(["docker", "exec", source_id, "ffprobe", "-v", "error", "-rtsp_transport", "tcp",
                             "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                             "rtsp://camera-source:8554/live"], timeout=10, check=False)
        if probe.returncode == 0 and probe.stdout.strip():
            source_ready = True
            break
        time.sleep(1)
    require(source_ready, "synthetic RTSP source is not readable")

    # Normal authenticated stream operations and existing grants / broadcasts.
    for suffix in ("A", "B"):
        cam = fixture["cameras"][suffix]
        code, _ = app(config, tokens[suffix], "POST", f"/api/v1/streams/{cam['id']}/start",
                      tenant=cam["tenant_id"])
        require(code == 200, f"pipeline acquisition failed for {suffix}: HTTP {code}")
    pipelines = E4.wait_pipelines(config, fixture)
    driver_token = tokens["A"]
    probe_cameras = create_idle_probe_cameras(config, fixture_state)
    provision_idle_probe_cameras(config, fixture_state, probe_cameras, driver_token)
    pipelines = E4.wait_pipelines(config, fixture)
    broadcasts = create_broadcasts(config, fixture_state)
    admissions = {}
    for suffix in ("A", "B"):
        credential = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        code, admission = app(config, tokens[suffix], "POST",
                              f"/api/playback/{broadcasts[suffix]['publicId']}/session",
                              {"credential": credential}, fixture["tenants"][suffix]["id"])
        require(code == 200 and admission.get("sessionId"), f"playback admission failed for {suffix}: HTTP {code}")
        admissions[suffix] = {**admission, "opaqueCredential": credential}
    baseline_media = {suffix: hls(config, fixture_state, suffix, broadcasts[suffix], admissions[suffix])
                      for suffix in ("A", "B")}
    before = snapshot(config, fixture)
    require(len(pipelines) == 2 and len(before["leases"]) == 4, "unexpected baseline pipeline/lease state")
    record(config, "MEDIA-E5-BASELINE", "PASS", {"pipelines": pipelines, "leases": before["leases"],
            "activeViewerCounts": before["activeViewerCounts"], "broadcasts": broadcasts, "hls": baseline_media})

    camera_a = fixture["cameras"]["A"]; tenant_a = fixture["tenants"]["A"]["id"]
    code, state = driver(config, driver_token, f"/camera/{camera_a['id']}?action=READ", method="GET")
    require(code == 200, "READ credential state unavailable")
    active_read = next(row for row in state if row["state"] == "ACTIVE")
    code, result = driver(config, driver_token, "/rotate", body={"cameraId": camera_a["id"], "tenantId": tenant_a,
                         "action": "READ", "overlapSeconds": 45})
    require(code == 200, "READ rotation failed")
    new_read = result["credentialId"]
    code, state = driver(config, driver_token, f"/camera/{camera_a['id']}?action=READ", method="GET")
    require(code == 200 and sum(row["state"] == "ACTIVE" for row in state) == 1
            and sum(row["state"] == "OVERLAP" for row in state) == 1, "READ overlap lifecycle state incorrect")
    old_hls = driver(config, driver_token, f"/probe-read/{active_read['credentialId']}")
    new_hls = driver(config, driver_token, f"/probe-read/{new_read}")
    cross_hls = driver(config, driver_token, f"/probe-read/{new_read}?targetCameraId={fixture['cameras']['B']['id']}")
    require(old_hls[0] == new_hls[0] == cross_hls[0] == 200 and old_hls[1]["mediaMtxAuthorized"]
            and new_hls[1]["mediaMtxAuthorized"] and not cross_hls[1]["mediaMtxAuthorized"],
            "READ overlap or cross-tenant callback authorization failed")
    ongoing = {suffix: hls(config, fixture_state, suffix, broadcasts[suffix], admissions[suffix])
               for suffix in ("A", "B")}
    record(config, "MEDIA-E-06", "PASS", {"oldAndNewReadAccepted": True, "crossTenantDenied": True,
            "actionBound": True, "duringRotationHls": ongoing, "credentialIds": [active_read["credentialId"], new_read]})

    # Publish generation rotation goes through StreamManager; an inactive synthetic
    # Camera path prevents a second publisher from being confused with authentication.
    probe_camera = probe_cameras["C"]
    code, state = driver(config, driver_token, f"/camera/{probe_camera['id']}?action=PUBLISH", method="GET")
    active_publish = next(row for row in state if row["state"] == "ACTIVE")
    code, result = driver(config, driver_token, "/rotate", body={"cameraId": probe_camera["id"],
                         "tenantId": probe_camera["tenant_id"],
                         "action": "PUBLISH", "overlapSeconds": 45})
    require(code == 200, "PUBLISH rotation failed")
    new_publish = result["credentialId"]
    time.sleep(8)
    code, state = driver(config, driver_token, f"/camera/{probe_camera['id']}?action=PUBLISH", method="GET")
    old_pub = driver(config, driver_token, "/probe-publish", body={"credentialId": active_publish["credentialId"]})
    new_pub = driver(config, driver_token, "/probe-publish", body={"credentialId": new_publish})
    camera_b_state = driver(config, driver_token, f"/camera/{fixture['cameras']['B']['id']}?action=PUBLISH", method="GET")
    b_publish = next(row for row in camera_b_state[1] if row["state"] == "ACTIVE")
    cross_camera_pub = driver(config, driver_token, "/probe-publish", body={
        "credentialId": next(row for row in driver(config, driver_token,
            f"/camera/{camera_a['id']}?action=PUBLISH", method="GET")[1] if row["state"] == "ACTIVE")["credentialId"],
        "targetCameraId": probe_camera["id"]})
    cross_tenant_pub = driver(config, driver_token, "/probe-publish", body={
        "credentialId": b_publish["credentialId"], "targetCameraId": probe_camera["id"]})
    read_to_publish = driver(config, driver_token, "/probe-publish", body={
        "credentialId": active_read["credentialId"], "targetCameraId": probe_camera["id"]})
    require(old_pub[0] == new_pub[0] == cross_camera_pub[0] == cross_tenant_pub[0] == read_to_publish[0] == 200
            and old_pub[1]["result"] == new_pub[1]["result"] == "AUTHORIZED"
            and cross_camera_pub[1]["result"] == cross_tenant_pub[1]["result"] == read_to_publish[1]["result"] == "AUTH_REJECTED",
            "publish overlap/action/cross-tenant MediaMTX authorization failed")
    record(config, "MEDIA-E-06-PUBLISH", "PASS", {"oldAndNewPublishAccepted": True,
            "crossCameraDenied": True, "crossTenantDenied": True, "readAsPublishDenied": True,
            "individualResults": {"active": old_pub[1]["result"], "overlap": new_pub[1]["result"],
                "crossCamera": cross_camera_pub[1]["result"], "crossTenant": cross_tenant_pub[1]["result"],
                "readAsPublish": read_to_publish[1]["result"]},
            "pipelineStatus": E4.wait_pipelines(config, fixture),
            "credentials": state})

    # Wait until the bounded READ overlap deadline, then prove callback denial independent of sweep.
    remaining = max(0, (dt.datetime.fromisoformat(active_read.get("retirementAt").replace("Z", "+00:00"))
                        - dt.datetime.now(dt.timezone.utc)).total_seconds()) if active_read.get("retirementAt") else 46
    time.sleep(min(50, remaining + 1))
    expired_read = driver(config, driver_token, f"/probe-read/{active_read['credentialId']}")
    active_read_probe = driver(config, driver_token, f"/probe-read/{new_read}")
    require(expired_read[0] == active_read_probe[0] == 200 and not expired_read[1]["mediaMtxAuthorized"]
            and active_read_probe[1]["mediaMtxAuthorized"], "expired READ overlap was not denied")
    after = snapshot(config, fixture)
    require(after["ownership"] == before["ownership"] and after["broadcasts"] == before["broadcasts"]
            and after["leases"] == before["leases"], "rotation changed owner, Broadcast or lease state")
    record(config, "MEDIA-E-07", "PASS", {"expiredReadDeniedForNewHlsAuth": True,
            "activeReadAccepted": True, "ownershipBroadcastsLeasesPreserved": True,
            "viewerCounts": after["activeViewerCounts"]})

    # Explicitly revoke a prepared generation and verify denial without exposing the secret.
    code, prepared = driver(config, driver_token, "/prepare", body={"cameraId": camera_a["id"], "action": "READ"})
    require(code == 200, "could not prepare recovery credential")
    code, revoked = driver(config, driver_token, f"/revoke/{prepared['credentialId']}")
    require(code == 200, "prepared credential revoke failed")
    revoked_probe = driver(config, driver_token, f"/probe-read/{prepared['credentialId']}")
    require(revoked_probe[0] == 409 and "secret" not in json.dumps(revoked_probe[1]).lower(),
            "revoked credential probe did not fail closed")
    record(config, "MEDIA-E-10-RECOVERY", "PASS", {"preparedCredentialRevoked": True,
            "revokedCredentialRejected": True, "activeGeneration": new_read})

    final_media = {suffix: hls(config, fixture_state, suffix, broadcasts[suffix], admissions[suffix])
                   for suffix in ("A", "B")}
    final_pipelines = E4.wait_pipelines(config, fixture)
    final_state = snapshot(config, fixture)
    require(len(final_pipelines) == 2 and final_state["leases"] == before["leases"],
            "pipeline or shared lease identity changed")
    record(config, "MEDIA-E-09-13", "PASS", {"finalHls": final_media, "pipelines": final_pipelines,
            "leases": final_state["leases"], "activeViewerCounts": final_state["activeViewerCounts"],
            "unrelatedCameraBContinuity": "three non-empty HLS segment samples throughout; pipeline retained"})
    print(json.dumps({"project": config["project"], "cameras": {k: v["id"] for k, v in fixture["cameras"].items()},
                      "result": "partial rotation acceptance recorded"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"E.5 runtime acceptance blocked: {E4.safe_error_message(error)}")
        raise SystemExit(1)
