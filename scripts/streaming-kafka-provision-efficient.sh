#!/usr/bin/env bash
set -euo pipefail

if (($# == 0)); then
  echo "usage: streaming-kafka-provision-efficient.sh [docker compose options]" >&2
  exit 2
fi

check_only=false
if [[ ${1:-} == --check-only ]]; then
  check_only=true
  shift
fi
exec_args=()
if [[ "$check_only" == true ]]; then
  exec_args=(-e STREAMING_KAFKA_CHECK_ONLY=1)
fi
exec docker compose "$@" exec -T "${exec_args[@]}" kafka /bin/bash -se <<'KAFKA_PROVISION'
umask 077
test -n "${STREAMING_KAFKA_ADMIN_PASSWORD:-}"
client="$(mktemp /tmp/streaming-kafka-admin.XXXXXX.properties)"
topics_out="$(mktemp /tmp/streaming-kafka-topics.XXXXXX.txt)"
describe_out="$(mktemp /tmp/streaming-kafka-describe.XXXXXX.txt)"
acls_out="$(mktemp /tmp/streaming-kafka-acls.XXXXXX.txt)"
trap 'rm -f "$client" "$topics_out" "$describe_out" "$acls_out"' EXIT
printf "security.protocol=SASL_PLAINTEXT\nsasl.mechanism=PLAIN\nsasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username=\"streaming_admin\" password=\"%s\";\n" \
  "$STREAMING_KAFKA_ADMIN_PASSWORD" > "$client"

topics=/opt/kafka/bin/kafka-topics.sh
acls=/opt/kafka/bin/kafka-acls.sh
configs=/opt/kafka/bin/kafka-configs.sh
bootstrap=localhost:29092
measure() {
  label="$1"
  output="$2"
  shift 2
  start="$(date +%s%3N)"
  timeout 60s "$@" > "$output"
  end="$(date +%s%3N)"
  printf 'command=%s duration_ms=%s\n' "$label" "$((end - start))"
}

# One authenticated topic description replaces both a separate list request
# and dozens of redundant Kafka JVM invocations on a repeat install.
measure topics-describe "$describe_out" "$topics" --bootstrap-server "$bootstrap" --command-config "$client" --describe
# A fresh broker can legitimately return no topic rows. Keep an empty
# inventory so the idempotent ensure_topic loop below provisions the set.
awk '/^Topic: / { sub(/^Topic: /, ""); sub(/[[:space:]].*$/, ""); print }' "$describe_out" > "$topics_out"
measure acls-list "$acls_out" "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --list

acl_inventory="$(mktemp /tmp/streaming-kafka-acl-inventory.XXXXXX.txt)"
trap 'rm -f "$client" "$topics_out" "$describe_out" "$acls_out" "$acl_inventory"' EXIT
awk '
  /Current ACLs for resource/ {
    resource_type = $0
    sub(/^.*resourceType=/, "", resource_type)
    sub(/,.*/, "", resource_type)
    resource_name = $0
    sub(/^.*name=/, "", resource_name)
    sub(/,.*/, "", resource_name)
  }
  /principal=/ && /host=\*, operation=/ && /permissionType=ALLOW/ {
    principal = $0
    sub(/^.*principal=/, "", principal)
    sub(/,.*/, "", principal)
    operation = $0
    sub(/^.*operation=/, "", operation)
    sub(/,.*/, "", operation)
    print resource_type "|" resource_name "|" principal "|" operation
  }
' "$acls_out" > "$acl_inventory"

created_topics=0
updated_retention=0
added_acls=0
check_only="${STREAMING_KAFKA_CHECK_ONLY:-0}"
ensure_topic() {
  topic="$1"
  if ! grep -Fxq "$topic" "$topics_out"; then
    if [[ "$check_only" == 1 ]]; then
      printf 'missing_topic=%s\n' "$topic"
      created_topics=$((created_topics + 1))
      return
    fi
    timeout 60s "$topics" --bootstrap-server "$bootstrap" --command-config "$client" \
      --create --if-not-exists --topic "$topic" --partitions 3 --replication-factor 1
    printf '%s\n' "$topic" >> "$topics_out"
    created_topics=$((created_topics + 1))
  fi
}
ensure_dlt() {
  topic="$1"
  ensure_topic "$topic"
  if ! grep -F "Topic: $topic" "$describe_out" | grep -Fq 'retention.ms=2592000000'; then
    if [[ "$check_only" == 1 ]]; then
      printf 'missing_dlt_retention=%s\n' "$topic"
      updated_retention=$((updated_retention + 1))
      return
    fi
    timeout 60s "$configs" --bootstrap-server "$bootstrap" --command-config "$client" \
      --entity-type topics --entity-name "$topic" --alter --add-config retention.ms=2592000000
    updated_retention=$((updated_retention + 1))
  fi
}
ensure_acl() {
  resource_type="$1"
  resource_name="$2"
  principal="$3"
  operation="$4"
  case "$operation" in
    Write) operation_key=WRITE ;;
    Read) operation_key=READ ;;
    Describe) operation_key=DESCRIBE ;;
    IdempotentWrite) operation_key=IDEMPOTENT_WRITE ;;
    *) echo "unsupported ACL operation: $operation" >&2; exit 2 ;;
  esac
  key="$resource_type|$resource_name|User:$principal|$operation_key"
  if ! grep -Fxq "$key" "$acl_inventory"; then
    if [[ "$check_only" == 1 ]]; then
      printf 'missing_acl=%s\n' "$key"
      added_acls=$((added_acls + 1))
      return
    fi
    case "$resource_type" in
      TOPIC)
        timeout 60s "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
          --allow-principal "User:$principal" --operation "$operation" --topic "$resource_name"
        ;;
      GROUP)
        timeout 60s "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
          --allow-principal "User:$principal" --operation "$operation" --group "$resource_name"
        ;;
      CLUSTER)
        timeout 60s "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
          --allow-principal "User:$principal" --operation "$operation" --cluster
        ;;
      *) echo "unsupported ACL resource type: $resource_type" >&2; exit 2 ;;
    esac
    printf '%s\n' "$key" >> "$acl_inventory"
    added_acls=$((added_acls + 1))
  fi
}
topic_acl() {
  principal="$1" operation="$2" topic="$3"
  ensure_acl TOPIC "$topic" "$principal" "$operation"
  ensure_acl TOPIC "$topic" "$principal" Describe
}
consumer_acl() {
  principal="$1" topic="$2" group="$3"
  topic_acl "$principal" Read "$topic"
  ensure_acl GROUP "$group" "$principal" Read
  ensure_acl GROUP "$group" "$principal" Describe
}
producer_acl() {
  principal="$1" topic="$2"
  topic_acl "$principal" Write "$topic"
  ensure_acl CLUSTER kafka-cluster "$principal" IdempotentWrite
}

for topic in camera.events camera.heartbeat stream.events camera.websocket.events stream.websocket.events; do
  ensure_topic "$topic"
done
for topic in camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  ensure_dlt "$topic"
done

producer_acl camera_service camera.events
producer_acl camera_service camera.heartbeat
producer_acl camera_service camera.websocket.events
consumer_acl stream_service camera.events stream-service
producer_acl stream_service stream.events
producer_acl stream_service stream.websocket.events
consumer_acl camera_service stream.events camera-service
consumer_acl websocket_service camera.websocket.events websocket-service-camera
consumer_acl websocket_service stream.websocket.events websocket-service-stream

producer_acl stream_service camera.events.DLT
producer_acl camera_service stream.events.DLT
producer_acl websocket_service camera.websocket.events.DLT
producer_acl websocket_service stream.websocket.events.DLT
for topic in camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  consumer_acl dlt_operator "$topic" streaming-dlt-operator
done
for topic in camera.events stream.events camera.websocket.events stream.websocket.events; do
  producer_acl dlt_operator "$topic"
done

ensure_acl CLUSTER kafka-cluster streaming_monitor Describe
for topic in camera.events camera.heartbeat stream.events camera.websocket.events stream.websocket.events \
  camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  topic_acl streaming_monitor Describe "$topic"
done
for group in stream-service camera-service websocket-service-camera websocket-service-stream streaming-dlt-operator; do
  ensure_acl GROUP "$group" streaming_monitor Describe
done

printf 'provision_result created_topics=%s updated_dlt_retention=%s added_acls=%s\n' \
  "$created_topics" "$updated_retention" "$added_acls"
if [[ "$check_only" == 1 ]] && ((created_topics + updated_retention + added_acls > 0)); then
  exit 1
fi
KAFKA_PROVISION
