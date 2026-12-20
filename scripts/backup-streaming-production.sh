#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${BACKUP_ENV_FILE:?Set the protected deployment env file path}"
: "${BACKUP_DESTINATION:?Set a protected encrypted backup directory}"
: "${BACKUP_GPG_RECIPIENT:?Set the backup encryption recipient fingerprint}"
: "${STREAMING_AGENT_METRICS_TOKEN_FILE:?Set the protected Agent metrics token file path}"
: "${STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE:?Set the protected Prometheus OIDC client secret file path}"
: "${KEYCLOAK_REALM_IMPORT_FILE:?Set the Keycloak realm import file path}"
[[ "$BACKUP_GPG_RECIPIENT" =~ ^[A-Fa-f0-9]{40}$ ]] || {
  echo "BACKUP_GPG_RECIPIENT must be a full 40-character fingerprint" >&2
  exit 2
}
BACKUP_LOCAL_MODE="${BACKUP_LOCAL_MODE:-false}"
BACKUP_INGRESS_MODE="${BACKUP_INGRESS_MODE:-single-host}"
BACKUP_DLT_REPLAY_ENABLED="${BACKUP_DLT_REPLAY_ENABLED:-true}"
BACKUP_OFFLINE_IMAGES="${BACKUP_OFFLINE_IMAGES:-false}"
case "$BACKUP_OFFLINE_IMAGES" in true|false) ;; *) echo "BACKUP_OFFLINE_IMAGES must be true or false" >&2; exit 2 ;; esac
case "$BACKUP_DLT_REPLAY_ENABLED" in true|false) ;; *) echo "BACKUP_DLT_REPLAY_ENABLED must be true or false" >&2; exit 2 ;; esac
case "$BACKUP_LOCAL_MODE" in
  true) ;;
  false)
    case "$BACKUP_INGRESS_MODE" in
      single-host)
        : "${NGINX_TLS_DIRECTORY:?Set the production TLS certificate directory}"
        : "${STREAMING_NGINX_CONFIG_FILE:?Set the active production Nginx configuration file path}"
        ;;
      customer-ingress)
        : "${CUSTOMER_INGRESS_NGINX_CONFIG:?Set Customer Ingress nginx.conf}"
        : "${CUSTOMER_INGRESS_ROUTES_CONFIG:?Set Customer Ingress customer-routes.conf}"
        : "${CUSTOMER_INGRESS_TLS_DIRECTORY:?Set Customer Ingress TLS directory}"
        ;;
      *) echo "BACKUP_INGRESS_MODE must be single-host or customer-ingress" >&2; exit 2 ;;
    esac
    if [[ "$BACKUP_DLT_REPLAY_ENABLED" == true ]]; then
      : "${STREAMING_DLT_AUDIT_FILE:?Set the protected DLT replay audit journal path}"
      : "${STREAMING_DLT_OPERATORS_FILE:?Set the protected DLT replay operator allowlist path}"
    fi
    ;;
  *) echo "BACKUP_LOCAL_MODE must be true or false" >&2; exit 2 ;;
esac

if (($# == 0)); then
  echo "usage: BACKUP_ENV_FILE=... BACKUP_DESTINATION=... BACKUP_GPG_RECIPIENT=... $0 [docker compose options]" >&2
  exit 2
fi

repo_root="${STREAMING_BACKUP_REPO_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
test -f "$repo_root/scripts/validate-streaming-production-secrets.py" || {
  echo "backup repository root is unavailable" >&2
  exit 1
}
if [[ "$BACKUP_LOCAL_MODE" == true || "$BACKUP_OFFLINE_IMAGES" == true ]]; then
  "$repo_root/scripts/validate-streaming-production-secrets.py" "$BACKUP_ENV_FILE" --local-images
else
  "$repo_root/scripts/validate-streaming-production-secrets.py" "$BACKUP_ENV_FILE"
fi
if [[ "$BACKUP_OFFLINE_IMAGES" == true && "$BACKUP_LOCAL_MODE" != true ]]; then
  : "${BACKUP_BASELINE_RELEASE_MANIFEST:?Set verified baseline release manifest}"
  : "${BACKUP_BASELINE_IMAGES_ENV:?Set verified baseline image mapping}"
fi

require_private_file() {
  local path="$1" label="$2" info mode parent_mode
  test -f "$path" && test ! -L "$path" || { echo "$label must be a regular, non-symlink file" >&2; exit 1; }
  info="$(stat -c '%u:%a' "$path")"
  mode="${info#*:}"
  [[ "${info%%:*}" == "0" || "${info%%:*}" == "$(id -u)" ]] || { echo "$label has an unexpected owner" >&2; exit 1; }
  if (( (8#$mode & 077) != 0 )); then
    parent_mode="$(stat -c '%a' "$(dirname "$path")")"
    if [[ "$mode" != "444" ]] || (( (8#$parent_mode & 077) != 0 )); then
      echo "$label grants group or other access outside a protected directory" >&2
      exit 1
    fi
  fi
}

dest="$BACKUP_DESTINATION"
test -d "$dest" || { echo "backup destination must be a pre-mounted directory" >&2; exit 1; }
mode="$(stat -c '%a' "$dest")"
if (( (8#$mode & 077) != 0 )); then
  echo "backup destination must not grant group or other access" >&2
  exit 1
fi

stage="$(mktemp -d "${TMPDIR:-/var/tmp}/streaming-backup.XXXXXX")"
archive="${TMPDIR:-/var/tmp}/streaming-backup.$$.tar.gz"
encrypted_tmp="$dest/.streaming-backup.$$.gpg"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
final="$dest/streaming-$timestamp.tar.gz.gpg"
test ! -e "$final" || { echo "backup output already exists; refusing to overwrite" >&2; exit 1; }
cleanup() { rm -rf -- "$stage"; rm -f -- "$archive" "$encrypted_tmp"; }
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

compose=(docker compose "$@")
if [[ "$BACKUP_OFFLINE_IMAGES" == true && "$BACKUP_LOCAL_MODE" != true ]]; then
  "${compose[@]}" config --format json > "$stage/effective-compose.json"
  "$repo_root/scripts/validate-backup-offline-images.py" "$BACKUP_ENV_FILE" "$BACKUP_BASELINE_RELEASE_MANIFEST" "$BACKUP_BASELINE_IMAGES_ENV" "$stage/effective-compose.json" "$stage/image-inventory.json"
  rm -f "$stage/effective-compose.json"
fi
"${compose[@]}" exec -T streaming-postgres pg_dump -U streaming_admin -d streaming -Fc > "$stage/streaming-db.dump"
"${compose[@]}" exec -T keycloak-postgres pg_dump -U keycloak -d keycloak -Fc > "$stage/keycloak-db.dump"

"${compose[@]}" exec -T kafka /bin/bash -euc '
  umask 077
  client="$(mktemp /tmp/streaming-kafka-backup.XXXXXX.properties)"
  trap '\''rm -f "$client"'\'' EXIT
  printf "security.protocol=SASL_PLAINTEXT\nsasl.mechanism=PLAIN\nsasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username=\\\"streaming_admin\\\" password=\\\"%s\\\";\n" \
    "$STREAMING_KAFKA_ADMIN_PASSWORD" > "$client"
  /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:29092 --command-config "$client" --describe
  /opt/kafka/bin/kafka-acls.sh --bootstrap-server kafka:29092 --command-config "$client" --list
  /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:29092 --command-config "$client" --list
  for topic in camera.events.DLT stream.events.DLT camera.websocket.events.DLT stream.websocket.events.DLT; do
    /opt/kafka/bin/kafka-configs.sh --bootstrap-server kafka:29092 --command-config "$client" \
      --entity-type topics --entity-name "$topic" --describe
  done
' > "$stage/kafka-topics-acls-groups.txt"

cp "$BACKUP_ENV_FILE" "$stage/streaming-production.env"
cp "$repo_root/docker-compose.streaming.yml" "$repo_root/docker-compose.streaming.production.yml" \
  "$repo_root/docker/streaming-db-roles.sql" "$repo_root/docker/streaming-db-init.sql" \
  "$repo_root/docker/002-streaming-initial-owners.sql" "$repo_root/deploy/nginx/streaming-edge.conf.example" \
  "$repo_root/deploy/nginx/streaming-forwarded-headers.conf" \
  "$repo_root/deploy/monitoring/streaming-production.yml" "$repo_root/deploy/monitoring/streaming-alerts.yml" \
  "$repo_root/deploy/monitoring/blackbox.yml" "$repo_root/deploy/monitoring/alertmanager.yml.example" \
  "$repo_root/deploy/monitoring/prometheus-web.yml.example" \
  "$repo_root/docker/streaming-db-monitor-role.sql" "$repo_root/docker/keycloak-db-monitor-role.sql" \
  "$repo_root/scripts/streaming-kafka-provision.sh" "$repo_root/scripts/generate-streaming-redis-acl.py" "$stage/"

realm_import_available=false
if [[ -f "$KEYCLOAK_REALM_IMPORT_FILE" && ! -L "$KEYCLOAK_REALM_IMPORT_FILE" ]]; then
  realm_import_available=true
elif [[ "$BACKUP_LOCAL_MODE" != true ]]; then
  echo "configured Keycloak realm import is unavailable" >&2
  exit 1
fi
if [[ "$BACKUP_LOCAL_MODE" != true ]]; then
  if [[ "$BACKUP_INGRESS_MODE" == single-host ]]; then
    test -d "$NGINX_TLS_DIRECTORY" && test -f "$NGINX_TLS_DIRECTORY/privatekey.pem" && test -f "$STREAMING_NGINX_CONFIG_FILE" || { echo "single-host TLS or Nginx config is unavailable" >&2; exit 1; }
  else
    test -f "$CUSTOMER_INGRESS_NGINX_CONFIG" && test -f "$CUSTOMER_INGRESS_ROUTES_CONFIG" && test -d "$CUSTOMER_INGRESS_TLS_DIRECTORY" || { echo "Customer Ingress config or TLS directory is unavailable" >&2; exit 1; }
    test -f "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.crt" && test -f "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.key" || { echo "Customer Ingress browser certificate/key is unavailable" >&2; exit 1; }
    cmp -s <(openssl x509 -in "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.crt" -pubkey -noout) <(openssl pkey -in "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.key" -pubout) || { echo "Customer Ingress certificate and key do not match" >&2; exit 1; }
  fi
fi
test -f "$STREAMING_AGENT_METRICS_TOKEN_FILE" || { echo "Agent metrics token file is unavailable" >&2; exit 1; }
test -f "$STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE" || { echo "monitoring client secret file is unavailable" >&2; exit 1; }
test -f "$STREAMING_POSTGRES_MONITOR_PASSWORD_FILE" || { echo "Streaming PostgreSQL monitor password file is unavailable" >&2; exit 1; }
test -f "$STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE" || { echo "Keycloak PostgreSQL monitor password file is unavailable" >&2; exit 1; }
test -f "$STREAMING_REDIS_MONITOR_PASSWORD_FILE" || { echo "Redis monitor password file is unavailable" >&2; exit 1; }
test -f "$STREAMING_KAFKA_MONITOR_PASSWORD_FILE" || { echo "Kafka monitor password file is unavailable" >&2; exit 1; }
test -f "$STREAMING_PROMETHEUS_WEB_CONFIG_FILE" || { echo "Prometheus web-auth config is unavailable" >&2; exit 1; }
test -f "$STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE" || { echo "Prometheus health password file is unavailable" >&2; exit 1; }
test -f "$STREAMING_ALERTMANAGER_CONFIG_FILE" || { echo "Alertmanager config is unavailable" >&2; exit 1; }
test -f "$STREAMING_REDIS_ACL_FILE" || { echo "Redis ACL file is unavailable" >&2; exit 1; }
test -f "$STREAMING_REDIS_EXPORTER_PASSWORDS_FILE" || { echo "Redis exporter password file is unavailable" >&2; exit 1; }
local_dlt_audit_file="${STREAMING_DLT_AUDIT_FILE:-}"
local_dlt_operators_file="${STREAMING_DLT_OPERATORS_FILE:-}"
if [[ "$BACKUP_LOCAL_MODE" != true && "$BACKUP_DLT_REPLAY_ENABLED" == true ]]; then
  test -f "$STREAMING_DLT_AUDIT_FILE" || { echo "DLT replay audit journal is unavailable" >&2; exit 1; }
  test -f "$STREAMING_DLT_OPERATORS_FILE" || { echo "DLT replay operator allowlist is unavailable" >&2; exit 1; }
fi
if [[ "$realm_import_available" == true ]]; then
  require_private_file "$KEYCLOAK_REALM_IMPORT_FILE" "Keycloak realm import"
fi
if [[ "$BACKUP_LOCAL_MODE" != true && "$BACKUP_DLT_REPLAY_ENABLED" == true ]]; then
  require_private_file "$STREAMING_DLT_AUDIT_FILE" "DLT replay audit journal"
  require_private_file "$STREAMING_DLT_OPERATORS_FILE" "DLT replay operator allowlist"
else
  if [[ -n "$local_dlt_audit_file" ]]; then
    require_private_file "$local_dlt_audit_file" "DLT replay audit journal"
  fi
  if [[ -n "$local_dlt_operators_file" ]]; then
    require_private_file "$local_dlt_operators_file" "DLT replay operator allowlist"
  fi
fi
require_private_file "$STREAMING_AGENT_METRICS_TOKEN_FILE" "Agent metrics token"
require_private_file "$STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE" "monitoring client secret"
require_private_file "$STREAMING_POSTGRES_MONITOR_PASSWORD_FILE" "Streaming PostgreSQL monitor password"
require_private_file "$STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE" "Keycloak PostgreSQL monitor password"
require_private_file "$STREAMING_REDIS_MONITOR_PASSWORD_FILE" "Redis monitor password"
require_private_file "$STREAMING_KAFKA_MONITOR_PASSWORD_FILE" "Kafka monitor password"
require_private_file "$STREAMING_PROMETHEUS_WEB_CONFIG_FILE" "Prometheus web-auth config"
require_private_file "$STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE" "Prometheus health password"
require_private_file "$STREAMING_ALERTMANAGER_CONFIG_FILE" "Alertmanager config"
require_private_file "$STREAMING_REDIS_ACL_FILE" "Redis ACL file"
require_private_file "$STREAMING_REDIS_EXPORTER_PASSWORDS_FILE" "Redis exporter password file"
if [[ "$BACKUP_LOCAL_MODE" != true ]]; then
  if [[ "$BACKUP_INGRESS_MODE" == single-host ]]; then
    require_private_file "$NGINX_TLS_DIRECTORY/privatekey.pem" "TLS private key"
  else
    require_private_file "$CUSTOMER_INGRESS_NGINX_CONFIG" "Customer Ingress nginx.conf"
    require_private_file "$CUSTOMER_INGRESS_ROUTES_CONFIG" "Customer Ingress routes config"
    require_private_file "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.crt" "Customer Ingress browser certificate"
    require_private_file "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.key" "Customer Ingress browser private key"
  fi
fi
if [[ "$realm_import_available" == true ]]; then
  cp "$KEYCLOAK_REALM_IMPORT_FILE" "$stage/keycloak-realm-import.json"
fi
cp "$STREAMING_AGENT_METRICS_TOKEN_FILE" "$stage/streaming-agent-metrics-token"
cp "$STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE" "$stage/streaming-monitoring-oidc-client-secret"
cp "$STREAMING_POSTGRES_MONITOR_PASSWORD_FILE" "$stage/streaming-postgres-monitor-password"
cp "$STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE" "$stage/keycloak-postgres-monitor-password"
cp "$STREAMING_REDIS_MONITOR_PASSWORD_FILE" "$stage/streaming-redis-monitor-password"
cp "$STREAMING_KAFKA_MONITOR_PASSWORD_FILE" "$stage/streaming-kafka-monitor-password"
cp "$STREAMING_PROMETHEUS_WEB_CONFIG_FILE" "$stage/prometheus-web.yml"
cp "$STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE" "$stage/prometheus-health-password"
cp "$STREAMING_ALERTMANAGER_CONFIG_FILE" "$stage/alertmanager.yml"
cp "$STREAMING_REDIS_ACL_FILE" "$stage/redis-users.acl"
cp "$STREAMING_REDIS_EXPORTER_PASSWORDS_FILE" "$stage/redis-exporter-passwords.json"
if [[ "$BACKUP_LOCAL_MODE" != true ]]; then
  if [[ "$BACKUP_INGRESS_MODE" == single-host ]]; then
    cp "$STREAMING_NGINX_CONFIG_FILE" "$stage/streaming-edge-active.conf"
    cp -R "$NGINX_TLS_DIRECTORY" "$stage/nginx-tls"
  else
    mkdir -m 700 -p "$stage/customer-ingress/tls"
    cp "$CUSTOMER_INGRESS_NGINX_CONFIG" "$stage/customer-ingress/nginx.conf"
    cp "$CUSTOMER_INGRESS_ROUTES_CONFIG" "$stage/customer-ingress/customer-routes.conf"
    cp "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.crt" "$stage/customer-ingress/tls/browser.crt"
    cp "$CUSTOMER_INGRESS_TLS_DIRECTORY/browser.key" "$stage/customer-ingress/tls/browser.key"
  fi
  if [[ "$BACKUP_DLT_REPLAY_ENABLED" == true ]]; then
    cp "$STREAMING_DLT_AUDIT_FILE" "$stage/dlt-replay-audit.jsonl"
    cp "$STREAMING_DLT_OPERATORS_FILE" "$stage/dlt-replay-operators.txt"
  else
    printf 'DLT Replay is explicitly disabled for this rollout; audit journal and operator allowlist are absent and were not fabricated. Kafka DLT topics, records, offsets and consumer groups remain in the separately preserved Kafka volume.\n' >> "$stage/README.txt"
  fi
elif [[ -n "$local_dlt_audit_file" && -f "$local_dlt_audit_file" ]]; then
  require_private_file "$local_dlt_audit_file" "DLT replay audit journal"
  cp "$local_dlt_audit_file" "$stage/dlt-replay-audit.jsonl"
fi
if [[ "$BACKUP_LOCAL_MODE" == true && -n "$local_dlt_operators_file" && -f "$local_dlt_operators_file" ]]; then
  require_private_file "$local_dlt_operators_file" "DLT replay operator allowlist"
  cp "$local_dlt_operators_file" "$stage/dlt-replay-operators.txt"
fi

cat > "$stage/README.txt" <<EOF
Streaming logical backup created at $timestamp UTC.
Databases: streaming, keycloak. Kafka backup: topic/ACL/consumer-group metadata listing.
This archive contains secrets and encryption keys. Keep encrypted and access-controlled.
Kafka records and offsets remain in the broker data volume and are not included in this logical backup.
For Kafka payload/offset recovery, quiesce producers and consumers, stop the broker, take an encrypted off-host cold snapshot of the complete project Kafka volume, and restore it before Kafka starts. The logical metadata archive alone is insufficient.
EOF
if [[ "$BACKUP_LOCAL_MODE" == true ]]; then
  printf 'Local rehearsal mode: host Nginx/TLS and production DLT replay files are not configured and are not present in this archive.\n' >> "$stage/README.txt"
  if [[ "$realm_import_available" != true ]]; then
    printf 'No Keycloak realm-import JSON was configured as a regular file. The persisted realm is contained in keycloak-db.dump; the original configured path and filesystem state are preserved in the cold deployment backup. Do not restore this logical archive onto an empty Keycloak database without a separately reviewed realm seed.\n' >> "$stage/README.txt"
  fi
fi
(cd "$stage" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
 (cd "$stage" && sha256sum -c SHA256SUMS >/dev/null)
for dump in "$stage/streaming-db.dump" "$stage/keycloak-db.dump"; do
  "${compose[@]}" exec -T streaming-postgres pg_restore --list < "$dump" >/dev/null
done
tar -C "$stage" -czf "$archive" .
gpg --batch --yes --trust-model always --encrypt --recipient "$BACKUP_GPG_RECIPIENT" --output "$encrypted_tmp" "$archive"
chmod 600 "$encrypted_tmp"
gpg --batch --list-only --list-packets "$encrypted_tmp" >/dev/null 2>&1
mv -- "$encrypted_tmp" "$final"
chmod 600 "$final"
echo "Encrypted backup staged for recipient-side decrypt verification: $final"
