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

The Phase 4.2B.6b.1 local release build and generated-artifact verification passed for the recorded clean checkpoint. This demonstrates image construction and manifest integrity, not installation, authenticated runtime operation, production migration compatibility, UID 10001 private-key ownership, WAN deployment or capacity acceptance. Failed output is retained with `BUILD_INCOMPLETE` for diagnosis; no cleanup of Docker images or caches is performed.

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

## Phase 4.2B.6b.1 release build (2026-12-14)

- Packaging checkpoint and clean build source revision: `3d307707b4165a5862102e20f9b8ae35e503f990`; source tree `55591896654b7f7bf87bcb4b7ffa4085b2e59351`; detached worktree was clean before build.
- Release: `v4.2.6-demo.1`, target `linux/amd64`. Builder completed all ten images sequentially in approximately 12 minutes (release output directory birth to final manifest/checksum write: 11m59s). No registry push occurred.
- Artifact directory: `/tmp/phase426b-release-output/v4.2.6-demo.1`; manifest: `/tmp/phase426b-release-output/v4.2.6-demo.1/release-manifest.json`. Files are mode `0600` and directory mode `0700`; the image environment contains references only. Demo build URLs use the reserved `.invalid` domain.
- `validate-streaming-release-manifest.py ... --local`: PASS against the generated artifact and installed images; result reports ten application images. All OCI revision labels equal the checkpoint SHA. `sourceTree`, clean worktree record, timestamp, target, configuration fingerprint and database migration inventory fingerprint match the source inventory.
- `sha256sum -c SHA256SUMS`: PASS for manifest and local image environment. Manifest SHA-256: `4843cb4598290d4ec1cfdff891c55771ffbe1c952565446b15f303beaf8f312b`; image environment SHA-256: `a687c8dc57408b6a2502f88a0e195b256aec7de2652ba0fb92effc68dfa27224`.
- All three Compose profiles (`docker-compose.streaming.yml` + production overlay, External Gateway server, customer Agent) passed `config -q` with the release's exact first-party refs and third-party digests plus synthetic nonsecret deployment defaults.
- The built player image contains and loads `/runtime-config.js`; a no-network read-only container with a synthetic URL bind-mounted at that path passed. Runtime deployment configuration remains overrideable independently of the build-time fallback.
- Disk availability was 65 GiB before and during the build; after the build it was 64.1 GiB (67,242,540 KiB). Builder disk guards did not block. Existing integration containers remained running.

| First-party image | Local Docker image ID | Size, bytes |
|---|---|---:|
| `surveillance/streaming-camera-service:v4.2.6-demo.1` | `sha256:aa57aac3459fba444153e3dec25d3894469e28cb3629224109ac523a23b05ab5` | 446,234,092 |
| `surveillance/streaming-stream-service:v4.2.6-demo.1` | `sha256:b2eb6cb362fc92325eec6a8e89f8657e2c432bc52ea5908370da776d6bdcdf33` | 344,720,764 |
| `surveillance/streaming-identity-service:v4.2.6-demo.1` | `sha256:b67f820828f43c9645e33682b1399f82164273c0859785c42be19b4635afd32f` | 299,040,414 |
| `surveillance/streaming-websocket-service:v4.2.6-demo.1` | `sha256:6f553d712e36a570fe491cc5c88e42e58f518c302fbb4108cda506be03c61422` | 338,504,751 |
| `surveillance/streaming-camera-gateway:v4.2.6-demo.1` | `sha256:6283b2c7b720bfa05ae51a1ad4f8be6983c7c1b14d86f86f80a159b7327a486c` | 336,949,632 |
| `surveillance/streaming-video-ingest-agent:v4.2.6-demo.1` | `sha256:5e1b8e68d2d3e6ea83d20da5b574717d512f79a77a49673acc59ef484fca9120` | 206,696,358 |
| `surveillance/streaming-broadcast-player:v4.2.6-demo.1` | `sha256:cd0d38af2b2aa28115fa2eda96307bcc9ecd78a2c2986ad76bd9cee7213dc27b` | 21,255,059 |
| `surveillance/external-gateway:v4.2.6-demo.1` | `sha256:61ac1578b1f3c037f715c99ee479e407675eb5f015f4905684b5c201fdd13428` | 30,894,484 |
| `surveillance/gateway-agent:v4.2.6-demo.1` | `sha256:70c22f9e5e98e2c9947d603b2792bc9ced12b266470ced24f4f4724b72ff1a58` | 30,658,751 |
| `surveillance/gateway-admin:v4.2.6-demo.1` | `sha256:e3277f539211fb7570c9fb6fbd196fc827ae1cc386eb9d4892ce081427757e72` | 32,019,986 |

All six third-party images and registry digests are present in the generated manifest and were compared to Docker inspection during validation; their digest values remain listed in [External Gateway packaging](../../external-gateway/PACKAGING.md). First-party local IDs are not registry digests. The migration metadata is an inventory fingerprint (`80564fe712f266f30f622d56804aa59911de024212293441472cad65b2692680`); it does not establish forward/backward schema compatibility. Production deployment still requires backup and explicit migration compatibility review. No offline bundle or installation was produced in this build phase.

Carry forward production UID 10001 private-key ownership checks, bounded container log rotation, Nginx query-safe logging and the historical grant-bearing log retention risk. Preserve canonical OIDC issuer and internal JWKS configuration and independent local HTTPS operation. Installation registry provisioning, certificate lifecycle, local ingress wiring, update/rollback automation and explicit migration compatibility review remain required for deployment qualification. See [External Gateway packaging](../../external-gateway/PACKAGING.md).

## Coordinated transition and rollback gate (Phase 4.2B.6d.1)

Use the existing Phase 3.8 Ansible deployment and backup workflow with `scripts/phase38f2/release-transition.py` before changing an installed release. It verifies checksummed artifacts, exact local image IDs and first-party OCI revision labels. Customer schema changes require a release-pair-bound migration review; every rollback separately requires an exact release-pair application/state compatibility review and a known-good manifest-history entry. The manifest's migration inventory fingerprint is an identity signal, not rollback proof. Gateway, Agent and customer-platform scope checks are independent; mixed Gateway/Agent releases require an explicit accepted version-pair entry. See [`Phase 4.2B.6d.1`](../../PHASE_4_2B_6D1_REPORT.md) for commands, backup limits and current transaction gaps.
