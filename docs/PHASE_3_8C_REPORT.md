# Phase 3.8C — Local Build and Deployment Qualification

## Outcome

**Implementation ready for Phase 3.8D rehearsal preparation; runtime deployment is NOT RUN.** The VMware host was inventoried and the local Compose isolation preflight passed with synthetic settings. No image was built, no deployment was started, and no existing container, volume, database, or application data was changed.

The working tree is not clean. The local release builder deliberately refuses to create a release from an uncommitted tree. Do not commit or rewrite history as part of this report; release qualification needs a reviewed, clean source commit before a release can be built.

## Host preflight

| Check | Result | Evidence |
|---|---|---|
| CPU / memory | PASS | 6 vCPU; 25 GiB RAM; 17 GiB available at inspection; 4 GiB swap with 2.8 GiB used. |
| Disk | PASS | 34 GiB free on the filesystem containing the workspace and Docker data. |
| Docker | PASS | Engine 29.1.3; Compose 2.40.3. |
| Buildx | BLOCKED | `docker buildx` is not installed. Local mode uses Docker Engine BuildKit through `DOCKER_BUILDKIT=1 docker build`; the GHCR path retains Buildx. |
| Docker socket | PASS / restricted | `/var/run/docker.sock` is `root:docker` mode `0660`; the ordinary shell was denied API access. Read-only inventory was completed with approved elevated access. Permissions were not changed. |
| Containers | PASS | 181 total, 5 running at inventory. Existing GPS database and Phase 3.3B acceptance containers were observed and preserved. |
| Images and cache | PASS | Docker reports 90 images / 54.38 GB, 213 volumes / 4.729 GB, and 31.59 GB build cache. No cleanup was performed. |
| Networks / volumes | PASS | Existing networks and volumes were inventoried. No rehearsal resources were created. |
| Listening ports | PASS | Existing ports were inspected. Proposed loopback ports 25173, 28081 and 28180 were free; the isolation preflight bound them read-only. |
| Ansible | BLOCKED | `ansible-playbook` is not installed. An isolated venv was created under `/tmp`; package download was blocked by network policy and the elevated retry was interrupted. No system package was installed. Reproducible venv commands are documented in [LOCAL_DEPLOYMENT_REHEARSAL.md](LOCAL_DEPLOYMENT_REHEARSAL.md). |
| Git state | PASS | Existing modified and untracked files were inspected and preserved. No unrelated file was reset, staged, or removed. |

The host also has unrelated listeners on `0.0.0.0:5432`, `:22` and `:25`; the rehearsal does not use or alter them. Keep the rehearsal app bindings on loopback.

## Implemented

- Added local mode to the existing seven-image release builder and a clear `build-streaming-local-release.sh` entry point. It uses local tags, verifies each Docker image ID, records source commit/tree and player configuration fingerprint, refuses dirty trees and tag/output collisions, serializes builds, marks incomplete releases, and never logs in to or pushes to a registry.
- Preserved the GHCR Buildx/publish mode. It remains manual and is gated by `STREAMING_RELEASE_ENABLED`; automatic CI jobs are gated by `STREAMING_CI_ENABLED`. These variables were not changed in GitHub settings. With either variable unset, its jobs are skipped. Re-enable only after repository owners approve.
- Added persistent BuildKit dependency caches for Gradle, Cargo and npm, plus local-release disk guards. Summing displayed image sizes gives about 13.5 GB for two sets before shared layers, plus roughly 4–8 GB for incremental cache/temporary layers. The builder requires 28 GiB free before starting and stops if free space falls below 10 GiB. Current free space is 34 GiB. These are estimates, not build measurements.
- Added a local-only Compose resource overlay. Its application/service memory caps total about 9.7 GiB and CPU ceilings total about 11.25 vCPU; these are ceilings, not reservations or measured capacity. Monitoring is off by default.
- Adapted Ansible for a local connection and local image manifests. It verifies the seven image IDs, pulls only missing infrastructure images, starts app services with `--pull never --no-build`, and preserves the migration/readiness order. Local mode skips system Nginx and never binds application ports beyond loopback.
- Added read-only project/port/subnet preflight and a secret-free interrupted-deployment journal. Resume requires the exact same release plus explicit `streaming_recover_interrupted=true`. Existing-project upgrades require explicit migration-compatibility acknowledgement and a successful backup before image changes.
- Documented local build, deployment, recovery, retention and investor-MVP procedures.

## Verification

| Check | Result | Evidence |
|---|---|---|
| Shell syntax | PASS | `bash -n` on local wrapper and shared release builder. |
| Python compile | PASS | Release merge/manifest/secret helpers, Compose helpers, local preflight/pull helpers and focused tests compile. |
| Release-helper tests | PASS | 5 tests; includes digest-pinned remote behavior, local tag/image-ID manifest validation using a mocked Docker inspector, and seven-image naming consistency. |
| Compose configuration | PASS | Base + production + local overlays parsed with synthetic, mode-0600 environment placeholders; `config --quiet` only. |
| Compose isolation | PASS | `phase38c-preflight`: 3 loopback ports, 2 non-overlapping subnets, project-qualified volumes/networks, zero existing containers under that project. No resources were created. |
| Local image resolution | NOT RUN | No local application release was built; local image IDs were verified by a mocked focused test only. |
| GitHub workflow | PASS / limited | YAML parsed. No workflow was triggered; `actionlint` was unavailable/not run. |
| Ansible semantic syntax | BLOCKED | No Ansible executable; isolated install was blocked/interrupted. CI syntax-check remains available after `STREAMING_CI_ENABLED=true`. |
| Secret helper behavior | PASS / focused | Env merge enforces mode `0600`; local/remote references and manifest mismatch paths are covered in the 5 helper tests. Actual secret-bundle validation is NOT RUN because no protected realm/token/config bundle was supplied. |
| Deployment prerequisites | PASS / synthetic isolation only | Project namespace, free loopback ports and non-overlapping Docker subnets passed read-only preflight. Real secrets/realm/viewer prerequisites are NOT RUN. |
| Backup/upgrade/rollback logic | PASS / static review; runtime NOT RUN | Backup runs before changes to an existing project; upgrades require explicit migration compatibility; interrupted deployments require exact-release resume. No databases, volumes or deployment state were changed. |
| Build / publish / deploy | NOT RUN | No full image build, GHCR activity, migrations, Nginx changes, or container starts. |

`docker compose up --help` confirms `--pull never`; `docker build --help` confirms the local Engine build command and `--platform` option. No build was executed.

## Remaining limitations

- Dockerfiles still use versioned upstream base tags, and the JVM image installs distro packages without a snapshot lock. The release manifest fixes the deployed local image IDs, but rebuilding the same source later is not guaranteed to be bit-for-bit identical. Pin upstream base digests/package snapshots before claiming hermetic reproducibility.
- The host lacks cached `node:22-alpine` and `nginx:1.27-alpine` build bases. The frontend image build will need those upstream bases available; no application images are published by local mode.
- Local application image IDs are host-local. Do not copy the manifest to another Docker host without transferring the exact images and verifying their IDs.
- Ansible semantic validation and actual token/PRIVATE playback smoke remain for Phase 3.8D. No host-side Nginx or TLS browser flow was exercised.
- Existing high Docker image/cache usage remains untouched. No deletion is authorized by this work.
- The 3.8A short pilot supports demo preparation, not a capacity guarantee; 10-Camera/10–20-viewer behavior still needs local runtime qualification.

## Phase 3.8D readiness

**READY to begin the local build/deployment rehearsal after the pending implementation is reviewed and committed by explicit authorization, a clean release commit exists, and a protected local secret/realm/token fixture is prepared.** Phase 3.8D must first install pinned Ansible in an isolated venv, run semantic syntax checks, validate the local manifest and secrets, then start only `phase38c-rehearsal` with the documented loopback ports, unique subnets and resource overlay. Keep the existing projects and volumes untouched.
