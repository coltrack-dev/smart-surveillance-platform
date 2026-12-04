#!/usr/bin/env bash
set -euo pipefail
umask 022
export LC_ALL=C

if (($# != 2)); then
  echo "usage: streaming-container-restart-metrics.sh COMPOSE_PROJECT TEXTFILE_DIRECTORY" >&2
  exit 2
fi

project="$1"
directory="$2"
[[ "$project" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$ ]] || {
  echo "invalid Compose project identifier" >&2; exit 2;
}
[[ "$directory" == /* && -d "$directory" && ! -L "$directory" && -w "$directory" ]] || {
  echo "textfile directory must be an existing writable absolute directory" >&2; exit 1;
}

mapfile -t container_ids < <(docker ps --all --quiet \
  --filter "label=com.docker.compose.project=$project")
((${#container_ids[@]} > 0)) || { echo "no Compose containers found for the selected project" >&2; exit 1; }

declare -A counts=()
for container_id in "${container_ids[@]}"; do
  row="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}} {{.RestartCount}}' \
    "$container_id" 2>/dev/null)" || continue
  read -r service restart_count <<<"$row"
  [[ "$service" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$ && "$restart_count" =~ ^[0-9]+$ ]] || continue
  counts["$service"]=$(( ${counts[$service]:-0} + restart_count ))
done
((${#counts[@]} > 0)) || { echo "no valid Compose restart counters were collected" >&2; exit 1; }

temporary="$(mktemp "$directory/.streaming-container-restarts.XXXXXX")"
trap 'rm -f -- "$temporary"' EXIT
{
  echo '# HELP streaming_container_restarts_total Docker restart count for current Compose container instances.'
  echo '# TYPE streaming_container_restarts_total counter'
  for service in "${!counts[@]}"; do
    printf 'streaming_container_restarts_total{project="%s",service="%s"} %s\n' \
      "$project" "$service" "${counts[$service]}"
  done | sort
  echo '# HELP streaming_container_restart_scan_timestamp_seconds Unix time of the last successful host scan.'
  echo '# TYPE streaming_container_restart_scan_timestamp_seconds gauge'
  printf 'streaming_container_restart_scan_timestamp_seconds{project="%s"} %s\n' \
    "$project" "$(date +%s)"
} >"$temporary"
chmod 0644 "$temporary"
mv -f -- "$temporary" "$directory/streaming-container-restarts.prom"
trap - EXIT
