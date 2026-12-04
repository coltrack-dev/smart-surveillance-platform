#!/usr/bin/env bash
set -euo pipefail

if (($# == 0)); then
  echo "usage: streaming-kafka-provision.sh [docker compose options, e.g. -p PROJECT -f FILE ...]" >&2
  exit 2
fi

# The admin secret stays inside the Kafka container environment and is written
# only to a mode-0600 temporary client file. Do not enable shell tracing here.
exec docker compose "$@" exec -T kafka /bin/bash -euc '
umask 077
test -n "${STREAMING_KAFKA_ADMIN_PASSWORD:-}"
client="$(mktemp /tmp/streaming-kafka-admin.XXXXXX.properties)"
trap '\''rm -f "$client"'\'' EXIT
printf "security.protocol=SASL_PLAINTEXT\nsasl.mechanism=PLAIN\nsasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username=\\\"streaming_admin\\\" password=\\\"%s\\\";\n" \
  "$STREAMING_KAFKA_ADMIN_PASSWORD" > "$client"
topics=/opt/kafka/bin/kafka-topics.sh
acls=/opt/kafka/bin/kafka-acls.sh
configs=/opt/kafka/bin/kafka-configs.sh
bootstrap=localhost:29092

create_topic() {
  "$topics" --bootstrap-server "$bootstrap" --command-config "$client" \
    --create --if-not-exists --topic "$1" --partitions 3 --replication-factor 1
}
create_dlt() {
  create_topic "$1"
  "$configs" --bootstrap-server "$bootstrap" --command-config "$client" \
    --entity-type topics --entity-name "$1" --alter --add-config retention.ms=2592000000
}
topic_acl() {
  "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
    --allow-principal "User:$1" --operation "$2" --operation Describe --topic "$3"
}
consumer_acl() {
  topic_acl "$1" Read "$2"
  "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
    --allow-principal "User:$1" --operation Read --operation Describe --group "$3"
}
producer_acl() {
  topic_acl "$1" Write "$2"
  "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
    --allow-principal "User:$1" --operation IdempotentWrite --cluster
}

for topic in camera.events camera.heartbeat stream.events camera.websocket.events stream.websocket.events; do
  create_topic "$topic"
done
for topic in camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  create_dlt "$topic"
done

# Application source-topic ownership and consumers.
producer_acl camera_service camera.events
producer_acl camera_service camera.heartbeat
producer_acl camera_service camera.websocket.events
consumer_acl stream_service camera.events stream-service
producer_acl stream_service stream.events
producer_acl stream_service stream.websocket.events
consumer_acl camera_service stream.events camera-service
consumer_acl websocket_service camera.websocket.events websocket-service-camera
consumer_acl websocket_service stream.websocket.events websocket-service-stream

# Each retry/DLT owner writes only the DLT for a topic it consumes.
producer_acl stream_service camera.events.DLT
producer_acl camera_service stream.events.DLT
producer_acl websocket_service camera.websocket.events.DLT
producer_acl websocket_service stream.websocket.events.DLT

# The separate replay principal may read DLTs and republish only allowlisted
# source records; the host-side OS allowlist and audit journal remain required.
for topic in camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  consumer_acl dlt_operator "$topic" streaming-dlt-operator
done
for topic in camera.events stream.events camera.websocket.events stream.websocket.events; do
  producer_acl dlt_operator "$topic"
done

# Read-only monitoring identity: it can see topic metadata and consumer-group
# offsets, but cannot read or produce records and cannot administer the broker.
"$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
  --allow-principal User:streaming_monitor --operation Describe --cluster
for topic in camera.events camera.heartbeat stream.events camera.websocket.events stream.websocket.events \
  camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  topic_acl streaming_monitor Describe "$topic"
done
for group in stream-service camera-service websocket-service-camera websocket-service-stream streaming-dlt-operator; do
  "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --add \
    --allow-principal User:streaming_monitor --operation Describe --group "$group"
done

echo "Streaming Kafka topics, ACLs, and DLT retention provisioned; no credentials emitted."
'
