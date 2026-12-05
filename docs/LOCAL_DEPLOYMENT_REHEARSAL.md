# Local deployment rehearsal — Phase 3.8D runbook

**Phase 3.8D local functional rehearsal passed on 2026-12-05.** Use only the existing VMware Ubuntu instance. The playbook's local mode is bound to inventory host `localhost`, requires project name prefix `phase38c-`, uses the existing Streaming base/production Compose files plus `docker-compose.streaming.local.yml`, and skips host Nginx. Keep ingress loopback-only. The accepted project is `phase38c-r38d3-20261205`; do not redeploy it as a first install.

> This is the historical Phase 3.8D VMware rehearsal runbook. The current physical staging deployment is on `iMac18-2`, project `phase38c-imac18-2`, release `.3`; follow [REMOTE_HOST_DEPLOYMENT.md](REMOTE_HOST_DEPLOYMENT.md) for that environment. Do not copy rehearsal credentials or target the staging project from these local commands.

## 1. Install the pinned Ansible toolchain in an isolated venv

No system package installation is required. The pinned environment is installed at `/tmp/phase38c-ansible-venv`. For a new isolated rehearsal, after package access is available:

```sh
python3 -m venv /tmp/phase38c-ansible-venv
/tmp/phase38c-ansible-venv/bin/python -m pip install \
  --disable-pip-version-check \
  -r deploy/ansible/requirements-ci.txt
/tmp/phase38c-ansible-venv/bin/ansible-playbook \
  -i deploy/ansible/inventory/demo.example.yml \
  deploy/ansible/bootstrap-streaming-host.yml --syntax-check
/tmp/phase38c-ansible-venv/bin/ansible-playbook \
  -i deploy/ansible/inventory/demo.example.yml \
  deploy/ansible/deploy-streaming.yml --syntax-check
```

The first playbook is for a future explicitly dedicated host only; **do not run it on the shared VMware instance**. For this local rehearsal, do not run bootstrap.

## 2. Prepare protected local inputs

Create these outside Git with mode `0600` and synthetic random credentials:

- Complete local deployment environment, e.g. `/secure/phase38c/streaming-local.env`, including infrastructure images pinned by digest, all service credentials, encryption keys, protected file paths, Redis ACL/exporter configuration, realm path and local player settings. The existing validator rejects low-entropy values and obvious placeholder strings.
- Synthetic Keycloak realm with one test tenant/viewer and redirect/origin allowlists for loopback URLs.
- Controller-side OIDC token file for the test viewer, mode `0600`.
- Protected file mounts required by `validate-streaming-production-secrets.py`, also owned/mode as its checks require.

Set these loopback-only rehearsal values in the protected environment:

```text
KEYCLOAK_PORT=28180
STREAMING_GATEWAY_PORT=28081
BROADCAST_PLAYER_PORT=25173
STREAMING_PROMETHEUS_PORT=29090
STREAMING_PRODUCTION_APP_SUBNET=10.254.56.0/24
STREAMING_PRODUCTION_MEDIA_AUTH_SUBNET=10.254.57.0/29
STREAMING_PRODUCTION_STREAM_AUTH_IP=10.254.57.3
STREAMING_PRODUCTION_MEDIAMTX_AUTH_IP=10.254.57.2
STREAMING_TRUSTED_PROXY_CIDRS=127.0.0.1/32
STREAMING_KEYCLOAK_TRUSTED_PROXY_ADDRESSES=127.0.0.1/32
STREAMING_PUBLIC_API_URL=http://127.0.0.1:28081/api
STREAMING_PUBLIC_PLAYER_BASE_URL=http://127.0.0.1:25173
STREAMING_PUBLIC_PLAYER_ORIGIN=http://127.0.0.1:25173
STREAMING_OIDC_BASE_URL=http://127.0.0.1:28180
STREAMING_OIDC_ISSUER_URI=http://127.0.0.1:28180/realms/streaming
STREAMING_OIDC_REDIRECT_URI=http://127.0.0.1:25173/
```

Keep monitoring disabled for the first rehearsal. If enabled later, allocate and preflight its loopback port and resources too. The chosen ports/subnets passed a read-only check on 2026-12-04; the playbook rechecks them at runtime.

## 3. Review local release before running Ansible

After building from a clean commit, use the exact output paths and run:

```sh
python3 scripts/merge-streaming-release-env.py \
  /secure/phase38c/streaming-local.env \
  "$PWD/local-releases/RELEASE_VERSION/streaming-local-images.env" \
  /tmp/phase38c-rendered.env --local
python3 scripts/validate-streaming-release-manifest.py \
  "$PWD/local-releases/RELEASE_VERSION/release-manifest.json" \
  /tmp/phase38c-rendered.env --local
python3 scripts/validate-streaming-production-secrets.py \
  /tmp/phase38c-rendered.env --local-images
```

The Ansible playbook repeats these checks, confirms every local image ID, checks Compose configuration, checks the unique project label, and rejects non-loopback ports or overlapping Docker subnets. Use a unique `phase38c-*` project; Compose prefixes its networks and named database/Kafka volumes. Never target the accepted `phase38c-r38d3-20261205` project as a first install.

## 4. First local deployment command

For an explicitly isolated localhost deployment, invoke the playbook through the lock wrapper, without `--ask-become-pass`: local mode does not require sudo and must not inherit privilege escalation. Create the protected lock directory first. Keep the production/remote path separate; host bootstrap remains restricted to a dedicated host.

```sh
install -d -m 0700 /tmp/phase38c-deployment-state
STREAMING_DEPLOY_LOCK_FILE=/tmp/phase38c-deployment-state/deploy.lock \
  scripts/run-streaming-deploy-locked.sh ansible-playbook \
  -i deploy/ansible/inventory/local-rehearsal.example.yml \
  --connection local \
  deploy/ansible/deploy-streaming.yml \
  -e streaming_local_release=true \
  -e required_streaming_project_name=phase38c-NONCONFLICTING-IDENTIFIER \
  -e required_streaming_local_repo_path="$PWD" \
  -e required_streaming_local_state_owner="$(id -un)" \
  -e required_streaming_install_root=/tmp/phase38c-deployment-state \
  -e required_streaming_secret_env_file=/secure/phase38c/streaming-local.env \
  -e required_keycloak_realm_import_file=/secure/phase38c/realm-streaming.json \
  -e required_release_manifest_local="$PWD/local-releases/RELEASE_VERSION/release-manifest.json" \
  -e required_release_images_local="$PWD/local-releases/RELEASE_VERSION/streaming-local-images.env" \
  -e required_playback_smoke_token_file=/secure/phase38c/viewer-token.json \
  -e required_playback_smoke_tenant_id=TEST_TENANT_UUID \
  -e required_playback_smoke_broadcast_id=PRIVATE_BROADCAST_UUID \
  -e required_playback_smoke_api_url=http://127.0.0.1:28081 \
  -e required_playback_smoke_oidc_token_url=http://127.0.0.1:28180/realms/streaming/protocol/openid-connect/token \
  -e required_playback_smoke_host_header=127.0.0.1:28081 \
  -e required_playback_smoke_oidc_host_header=127.0.0.1:28180
```

Secret values are read only from protected files, never extra-vars. The playbook pulls only missing infrastructure images. It uses `--pull never --no-build` for all application starts, keeps migration/readiness order, validates secrets and Compose config, and performs one PRIVATE HLS smoke request with grant renewal. Local mode does not install or reload host Nginx, modify firewall rules, open public bindings, or run bootstrap.

## 5. Upgrade, recovery and rollback

- Before upgrading an existing project, review the migration scripts and compatibility notes, pass `streaming_migration_compatibility_acknowledged=true`, provide the encrypted backup destination/recipient, and confirm the backup passes. The playbook fails closed when these are absent.
- For local upgrades, the playbook runs the candidate source's backup helper with `BACKUP_LOCAL_MODE=true`; for local rollback, it uses the currently active release's helper so an older target revision does not force a legacy backup mode. It validates local image tags and archives the active databases, Keycloak realm/configuration, mounted secrets, and Kafka topic/ACL/group metadata. Set a mode-0700 disposable encrypted backup directory and a synthetic GPG recipient for local qualification. The helper records that host Nginx/TLS and production DLT files are absent when they are not configured. Kafka broker records and offsets are not in this logical archive; keep the Kafka volume intact and take a separate cold volume snapshot before any operation that could alter it.
- A secret-free pending journal is written before image/container mutation. On failure it remains. Recovery accepts only the same release version and source commit and requires `streaming_recover_interrupted=true`. Inspect Compose status/logs and the journal before resuming. Do not remove volumes.
- Rollback uses the previous manifest, matching local images and preserved source worktree. Explicitly acknowledge schema compatibility. Image rollback does not reverse Flyway migrations.
- Restore a database only when migration compatibility requires it and an operator explicitly authorizes it. Use the documented encrypted backup restore procedure and matching media encryption key; do not restore as an automatic playbook action.
- Keep the current and prior successful manifests, image tags, deployment status and Git worktrees. No retention cleanup is automated.

## Expected result

Only a newly verified, nonconflicting `phase38c-*` project may be created. Services bind to loopback ports 25173, 28081 and 28180, and receive the resource caps in `docker-compose.streaming.local.yml`. Existing GPS, acceptance, Surveillance and preview deployments, networks, volumes and data must remain untouched.

### Verified Phase 3.8D baseline

The accepted project `phase38c-r38d3-20261205` runs `v3.8.0-local.3` from source revision `d734284638a9325241068939ba9fbe9081acb997`. Its manifest is retained at `/tmp/phase38d-release-artifacts/v3.8.0-local.3-retry/release-manifest.json`; protected rendered configuration and deployment status are under `/tmp/phase38d-state-20261205`. The seven image IDs, service status, migration results and focused OIDC/PRIVATE HLS smoke are recorded in `docs/PHASE_3_8D_REPORT.md`. Do not rebuild or replace these images when using `.3` for rollback.

Phase 3.8E locally qualified upgrade to `v3.8.0-local.7` and rollback to `.3`; see `docs/PHASE_3_8E_REPORT.md` for source revisions, image IDs, measured transition failures, backup checks and data continuity. The rehearsal recorded nonzero HLS request failures during replacement, so do not describe this Compose deployment as zero-downtime.

Local deployment changes run without sudo. The successful one-viewer baseline smoke used 13 HTTP requests, 3 admissions/renewals, 6 playlists, 3 segments, one release and zero failures. This does not qualify 10-camera/20-viewer capacity, interactive browser sign-in or public TLS ingress.

All deployment invocations for one host must use `scripts/run-streaming-deploy-locked.sh` with the same protected lock-file path. It holds an exclusive nonblocking OS file lock for the complete Ansible process and returns 75 when another deployment owns the lock. Direct concurrent playbook invocations bypass this controller-side lock and are unsupported. On a multi-operator production host, use a shared controller or a host-side lock mechanism before allowing parallel deployment operators.

For a separate physical Ubuntu host, use `docs/REMOTE_HOST_DEPLOYMENT.md`; do not reuse this VMware project's secrets, volumes or project state.
