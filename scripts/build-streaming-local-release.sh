#!/usr/bin/env bash
set -euo pipefail

: "${RELEASE_VERSION:?Set an explicit local release version, e.g. v3.8.0-local.1}"
export RELEASE_MODE=local
exec "$(dirname "$0")/publish-streaming-release.sh"
