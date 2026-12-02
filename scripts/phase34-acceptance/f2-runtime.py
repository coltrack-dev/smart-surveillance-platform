#!/usr/bin/env python3
"""Focused F.2 broker acceptance using an isolated Phase 3.4F.2 project."""

from __future__ import annotations

import datetime as dt
import getpass
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path


def main() -> int:
    if len(sys.argv) not in {2, 3} or (len(sys.argv) == 3 and sys.argv[2] != "--tail-only"):
        print("usage: f2-runtime.py /absolute/path/to/phase34f2-state [--tail-only]", file=sys.stderr)
        return 2
    tail_only = len(sys.argv) == 3
    state = Path(sys.argv[1]).resolve()
    os.environ["PHASE34_ACCEPTANCE_STATE_DIR"] = str(state)
    os.environ["PHASE34_ACCEPTANCE_PROJECT_PREFIX"] = "phase34f2"
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import runtime as rt
    from kafka_utility import publish_record, read_records

    if rt.STATE != state or not state.name.startswith("phase34f2"):
        raise RuntimeError("F.2 state directory identity mismatch")
    config = rt.load_config()
    project = config.get("project", "")
    if not project.startswith("phase34f2-"):
        raise RuntimeError("refusing to operate outside the F.2 Compose project")
    baseline = rt.unrelated_running_state(config)
    evidence = state / "evidence.jsonl"
    evidence.touch(mode=0o600, exist_ok=True)
    evidence.chmod(0o600)
    fixtures = None
    statuses: list[dict] = []
    audit = state / "operator-audit.jsonl"
    operator_file = state / "replay-operators.txt"
    operator = getpass.getuser()
    rt.write_private(operator_file, operator + "\n")
    stage = "infrastructure startup"
    try:
        rt.start_infrastructure(config)
        stage = "Camera and Identity startup"
        rt.compose(config, "up", "-d", "--no-build", "identity-service", "camera-service")
        rt.wait_for_http(f"http://127.0.0.1:{config['ports']['identity']}/actuator/health", timeout=300)
        rt.wait_for_http(f"http://127.0.0.1:{config['ports']['camera']}/api/cameras",
                         expected={401}, timeout=300)
        fixture_state = rt.ensure_identity_fixtures(config, include_runtime_kafka=True)
        fixtures = fixture_state["fixture"]
        rt.persisted_ownership(config, fixtures)
        ensure_dlt_topic(rt, config)

        baseline_camera = fixtures["cameras"]["A-KAFKA-01"]
        if not tail_only:
            # A valid baseline event confirms this is the real Camera listener and group.
            baseline_event = publish_status(config, publish_record, baseline_camera, "v1", "started")
            stage = "baseline event processing"
            if not rt.wait_camera_status(config, baseline_camera["id"], "ONLINE", timeout=20):
                raise RuntimeError("baseline lifecycle event was not applied")
            statuses.append(row("F2-BASELINE", "PASSED", event_id=baseline_event["eventId"]))

            # Callback-independent transient failure: the DB is paused, so a valid
            # event exhausts the production listener retry policy and reaches DLT.
            pause_db(rt, config)
            try:
                stage = "retry exhaustion and DLT routing"
                dlt_start = rt.kafka_topic_end_offset(config, "stream.events.DLT", 0)
                failed_event = publish_status(config, publish_record, baseline_camera, "v1", "stopped")
                dlt = wait_for_dlt(rt, config, dlt_start, timeout=45)
            finally:
                resume_db(rt, config)
            statuses.append(row("F2-RETRY-TO-DLT", "PASSED", event_id=failed_event["eventId"],
                                retries=3, dlt_partition=dlt["partition"], dlt_offset=dlt["offset"]))

            args = replay_args(config, state, operator_file, audit, operator,
                               failed_event["eventId"], dlt)
            source_end_before = rt.kafka_topic_end_offset(config, "stream.events", 0)
            stage = "operator replay authorization"
            unauthorized = invoke_replay(args, operator_override="unauthorized-operator", expect_success=False)
            if rt.kafka_topic_end_offset(config, "stream.events", 0) != source_end_before:
                raise RuntimeError("unauthorized replay published a source record")
            statuses.append(row("F2-UNAUTHORIZED-REPLAY", "PASSED", exit_code=unauthorized))

            stage = "corrected DLT replay and duplicate protection"
            invoke_replay(args, expect_success=True)
            if not rt.wait_camera_status(config, baseline_camera["id"], "OFFLINE", timeout=20):
                raise RuntimeError("replayed corrected event did not reach the normal listener")
            replayed_end = rt.kafka_topic_end_offset(config, "stream.events", 0)
            duplicate = invoke_replay(args, expect_success=False)
            if rt.kafka_topic_end_offset(config, "stream.events", 0) != replayed_end:
                raise RuntimeError("duplicate replay created an additional source event")
            statuses.append(row("F2-REPLAY-AND-DUPLICATE", "PASSED", event_id=failed_event["eventId"],
                                duplicate_exit_code=duplicate))

        # Physical process death during retry leaves the offset uncommitted;
        # after DB recovery the restarted Camera consumer receives the record.
        replay_camera = fixtures["cameras"]["B-KAFKA-02"]
        stage = "physical restart: establish committed group offset"
        seed_receipts_before = camera_receipt_count(rt, config, replay_camera["id"], "StreamStartedEvent")
        seed_event = publish_status(config, publish_record, replay_camera, "v1", "started")
        receipt_deadline = time.monotonic() + 20
        while (camera_receipt_count(rt, config, replay_camera["id"], "StreamStartedEvent")
               <= seed_receipts_before and time.monotonic() < receipt_deadline):
            time.sleep(0.2)
        if camera_receipt_count(rt, config, replay_camera["id"], "StreamStartedEvent") <= seed_receipts_before:
            raise RuntimeError("physical-restart seed event was not received by the Camera listener")
        if not wait_group_offset(rt, config, seed_event["offset"] + 1, timeout=20):
            raise RuntimeError("Camera consumer group did not commit the seed event before outage")
        stage = "physical restart: read consumer offset before outage"
        committed_before = consumer_offset(rt, config)
        if committed_before != seed_event["offset"] + 1:
            raise RuntimeError("Camera consumer group did not commit the seed event before outage")
        pause_db(rt, config)
        try:
            stage = "physical restart: receive uncommitted record"
            receipts_before_physical = camera_receipt_count(rt, config, replay_camera["id"], "StreamStartedEvent")
            physical_event = publish_status(config, publish_record, replay_camera, "v1", "started")
            wait_for_camera_receipt(rt, config, replay_camera["id"],
                                    minimum_count=receipts_before_physical + 1, timeout=20)
            committed_during_failure = consumer_offset(rt, config)
            if committed_during_failure != physical_event["offset"]:
                raise RuntimeError("Kafka committed the record before its failed database transaction")
            stage = "physical restart: terminate consumer process"
            rt.compose(config, "kill", "-s", "SIGKILL", "camera-service", timeout=30)
        finally:
            resume_db(rt, config)
        stage = "physical restart: start new consumer process"
        restart = rt.compose(config, "up", "-d", "--no-build", "--no-deps",
                             "camera-service", timeout=120, check=False)
        running = rt.run(["docker", "ps", "--filter",
                          f"label=com.docker.compose.project={project}",
                          "--format", "{{.Names}}\t{{.Status}}"], check=False)
        camera_container = f"{project}-camera-service-1"
        camera_status = next((line.split("\t", 1)[1] for line in running.stdout.splitlines()
                              if line.startswith(camera_container + "\t")), "unavailable")
        if not camera_status.startswith("Up"):
            raise RuntimeError(f"Camera container did not restart (compose exit={restart.returncode}, state={camera_status})")
        rt.wait_for_http(f"http://127.0.0.1:{config['ports']['camera']}/api/cameras",
                         expected={401}, timeout=300)
        stage = "physical restart: verify redelivered event applied"
        if not rt.wait_camera_status(config, replay_camera["id"], "ONLINE", timeout=25):
            raise RuntimeError("uncommitted Kafka event was not applied after Camera process restart")
        stage = "physical restart: verify offset committed"
        # Kafka retains the dead member until the configured 45-second
        # session timeout. Allow bounded rebalance plus listener processing.
        if not wait_group_offset(rt, config, physical_event["offset"] + 1, timeout=90):
            raise RuntimeError("Camera consumer group did not commit the event after restart")
        stage = "physical restart: verify listener redelivery receipt"
        receipts = camera_receipt_count(rt, config, replay_camera["id"], "StreamStartedEvent")
        if receipts < receipts_before_physical + 2:
            raise RuntimeError("same source record was not observed before and after physical restart")
        statuses.append(row("F1-PHYSICAL-REDELIVERY", "PASSED", event_id=physical_event["eventId"],
                            listener_receipts=receipts, committed_before_restart=committed_before,
                            committed_after_restart=physical_event["offset"] + 1,
                            consumer_group="camera-service"))

        # A later valid event advances the Camera watermark; replaying an older
        # DLT status must not roll that state backward.
        stale_time = "2020-01-01T00:00:00Z"
        stage = "stale replay and subsequent event"
        pause_db(rt, config)
        try:
            stale_dlt_start = rt.kafka_topic_end_offset(config, "stream.events.DLT", 0)
            stale_event = publish_status(config, publish_record, baseline_camera, "v1", "started",
                                         event_time=stale_time)
            stale_dlt = wait_for_dlt(rt, config, stale_dlt_start, timeout=45)
        finally:
            resume_db(rt, config)
        newer_event = publish_status(config, publish_record, baseline_camera, "v1", "stopped")
        if not rt.wait_camera_status(config, baseline_camera["id"], "OFFLINE", timeout=20):
            raise RuntimeError("subsequent valid lifecycle event was not processed")
        before = rt.camera_state(config, baseline_camera["id"])
        stale_args = replay_args(config, state, operator_file, audit, operator,
                                 stale_event["eventId"], stale_dlt)
        invoke_replay(stale_args, expect_success=True)
        after = rt.camera_state(config, baseline_camera["id"])
        if after != before:
            raise RuntimeError("stale DLT replay changed a newer Camera state")
        statuses.append(row("F2-STALE-REPLAY-AND-FOLLOWUP", "PASSED",
                            stale_event_id=stale_event["eventId"],
                            newer_event_id=newer_event["eventId"], final_status=after[0]))

    except Exception as error:
        statuses.append(row("F2-ACCEPTANCE", "FAILED", stage=stage, error_type=type(error).__name__))
        print(f"F.2 isolated runtime acceptance failed at {stage}: {type(error).__name__}", file=sys.stderr)
    finally:
        for item in statuses:
            with evidence.open("a", encoding="utf-8") as output:
                output.write(json.dumps({"project": project, "at": rt.utc_now(), **item},
                                        sort_keys=True) + "\n")
        try:
            rt.stop_and_verify(config, baseline)
        except Exception as error:
            print(f"F.2 isolated stop verification failed: {type(error).__name__}", file=sys.stderr)
            statuses.append(row("F2-CLEANUP", "FAILED", error_type=type(error).__name__))
    print(json.dumps(statuses, sort_keys=True))
    return 0 if statuses and all(item["status"] == "PASSED" for item in statuses) else 1


def publish_status(config, publish, camera, mode, status, event_time=None):
    import datetime as dt
    import uuid
    camera_id = camera["id"]
    tenant_id = camera["tenant_id"]
    event_id = str(uuid.uuid4())
    correlation = "phase34f2-" + uuid.uuid4().hex
    created = event_time or dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if status == "stopped":
        payload, event_type = {"eventId": event_id, "cameraId": camera_id, "stoppedAt": created}, "StreamStoppedEvent"
    else:
        payload, event_type = {"eventId": event_id, "cameraId": camera_id,
                               "hlsUrl": "http://127.0.0.1:1/f2-test/index.m3u8",
                               "startedAt": created}, "StreamStartedEvent"
    metadata = {"eventId": event_id, "eventType": event_type, "schemaVersion": 1,
                "resourceId": camera_id, "tenantId": tenant_id, "correlationId": correlation,
                "eventCreatedAt": created}
    start = __import__("runtime").kafka_topic_end_offset(config, "stream.events", 0)
    publish(config, {"topic": "stream.events", "key": camera_id, "mode": "v1",
                     "typeId": f"com.coltrack.events.{event_type}",
                     "metadata": metadata, "payload": payload}, allow_application_topics=True)
    deadline = time.monotonic() + 8
    end = start
    while end == start and time.monotonic() < deadline:
        time.sleep(0.1)
        end = __import__("runtime").kafka_topic_end_offset(config, "stream.events", 0)
    if end != start + 1:
        raise RuntimeError("F.2 source record did not append exactly once")
    return {"eventId": event_id, "correlationId": correlation, "offset": start}


def pause_db(rt, config):
    result = rt.compose(config, "pause", "streaming-postgres", timeout=30, check=False)
    listed = rt.run(["docker", "ps", "-a", "--filter",
                     f"label=com.docker.compose.project={config['project']}",
                     "--format", "{{.Names}}\t{{.Status}}"], check=False)
    target = f"{config['project']}-streaming-postgres-1"
    statuses = {line.split("\t", 1)[0]: line.split("\t", 1)[1]
                for line in listed.stdout.splitlines() if "\t" in line}
    observed_status = statuses.get(target, "unavailable")
    # Docker Compose can return a nonzero status after Docker has already
    # paused the container. The observed container state is authoritative.
    if "Paused" not in observed_status:
        raise RuntimeError(f"isolated PostgreSQL pause did not take effect (exit={result.returncode}, state={observed_status})")


def resume_db(rt, config):
    rt.compose(config, "unpause", "streaming-postgres", timeout=30)
    rt.compose(config, "exec", "-T", "streaming-postgres", "pg_isready", "-U", "streaming_admin",
               "-d", "streaming", timeout=30)


def ensure_dlt_topic(rt, config):
    rt.kafka_exec(config, "kafka-topics.sh", ["--bootstrap-server", "kafka:29092", "--create",
                   "--if-not-exists", "--topic", "stream.events.DLT", "--partitions", "1",
                   "--replication-factor", "1"], timeout=20)


def wait_for_dlt(rt, config, start_offset, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        end_offset = rt.kafka_topic_end_offset(config, "stream.events.DLT", 0)
        if end_offset > start_offset:
            return {"partition": 0, "offset": start_offset, "end_offset": end_offset}
        time.sleep(0.3)
    raise RuntimeError("bounded observation did not see a new DLT offset")


def wait_for_camera_receipt(rt, config, camera_id, minimum_count, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if camera_receipt_count(rt, config, camera_id, "StreamStartedEvent") >= minimum_count:
            return
        time.sleep(0.15)
    raise RuntimeError("Camera listener did not receive the pending source record")


def consumer_offset(rt, config):
    result = rt.kafka_exec(config, "kafka-consumer-groups.sh", ["--bootstrap-server", "kafka:29092",
                           "--describe", "--group", "camera-service"], timeout=20, check=False)
    if result.returncode:
        raise RuntimeError(f"Camera consumer group offset query failed (exit={result.returncode})")
    for line in result.stdout.splitlines():
        fields = line.split()
        # Kafka's group-wide describe format is GROUP TOPIC PARTITION
        # CURRENT-OFFSET; retain compatibility with topic-first output too.
        if len(fields) >= 4 and fields[0] == "camera-service" and fields[1] == "stream.events":
            return int(fields[3])
        if len(fields) >= 3 and fields[0] == "stream.events":
            return int(fields[2])
    raise RuntimeError("Camera consumer group offset is unavailable")


def wait_group_offset(rt, config, expected, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            # A preceding retry or already-enqueued record may advance the
            # same partition beyond this offset before the poll observes it.
            if consumer_offset(rt, config) >= expected:
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def camera_receipt_count(rt, config, camera_id, event_type):
    result = rt.compose(config, "logs", "--no-color", "camera-service", check=False)
    text = result.stdout or ""
    needle = f"Received stream event type={event_type} cameraId={camera_id}"
    return text.count(needle)


def replay_args(config, state, operator_file, audit, operator, event_id, dlt):
    return ["--bootstrap-servers", f"localhost:{config['ports']['kafka']}",
            "--dlt-topic", "stream.events.DLT", "--partition", str(dlt["partition"]),
            "--offset", str(dlt["offset"]), "--event-id", event_id,
            "--operator", operator, "--ticket", "CHG-F2-ACCEPTANCE",
            "--operators-file", str(operator_file), "--audit-file", str(audit)]


def invoke_replay(args, *, operator_override=None, expect_success):
    import shlex
    values = list(args)
    if operator_override:
        values[values.index("--operator") + 1] = operator_override
    result = subprocess.run(["./gradlew", "--no-daemon", "--no-parallel", "--max-workers=1",
                             ":common:common-kafka:streamingDltReplay", "--args=" + shlex.join(values)],
                            cwd=Path(__file__).resolve().parents[2], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if expect_success and result.returncode:
        raise RuntimeError("authorized DLT replay command did not publish")
    if not expect_success and result.returncode == 0:
        raise RuntimeError("unauthorized or repeated DLT replay was accepted")
    return result.returncode


def row(scenario, status, **details):
    return {"scenario": scenario, "status": status, **details}


if __name__ == "__main__":
    raise SystemExit(main())
