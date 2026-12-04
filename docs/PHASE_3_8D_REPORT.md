# Phase 3.8D — Local Build and Deployment Rehearsal

**Status: IN PROGRESS, partial local build.** Phase 3.8D is not complete: the seven-image release did not finish and no deployment was started. The approved Phase 3.8B/C commit is `957c6580b3a11829acce872c4823f275ce43a892` (`feat(deployment): add local Streaming release and rehearsal support`). The detached source worktree is `/tmp/phase38c-release-957c658`; it is clean at that commit. Unrelated main-worktree changes and data remain untouched.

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
| Local image build | FAIL / INCOMPLETE | Five of seven images built sequentially with `v3.8.0-local.1`; each carries source revision `957c6580b3a11829acce872c4823f275ce43a892`. Agent build failed because the builder passes `--file Dockerfile` while its context is `agents/video-ingest-agent`, causing Docker to select the repository-root `Dockerfile`. The player build was not reached. No coordinated manifest was produced. |
| Build definition correction | PASS | Builder now resolves from its own repository root, checks that all seven Dockerfiles exist inside their contexts before building, and uses explicit Agent/player Dockerfile paths. Focused Python regression test passed; Buildx `--check` passed for all seven definitions with no warnings. Follow-up fix commit and `.2` build are pending execution. |
| Local publication | PASS | No image was pushed or published. |
| Automated deployment/runtime | NOT RUN | No Compose project was started. Protected local env, realm and viewer token files do not exist at the documented `/secure/phase38c/` paths. Health, OIDC, migration, and playback checks remain outstanding. |

The host had 34 GiB free before the build and 30 GiB afterward. Docker usage changed from 90 to 95 images (54.38 to 58.43 GB), 282 to 327 cache records (31.59 to 34.77 GB), and 864 MB to 3.411 GB reclaimable cache. Existing container and volume counts remained 181/213. The first image's Gradle task took 2m 2s; later Gradle tasks benefited from BuildKit cache. The original failed attempt left an empty `local-releases/v3.8.0-local.1/BUILD_INCOMPLETE` marker in the detached worktree. The retry produced five tags and `BUILD_INCOMPLETE` under `/tmp/phase38c-local-releases/v3.8.0-local.1/`. These artifacts are preserved; the builder correctly refused to overwrite the first output directory. Do not reuse the same tag without an approved recovery path. Recheck the 28 GiB launch guard and 10 GiB per-image guard before continuing. The historical estimate for two release sets is 18–22 GiB including incremental cache/temp space; no capacity guarantee follows from these estimates.

Built image IDs and sizes:

```text
camera-service       sha256:6cbe678b685c2fb5f5d3b60623632de5fc206307253ad9e2462b333a607ad7d4  445301171 bytes
stream-service       sha256:7eadec1e15bc62cd8ac141a05b2cfb9a8bd37ffa69a211275a880985dc514535  343787393 bytes
identity-service     sha256:04df88636aa2541549141d10af7362642a7a285cc10b5cab5aebf1d93dcd5f0b  298107191 bytes
websocket-service    sha256:d3a1c80519ed9850d295931f4e5c02d5b4c90807acb3a6518c361c27203346d3  337571283 bytes
camera-gateway       sha256:cc2ddb82258ba2e66d160f5f4084571aab65d578cd52bda2a9f6f66e218b7c89  336016354 bytes
video-ingest-agent   NOT BUILT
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

The build command exited nonzero at the Agent image due to the Dockerfile path mismatch above. Five image tags exist; the other two do not. The working Dockerfile is `agents/video-ingest-agent/Dockerfile`; the confirmed minimal script correction is to pass repository-root-relative Dockerfile paths for non-root contexts, including `agents/video-ingest-agent/Dockerfile` and `frontend/Dockerfile`. The user authorized a separate fix commit; the existing commit must not be amended. A retry uses a fresh release version because tags are immutable and the five `.1` tags already exist.

After the correction, the same installed plugin ran sequential `docker buildx build --check` validation for all five JVM definitions, the Agent definition and the player definition. Each returned “Check complete, no warnings found.” These checks did not export application images or start containers.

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

The user approved the focused correction commit and continued 3.8D execution. After committing, create a new clean release worktree, use `v3.8.0-local.2`, rerun preflight and build all seven images sequentially. Validate image IDs and the coordinated manifest before deployment. Deployment uses `phase38c-rehearsal` with loopback-only bindings and dedicated project/volumes/networks. The exact commands and protected input requirements are in [`LOCAL_RELEASE_PROCEDURE.md`](LOCAL_RELEASE_PROCEDURE.md) and [`LOCAL_DEPLOYMENT_REHEARSAL.md`](LOCAL_DEPLOYMENT_REHEARSAL.md).

No runtime defect was established because runtime work did not begin. Upgrade and rollback qualification is NOT RUN and remains pending successful first deployment and explicit authorization for that qualification.
