# Phase 3.8D — Local Build and Deployment Rehearsal

**Status: BLOCKED by the required build-space guard.** Phase 3.8D is not complete: neither seven-image release finished and no deployment was started. The Phase 3.8B/C commit is `957c6580b3a11829acce872c4823f275ce43a892`; separate build fixes are `7af182100ffc0b74495144e97a77d5da4fa48d90` and `b95f4e8ede7b47334b0c846b1bfa78530b7ad80e`. All commits remain unchanged. Clean detached worktrees are `/tmp/phase38c-release-957c658`, `/tmp/phase38c-release-7af1821`, and `/tmp/phase38c-release-b95f4e8`. Unrelated main-worktree changes and data remain untouched.

## Prerequisites and verification

| Check | Result | Evidence |
|---|---|---|
| Host capacity | PASS | Existing VMware host: 6 vCPU, 25 GiB RAM, 34 GiB free disk; 16 GiB memory available and 4 GiB swap (2.4 GiB used) at inspection. |
| Docker toolchain | PASS with local prerequisite | Docker Engine 29.1.3, Compose 2.40.3. Buildx was initially absent, and the first build stopped before creating an image. Ubuntu `docker-buildx` 0.30.1 was downloaded and extracted under `/tmp/phase38c-docker-config`; it was not installed system-wide. `docker buildx inspect default` verified the existing Docker driver and BuildKit v0.26.2. |
| Existing deployments and isolation | PASS | Existing containers/projects and port/subnet use were inventoried read-only. Local rehearsal preflight passed for project `phase38c-preflight`, three loopback ports, two Docker subnets, and zero existing containers for that project. Existing 5 running containers and 90 volumes remained unchanged; no deployment was started. |
| Docker access | PASS | Docker socket ownership/mode were inspected. Normal sandbox access is denied; the existing approved elevated read-only Docker command mechanism works. Socket permissions were not changed. |
| Pinned Ansible | PASS | Installed `ansible-core==2.18.6` into `/tmp/phase38c-ansible-venv`, not system Python. |
| Ansible syntax and local inventory | PASS | Both bootstrap and deployment `--syntax-check` pass. `ansible-inventory --list` resolves `streaming_demo` to `localhost` with `ansible_connection: local` and `streaming_demo_dedicated_host: false`. |
| Builder and helper static checks | PASS | Shell syntax, Python compilation, five focused release helper tests, Compose config validation with synthetic inputs, isolation preflight, and `git diff --check` passed. No application tests or full regression were run. |
| Clean release source | PASS | Latest clean detached worktree `/tmp/phase38c-release-b95f4e8` is at `b95f4e8ede7b47334b0c846b1bfa78530b7ad80e`; required Dockerfiles, Gradle/Rust inputs, frontend sources, and release scripts are present. |
| Local image build | FAIL / INCOMPLETE | Five `.1` images carry revision `957c6580b3a11829acce872c4823f275ce43a892`; five `.2` images carry revision `7af182100ffc0b74495144e97a77d5da4fa48d90`. The `.2` Agent compiled but assembly failed because its executable was inside an ephemeral BuildKit cache mount. No player image or coordinated manifest exists. All partial tags are preserved. |
| Build definition correction | PASS | Builder resolves from repository root, validates all seven Dockerfile/context pairs before building, and uses explicit Agent/player paths. Focused Python regression passed; Buildx `--check` passed for all seven. |
| Agent artifact copy | PASS / FIX COMMITTED | The `.2` Rust compile succeeded, but runtime-stage `COPY` could not find the binary because `/build/target` was a BuildKit cache mount. Commit `b95f4e8` removes that mount while retaining Cargo registry/Git mounts; the focused regression asserts output persistence. A fresh release needs `.3` because `.1` and `.2` tags already exist. |
| Synthetic rehearsal configuration | PASS (static) | Independently generated `/tmp/phase38d-20261204` synthetic env, Keycloak realm, viewer login and protected configuration files. Secret validator passed (35 inputs, 4 private config files); Compose configuration validation passed. State directory mode is 0700 and env/realm/login fixture modes are 0600. No values were emitted. A live viewer token has not been issued; Keycloak is not running. |
| Local publication | PASS | No image was pushed or published. |
| Automated deployment/runtime | NOT RUN | No Compose project was started and no migration ran. OIDC token issuance, readiness, PRIVATE playback, unauthorized denial and endpoint isolation remain outstanding. |

Docker storage had 34 GiB free before building and 30 GiB after the `.1` partial attempt. It is **26.30 GiB at the latest check** (`df` reports 27,572,372 KiB available) after `.2`, below the mandatory 28 GiB build-start guard. Read-only Docker inspection confirms 100 images (62 GB; 31.04 GB reclaimable), 181 containers (5 running; 1.37 GB), 213 volumes (90 active; 4.729 GB), and 37.35 GB build cache (5.514 GB reclaimable). No cleanup was performed or authorized and no socket permissions were changed. Do not start another build until free storage is at least 28 GiB. A fresh `.3` release is necessary because both prior versions have partial immutable tags. The original `.1` and `.2` incomplete markers and all five images per release are preserved. The prior 18–22 GiB estimate for two release sets is not a capacity guarantee.

Built image IDs and sizes:

```text
camera-service       sha256:6cbe678b685c2fb5f5d3b60623632de5fc206307253ad9e2462b333a607ad7d4  445301171 bytes
stream-service       sha256:7eadec1e15bc62cd8ac141a05b2cfb9a8bd37ffa69a211275a880985dc514535  343787393 bytes
identity-service     sha256:04df88636aa2541549141d10af7362642a7a285cc10b5cab5aebf1d93dcd5f0b  298107191 bytes
websocket-service    sha256:d3a1c80519ed9850d295931f4e5c02d5b4c90807acb3a6518c361c27203346d3  337571283 bytes
camera-gateway       sha256:cc2ddb82258ba2e66d160f5f4084571aab65d578cd52bda2a9f6f66e218b7c89  336016354 bytes
video-ingest-agent   .1 NOT BUILT; .2 compiled but image assembly failed
broadcast-player     NOT BUILT
```

Ansible initially tried to write under the read-only home directory. The verified command environment redirects its state to `/tmp`:

```sh
ANSIBLE_HOME=/tmp/phase38c-ansible-home \
ANSIBLE_LOCAL_TEMP=/tmp/phase38c-ansible-local \
  /tmp/phase38c-ansible-venv/bin/ansible-playbook \
  -i deploy/ansible/inventory/local-rehearsal.example.yml \
  deploy/ansible/deploy-streaming.yml --syntax-check
```

The equivalent syntax check passed for `bootstrap-streaming-host.yml`. The local inventory and runbook now use the explicit rehearsal inventory instead of relying on implicit localhost matching. Bootstrap remains prohibited on the shared VMware host. The focused correction checks also passed:

```sh
bash -n scripts/publish-streaming-release.sh scripts/build-streaming-local-release.sh
python3 -m unittest discover -s scripts/tests -p test_streaming_local_build_definitions.py
git diff --check
```

### Actual commands and outcomes

```sh
git worktree add --detach /tmp/phase38c-release-957c658 957c6580b3a11829acce872c4823f275ce43a892
DOCKER_CONFIG=/tmp/phase38c-docker-config RELEASE_VERSION=v3.8.0-local.1 \
STREAMING_RELEASE_OUTPUT_DIR=/tmp/phase38c-local-releases/v3.8.0-local.1 \
STREAMING_PUBLIC_API_URL=http://127.0.0.1:28081/api \
STREAMING_OIDC_ISSUER_URI=http://127.0.0.1:28180/realms/streaming \
STREAMING_OIDC_REDIRECT_URI=http://127.0.0.1:25173/ \
  ./scripts/build-streaming-local-release.sh
```

The `.1` build exited at the Agent image because of the path mismatch. The `.2` build, after the first fix commit, reached and compiled the Agent but failed at the runtime-stage binary copy. The path fix commit is `7af182100ffc0b74495144e97a77d5da4fa48d90`; the target-cache correction is the separate commit `b95f4e8ede7b47334b0c846b1bfa78530b7ad80e`. The original `957c658` commit was not amended. A new release version is required because the builder does not overwrite partial `.1` or `.2` tags.

After the path correction, the installed plugin ran sequential `docker buildx build --check` validation for all five JVM definitions, the Agent definition and the player definition. Each returned “Check complete, no warnings found.” These checks did not export application images or start containers. After the target-cache correction, the focused regression test and Agent Dockerfile check were rerun.

The prior isolated Phase 3.7F directory contains a protected synthetic Streaming environment and fixture files, but it was not used as the independent Phase 3.8D rehearsal configuration. The new synthetic environment and realm are generated under `/tmp/phase38d-20261204` and passed secret and Compose static validation. A real viewer token remains pending live Keycloak startup; no token was fabricated.

## Reviewed release-source files in the local commit

These files comprise the 3.8B/C automation, documentation, and 3.8D local-inventory/runbook correction. The commit is:

```text
feat(deployment): add local Streaming release and rehearsal support
```

Tracked changes:

```text
.github/workflows/video-ingest-agent.yml
.gitignore
Dockerfile.service
agents/video-ingest-agent/Dockerfile
docs/saas/PHASE_3_ROADMAP.md
docs/saas/phase-3.7/RELEASE_ACCEPTANCE.md
frontend/Dockerfile
scripts/validate-streaming-production-secrets.py
```

New files:

```text
.github/workflows/publish-streaming-release.yml
deploy/ansible/bootstrap-streaming-host.yml
deploy/ansible/deploy-streaming.yml
deploy/ansible/inventory/demo.example.yml
deploy/ansible/inventory/local-rehearsal.example.yml
deploy/ansible/requirements-ci.txt
deploy/nginx/streaming-edge.conf.j2
docker-compose.streaming.local.yml
docs/INVESTOR_MVP_DEPLOYMENT_PLAN.md
docs/LOCAL_DEPLOYMENT_REHEARSAL.md
docs/LOCAL_RELEASE_PROCEDURE.md
docs/PHASE_3_8C_REPORT.md
docs/RELEASE_QUALIFICATION.md
docs/PHASE_3_8D_REPORT.md
docs/saas/phase-3.8/CI_CD_DEPLOYMENT.md
scripts/build-streaming-local-release.sh
scripts/merge-streaming-release-env.py
scripts/publish-streaming-release.sh
scripts/pull-streaming-infrastructure-if-missing.py
scripts/streaming-compose-health.py
scripts/streaming-deploy-preflight.py
scripts/streaming-deploy-status.py
scripts/tests/test_streaming_release_env.py
scripts/validate-streaming-release-manifest.py
```

Explicitly excluded from the proposed commit: `AGENTS.md`; `acceptance-evidence/phase34c4-20261129/`; `acceptance-evidence/phase38a-20261204/`; `data/`; `services/recording-service/data/`; `services/stream-service/data/`; `scripts/reset-surveillance-test-data.sh`; and `yolo11n.pt`. These are unrelated to the release automation or are existing evidence/data and must remain untouched. No history rewrite or amendment is proposed.

## Next authorized execution

After storage is increased or a narrowly reviewed cleanup is authorized, create a clean worktree at the newest fix commit, use `v3.8.0-local.3`, rerun preflight and build all seven images sequentially. Validate image IDs and the coordinated manifest before deployment. Deployment uses `phase38c-rehearsal` with loopback-only bindings and dedicated project/volumes/networks. The exact commands and protected input requirements are in [`LOCAL_RELEASE_PROCEDURE.md`](LOCAL_RELEASE_PROCEDURE.md) and [`LOCAL_DEPLOYMENT_REHEARSAL.md`](LOCAL_DEPLOYMENT_REHEARSAL.md).

Runtime acceptance has not begun. No deployment or migration was run, so application runtime defects remain unknown. Upgrade and rollback qualification is NOT RUN and remains pending successful first deployment.

## 2026-12-05 storage recheck and `.3` release update

This addendum supersedes the earlier storage-blocked and `.3`-not-built statements above; historical `.1`/`.2` outcomes remain unchanged.

| Gate | Result | Evidence |
|---|---|---|
| Docker/containerd storage locations | PASS | Docker Engine 29.1.3 reports `DockerRootDir=/var/lib/docker` on `/dev/sda2`; its containerd snapshotter uses `/pgdata/containerd` on `/dev/sdb1`. BuildKit Docker driver reports BuildKit 0.26.2. The release guard now checks free space on DockerRootDir and the active containerd root (commit `d734284638a9325241068939ba9fbe9081acb997`). |
| Current storage guards | PASS | At recheck, `/` (including DockerRootDir) had 86 GiB free and `/pgdata` had 398 GiB free. Both exceeded 28 GiB before build and remained above 10 GiB during build. Docker socket access required the existing elevated command path; socket permissions were not changed. |
| Local release `.3` | PASS | Built sequentially from clean detached worktree `/tmp/phase38d-release-20261205`, source `d734284638a9325241068939ba9fbe9081acb997`, with release `v3.8.0-local.3`. Manifest: `/tmp/phase38d-release-artifacts/v3.8.0-local.3-retry/release-manifest.json`; image env is alongside it. Seven local image IDs were recorded and verified against Docker. No registry was contacted. |
| Build cache and resources | PASS | BuildKit cache was preserved; Docker system view after build showed 40.42 GB cache, 2.269 GB reclaimable. Java Gradle build layers were cached; Agent compilation and player production build completed. Free space after build remained 86 GiB on `/` and 398 GiB on `/pgdata`. No old image, container, volume, or cache was removed. |
| Release and synthetic config validation | PASS | Local manifest validation confirmed seven image records and matching source revision. Secret validation passed for 35 synthetic secret inputs and four private configuration files. Combined Compose `config -q` passed. Synthetic files are isolated under `/tmp/phase38d-runtime-20261205` with private directory and env/realm/viewer-password permissions; no secret values were emitted. |
| Ansible and local inventory | PASS | Pinned Ansible Core 2.18.6 installed in `/tmp/phase38c-ansible-venv`; deployment playbook syntax check passed, and inventory resolves only `localhost` with local connection. |
| Automated deployment and runtime acceptance | BLOCKED | No rehearsal containers, networks, or volumes were created. The playbook uses `become: true`; the current VMware account cannot perform that operation noninteractively (`sudo -n true` returned `sudo: a password is required`; the sandboxed command context also has no-new-privileges). No host privilege configuration was changed. Deployment readiness, migrations, OIDC, PRIVATE playback, denial checks, and resource observation are therefore NOT RUN. |

### `.3` image manifest IDs

```text
camera-service       sha256:ea461075d5b6e952cc028ff2ff3a86c66ea4e218af1a0532779135e055efb383
stream-service       sha256:d40058fb38140d2d8ece70b310797c1449746bdee993f2509f1f758a537e7972
identity-service     sha256:cfadc412b9674da25cc0df5c0f74f2705de42155d572c72a35a340356c7b51d0
websocket-service    sha256:14a75b7477dac8a801a5b847df4bdd7d694de11c6b9309a5d5fa1ce76c18a523
camera-gateway       sha256:da93c5a2eb7fd39282fc69bd61bfd279d04602bbaa61654dc3fb594332a2bb75
video-ingest-agent   sha256:667fd35c01ca7cfc4e57650ac34b97aa7116c203e566202f6a77c5c70064b490
broadcast-player     sha256:cad843ee3c1295ab730adb1d8eff4bfe69a4903e151297aaa6241e0e42593e7d
```

The initial Docker build attempt could not find the Docker Buildx CLI plugin. A checksum-verified Ubuntu Buildx package was extracted into `/tmp` only; no system package or Docker setting was changed. The subsequent sequential build completed. Ansible syntax check and inventory validation passed with temporary Ansible directories under `/tmp`.

**Next gate:** provide an authorized local execution context capable of the playbook's required become operations, or approve a narrowly scoped local-mode playbook change that runs under the current account and owns its rehearsal files without root. Then resume using the existing `.3` images and fixtures; do not rebuild unless the committed release source changes. The original deployment remains untouched.

## 2026-12-05 local deployment and functional acceptance

This addendum supersedes the earlier Ansible privilege blocker and the statement that runtime acceptance had not begun. The four deployment-only corrections are separate commits; they do not modify the `.3` application images or their source revision metadata:

```text
5c24b65 fix(deployment): run isolated local rehearsal without sudo
5d8d33f fix(deployment): escape Docker format in Ansible
ce47665 fix(deployment): require successful private HLS smoke
```

Local mode now avoids inherited privilege escalation and owns rehearsal files as the current user. Host bootstrap and production/remote deployment retain their root requirements. Docker operations continue through existing socket access; socket permissions and user groups were not changed. The later two commits fix Ansible's Docker Go-template interpolation and make the smoke task fail unless admissions, playlists, segments and release all succeed.

| Acceptance gate | Result | Runtime evidence |
|---|---|---|
| Release and image integrity | PASS | Existing `v3.8.0-local.3` manifest and all seven image IDs were checked against local Docker images. Images were not rebuilt. Their source revision remains `d734284638a9325241068939ba9fbe9081acb997`. |
| Ansible and configuration | PASS | Pinned Ansible Core 2.18.6 syntax and localhost inventory checks pass. Compose config validation, 35 synthetic secret-input checks, private configuration checks and isolated-project preflight pass. Local operations ran without sudo; no password bypass or host permission change was used. |
| Isolated deployment | PASS | Ansible deployed the 13-service project `phase38c-r38d3-20261205` using dedicated networks and volumes. All services are running; available health checks report healthy for Gateway, Identity, Camera, Stream, WebSocket, Agent, both PostgreSQL instances, Kafka, Redis and Keycloak PostgreSQL. Stream Service and MediaMTX were healthy by their readiness/runtime probes. Database migrations completed successfully: Identity 6/6, Camera 7/7, Stream 7/7. Authenticated Kafka provisioning and Camera-to-Stream event consumption were observed. |
| OIDC and application flow | PASS | Synthetic OIDC access token was issued by the isolated Keycloak and accepted by the Gateway. An organization, Camera and PRIVATE Broadcast were created and enabled through the authenticated API. The token was synthetic and protected outside the repository. Interactive browser login UI was not separately exercised. |
| PRIVATE HLS playback | PASS | Real synthetic H.264 source flowed through the deployed Agent, scoped MediaMTX and Gateway. Load helper result: 17 requests; 4 admissions/renewals, 8 playlists, 4 segments, 1 release; zero failures; p50 34.14 ms, p95 48.92 ms; 260,084 response bytes. Ansible's strengthened smoke assertion passed and release status records `playbackSmoke=PASS`. |
| Unauthorized playback and internal routes | PASS | PRIVATE playback without a Bearer token returned HTTP 401. Gateway requests to `/internal/media-auth/authorize` and `/actuator/prometheus` were denied (401). Frontend loopback URL returned HTTP 200. MediaMTX and both synthetic source/publisher sidecars have no host port bindings. Gateway, player and Keycloak are bound only to loopback ports 28081, 25173 and 28180. |
| Synthetic log secret scan | PASS | Read-only scan covered 15 project/test containers over their available two-hour logs against 47 synthetic sensitive fixture values and JWT/Bearer/credential-URL patterns. No sensitive fixture value or credential pattern matched. The initial broader scan matched ordinary IDs/config strings; it was narrowed to sensitive values and credential patterns before recording this result. |
| Existing deployment preservation | PASS | The Phase 3.7F deployment and unrelated `gps-test-postgres` / `phase33b1` services remain running and unchanged. No existing volume, container, image or cache was deleted. |
| Runtime resource observation | PASS | At observation, host had 25 GiB RAM (15 GiB available), 4 GiB swap (0 used), and 85 GiB free on `/`; `/pgdata` had 398 GiB free. Rehearsal containers used about 2.41 GiB combined at the sampled idle/functional point. Per-container CPU/memory sample (MiB): Gateway 243 / 0.21%; Stream 289 / 0.90%; Camera 331 / 0.28%; Identity 209 / 0.37%; WebSocket 229 / 0.37%; Agent 18 / 0.25%; player 9 / 0%; MediaMTX 37 / 0.93%; Kafka 391 / 1.69%; Redis 8 / 0.19%; Streaming PostgreSQL 108 / 2.83%; Keycloak PostgreSQL 39 / 2.15%; Keycloak 558 / 0.46%. This is a point-in-time functional sample, not capacity qualification. |

### Rehearsal commands and remaining limits

The deployment was invoked with the isolated local inventory, protected environment/extra-vars files, `.3` image environment and production plus local Compose overlays, through `ansible-playbook deploy/ansible/deploy-streaming.yml`; the focused follow-up resumed at the PRIVATE playback smoke task. The playback helper command and exact fixture paths are recorded in the protected runtime state under `/tmp/phase38d-runtime-20261205` and `/tmp/phase38d-state-20261205`; no secret-bearing arguments are reproduced here. Project name, state directory, local ports and subnets are listed above and in the deployment status artifact.

The loopback rehearsal intentionally did not configure public TLS, DNS, host Nginx or firewall rules. The focused OIDC test used the token endpoint/API rather than interactive browser login. These are not public deployment claims. Production TLS ingress, production credentials, external backup delivery, full browser sign-in, 10-camera/20-viewer capacity qualification, upgrade/rollback, and extended soak remain separate gates. The two bounded synthetic source/publisher sidecars remain running on the private rehearsal network to retain the working playback fixture; they have no published host ports. No broad regression, capacity test, image rebuild or destructive cleanup was performed.

**Phase 3.8D local build and automated functional deployment acceptance: PASS.** This closes the requested first local release build and functional rehearsal gates; it does not qualify pilot capacity or production readiness.
