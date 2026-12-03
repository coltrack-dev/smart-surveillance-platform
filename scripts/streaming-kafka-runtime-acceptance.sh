#!/usr/bin/env bash
set -euo pipefail

if (($# == 0)); then
  echo "usage: streaming-kafka-runtime-acceptance.sh [docker compose options]" >&2
  exit 2
fi

exec docker compose "$@" exec -T kafka /bin/bash -euc '
umask 077
tmp="$(mktemp -d /tmp/streaming-kafka-acceptance.XXXXXX)"
trap '\''rm -rf "$tmp"'\'' EXIT
stage=initialization
trap '\''code=$?; echo "FAIL: Kafka acceptance stage=${stage:-unknown} exit=$code" >&2; exit "$code"'\'' ERR
producer=/opt/kafka/bin/kafka-console-producer.sh
consumer=/opt/kafka/bin/kafka-console-consumer.sh
topics=/opt/kafka/bin/kafka-topics.sh
groups=/opt/kafka/bin/kafka-consumer-groups.sh
configs=/opt/kafka/bin/kafka-configs.sh
admin_config="$tmp/admin.properties"

write_config() {
  local file="$1" user="$2" password_var="$3"
  local password="${!password_var:-}"
  test -n "$password"
  printf "security.protocol=SASL_PLAINTEXT\\nsasl.mechanism=PLAIN\\nsasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username=\\\"%s\\\" password=\\\"%s\\\";\\n" \
    "$user" "$password" > "$file"
}
write_config "$admin_config" streaming_admin STREAMING_KAFKA_ADMIN_PASSWORD
write_config "$tmp/camera.properties" camera_service STREAMING_KAFKA_CAMERA_SERVICE_PASSWORD
write_config "$tmp/stream.properties" stream_service STREAMING_KAFKA_STREAM_SERVICE_PASSWORD
write_config "$tmp/dlt.properties" dlt_operator STREAMING_KAFKA_DLT_OPERATOR_PASSWORD
for topic in camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
  retention="$("$configs" --bootstrap-server localhost:29092 --command-config "$admin_config" \
    --entity-type topics --entity-name "$topic" --describe)"
  if ! grep -q 'retention.ms=2592000000' <<<"$retention"; then
    echo "FAIL: $topic retention is not 30 days" >&2; exit 12
  fi
done
echo "PASS: all four DLT topics use 30-day retention"
"$groups" --bootstrap-server localhost:29092 --command-config "$admin_config" \
  --group stream-service --topic camera.events --reset-offsets --to-latest --execute >/dev/null 2>&1 || true
"$groups" --bootstrap-server localhost:29092 --command-config "$admin_config" \
  --group streaming-dlt-operator --topic camera.events.DLT --reset-offsets --to-latest --execute >/dev/null 2>&1 || true

nonce="acceptance-$(date +%s)-$$"
stage=authorized-source-produce-and-consume
send() {
  local config="$1" topic="$2" value="$3"
  printf "%s\\n" "$value" | "$producer" --bootstrap-server localhost:29092 \
    --producer.config "$config" --topic "$topic" >/dev/null 2>"$tmp/producer.err"
}
try_send() {
  local config="$1" topic="$2" value="$3"
  printf "%s\\n" "$value" | "$producer" --bootstrap-server localhost:29092 \
    --producer.config "$config" --topic "$topic"
}
expect_denied() {
  local name="$1" pattern="$2"; shift 2
  local command_status=0
  "$@" >"$tmp/denied.out" 2>"$tmp/denied.err" || command_status=$?
  if grep -Eiq "$pattern" "$tmp/denied.err" "$tmp/denied.out"; then
    echo "PASS: $name"
    return
  fi
  if ((command_status == 0)); then
    echo "FAIL: $name unexpectedly succeeded" >&2; exit 10
  else
    echo "FAIL: $name failed without the expected authorization result" >&2; exit 11
  fi
}

send "$tmp/camera.properties" camera.events "$nonce-camera"
got="$("$consumer" --bootstrap-server localhost:29092 --consumer.config "$tmp/stream.properties" \
  --topic camera.events --group stream-service --from-beginning --max-messages 1 --timeout-ms 10000 2>"$tmp/consumer.err")"
test "$got" = "$nonce-camera"
echo "PASS: authenticated Camera producer to authorized Stream consumer/group"

expect_denied "Camera write to Stream-owned topic" "TopicAuthorizationException|TOPIC_AUTHORIZATION_FAILED|not authorized" \
  try_send "$tmp/camera.properties" stream.events "$nonce-denied-topic"
stage=unauthorized-consumer-group
expect_denied "Camera read with unauthorized consumer group" "GroupAuthorizationException|GROUP_AUTHORIZATION_FAILED|not authorized" \
  "$consumer" --bootstrap-server localhost:29092 --consumer.config "$tmp/camera.properties" \
  --topic stream.events --group unauthorized-camera-group --from-beginning --max-messages 1 --timeout-ms 5000

stage=authorized-dlt-operator
send "$admin_config" camera.events.DLT "$nonce-dlt"
got="$("$consumer" --bootstrap-server localhost:29092 --consumer.config "$tmp/dlt.properties" \
  --topic camera.events.DLT --group streaming-dlt-operator --from-beginning --max-messages 1 --timeout-ms 10000 2>"$tmp/dlt-consumer.err")"
test "$got" = "$nonce-dlt"
send "$tmp/dlt.properties" camera.events "$nonce-replay-source"
got="$("$consumer" --bootstrap-server localhost:29092 --consumer.config "$tmp/stream.properties" \
  --topic camera.events --group stream-service --from-beginning --max-messages 1 --timeout-ms 10000 2>"$tmp/source-consumer.err")"
test "$got" = "$nonce-replay-source"
echo "PASS: DLT operator can read its DLT and write only through its allowlisted source ACL"

stage=unauthorized-dlt-operator
expect_denied "application cannot read protected DLT" "TopicAuthorizationException|TOPIC_AUTHORIZATION_FAILED|not authorized" \
  "$consumer" --bootstrap-server localhost:29092 --consumer.config "$tmp/camera.properties" \
  --topic camera.events.DLT --group camera-service --from-beginning --max-messages 1 --timeout-ms 5000
expect_denied "DLT operator cannot write DLT" "TopicAuthorizationException|TOPIC_AUTHORIZATION_FAILED|not authorized" \
  try_send "$tmp/dlt.properties" camera.events.DLT "$nonce-denied-dlt"

stage=bad-password
write_config "$tmp/wrong.properties" camera_service STREAMING_KAFKA_CAMERA_SERVICE_PASSWORD
sed -i "s/password=\\\".*\\\"/password=\\\"invalid-invalid-invalid-invalid-invalid-invalid-invalid-invalid\\\"/" "$tmp/wrong.properties"
expect_denied "invalid Kafka password" "SaslAuthenticationException|SASL_AUTHENTICATION_FAILED|Authentication failed" \
  "$topics" --bootstrap-server localhost:29092 --command-config "$tmp/wrong.properties" --list

echo "PASS: isolated Kafka ACL acceptance completed; credentials were not emitted"
'
