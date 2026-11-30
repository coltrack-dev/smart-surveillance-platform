#!/usr/bin/env python3
"""Isolated internal-to-scoped rollout acceptance on the maintained Streaming profile."""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid

import runtime


def evidence(config: dict, scenario: str, result: str, details: dict) -> None:
    row = {"scenario": scenario, "result": result, "recordedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
           "composeProject": config["project"], **details}
    runtime.EVIDENCE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with runtime.EVIDENCE_FILE.open("a", encoding="utf-8") as output:
        output.write(json.dumps(row, sort_keys=True) + "\n")
    runtime.EVIDENCE_FILE.chmod(0o600)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise runtime.HarnessError(message)


def safe_error_message(error: Exception) -> str:
    message = str(error)[:400]
    message = re.sub(r"(?i)(bearer\s+)\S+", r"\1[redacted]", message)
    message = re.sub(r"(?i)(password|secret|token|credential)(\s*[=:]\s*)[^\s,;]+",
                     r"\1\2[redacted]", message)
    message = re.sub(r"(?i)rtsp://[^/@\s]+@", "rtsp://[redacted]@", message)
    message = re.sub(r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\b",
                     "[redacted-jwt]", message)
    return message


def camera_api(config: dict, fixture_state: dict, camera_id: str, tenant: str,
               *, method: str = "PUT", payload: dict) -> tuple[int, dict | list | None]:
    base = f"http://127.0.0.1:{config['ports']['camera']}"
    token = fixture_state["tokens"][tenant]
    return runtime.host_http(base + f"/api/cameras/{camera_id}", token=token, method=method,
                             payload=payload, extra_headers={"X-Tenant-ID": fixture_state["fixture"]["tenants"][tenant]["id"]})


def pg(config: dict, sql: str) -> list[str]:
    result = runtime.compose(config, "exec", "-T", "streaming-postgres", "psql", "-X", "-q", "-A", "-t",
                             "-U", "streaming_admin", "-d", "streaming", "-v", "ON_ERROR_STOP=1", "-c", sql)
    return [line for line in result.stdout.splitlines() if line.strip()]


def snapshot(config: dict, fixture: dict) -> dict:
    camera_ids = [fixture["cameras"][key]["id"] for key in ("A", "B")]
    csv_ids = ",".join(f"'{camera_id}'" for camera_id in camera_ids)
    ownership = pg(config, f"SELECT id::text || '|' || tenant_id::text FROM cameras WHERE id IN ({csv_ids}) ORDER BY id")
    broadcasts = pg(config, f"SELECT id::text || '|' || public_id::text || '|' || visibility || '|' || enabled::text || '|' || tenant_id::text FROM broadcasts WHERE camera_id IN ({csv_ids}) ORDER BY camera_id")
    leases = pg(config, f"SELECT camera_id::text || '|' || consumer_id || '|' || consumer_type || '|' || COALESCE(tenant_id::text,'') FROM stream_consumer_leases WHERE camera_id IN ({csv_ids}) ORDER BY camera_id, consumer_type, consumer_id")
    viewers = pg(config, f"SELECT tenant_id::text || '|' || count(*)::text FROM viewer_sessions WHERE broadcast_id IN (SELECT id FROM broadcasts WHERE camera_id IN ({csv_ids})) AND revoked_at IS NULL AND expires_at > now() GROUP BY tenant_id ORDER BY tenant_id")
    media_creds = pg(config, f"SELECT camera_id::text || '|' || action || '|' || state || '|' || generation::text || '|' || canonical_path FROM media_credentials WHERE camera_id IN ({csv_ids}) ORDER BY camera_id, action, generation")
    return {"ownership": ownership, "broadcasts": broadcasts, "leases": leases,
            "activeViewerCounts": viewers, "mediaCredentials": media_creds}


def expected_scoped_credentials(fixture: dict) -> set[str]:
    expected = set()
    for suffix in ("A", "B"):
        camera_id = fixture["cameras"][suffix]["id"]
        tenant_id = fixture["tenants"][suffix]["id"]
        path = f"{tenant_id}/{camera_id}"
        for action in ("PUBLISH", "READ"):
            expected.add(f"{camera_id}|{action}|ACTIVE|1|{path}")
    return expected


def pipeline_status(config: dict, fixture: dict) -> list[dict]:
    request = urllib.request.Request(f"http://127.0.0.1:{config['ports']['agent']}/v1/pipelines",
                                     headers={"Authorization": "Bearer " + config["env_values"]["VIDEO_INGEST_AGENT_TOKEN"]})
    with runtime.LOCAL_HTTP_OPENER.open(request, timeout=10) as response:
        data = json.loads(response.read())
    wanted = {fixture["cameras"][key]["id"] for key in ("A", "B")}
    selected = [entry for entry in data if entry.get("cameraId") in wanted]
    require(len(data) == 2 and len(selected) == 2, "expected exactly two Agent pipelines")
    require(all(entry.get("state") == "RUNNING" and entry.get("lastOutputTimeMs") for entry in selected),
            "Agent pipelines were not output-ready: " + json.dumps([
                {key: entry.get(key) for key in ("cameraId", "state", "lastOutputTimeMs", "restartCount")}
                for entry in selected], sort_keys=True))
    safe = []
    for entry in selected:
        output_url = entry.get("outputUrl") or ""
        userinfo = re.search(r"rtsp://[^/@\s:]+:([^/@\s]+)@", output_url)
        require(userinfo is None or userinfo.group(1) == "***", "Agent status exposed RTSP credentials")
        safe.append({"cameraId": entry["cameraId"], "commandId": entry["commandId"],
                     "state": entry["state"], "lastOutputTimeMs": entry["lastOutputTimeMs"],
                     "redactedOutputUrl": bool(output_url and "***" in output_url)})
    return sorted(safe, key=lambda item: item["cameraId"])


def verify_callback_topology(config: dict) -> dict:
    mtx_id = runtime.compose(config, "ps", "-q", "mediamtx").stdout.strip()
    stream_id = runtime.compose(config, "ps", "-q", "stream-service").stdout.strip()
    require(mtx_id and stream_id, "MediaMTX callback containers are missing")
    mtx = runtime.docker_json(["docker", "inspect", mtx_id])[0]
    stream = runtime.docker_json(["docker", "inspect", stream_id])[0]
    mtx_env = dict(item.split("=", 1) for item in mtx["Config"].get("Env", []) if "=" in item)
    stream_env = dict(item.split("=", 1) for item in stream["Config"].get("Env", []) if "=" in item)
    mtx_networks = mtx.get("NetworkSettings", {}).get("Networks", {})
    stream_networks = stream.get("NetworkSettings", {}).get("Networks", {})
    mtx_media = next((item for name, item in mtx_networks.items() if name.endswith("_media-auth")), None)
    stream_media = next((item for name, item in stream_networks.items() if name.endswith("_media-auth")), None)
    require(mtx_media and stream_media, "MediaMTX and Stream Service do not share the dedicated callback network")
    mtx_ip = mtx_media.get("IPAddress")
    stream_ip = stream_media.get("IPAddress")
    callback = mtx_env.get("MTX_AUTHHTTPADDRESS", "")
    expected_callback = f"http://{stream_ip}:8094/internal/media-auth/authorize"
    require(callback == expected_callback, "MediaMTX callback does not target the dedicated-network Stream Service address")
    require(stream_env.get("STREAMING_MEDIA_CREDENTIALS_CALLBACK_PEER_ADDRESS") == mtx_ip,
            "Stream Service callback peer does not match MediaMTX dedicated-network address")
    bindings = [value for values in mtx.get("NetworkSettings", {}).get("Ports", {}).values()
                if values for value in values]
    require(not bindings, "MediaMTX acquired a host port binding")
    return {"callbackTarget": callback, "configuredPeer": mtx_ip,
            "mediamtxMediaAuthAddress": mtx_ip, "streamServiceMediaAuthAddress": stream_ip,
            "hostPortBindings": len(bindings)}


def wait_pipelines(config: dict, fixture: dict, timeout: int = 150) -> list[dict]:
    deadline = time.monotonic() + timeout
    last_error = "not ready"
    while time.monotonic() < deadline:
        try:
            return pipeline_status(config, fixture)
        except Exception as error:
            last_error = safe_error_message(error)
            time.sleep(1)
    raise runtime.HarnessError(f"Agent pipeline readiness timed out ({last_error})")


def empty_agent(config: dict, timeout: int = 30) -> None:
    request = urllib.request.Request(f"http://127.0.0.1:{config['ports']['agent']}/v1/pipelines",
                                     headers={"Authorization": "Bearer " + config["env_values"]["VIDEO_INGEST_AGENT_TOKEN"]})
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with runtime.LOCAL_HTTP_OPENER.open(request, timeout=8) as response:
            if json.loads(response.read()) == []:
                return
        time.sleep(0.5)
    raise runtime.HarnessError("Agent retained a pipeline after the authenticated stop operations")


def obtain_viewer(config: dict, fixture_state: dict, suffix: str, broadcast: dict,
                  credential: str) -> dict:
    fixture = fixture_state["fixture"]
    token = fixture_state["tokens"].get(suffix) if suffix == "B" else None
    headers = ({"X-Tenant-ID": fixture["tenants"][suffix]["id"]} if token else None)
    status, result = runtime.host_http(
        f"http://127.0.0.1:{config['ports']['stream']}/api/playback/{broadcast['publicId']}/session",
        token=token, method="POST", payload={"credential": credential}, extra_headers=headers)
    require(status == 200 and isinstance(result, dict), f"viewer admission failed for {suffix}: HTTP {status}")
    require(result.get("sessionId") and result.get("playlistUrl") and result.get("token"),
            "playback admission omitted required session fields")
    return result


def fetch_hls(config: dict, fixture_state: dict, suffix: str, broadcast: dict,
              credential: str, admission: dict) -> dict:
    base = f"http://127.0.0.1:{config['ports']['stream']}"
    # Renew using the same opaque viewer credential, preserving the existing session when still active.
    renewed = obtain_viewer(config, fixture_state, suffix, broadcast, credential)
    url = urllib.parse.urljoin(base + "/", renewed["playlistUrl"])
    master_status, master = runtime.http_bytes(url)
    require(master_status == 200 and master.startswith(b"#EXTM3U"), f"master HLS failed for {suffix}: HTTP {master_status}")
    master_lines = [line.strip() for line in master.decode("utf-8", errors="replace").splitlines()
                    if line.strip() and not line.lstrip().startswith("#")]
    variant = next((line for line in master_lines if urllib.parse.urlsplit(line).path.lower().endswith(".m3u8")), None)
    require(variant is not None, "master playlist had no media playlist reference")
    media_url = urllib.parse.urljoin(url, variant)
    media_status, media = runtime.http_bytes(media_url)
    require(media_status == 200 and media.startswith(b"#EXTM3U"), f"media playlist failed for {suffix}: HTTP {media_status}")
    media_text = media.decode("utf-8", errors="replace")
    references = [line.strip() for line in media_text.splitlines()
                  if line.strip() and not line.lstrip().startswith("#")]
    references.extend(re.findall(r'(?i)URI="([^"]+)"', media_text))
    segment_ref = next((ref for ref in references if urllib.parse.urlsplit(ref).path.lower().endswith(
                        (".ts", ".m4s", ".mp4", ".aac", ".mp3"))), None)
    require(segment_ref is not None, "media playlist had no segment reference")
    segment_status, segment = runtime.http_bytes(urllib.parse.urljoin(media_url, segment_ref))
    require(segment_status == 200 and bool(segment), f"media segment failed for {suffix}: HTTP {segment_status}")
    require(b"rtsp://" not in master.lower() + media.lower(), "HLS playlist exposed an RTSP URL")
    return {"masterStatus": master_status, "mediaPlaylistStatus": media_status,
            "segmentStatus": segment_status, "segmentBytes": len(segment),
            "sameViewerSession": renewed["sessionId"] == admission["sessionId"],
            "sessionId": renewed["sessionId"]}


def create_broadcasts(config: dict, fixture_state: dict) -> dict:
    stream_base = f"http://127.0.0.1:{config['ports']['stream']}"
    result = {}
    for suffix, visibility in (("A", "PUBLIC"), ("B", "PRIVATE")):
        camera_id = fixture_state["fixture"]["cameras"][suffix]["id"]
        tenant = fixture_state["fixture"]["tenants"][suffix]["id"]
        status, broadcast = runtime.host_http(stream_base + "/api/broadcasts", token=fixture_state["tokens"][suffix],
                                              method="POST", payload={"cameraId": camera_id, "visibility": visibility},
                                              extra_headers={"X-Tenant-ID": tenant})
        require(status in (200, 201) and isinstance(broadcast, dict), f"Broadcast creation failed for {suffix}: HTTP {status}")
        require(broadcast.get("publicId") and broadcast.get("id"), "Broadcast omitted stable identifiers")
        status, enabled = runtime.host_http(stream_base + f"/api/broadcasts/{broadcast['id']}/enabled",
                                            token=fixture_state["tokens"][suffix], method="PUT",
                                            payload={"enabled": True}, extra_headers={"X-Tenant-ID": tenant})
        require(status == 200, f"Broadcast enable failed for {suffix}: HTTP {status}")
        status, watch = runtime.host_http(stream_base + f"/api/broadcasts/{broadcast['id']}/playback",
                                          token=fixture_state["tokens"][suffix],
                                          extra_headers={"X-Tenant-ID": tenant})
        require(status == 200 and isinstance(watch, dict), f"watch URL lookup failed for {suffix}")
        result[suffix] = {"id": broadcast["id"], "publicId": broadcast["publicId"],
                          "visibility": visibility, "watchUrl": watch.get("playerUrl")}
    return result


def verify_watch_urls(config: dict, fixture_state: dict, broadcasts: dict) -> dict[str, str]:
    base = f"http://127.0.0.1:{config['ports']['stream']}"
    urls = {}
    for suffix in ("A", "B"):
        status, result = runtime.host_http(
            base + f"/api/broadcasts/{broadcasts[suffix]['id']}/playback",
            token=fixture_state["tokens"][suffix],
            extra_headers={"X-Tenant-ID": fixture_state["fixture"]["tenants"][suffix]["id"]})
        require(status == 200 and isinstance(result, dict) and result.get("playerUrl"),
                f"permanent Broadcast watch URL lookup failed for {suffix}")
        urls[suffix] = result["playerUrl"]
    return urls


def set_mode(config: dict, mode: str, auth_method: str) -> None:
    config["env_values"]["STREAMING_MEDIA_CREDENTIALS_MODE"] = mode
    config["env_values"]["STREAMING_MEDIAMTX_AUTH_METHOD"] = auth_method
    runtime.write_private(runtime.CONFIG_FILE, json.dumps(config, indent=2) + "\n")
    runtime.write_env(config["env_values"])
    runtime.compose(config, "up", "-d", "--no-build", "--force-recreate", "--no-deps",
                    "mediamtx", "stream-service", timeout=180)
    runtime.wait_for_http(f"http://127.0.0.1:{config['ports']['stream']}/actuator/health", timeout=180)


def stop_cameras(config: dict, fixture_state: dict, broadcasts: dict) -> None:
    base = f"http://127.0.0.1:{config['ports']['stream']}"
    for suffix in ("A", "B"):
        tenant = fixture_state["fixture"]["tenants"][suffix]["id"]
        token = fixture_state["tokens"][suffix]
        status, _ = runtime.host_http(base + f"/api/broadcasts/{broadcasts[suffix]['id']}/enabled",
                                      token=token, method="PUT", payload={"enabled": False},
                                      extra_headers={"X-Tenant-ID": tenant})
        require(status == 200, f"Broadcast disable failed for {suffix}: HTTP {status}")
        camera_id = fixture_state["fixture"]["cameras"][suffix]["id"]
        status, _ = runtime.host_http(base + f"/api/streams/{camera_id}/stop", token=token, method="POST",
                                      extra_headers={"X-Tenant-ID": tenant})
        require(status == 204, f"stream stop failed for {suffix}: HTTP {status}")
    empty_agent(config)


def start_cameras(config: dict, fixture_state: dict) -> None:
    base = f"http://127.0.0.1:{config['ports']['stream']}"
    for suffix in ("A", "B"):
        tenant = fixture_state["fixture"]["tenants"][suffix]["id"]
        token = fixture_state["tokens"][suffix]
        camera_id = fixture_state["fixture"]["cameras"][suffix]["id"]
        status, _ = runtime.host_http(base + f"/api/streams/{camera_id}/start", token=token,
                                      method="POST", extra_headers={"X-Tenant-ID": tenant})
        require(status == 200, f"authenticated stream start failed for {suffix}: HTTP {status}")


def scoped_legacy_denials(config: dict, fixture: dict) -> dict:
    source_id = runtime.compose(config, "ps", "-q", "source-publisher").stdout.strip()
    require(bool(source_id), "isolated synthetic source publisher container is missing")
    output = {}
    for suffix in ("A", "B"):
        tenant = fixture["tenants"][suffix]["id"]
        camera = fixture["cameras"][suffix]["id"]
        path = f"{tenant}/{camera}"
        read_cmd = ("ffprobe -v error -rtsp_transport tcp -select_streams v:0 -show_entries stream=index "
                    f"-of csv=p=0 \"rtsp://$LEGACY_READ_USER:$LEGACY_READ_PASSWORD@mediamtx:8554/{path}\"")
        read_result = runtime.run(["docker", "exec", source_id, "sh", "-lc", read_cmd], timeout=15, check=False)
        publish_cmd = ("ffmpeg -nostdin -hide_banner -loglevel error -f lavfi -i testsrc=size=64x64:rate=1 "
                       "-t 1 -an -c:v libx264 -preset ultrafast -f rtsp -rtsp_transport tcp "
                       f"\"rtsp://$LEGACY_PUBLISH_USER:$LEGACY_PUBLISH_PASSWORD@mediamtx:8554/{path}\"")
        publish_result = runtime.run(["docker", "exec", source_id, "sh", "-lc", publish_cmd], timeout=15, check=False)
        output[suffix] = {"legacyReadDenied401": read_result.returncode != 0 and "401" in read_result.stderr,
                          "legacyPublishDenied401": publish_result.returncode != 0 and
                          ("401" in publish_result.stderr or "401" in publish_result.stdout)}
        require(output[suffix]["legacyReadDenied401"] and output[suffix]["legacyPublishDenied401"],
                f"legacy shared credentials were not explicitly denied on scoped path for tenant {suffix}")
    return output


def main() -> int:
    config = runtime.load_config()
    require(config["project"].startswith("phase34e4-"), "refusing to run outside a dedicated E.4 project")
    unrelated = runtime.state(config["project"])
    fixture_state = None
    broadcasts = None
    credentials = {suffix: base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=") for suffix in ("A", "B")}
    admissions = {}
    phase = "infrastructure"
    start_time = time.monotonic()
    failure = None
    try:
        infra = runtime.start_infrastructure(config)
        phase = "applications"
        runtime.compose(config, "up", "-d", "--no-build", "identity-service", "camera-service",
                        "video-ingest-agent", "mediamtx", "stream-service", "camera-source", "source-publisher",
                        timeout=300)
        ports = config["ports"]
        runtime.wait_for_http(f"http://127.0.0.1:{ports['identity']}/actuator/health", timeout=300)
        runtime.wait_for_http(f"http://127.0.0.1:{ports['camera']}/api/cameras", expected={401}, timeout=300)
        runtime.wait_for_http(f"http://127.0.0.1:{ports['stream']}/actuator/health", timeout=300)
        runtime.wait_for_http(f"http://127.0.0.1:{ports['agent']}/ready", timeout=300)
        phase = "authenticated-fixtures"
        fixture_state = runtime.ensure_identity_fixtures(config)
        fixture = fixture_state["fixture"]
        source_url = "rtsp://camera-source:8554/live"
        for suffix in ("A", "B"):
            camera_id = fixture["cameras"][suffix]["id"]
            payload = {"name": f"Phase 3.4E.4 Camera {suffix}", "lbsLocationId": None,
                       "categoryId": None, "rtspUrl": source_url, "rtspUsername": None,
                       "rtspPassword": None, "rtspUrlFormat": "STANDARD",
                       "videoProcessingMode": "COPY", "autoStart": False}
            status, _ = camera_api(config, fixture_state, camera_id, suffix, payload=payload)
            require(status == 200, f"synthetic Camera source update failed for {suffix}: HTTP {status}")
        source_container = runtime.compose(config, "ps", "-q", "source-publisher").stdout.strip()
        source_ready_deadline = time.monotonic() + 30
        source_ready = False
        while source_container and time.monotonic() < source_ready_deadline:
            probe = runtime.run(["docker", "exec", source_container, "ffprobe", "-v", "error",
                                 "-rtsp_transport", "tcp", "-show_entries", "stream=codec_name",
                                 "-of", "csv=p=0", "rtsp://camera-source:8554/live"], timeout=10, check=False)
            if probe.returncode == 0 and probe.stdout.strip():
                source_ready = True
                break
            time.sleep(1)
        require(source_ready, "isolated synthetic RTSP source did not become readable")

        phase = "internal-baseline"
        start_cameras(config, fixture_state)
        phase = "internal-baseline-pipeline"
        before_pipeline = wait_pipelines(config, fixture)
        phase = "internal-baseline-broadcast"
        broadcasts = create_broadcasts(config, fixture_state)
        after_broadcast_pipeline = wait_pipelines(config, fixture)
        require({x["cameraId"]: x["commandId"] for x in before_pipeline} ==
                {x["cameraId"]: x["commandId"] for x in after_broadcast_pipeline},
                "Broadcast lease acquisition changed the existing Agent pipeline identity")
        for suffix in ("A", "B"):
            admissions[suffix] = obtain_viewer(config, fixture_state, suffix, broadcasts[suffix], credentials[suffix])
        phase = "internal-baseline-hls"
        baseline_media = {suffix: fetch_hls(config, fixture_state, suffix, broadcasts[suffix], credentials[suffix], admissions[suffix])
                          for suffix in ("A", "B")}
        phase = "internal-baseline-snapshot"
        baseline_snapshot = snapshot(config, fixture)
        require(len(baseline_snapshot["ownership"]) == 2 and len(baseline_snapshot["broadcasts"]) == 2,
                "baseline Camera/Broadcast database state was incomplete")
        require(len(baseline_snapshot["leases"]) == 4, "baseline should have LEGACY and BROADCAST leases per Camera")
        expected_credentials = expected_scoped_credentials(fixture)
        require(not baseline_snapshot["mediaCredentials"]
                or set(baseline_snapshot["mediaCredentials"]) == expected_credentials,
                "pre-existing scoped credential records were not exactly bound to both Cameras/actions")
        for suffix in ("A", "B"):
            require(baseline_media[suffix]["masterStatus"] == baseline_media[suffix]["mediaPlaylistStatus"] == baseline_media[suffix]["segmentStatus"] == 200,
                    f"internal baseline HLS retrieval failed for {suffix}")
        evidence(config, "E4-INTERNAL-BASELINE", "PASS", {
            "tenantCameraIds": {key: fixture["cameras"][key]["id"] for key in ("A", "B")},
            "persistedOwnership": baseline_snapshot["ownership"], "broadcasts": broadcasts,
            "pipelineStatus": after_broadcast_pipeline, "consumerLeases": baseline_snapshot["leases"],
            "viewerSessions": baseline_snapshot["activeViewerCounts"],
            "preexistingScopedCredentials": len(baseline_snapshot["mediaCredentials"]), "hls": baseline_media,
            "mediamtxAuthMethod": "internal"})

        phase = "scoped-rollout"
        migration_started = time.monotonic()
        stop_cameras(config, fixture_state, broadcasts)
        set_mode(config, "scoped", "http")
        callback_topology = verify_callback_topology(config)
        start_cameras(config, fixture_state)
        for suffix in ("A", "B"):
            status, _ = runtime.host_http(f"http://127.0.0.1:{ports['stream']}/api/broadcasts/{broadcasts[suffix]['id']}/enabled",
                                          token=fixture_state["tokens"][suffix], method="PUT",
                                          payload={"enabled": True},
                                          extra_headers={"X-Tenant-ID": fixture["tenants"][suffix]["id"]})
            require(status == 200, f"scoped Broadcast re-enable failed for {suffix}: HTTP {status}")
        scoped_pipelines = wait_pipelines(config, fixture)
        after_scoped = snapshot(config, fixture)
        scoped_watch_urls = verify_watch_urls(config, fixture_state, broadcasts)
        require(set(after_scoped["mediaCredentials"]) == expected_credentials,
                "expected exactly one ACTIVE generation-1 PUBLISH and READ credential per Camera/path")
        scoped_media = {suffix: fetch_hls(config, fixture_state, suffix, broadcasts[suffix], credentials[suffix], admissions[suffix])
                        for suffix in ("A", "B")}
        legacy_denials = scoped_legacy_denials(config, fixture)
        require(after_scoped["ownership"] == baseline_snapshot["ownership"], "Camera ownership changed during rollout")
        require(after_scoped["broadcasts"] == baseline_snapshot["broadcasts"], "Broadcast identifiers or visibility changed during rollout")
        require(after_scoped["leases"] == baseline_snapshot["leases"], "StreamManager consumer leases changed or duplicated during rollout")
        require(scoped_watch_urls == {key: broadcasts[key]["watchUrl"] for key in ("A", "B")},
                "permanent Broadcast watch URLs changed during rollout")
        require(len(scoped_pipelines) == 2, "scoped rollout created an unexpected pipeline count")
        require(all(scoped_media[key]["masterStatus"] == scoped_media[key]["mediaPlaylistStatus"] == scoped_media[key]["segmentStatus"] == 200 for key in ("A", "B")),
                "scoped HLS did not return master, media playlist and segment")
        media_id = runtime.compose(config, "ps", "-q", "mediamtx").stdout.strip()
        media_info = runtime.docker_json(["docker", "inspect", media_id])[0]
        host_bindings = [value for values in media_info.get("NetworkSettings", {}).get("Ports", {}).values() if values for value in values]
        require(not host_bindings, "MediaMTX acquired a host port binding")
        mediamtx_networks = media_info.get("NetworkSettings", {}).get("Networks", {})
        require(any(name.endswith("_media-auth") for name in mediamtx_networks)
                and any(name.endswith("_default") for name in mediamtx_networks),
                "MediaMTX was not limited to the private app and callback networks")
        migration_duration = round(time.monotonic() - migration_started, 3)
        evidence(config, "E4-SCOPED-ROLLOUT", "PASS", {
            "mediaMtxAuthMethod": "http", "callbackTopology": callback_topology,
            "persistedOwnershipUnchanged": True, "scopedCredentials": after_scoped["mediaCredentials"],
            "scopedCredentialsPreexistedBaseline": after_scoped["mediaCredentials"] == baseline_snapshot["mediaCredentials"],
            "broadcastsUnchanged": after_scoped["broadcasts"], "pipelineStatus": scoped_pipelines,
            "consumerLeasesUnchanged": after_scoped["leases"], "viewerSessions": after_scoped["activeViewerCounts"],
            "hls": scoped_media, "sharedCredentialDenials": legacy_denials,
            "mediaMtxHostBindings": 0, "migrationDurationSeconds": migration_duration,
            "watchUrlsStable": scoped_watch_urls})

        phase = "rollback"
        rollback_started = time.monotonic()
        stop_cameras(config, fixture_state, broadcasts)
        set_mode(config, "internal", "internal")
        start_cameras(config, fixture_state)
        for suffix in ("A", "B"):
            status, _ = runtime.host_http(f"http://127.0.0.1:{ports['stream']}/api/broadcasts/{broadcasts[suffix]['id']}/enabled",
                                          token=fixture_state["tokens"][suffix], method="PUT",
                                          payload={"enabled": True},
                                          extra_headers={"X-Tenant-ID": fixture["tenants"][suffix]["id"]})
            require(status == 200, f"internal rollback Broadcast re-enable failed for {suffix}: HTTP {status}")
        rollback_pipelines = wait_pipelines(config, fixture)
        rollback_snapshot = snapshot(config, fixture)
        rollback_watch_urls = verify_watch_urls(config, fixture_state, broadcasts)
        rollback_media = {suffix: fetch_hls(config, fixture_state, suffix, broadcasts[suffix], credentials[suffix], admissions[suffix])
                          for suffix in ("A", "B")}
        require(rollback_snapshot["ownership"] == baseline_snapshot["ownership"], "rollback changed Camera ownership")
        require(rollback_snapshot["broadcasts"] == baseline_snapshot["broadcasts"], "rollback changed Broadcast identities")
        require(rollback_snapshot["leases"] == baseline_snapshot["leases"], "rollback changed or duplicated leases")
        require(rollback_watch_urls == {key: broadcasts[key]["watchUrl"] for key in ("A", "B")},
                "rollback changed permanent Broadcast watch URLs")
        require(rollback_snapshot["mediaCredentials"] == after_scoped["mediaCredentials"], "rollback destroyed scoped credential records")
        require(len(rollback_pipelines) == 2, "rollback created duplicate Agent pipelines")
        require(all(rollback_media[key]["segmentStatus"] == 200 for key in ("A", "B")), "rollback HLS media retrieval failed")
        rollback_duration = round(time.monotonic() - rollback_started, 3)
        evidence(config, "E4-INTERNAL-ROLLBACK", "PASS", {
            "restoredMode": "internal/internal", "scopedCredentialRecordsPreserved": len(rollback_snapshot["mediaCredentials"]),
            "persistedOwnershipUnchanged": True, "broadcastsUnchanged": rollback_snapshot["broadcasts"],
            "pipelineStatus": rollback_pipelines, "consumerLeases": rollback_snapshot["leases"],
            "viewerSessions": rollback_snapshot["activeViewerCounts"], "hls": rollback_media,
            "rollbackDurationSeconds": rollback_duration, "watchUrlsStable": rollback_watch_urls,
            "rollbackScope": "isolated Compose environment variables and service recreation; same app image supports both modes"})

        # End synthetic viewer sessions and streams before stopping the isolated services.
        for suffix in ("A", "B"):
            runtime.host_http(f"http://127.0.0.1:{ports['stream']}/api/playback/{broadcasts[suffix]['publicId']}/session",
                              method="DELETE", payload={"credential": credentials[suffix]})
        stop_cameras(config, fixture_state, broadcasts)
        evidence(config, "E4-OVERALL-RESULT", "PASS", {
            "internalBaseline": True, "scopedRollout": True, "rollback": True,
            "surveillanceComposeChanged": False, "surveillanceRuntimeStarted": False,
            "overallElapsedSeconds": round(time.monotonic() - start_time, 3)})
        return 0
    except Exception as error:
        failure = error
        evidence(config, f"E4-{phase.upper()}", "FAIL", {"errorType": type(error).__name__,
                                                            "message": safe_error_message(error)})
        print(f"E4 acceptance stopped during {phase}: {type(error).__name__}: {safe_error_message(error)}")
        return 1
    finally:
        restore_error = None
        try:
            if failure is not None:
                # Restore the compatible mode before stopping after any mid-rollout failure.
                set_mode(config, "internal", "internal")
        except Exception as restore_exception:
            restore_error = type(restore_exception).__name__
        try:
            result = runtime.stop_and_verify(config, unrelated)
            if restore_error:
                result["restoreModeError"] = restore_error
            evidence(config, "E4-ISOLATED-CLEANUP", "PASS", result)
        except Exception as cleanup_error:
            evidence(config, "E4-ISOLATED-CLEANUP", "FAIL", {"errorType": type(cleanup_error).__name__})
            print(f"E4 cleanup failed: {type(cleanup_error).__name__}")


if __name__ == "__main__":
    raise SystemExit(main())
