#!/usr/bin/env bash
set -euo pipefail
umask 077

repository_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$repository_root"

: "${RELEASE_VERSION:?Release version is required}"
: "${STREAMING_PUBLIC_API_URL:?Set the public API URL for the player build}"
: "${STREAMING_OIDC_ISSUER_URI:?Set the public OIDC issuer URI for the player build}"
: "${STREAMING_OIDC_REDIRECT_URI:?Set the player redirect URI for the player build}"
: "${RELEASE_MODE:=ghcr}"

for tool in docker git jq sha256sum awk find sort xargs df; do
  command -v "$tool" >/dev/null 2>&1 || { echo "required release tool is missing: ${tool}" >&2; exit 2; }
done

for url in "$STREAMING_PUBLIC_API_URL" "$STREAMING_OIDC_ISSUER_URI" "$STREAMING_OIDC_REDIRECT_URI"; do
  [[ "$url" != *$'\n'* && "$url" != *$'\r'* ]] || { echo "player build URLs must not contain line breaks" >&2; exit 2; }
done

[[ "$RELEASE_VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([.-][A-Za-z0-9.-]+)?$ ]] || { echo "release version has an invalid format" >&2; exit 2; }
if [[ "$RELEASE_MODE" == ghcr ]]; then
  [[ "$STREAMING_PUBLIC_API_URL" == https://* ]] || { echo "public API URL must use HTTPS" >&2; exit 2; }
  [[ "$STREAMING_OIDC_ISSUER_URI" == https://*/realms/streaming ]] || { echo "OIDC issuer must use HTTPS and the streaming realm" >&2; exit 2; }
  [[ "$STREAMING_OIDC_REDIRECT_URI" == https://* ]] || { echo "player redirect URI must use HTTPS" >&2; exit 2; }
else
  [[ "$STREAMING_OIDC_ISSUER_URI" == */realms/streaming ]] || { echo "OIDC issuer must use the streaming realm" >&2; exit 2; }
  for url in "$STREAMING_PUBLIC_API_URL" "$STREAMING_OIDC_ISSUER_URI" "$STREAMING_OIDC_REDIRECT_URI"; do
    [[ "$url" == https://* || "$url" == http://localhost* || "$url" == http://127.0.0.1* ]] || {
      echo "local builds allow HTTPS or loopback-only HTTP player origins" >&2; exit 2;
    }
  done
fi

local_storage_roots() {
  local docker_root driver_status containerd_root
  docker_root="$(docker info --format '{{.DockerRootDir}}')"
  [[ -n "$docker_root" ]] || { echo "DockerRootDir could not be read" >&2; return 1; }
  printf '%s\n' "$docker_root"
  driver_status="$(docker info --format '{{json .DriverStatus}}')"
  if [[ "$driver_status" == *io.containerd.snapshotter* ]]; then
    command -v containerd >/dev/null 2>&1 || { echo "containerd is required to check its storage filesystem" >&2; return 1; }
    containerd_root="$(containerd config dump 2>/dev/null | sed -nE "s/^root = ['\"]([^'\"]+)['\"]$/\1/p" | head -n 1)"
    [[ -n "$containerd_root" ]] || { echo "containerd storage root could not be verified" >&2; return 1; }
    printf '%s\n' "$containerd_root"
  fi
}

check_local_build_space() {
  local minimum_gib="$1" minimum_kib storage_path free_kib storage_roots
  minimum_kib="$((minimum_gib * 1024 * 1024))"
  storage_roots="$(local_storage_roots)" || return 1
  while IFS= read -r storage_path; do
    [[ -n "$storage_path" ]] || continue
    free_kib="$(df -Pk "$storage_path" | awk 'NR == 2 {print $4}')"
    [[ "$free_kib" =~ ^[0-9]+$ && "$free_kib" -ge "$minimum_kib" ]] || {
      echo "stopping local build: storage filesystem for ${storage_path} has less than ${minimum_gib} GiB free" >&2
      return 1
    }
  done <<< "$storage_roots"
}

if [[ "$RELEASE_MODE" == ghcr ]]; then
  : "${GITHUB_REPOSITORY:?GitHub repository context is required}"
  : "${GITHUB_SHA:?Git source revision is required}"
  owner="${GITHUB_REPOSITORY%%/*}"
  owner="${owner,,}"
  registry="ghcr.io/${owner}"
  output="${GITHUB_WORKSPACE:-$(pwd)}/release-output"
elif [[ "$RELEASE_MODE" == local ]]; then
  GITHUB_SHA="$(git rev-parse HEAD)"
  [[ -z "$(git status --porcelain)" ]] || { echo "local release requires a clean Git worktree" >&2; exit 2; }
  command -v flock >/dev/null 2>&1 || { echo "flock is required to serialize local release builds" >&2; exit 2; }
  exec 9>/tmp/smart-surveillance-streaming-local-release.lock
  flock -n 9 || { echo "another local Streaming release build is in progress" >&2; exit 2; }
  registry="surveillance"
  output="${STREAMING_RELEASE_OUTPUT_DIR:-$(pwd)/local-releases/${RELEASE_VERSION}}"
  [[ ! -e "$output" && ! -L "$output" ]] || { echo "local release output already exists; refusing to overwrite it" >&2; exit 2; }
  min_free_gib="${STREAMING_LOCAL_BUILD_MIN_FREE_GIB:-28}"
  [[ "$min_free_gib" =~ ^[0-9]+$ ]] || { echo "STREAMING_LOCAL_BUILD_MIN_FREE_GIB must be an integer" >&2; exit 2; }
  check_local_build_space "$min_free_gib" || exit 2
else
  echo "RELEASE_MODE must be ghcr or local" >&2
  exit 2
fi

validate_build_definition() {
  local service="$1" context="$2" dockerfile="$3"
  local context_path dockerfile_path
  [[ -d "$context" ]] || { echo "missing build context for ${service}: ${context}" >&2; return 1; }
  [[ -f "$dockerfile" ]] || { echo "missing Dockerfile for ${service}: ${dockerfile}" >&2; return 1; }
  context_path="$(realpath -e -- "$context")"
  dockerfile_path="$(realpath -e -- "$dockerfile")"
  case "$dockerfile_path" in
    "$context_path"/*) ;;
    *) echo "Dockerfile for ${service} must be inside its build context" >&2; return 1 ;;
  esac
}

# Validate every context/Dockerfile pair before creating artifacts or starting
# any build. Docker resolves --file paths from the client working directory;
# use repository-root-relative paths for non-root contexts.
validate_build_definition camera-service . Dockerfile.service
validate_build_definition stream-service . Dockerfile.service
validate_build_definition identity-service . Dockerfile.service
validate_build_definition websocket-service . Dockerfile.service
validate_build_definition camera-gateway . Dockerfile.service
validate_build_definition video-ingest-agent agents/video-ingest-agent agents/video-ingest-agent/Dockerfile
validate_build_definition broadcast-player frontend frontend/Dockerfile
validate_build_definition external-gateway . gateways/Dockerfile.external-gateway
validate_build_definition gateway-agent . gateways/Dockerfile.gateway-agent
validate_build_definition gateway-admin . gateways/Dockerfile.gateway-admin

tree="$(git rev-parse "${GITHUB_SHA}^{tree}")"
if [[ "$RELEASE_MODE" == local ]]; then
  mkdir -p "$(dirname "$output")"
  mkdir -m 700 "$output"
else
  mkdir -m 700 -p "$output"
fi
release_env_file="$output/streaming-production-images.env"
if [[ "$RELEASE_MODE" == local ]]; then release_env_file="$output/streaming-local-images.env"; fi
records="$(mktemp "${RUNNER_TEMP:-/tmp}/streaming-release-images.XXXXXX")"
metadata="$(mktemp "${RUNNER_TEMP:-/tmp}/streaming-build-meta.XXXXXX")"
completed=false
trap 'if [[ "$RELEASE_MODE" == local && "$completed" != true ]]; then printf "incomplete\\n" > "$output/BUILD_INCOMPLETE"; chmod 600 "$output/BUILD_INCOMPLETE"; fi; rm -f "$records" "$metadata"' EXIT

release_services=(camera-service stream-service identity-service websocket-service camera-gateway video-ingest-agent broadcast-player external-gateway gateway-agent gateway-admin)
image_repository() {
  case "$1" in
    external-gateway|gateway-agent|gateway-admin) printf '%s/%s' "$registry" "$1" ;;
    *) printf '%s/streaming-%s' "$registry" "$1" ;;
  esac
}

for service in "${release_services[@]}"; do
  image="$(image_repository "$service")"
  for tag in "$RELEASE_VERSION" "sha-${GITHUB_SHA}-${RELEASE_VERSION}"; do
    if [[ "$RELEASE_MODE" == ghcr ]] && docker buildx imagetools inspect "${image}:${tag}" >/dev/null 2>&1; then
      echo "refusing to overwrite an existing release image tag" >&2
      exit 1
    fi
  done
done

if [[ "$RELEASE_MODE" == local ]]; then
  for service in "${release_services[@]}"; do
    if docker image inspect "$(image_repository "$service"):${RELEASE_VERSION}" >/dev/null 2>&1; then
      echo "refusing to overwrite an existing local release image tag" >&2
      exit 1
    fi
  done
fi

build_image() {
  if [[ "$RELEASE_MODE" == local ]]; then check_local_build_space 10; fi
  local service="$1" context="$2" dockerfile="$3" compose_var="$4"
  shift 4
  local image
  image="$(image_repository "$service")"
  local args=("$@")
  local source_label="https://github.com/${GITHUB_REPOSITORY:-local-worktree}"
  if [[ "$RELEASE_MODE" == local ]]; then
    source_label="local-worktree"
    DOCKER_BUILDKIT=1 docker build --platform linux/amd64 \
      --file "$dockerfile" --tag "${image}:${RELEASE_VERSION}" \
      --label "org.opencontainers.image.source=${source_label}" \
      --label "org.opencontainers.image.revision=${GITHUB_SHA}" \
      --label "org.opencontainers.image.version=${RELEASE_VERSION}" \
      --label "org.opencontainers.image.sourceRevision=${GITHUB_SHA}" \
      --build-arg "SOURCE_REVISION=${GITHUB_SHA}" \
      --build-arg "RELEASE_VERSION=${RELEASE_VERSION}" \
      "${args[@]}" "$context"
  else
    docker buildx build \
      --platform linux/amd64 \
      --file "$dockerfile" \
      --tag "${image}:${RELEASE_VERSION}" \
      --tag "${image}:sha-${GITHUB_SHA}-${RELEASE_VERSION}" \
      --label "org.opencontainers.image.source=${source_label}" \
      --label "org.opencontainers.image.revision=${GITHUB_SHA}" \
      --label "org.opencontainers.image.version=${RELEASE_VERSION}" \
      --label "org.opencontainers.image.sourceRevision=${GITHUB_SHA}" \
      --build-arg "SOURCE_REVISION=${GITHUB_SHA}" \
      --build-arg "RELEASE_VERSION=${RELEASE_VERSION}" \
      --cache-from "type=gha,scope=${service}" \
      --cache-to "type=gha,mode=max,scope=${service}" \
      --provenance=true --sbom=true --push --metadata-file "$metadata" \
      "${args[@]}" "$context"
  fi
  local digest image_id reference
  if [[ "$RELEASE_MODE" == local ]]; then
    image_id="$(docker image inspect --format '{{.Id}}' "${image}:${RELEASE_VERSION}")"
    [[ "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "could not verify local image ID" >&2; return 1; }
    digest="$image_id"
    reference="${image}:${RELEASE_VERSION}"
  else
    digest="$(jq -er '.["containerimage.digest"] | select(test("^sha256:[0-9a-f]{64}$"))' "$metadata")"
    image_id="$digest"
    reference="${image}@${digest}"
  fi
  jq -cn --arg name "$service" --arg image "$image" --arg digest "$digest" \
    --arg id "$image_id" --arg reference "$reference" \
    --arg version "$RELEASE_VERSION" --arg revision "$GITHUB_SHA" \
    '{name:$name,tag:"\($image):\($version)",reference:$reference,digest:$digest,imageId:$id,sourceRevision:$revision}' \
    >> "$records"
  printf '%s=%s\n' "$compose_var" "$reference" >> "$release_env_file"
}

: > "$release_env_file"
build_image camera-service . Dockerfile.service STREAMING_PRODUCTION_CAMERA_IMAGE \
  --build-arg GRADLE_MODULE=services:camera-service --build-arg MODULE_DIR=services/camera-service
build_image stream-service . Dockerfile.service STREAMING_PRODUCTION_STREAM_IMAGE \
  --build-arg GRADLE_MODULE=services:stream-service --build-arg MODULE_DIR=services/stream-service
build_image identity-service . Dockerfile.service STREAMING_PRODUCTION_IDENTITY_IMAGE \
  --build-arg GRADLE_MODULE=services:identity-service --build-arg MODULE_DIR=services/identity-service
build_image websocket-service . Dockerfile.service STREAMING_PRODUCTION_WEBSOCKET_IMAGE \
  --build-arg GRADLE_MODULE=services:websocket-service --build-arg MODULE_DIR=services/websocket-service
build_image camera-gateway . Dockerfile.service STREAMING_PRODUCTION_GATEWAY_IMAGE \
  --build-arg GRADLE_MODULE=gateway:camera-gateway --build-arg MODULE_DIR=gateway/camera-gateway
build_image video-ingest-agent agents/video-ingest-agent agents/video-ingest-agent/Dockerfile STREAMING_PRODUCTION_AGENT_IMAGE
build_image broadcast-player frontend frontend/Dockerfile STREAMING_PRODUCTION_PLAYER_IMAGE \
  --build-arg "VITE_API_URL=${STREAMING_PUBLIC_API_URL}" \
  --build-arg VITE_AUTH_MODE=oidc \
  --build-arg "VITE_OIDC_ISSUER_URI=${STREAMING_OIDC_ISSUER_URI}" \
  --build-arg VITE_OIDC_CLIENT_ID=streaming-vue \
  --build-arg VITE_OIDC_REALM=streaming \
  --build-arg "VITE_OIDC_REDIRECT_URI=${STREAMING_OIDC_REDIRECT_URI}"
build_image external-gateway . gateways/Dockerfile.external-gateway EXTERNAL_GATEWAY_IMAGE \
  --build-arg "SOURCE_REVISION=${GITHUB_SHA}" --build-arg "VERSION=${RELEASE_VERSION#v}"
build_image gateway-agent . gateways/Dockerfile.gateway-agent GATEWAY_AGENT_IMAGE \
  --build-arg "SOURCE_REVISION=${GITHUB_SHA}" --build-arg "VERSION=${RELEASE_VERSION#v}"
build_image gateway-admin . gateways/Dockerfile.gateway-admin GATEWAY_ADMIN_IMAGE \
  --build-arg "SOURCE_REVISION=${GITHUB_SHA}" --build-arg "VERSION=${RELEASE_VERSION#v}"

created="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
machine_arch="$(uname -m)"
case "$machine_arch" in x86_64) target_platform=linux/amd64 ;; *) echo "Streaming release is qualified only for linux/amd64, host is $machine_arch" >&2; exit 1 ;; esac
player_config_fingerprint="$(printf '%s\n%s\n%s\n' \
  "$STREAMING_PUBLIC_API_URL" "$STREAMING_OIDC_ISSUER_URI" "$STREAMING_OIDC_REDIRECT_URI" \
  | sha256sum | awk '{print $1}')"
player_build_config_file="$output/player-build-config.env"
printf 'STREAMING_PUBLIC_API_URL=%s\nSTREAMING_OIDC_ISSUER_URI=%s\nSTREAMING_OIDC_REDIRECT_URI=%s\n' \
  "$STREAMING_PUBLIC_API_URL" "$STREAMING_OIDC_ISSUER_URI" "$STREAMING_OIDC_REDIRECT_URI" \
  > "$player_build_config_file"
chmod 600 "$player_build_config_file"
third_party_json='[]'
for dependency in \
  'external-edge|nginx:1.28.0-alpine' \
  'postgres|postgres:16.13-alpine' \
  'keycloak|quay.io/keycloak/keycloak:26.8.2' \
  'kafka|apache/kafka:3.9.1' \
  'rate-limiter|redis:8.12.0-alpine3.23' \
  'mediamtx|bluenviron/mediamtx:1.13.1'; do
  name="${dependency%%|*}"
  reference="${dependency#*|}"
  inspected="$(docker image inspect --format '{{json .}}' "$reference")" || { echo "required third-party image is missing: $name" >&2; exit 1; }
  third_party_json="$(jq -cn --argjson prior "$third_party_json" --arg name "$name" --arg reference "$reference" --argjson image "$inspected" \
    '$prior + [{name:$name,tag:$reference,imageId:$image.Id,registryDigests:($image.RepoDigests // [])}]')"
done
configuration_fingerprint="$(sha256sum docker-compose.streaming.yml docker-compose.streaming.production.yml deploy/external-gateway/compose.yml deploy/customer-gateway/agent.compose.yml deploy/nginx/external-gateway-edge.conf.example deploy/nginx/streaming-edge.conf.j2 gateways/Dockerfile.external-gateway gateways/Dockerfile.gateway-agent gateways/Dockerfile.gateway-admin | sha256sum | awk '{print $1}')"
migration_fingerprint="$(find services -type f -path '*/db/migration/*' -print0 | sort -z | xargs -0 -r sha256sum | sha256sum | awk '{print $1}')"
jq -s --arg version "$RELEASE_VERSION" --arg revision "$GITHUB_SHA" \
  --arg tree "$tree" --arg created "$created" --arg registry "$registry" \
  --arg player_config "$player_config_fingerprint" \
  --arg configuration_fingerprint "$configuration_fingerprint" \
  --arg migration_fingerprint "$migration_fingerprint" --arg arch "$target_platform" \
  --argjson third_party "$third_party_json" \
  --arg mode "$RELEASE_MODE" \
  '{schemaVersion:(if $mode == "ghcr" then 2 else 3 end),mode:$mode,releaseVersion:$version,sourceRevision:$revision,sourceTree:$tree,workingTree:{clean:true},createdAt:$created,registry:$registry,platform:$arch,playerBuildConfigSha256:$player_config,configurationSha256:$configuration_fingerprint,databaseMigrationInventorySha256:$migration_fingerprint,images:.,thirdPartyImages:$third_party,registryDigestSemantics:(if $mode == "local" then "imageId is local Docker content identity; registry digests are recorded only when Docker reports RepoDigests" else "digest is the registry manifest digest" end)}' \
  "$records" > "$output/release-manifest.json"
chmod 600 "$output/release-manifest.json" "$release_env_file"
(
  cd "$output"
  sha256sum release-manifest.json "$(basename "$release_env_file")" player-build-config.env > SHA256SUMS
)
chmod 600 "$output/SHA256SUMS"
if [[ "$RELEASE_MODE" == local ]]; then
  completed=true
  rm -f "$output/BUILD_INCOMPLETE"
  echo "Built ten coordinated local first-party images and verified their image IDs; no registry was contacted."
else
  echo "Published ten digest-pinned first-party images; coordinated manifest is ready for reviewed deployment."
fi
