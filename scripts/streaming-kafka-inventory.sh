#!/usr/bin/env bash
set -euo pipefail

if (($# == 0)); then
  echo "usage: streaming-kafka-inventory.sh [docker compose options]" >&2
  exit 2
fi

exec docker compose "$@" exec -T kafka /bin/bash -se <<'KAFKA_INVENTORY'
umask 077
test -n "${STREAMING_KAFKA_ADMIN_PASSWORD:-}"
client="$(mktemp /tmp/streaming-kafka-inventory.XXXXXX.properties)"
topics_out="$(mktemp /tmp/streaming-kafka-topics.XXXXXX.txt)"
acls_out="$(mktemp /tmp/streaming-kafka-acls.XXXXXX.txt)"
describe_out="$(mktemp /tmp/streaming-kafka-describe.XXXXXX.txt)"
trap 'rm -f "$client" "$topics_out" "$acls_out" "$describe_out"' EXIT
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

measure topics-list "$topics_out" "$topics" --bootstrap-server "$bootstrap" --command-config "$client" --list
measure acls-list "$acls_out" "$acls" --bootstrap-server "$bootstrap" --command-config "$client" --list
measure topics-describe "$describe_out" "$topics" --bootstrap-server "$bootstrap" --command-config "$client" --describe
printf 'topic_count=%s\n' "$(wc -l < "$topics_out" | tr -d ' ')"
printf 'topics:\n'
cat "$topics_out"
printf 'described_topic_count=%s\n' "$(grep -c '^Topic:' "$describe_out" || true)"
printf 'topic_descriptions:\n'
grep '^Topic:' "$describe_out" || true
printf 'acl_entry_count=%s\n' "$(grep -c 'principal=' "$acls_out" || true)"
printf 'acl_inventory:\n'
cat "$acls_out"
for topic in camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  measure "dlt-retention-$topic" /dev/null "$configs" --bootstrap-server "$bootstrap" --command-config "$client" --entity-type topics --entity-name "$topic" --describe
done
KAFKA_INVENTORY
