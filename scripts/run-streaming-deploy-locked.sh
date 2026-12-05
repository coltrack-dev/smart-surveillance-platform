#!/usr/bin/env bash
set -euo pipefail
umask 077

if (($# == 0)); then
  echo "usage: STREAMING_DEPLOY_LOCK_FILE=/protected/path/deploy.lock $0 <command> [args...]" >&2
  exit 2
fi

: "${STREAMING_DEPLOY_LOCK_FILE:?Set a protected per-host Streaming deployment lock file}"
lock_dir="$(dirname -- "$STREAMING_DEPLOY_LOCK_FILE")"
if [[ ! -d "$lock_dir" || -L "$lock_dir" ]]; then
  echo "deployment lock directory must already exist and must not be a symlink" >&2
  exit 2
fi
if [[ -L "$STREAMING_DEPLOY_LOCK_FILE" ]]; then
  echo "deployment lock file must not be a symlink" >&2
  exit 2
fi
if ! command -v flock >/dev/null 2>&1; then
  echo "flock is required; refusing an unlocked deployment" >&2
  exit 2
fi

exec flock --exclusive --nonblock --conflict-exit-code 75 \
  "$STREAMING_DEPLOY_LOCK_FILE" "$@"
