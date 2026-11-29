#!/usr/bin/env python3
"""Kafka console-tool helpers for isolated Phase 3.4 acceptance topics."""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import uuid


class KafkaUtilityError(RuntimeError):
    pass


def _compose(config: dict) -> list[str]:
    from runtime import ROOT, ENV_FILE, OVERRIDE
    return ["docker", "compose", "--project-name", config["project"], "--env-file", str(ENV_FILE),
            "-f", str(ROOT / "docker-compose.streaming.yml"), "-f", str(OVERRIDE)]


def _kafka(config: dict, executable: str, args: list[str], input_text: str | None = None,
           timeout: int = 30) -> subprocess.CompletedProcess[str]:
    command = _compose(config) + ["exec", "-T", "kafka", f"/opt/kafka/bin/{executable}", *args]
    try:
        result = subprocess.run(command, input=input_text, text=True, encoding="utf-8",
                                errors="replace", stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise KafkaUtilityError("Kafka CLI operation failed or timed out") from error
    if result.returncode:
        # CLI diagnostics can include rejected record fragments. Never echo them.
        raise KafkaUtilityError(f"Kafka CLI operation failed ({result.returncode})")
    return result


def _validate_topic(topic: str, allow_application_topics: bool) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,249}", topic):
        raise KafkaUtilityError("invalid topic name")
    if not allow_application_topics and not topic.startswith("phase34c3.acceptance."):
        raise KafkaUtilityError("default Kafka utilities are restricted to the isolated acceptance topic namespace")


def _headers(document: dict) -> tuple[str, str, str]:
    mode = document.get("mode", "legacy")
    metadata = document.get("metadata") or {}
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    event_id = str(metadata.get("eventId") or uuid.uuid4())
    resource_id = str(metadata.get("resourceId") or document.get("resourceId") or uuid.uuid4())
    event_type = str(metadata.get("eventType") or document.get("eventType") or "AcceptanceSmokeEvent")
    correlation = str(metadata.get("correlationId") or document.get("correlationId") or f"phase34c3-{uuid.uuid4().hex}")
    tenant = metadata.get("tenantId", document.get("tenantId"))
    version = int(metadata.get("schemaVersion", 1))
    if mode == "legacy":
        return "", event_id, correlation
    if mode == "legacy-correlation":
        return f"correlationId:{correlation}", event_id, correlation
    fields = [("eventId", event_id), ("eventType", event_type), ("schemaVersion", str(version)),
              ("resourceId", resource_id)]
    if mode == "wrong-tenant" and not tenant:
        tenant = str(uuid.uuid4())
    if tenant and mode != "missing-tenant":
        fields.append(("tenantId", str(tenant)))
    fields.append(("correlationId", correlation))
    if metadata.get("causationId"):
        fields.append(("causationId", str(metadata["causationId"])))
    fields.append(("eventCreatedAt", str(metadata.get("eventCreatedAt") or now)))
    if mode == "partial":
        fields = [("eventId", event_id), ("schemaVersion", str(version))]
    if mode == "unsupported":
        fields = [(key, "99" if key == "schemaVersion" else value) for key, value in fields]
    if mode not in {"v1", "wrong-tenant", "missing-tenant", "partial", "unsupported"}:
        raise KafkaUtilityError("unsupported metadata mode")
    for key, value in fields:
        if any(char in value for char in ("\t", "\n", ",")):
            raise KafkaUtilityError("metadata contains a reserved Kafka console header delimiter")
    line = ",".join(f"{key}:{value}" for key, value in fields)
    return line, event_id, correlation


def publish_record(config: dict, document: dict, *, allow_application_topics: bool = False) -> dict:
    topic = str(document.get("topic", ""))
    _validate_topic(topic, allow_application_topics)
    payload = document.get("payload")
    if payload is None:
        raise KafkaUtilityError("payload is required")
    value = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"))
    headers, event_id, correlation_id = _headers(document)
    type_id = document.get("typeId")
    if type_id is not None:
        if not isinstance(type_id, str) or not re.fullmatch(r"com\.coltrack\.[A-Za-z0-9_.]+", type_id):
            raise KafkaUtilityError("invalid Spring JSON type identifier")
        headers = f"__TypeId__:{type_id}" + (f",{headers}" if headers else "")
    args = ["--bootstrap-server", "kafka:29092", "--topic", topic]
    key = document.get("key")
    if key is not None:
        if not isinstance(key, str) or not key or any(char in key for char in ("\t", "\n", ",")):
            raise KafkaUtilityError("invalid Kafka record key")
        args.extend(["--property", "parse.key=true", "--property", "key.separator=\t"])
    if headers:
        args.extend(["--property", "parse.headers=true", "--property", "headers.delimiter=\t",
                     "--property", "headers.separator=,"])
        wire = headers + "\t" + (key + "\t" if key is not None else "") + value + "\n"
    else:
        wire = (key + "\t" if key is not None else "") + value + "\n"
    _kafka(config, "kafka-console-producer.sh", args, wire)
    return {"topic": topic, "key": key, "partition": 0, "eventId": event_id, "correlationId": correlation_id,
            "headers": bool(headers), "payload_recorded": False}


def read_records(config: dict, topic: str, *, timeout_ms: int = 10000,
                 max_messages: int = 100, event_id: str | None = None,
                 correlation_id: str | None = None,
                 allow_application_topics: bool = False) -> dict:
    _validate_topic(topic, allow_application_topics)
    group = "phase34c3-reader-" + uuid.uuid4().hex
    result = _kafka(config, "kafka-console-consumer.sh",
                    ["--bootstrap-server", "kafka:29092", "--topic", topic,
                     "--group", group, "--from-beginning", "--max-messages", str(max_messages),
                     "--timeout-ms", str(timeout_ms), "--property", "print.headers=true"],
                    timeout=max(30, timeout_ms // 1000 + 15))
    records = [line for line in result.stdout.splitlines() if line and not line.startswith("Processed a total of")]
    matches = [line for line in records
               if (event_id is None or event_id in line)
               and (correlation_id is None or correlation_id in line)]
    return {"topic": topic, "consumer_group": group, "records_read": len(records),
            "match_count": len(matches), "event_id_matched": event_id is None or bool(matches),
            "correlation_id_matched": correlation_id is None or bool(matches),
            "payload_values_recorded": False}


def main() -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pub = sub.add_parser("publish", help="read a JSON record from stdin and publish it")
    pub.add_argument("--allow-application-topic", action="store_true")
    read = sub.add_parser("read", help="read and filter records without printing their payloads")
    read.add_argument("--topic", required=True)
    read.add_argument("--timeout-ms", type=int, default=10000)
    read.add_argument("--max-messages", type=int, default=100)
    read.add_argument("--event-id")
    read.add_argument("--correlation-id")
    read.add_argument("--allow-application-topic", action="store_true")
    args = parser.parse_args()
    try:
        from runtime import load_config
        config = load_config()
        if args.command == "publish":
            document = json.load(sys.stdin)
            result = publish_record(config, document, allow_application_topics=args.allow_application_topic)
        else:
            result = read_records(config, args.topic, timeout_ms=args.timeout_ms,
                                  max_messages=args.max_messages, event_id=args.event_id,
                                  correlation_id=args.correlation_id,
                                  allow_application_topics=args.allow_application_topic)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (KafkaUtilityError, OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Kafka utility error: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
