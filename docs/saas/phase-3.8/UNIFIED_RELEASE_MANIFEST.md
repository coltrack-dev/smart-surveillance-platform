# Unified local release builder and manifest

The existing `scripts/build-streaming-local-release.sh` and `scripts/publish-streaming-release.sh` produce the local streaming MVP release. The coordinated image generation contains the seven customer streaming images and the three External Gateway role images. The release tooling has been extended in place; do not create a second builder for Gateway images.

## Build and verify

Build from a clean source checkpoint. The builder rejects a dirty Git worktree before creating output, validates all ten build contexts, requires Docker/Git/JQ and related tools, checks local storage capacity (28 GiB by default before starting; 10 GiB before each image), serializes local builds with `flock`, refuses to overwrite existing tags/output, and builds sequentially for `linux/amd64`.

```sh
RELEASE_MODE=local RELEASE_VERSION=v4.2.6-demo.1 \
STREAMING_PUBLIC_API_URL=https://api.example.invalid \
STREAMING_OIDC_ISSUER_URI=https://id.example.invalid/realms/streaming \
STREAMING_OIDC_REDIRECT_URI=https://watch.example.invalid/ \
STREAMING_RELEASE_OUTPUT_DIR="$PWD/local-releases/v4.2.6-demo.1" \
bash scripts/build-streaming-local-release.sh

python3 scripts/merge-streaming-release-env.py \
  /etc/smart-surveillance/streaming-production.env \
  local-releases/v4.2.6-demo.1/streaming-local-images.env \
  /etc/smart-surveillance/releases/v4.2.6-demo.1.env --local

python3 scripts/validate-streaming-release-manifest.py \
  local-releases/v4.2.6-demo.1/release-manifest.json \
  /etc/smart-surveillance/releases/v4.2.6-demo.1.env --local

python3 scripts/streaming-release-image-bundle.py preflight \
  --manifest local-releases/v4.2.6-demo.1/release-manifest.json \
  --git-repository . --git-ref HEAD
```

The manifest validator verifies `SHA256SUMS`, private env-file permissions and exact environment/manifest image references. Unified schema 3 requires ten images; legacy local schema 2 and GHCR schema 1 remain readable as seven-image generations. Unified GHCR schema 2 requires ten images. The Ansible deployment schema gate accepts both documented generations, but its current streaming Compose role consumes the seven platform image variables; Gateway roles are deployed using the separate maintained Gateway Compose files pending installation/update automation.

## Provenance semantics

`sourceRevision` and `sourceTree` identify the exact clean Git checkpoint from which the coordinated build started. OCI labels on all first-party images are checked against the manifest source revision. Local `imageId` is the Docker engine's content identity, not a registry manifest digest. Local first-party `reference` remains a versioned tag and is coupled to its image ID by validation. A registry digest is included only where the registry build actually returns one. Third-party records include maintained version tags, local image IDs, and Docker-reported `RepoDigests`; absent registry digests are represented as an empty list, never guessed.

The manifest also records the UTC build timestamp, target platform, OIDC/player build-configuration fingerprint, deployment-input fingerprint, database migration inventory fingerprint, and third-party dependencies for the accepted Compose scope. `SHA256SUMS` covers the manifest and rendered release image environment. These hashes support identity and integrity checks; they do not prove database rollback compatibility or supply secret deployment configuration.

Ten first-party references are validated as one set, so missing members, tag/image-ID mismatch, revision mismatch, or older seven-image manifests presented as unified schema 3 fail closed. The verifier checks local Docker image IDs and third-party IDs/digests against the current engine. Artifact export adds image archive, source bundle, copied manifests/config and a checksum inventory through the existing bundle helper.

## Limits carried into deployment

The current bounded acceptance covers builder syntax and synthetic manifest fixtures, including missing-image and wrong-image-ID rejection. A full release is not accepted until the builder completes from a clean checkpoint and the resulting images, third-party references, manifest checksums and deployment render are verified. Failed output is retained with `BUILD_INCOMPLETE` for diagnosis; no cleanup of Docker images or caches is performed.

## Phase 4.2B.6b run record (2026-12-14)

- Available filesystem space: 65 GiB (`/dev/sda2`, 73% used). No release image rebuild was started.
- `bash -n scripts/publish-streaming-release.sh scripts/build-streaming-local-release.sh`: PASS.
- `python3 -m py_compile` for the manifest validator, environment merger, bundle helper and their changed tests: PASS.
- `python3 -m unittest scripts.tests.test_streaming_release_env scripts.tests.test_streaming_release_image_bundle`: 10/10 PASS. The fixtures cover old seven-image compatibility, ten-image references, checksum verification, missing images and incorrect local image identity.
- `docker compose ... config -q` for streaming production, External Gateway server, and customer Agent profile: PASS using a mode-0600 temporary file of synthetic nonsecret interpolation values. No services were started by these commands.
- Docker inspection confirmed existing Gateway, Agent and Admin local image IDs and UID/GID `10001:10001`, with version `0.1.0` and source label `8e2c632+dirty`. This verifies the accepted Phase 6a package inventory, not a clean-checkpoint 6b build.
- Docker inspection confirmed the six third-party repository digests listed in [External Gateway packaging](../../external-gateway/PACKAGING.md). `phase425a1` containers remained running.
- `scripts/build-streaming-local-release.sh` was invoked as `RELEASE_MODE=local` with `RELEASE_VERSION=v4.2.6-demo.1`, example HTTPS URLs and `/tmp/phase426b-release-attempt`; it stopped with `local release requires a clean Git worktree`. No output directory or image was created. This is a correct provenance guard in the current uncommitted repository state, and leaves full release generation NOT RUN.
- `git diff --check`: run as part of the final change validation for this phase.

Carry forward production UID 10001 private-key ownership checks, bounded container log rotation, Nginx query-safe logging and the historical grant-bearing log retention risk. Preserve canonical OIDC issuer and internal JWKS configuration and independent local HTTPS operation. Installation registry provisioning, certificate lifecycle, local ingress wiring, update/rollback automation and explicit migration compatibility review remain required for deployment qualification. See [External Gateway packaging](../../external-gateway/PACKAGING.md).
