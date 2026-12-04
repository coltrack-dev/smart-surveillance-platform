# Phase 3.8D — Local Build and Deployment Rehearsal

**Status: BLOCKED by the required build-space guard.** Phase 3.8D is not complete: neither seven-image release finished and no deployment was started. The Phase 3.8B/C commit is `957c6580b3a11829acce872c4823f275ce43a892`; the separate Dockerfile-path correction is `7af182100ffc0b74495144e97a77d5da4fa48d90`. Both commits remain unchanged. Clean detached worktrees are `/tmp/phase38c-release-957c658` and `/tmp/phase38c-release-7af1821`. Unrelated main-worktree changes and data remain untouched.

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
| Clean release source | PASS | Detached worktree is clean at commit `957c6580b3a11829acce872c4823f275ce43a892`; required Dockerfiles, Gradle/Rust inputs, frontend sources, and release scripts are present. |
| Local image build | FAIL / INCOMPLETE | Five `.1` images carry revision `957c6580b3a11829acce872c4823f275ce43a892`; five `.2` images carry revision `7af182100ffc0b74495144e97a77d5da4fa48d90`. The `.2` Agent compiled but assembly failed because its executable was inside an ephemeral BuildKit cache mount. No player image or coordinated manifest exists. All partial tags are preserved. |
| Build definition correction | PASS | Builder resolves from repository root, validates all seven Dockerfile/context pairs before building, and uses explicit Agent/player paths. Focused Python regression passed; Buildx `--check` passed for all seven. |
| Agent artifact copy | FAIL / FIX COMMITTED | The `.2` Rust compile succeeded, but runtime-stage `COPY` could not find the binary because `/build/target` was a BuildKit cache mount. That mount is removed while Cargo registry/Git mounts remain; the focused test asserts output persistence. A future release needs `.3` because `.1` and `.2` tags already exist. |
| Local publication | PASS | No image was pushed or published. |
| Automated deployment/runtime | NOT RUN | No Compose project was started. Protected local env, realm and viewer token files do not exist at the documented `/secure/phase38c/` paths. Health, OIDC, migration, and playback checks remain outstanding. |

Docker storage had 34 GiB free before building, 30 GiB after the `.1` partial attempt, and **25.73 GiB after `.2`**. Final observed Docker usage was 100 images/62 GB and 37.35 GB build cache (5.514 GB marked reclaimable); existing container and volume counts remained 181/213. The `.2` Agent compile took 2m 11s. This free space is below the mandatory 28 GiB build-start guard. No cleanup was performed or authorized. Do not start another build until free storage is at least 28 GiB. A fresh `.3` release is necessary because both prior versions have partial immutable tags. The original `.1` and `.2` incomplete markers and all five images per release are preserved. The prior 18–22 GiB estimate for two release sets is not a capacity guarantee.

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

The `.1` build exited at the Agent image because of the path mismatch. The `.2` build, after the first fix commit, reached and compiled the Agent but failed at the runtime-stage binary copy. The path fix commit is `7af182100ffc0b74495144e97a77d5da4fa48d90`; the original `957c658` commit was not amended. The target-cache correction is being recorded as a separate commit; neither prior commit will be amended. A new release version is required because the builder does not overwrite partial `.1` or `.2` tags.

After the path correction, the installed plugin ran sequential `docker buildx build --check` validation for all five JVM definitions, the Agent definition and the player definition. Each returned “Check complete, no warnings found.” These checks did not export application images or start containers. After the target-cache correction, the focused regression test and Agent Dockerfile check were rerun.

The prior isolated Phase 3.7F directory contains a protected synthetic Streaming environment and fixture files, but it is not the independent Phase 3.8D rehearsal configuration. No values were printed or reused. The new rehearsal env/realm/token remain to be generated in a dedicated mode-0600 state directory and validated before deployment.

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
