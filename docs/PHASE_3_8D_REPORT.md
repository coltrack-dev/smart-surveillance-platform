# Phase 3.8D — Local Build and Deployment Rehearsal

**Status: IN PROGRESS.** Phase 3.8D is not complete. The current release builder rejects a dirty worktree. The repository contains unrelated user data and changes; the user approved a commit limited to the reviewed file list below. Staging and the staged-diff review are complete. Build and deployment remain pending that commit and a detached clean source worktree.

## Prerequisites and verification

| Check | Result | Evidence |
|---|---|---|
| Host capacity | PASS | Existing VMware host: 6 vCPU, 25 GiB RAM, 34 GiB free disk; 16 GiB memory available and 4 GiB swap (2.4 GiB used) at inspection. |
| Docker toolchain | PASS | Docker Engine 29.1.3, Compose 2.40.3. Engine BuildKit fallback (`DOCKER_BUILDKIT=1 docker build`) is available; Buildx is absent. No build was started. |
| Existing deployments and isolation | PASS | Existing containers/projects and port/subnet use were inventoried read-only. Local rehearsal preflight passed for project `phase38c-preflight`, three loopback ports, two Docker subnets, and zero existing containers for that project. No container, volume, network, image, cache, or deployment was changed. |
| Docker access | PASS | Docker socket ownership/mode were inspected. Normal sandbox access is denied; the existing approved elevated read-only Docker command mechanism works. Socket permissions were not changed. |
| Pinned Ansible | PASS | Installed `ansible-core==2.18.6` into `/tmp/phase38c-ansible-venv`, not system Python. |
| Ansible syntax and local inventory | PASS | Both bootstrap and deployment `--syntax-check` pass. `ansible-inventory --list` resolves `streaming_demo` to `localhost` with `ansible_connection: local` and `streaming_demo_dedicated_host: false`. |
| Builder and helper static checks | PASS | Shell syntax, Python compilation, five focused release helper tests, Compose config validation with synthetic inputs, isolation preflight, and `git diff --check` passed. No application tests or full regression were run. |
| Clean release source | BLOCKED | Worktree contains the Phase 3.8B/C implementation together with unrelated `AGENTS.md`, acceptance evidence, local data, and other changes. Builder's clean-tree prerequisite cannot be bypassed. No release version, source commit, or image manifest exists. |
| Image build and publication | NOT RUN | No application image was built, pulled for the release, or published. GH Actions and GHCR were not used. |
| Automated deployment/runtime | NOT RUN | No Compose project was started. Health, OIDC, playback, migration, and runtime resource checks remain outstanding. |

The host has enough free disk for the documented 28 GiB builder launch guard by approximately 6 GiB at the time of inspection. This is a narrow margin: recheck immediately before an authorized build and stop if below 28 GiB initially or 10 GiB before any image. The historical estimate for two release sets is 18–22 GiB including incremental cache/temp space. No capacity guarantee follows from these estimates.

Ansible initially tried to write under the read-only home directory. The verified command environment redirects its state to `/tmp`:

```sh
ANSIBLE_HOME=/tmp/phase38c-ansible-home \
ANSIBLE_LOCAL_TEMP=/tmp/phase38c-ansible-local \
  /tmp/phase38c-ansible-venv/bin/ansible-playbook \
  -i deploy/ansible/inventory/local-rehearsal.example.yml \
  deploy/ansible/deploy-streaming.yml --syntax-check
```

The equivalent syntax check passed for `bootstrap-streaming-host.yml`. The local inventory and runbook now use the explicit rehearsal inventory instead of relying on implicit localhost matching. Bootstrap remains prohibited on the shared VMware host.

## Reviewed release-source files proposed for the local commit

These files comprise the 3.8B/C automation, documentation, and 3.8D local-inventory/runbook correction. The approved commit message is:

```text
feat(deployment): add local Streaming release and rehearsal support
```

Tracked changes proposed:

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

New files proposed:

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

After the approved commit, verify its clean detached worktree and rerun the read-only preflight. Then build sequentially with `RELEASE_VERSION=v3.8.0-local.1`, the protected loopback configuration, and the documented 28/10 GiB guards. Validate all seven local image IDs and the coordinated manifest before deployment. Deployment uses `phase38c-rehearsal` with loopback-only bindings and dedicated project/volumes/networks. The exact commands and protected input requirements are in [`LOCAL_RELEASE_PROCEDURE.md`](LOCAL_RELEASE_PROCEDURE.md) and [`LOCAL_DEPLOYMENT_REHEARSAL.md`](LOCAL_DEPLOYMENT_REHEARSAL.md).

No runtime defect was established because runtime work did not begin. Upgrade and rollback qualification is NOT RUN and remains pending successful first deployment and explicit authorization for that qualification.
