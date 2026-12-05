# Dedicated physical host deployment — Phase 3.8F.1

**Current state: Phase 3.8F.1 accepted; Phase 3.8F.2 functional upgrade and rollback acceptance PASS.** Release `v3.8.0-local.3` is running in Compose project `phase38c-imac18-2`. The verified `.7` release was deployed, reconciled idempotently, then rolled back to `.3`. The operator confirmed browser access through SSH port forwarding, interactive authentication, and working video playback. Continuous interruption measurement, Kafka ACL optimization, backup restoration and capacity qualification are deferred. See [`PHASE_3_8F2_REPORT.md`](PHASE_3_8F2_REPORT.md). The VMware release and acceptance environments remain unchanged.

The accepted target is reached through SSH alias `imac-staging` as `tatarino` (`iMac18-2`, Ubuntu 24.04.5, x86_64). Use remote interpreter `/usr/bin/python3.12`. Existing SSH host-key verification remains enabled. Current Docker/Compose versions are Engine 29.10.1 and Compose 5.8.1. The protected staging environment and realm are under `/home/tatarino/.local/share/phase38f1`; smoke token file permissions are `0600`. No VMware secrets or identities are reused.

### Accepted staging values and operational notes

- The active release is `.3`, source `d734284638a9325241068939ba9fbe9081acb997`. `.7`, source `b61883978472ca22192a9235ca695753e3a5be43`, remains imported and verified for a future controlled deployment.
- The complete archive, SHA-256 inventory and offline Compose overlay are installed under `/var/tmp/phase38f1-release-bundle`. It contains all 14 application tags plus pinned PostgreSQL, Keycloak, Kafka, Redis and MediaMTX images. The deployment uses `--pull never`; no application build or registry is needed.
- The smoke var `required_playback_smoke_broadcast_id` must contain the **public Broadcast ID** (not the internal database ID). The accepted synthetic PRIVATE Broadcast public ID is recorded only in the protected fixture files and report artifacts; do not copy its access token into vars or logs.
- Set duration values in Spring's supported ISO-8601 form. In particular, `BROADCAST_PLAYBACK_TTL=PT90S` is correct; a bare value `60` means 60 milliseconds and causes grants to expire before HLS retrieval. Keep the grant TTL longer than the browser renewal interval.
- The H.264 source is a controlled synthetic publisher on the private Compose network. It is not a deployment service or host port. If the publisher expires or the Camera fixture is changed, wait until the Agent/Stream path is running before interpreting an initial HLS 404 as an authorization failure.
- Refreshable OIDC tokens rotate their refresh token. If the smoke file is stale after a long pause, re-authenticate the synthetic identity through the browser Authorization Code + PKCE flow and preserve mode `0600`. The public `streaming-vue` client has password grants disabled; do not enable them to refresh acceptance tokens. Avoid re-running fixture provisioning once playback is stable: it reconciles Camera/Broadcast settings and can restart the ingest pipeline.
- The deployment playbook has a bounded retry for its PRIVATE smoke (five attempts, three seconds apart) while retaining zero-failure assertions for admission/renewal, playlists, segments and release. The latest local playbook syntax check passed.

## Exposure model

Start with the `docker-compose.streaming.local.yml` loopback profile on the iMac. Gateway (`28081`), player (`25173`), and Keycloak (`28180`) bind only to iMac loopback. MediaMTX, callbacks, databases, Kafka, Redis, and management endpoints have no host bindings. The private bootstrap option skips installing Nginx, so its default site cannot open an unintended LAN listener. Do not add firewall rules or LAN bindings until the physical host and network boundary have been inspected and an explicit entry point is configured.

The accepted player images use loopback API/OIDC origins. They can be used from a browser running on the iMac, or through SSH local port forwards from an operator workstation that has those local ports free. This does not authorize public or general LAN exposure.

## Host access and read-only qualification

Create a protected inventory outside Git, for example `/secure/phase38f1/imac.yml`:

```yaml
all:
  children:
    streaming_demo:
      hosts:
        imac-staging:
          ansible_host: imac-staging
          ansible_user: tatarino
          ansible_python_interpreter: /usr/bin/python3.12
          streaming_demo_dedicated_host: true
```

Protect the inventory and identity (`chmod 600`). First verify the host key out of band. Then run these read-only checks from the VMware control host:

```sh
ssh -o BatchMode=yes imac-staging hostname
/tmp/phase38c-ansible-venv/bin/ansible -i /secure/phase38f1/imac.yml streaming_demo -m ping
ssh imac-staging 'hostnamectl --static; uname -a; lscpu; free -h; swapon --show; df -hT /; lsblk -d -o NAME,MODEL,SIZE,ROTA,TRAN; findmnt -n -o SOURCE,FSTYPE /; ip -brief address; ip route; ss -lntup; python3 --version; docker version; docker compose version'
ssh imac-staging 'systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target 2>&1; systemd-inhibit --list'
```

Confirm the Ubuntu/kernel release, four-core CPU, AVX2, usable memory, swap, root filesystem, Docker/Compose, Python, addresses, and occupied ports. Identify the actual WD40EFPX root device using `findmnt` and `lsblk`; do not select the separate Apple APFS disk. Only after identifying the root HDD, an operator may run `sudo smartctl -H /dev/VERIFIED_ROOT_DISK` and `sudo smartctl -A /dev/VERIFIED_ROOT_DISK`. Inspect firewall state with `sudo ufw status verbose` and `sudo nft list ruleset`. Do not install or change firewall, power, disk, or Docker settings during this read-only step.

For interactive administrator verification, use `ssh -t tatarino@imac-staging 'sudo -v'`. On this host, Docker access and `ansible -b ... whoami` were verified without a stored sudo password. Bootstrap and deployment were already completed; do not rerun bootstrap on the active host. On another host, use `--ask-become-pass` (`-K`) only when its authorized sudo policy prompts; never save the password.

## Bootstrap the fresh Ubuntu host

After the read-only checks confirm this is the dedicated iMac and its root disk is the WD HDD, run the existing bootstrap playbook. The private loopback option installs Docker, Compose, Git, Python, rsync, SMART tools and sysstat, configures bounded Docker logs/live-restore, and omits Nginx for this initial private profile. It does not partition or mount disks.

```sh
/tmp/phase38c-ansible-venv/bin/ansible-playbook \
  -i /secure/phase38f1/imac.yml \
  deploy/ansible/bootstrap-streaming-host.yml \
  -e streaming_demo_dedicated_host=true \
  -e streaming_private_loopback_only=true \
  --ask-become-pass
```

The playbook restarts Docker when applying its daemon configuration. Run it only on the fresh, dedicated iMac. It does not add the account to the Docker group or configure passwordless sudo.

## Export, transfer, and import accepted releases

One combined archive stores the 14 accepted application image tags for `.3` and `.7`, sharing common layers within the archive. The coordinated manifests, image environment files, source Git bundle, helper and SHA-256 inventory accompany it. No application image is rebuilt.

The verified bundle currently available on the control host is:

```text
/pgdata/streaming-release-bundles/phase38f1-imac18-2-v3.8.0-local.3-and.7
```

It is 1,900,855,808 bytes (`images.tar`), mode `0600`; the directory is mode `0700`. To reproduce and verify it before transfer:

```sh
python3 scripts/streaming-release-image-bundle.py preflight \
  --manifest /tmp/phase38d-release-artifacts/v3.8.0-local.3-retry/release-manifest.json \
  --manifest /tmp/phase38e-release-artifacts/v3.8.0-local.7/release-manifest.json \
  --git-repository . --git-ref HEAD
python3 scripts/streaming-release-image-bundle.py verify \
  --bundle-directory /pgdata/streaming-release-bundles/phase38f1-imac18-2-v3.8.0-local.3-and.7 \
  --images
```

After inserting the real SSH alias/address, create a mode-0700 destination and transfer resumably:

```sh
ssh imac-staging 'install -d -m 0700 /var/tmp/phase38f1-release-bundle'
rsync -a --partial --append-verify --checksum --protect-args -e ssh \
  /pgdata/streaming-release-bundles/phase38f1-imac18-2-v3.8.0-local.3-and.7/ \
  imac-staging:/var/tmp/phase38f1-release-bundle/
```

If the transfer stops, rerun the same rsync command; it verifies and resumes partial files. On the iMac, check the entire inventory before loading, then import and verify image IDs:

```sh
cd /var/tmp/phase38f1-release-bundle
sha256sum -c SHA256SUMS
python3 streaming-release-image-bundle.py load --bundle-directory .
```

`load` refuses checksum errors or conflicting existing tags, validates the bundled source history, performs `docker load`, and verifies all 14 image IDs. The source bundle contains the exact `.3` and `.7` source commits. Clone it as the Ansible SSH user for the playbook's exact-revision worktrees:

```sh
git clone /var/tmp/phase38f1-release-bundle/source.bundle /home/tatarino/streaming-release-source
git -C /home/tatarino/streaming-release-source cat-file -e 'd734284638a9325241068939ba9fbe9081acb997^{commit}'
git -C /home/tatarino/streaming-release-source cat-file -e 'b61883978472ca22192a9235ca695753e3a5be43^{commit}'
```

The application release is registry-independent. The accepted combined bundle also includes the five pinned infrastructure images and offline Compose overlay, so deployment can run with no registry access when that verified bundle is loaded. The remote-local Ansible path does not pull infrastructure images; it fails safely if a required local image is absent. No GHCR login or application-image registry is used.

## Independent host configuration and first deployment

Generate new random host credentials, media encryption keys, Keycloak realm/users and protected files specifically for the iMac. Do not copy any VMware rehearsal secrets, users, database volumes, tokens or state. Keep secrets outside Git in mode-0600 files. The browser player configuration must retain these accepted loopback origins:

```text
STREAMING_PUBLIC_API_URL=http://127.0.0.1:28081/api
STREAMING_OIDC_ISSUER_URI=http://127.0.0.1:28180/realms/streaming
STREAMING_OIDC_REDIRECT_URI=http://127.0.0.1:25173/
```

The image manifests are on the control host; deployment secrets, realm, synthetic viewer token and application data are independent iMac files. Use a protected extra-vars file on the control host containing paths and non-secret settings only. Set `streaming_local_release=true`, `streaming_remote_local_release=true`, `streaming_demo_dedicated_host=true`, project name `phase38c-imac18-2`, `required_streaming_local_repo_path=/home/tatarino/streaming-release-source`, `required_streaming_install_root=/opt/smart-surveillance/streaming`, and `required_streaming_local_state_owner/group=tatarino`. Select the `.3` manifest and image env from the bundle. Never put credential values in Ansible arguments.

The target's private environment file must use the `.3` player origins above and the pinned infrastructure references below. The seven application image references are merged from the selected release image environment by Ansible. These infrastructure references are public image metadata, not VMware secrets. All five pinned infrastructure images are included in the verified bundle. Remote deployment has pulls disabled and stops safely if a required local image is missing.

```text
STREAMING_PRODUCTION_POSTGRES_IMAGE=postgres@sha256:4e6e670bb069649261c9c18031f0aded7bb249a5b6664ddec29c013a89310d50
STREAMING_PRODUCTION_KEYCLOAK_IMAGE=quay.io/keycloak/keycloak@sha256:7e66a96e4739239070aeaf72e4c5decf0f7f682cfc725b9f7ea2b336eaba38b3
STREAMING_PRODUCTION_KAFKA_IMAGE=apache/kafka@sha256:4ceccc577f03f51f6af8dbfda55194d0d892f4fa7913ffbded567ce3895622ed
STREAMING_PRODUCTION_REDIS_IMAGE=redis@sha256:5af80107c1eeecb484a2269b80a26d12bfa6521787da4663bd9f19f60a163483
STREAMING_PRODUCTION_MEDIAMTX_IMAGE=bluenviron/mediamtx@sha256:0296ef41522724a35d0be1c42f84824f8aa3e664e4af949cdddc2bdf30b6c364
```

First-stage protected extra-vars contain paths and flags only (mode `0600`):

```yaml
streaming_local_release: true
streaming_remote_local_release: true
streaming_first_install_bootstrap: true
streaming_demo_dedicated_host: true
required_streaming_project_name: phase38c-imac18-2
required_streaming_local_repo_path: /home/tatarino/streaming-release-source
required_streaming_install_root: /opt/smart-surveillance/streaming
required_streaming_local_state_owner: tatarino
required_streaming_local_state_group: tatarino
required_streaming_secret_env_file: /secure/smart-surveillance/streaming.env
required_keycloak_realm_import_file: /secure/smart-surveillance/realm-streaming.json
required_release_manifest_local: /pgdata/streaming-release-bundles/phase38f1-imac18-2-v3.8.0-local.3-and.7/releases/v3.8.0-local.3/release-manifest.json
required_release_images_local: /pgdata/streaming-release-bundles/phase38f1-imac18-2-v3.8.0-local.3-and.7/releases/v3.8.0-local.3/streaming-local-images.env
```

The second-stage file keeps those values and changes `streaming_first_install_bootstrap` to `false`, sets `streaming_recover_interrupted` and `streaming_migration_compatibility_acknowledged` to `true`, and adds the protected remote `required_playback_smoke_token_file`, `required_playback_smoke_tenant_id`, `required_playback_smoke_broadcast_id`, `required_playback_smoke_api_url=http://127.0.0.1:28081`, `required_playback_smoke_oidc_token_url=http://127.0.0.1:28180/realms/streaming/protocol/openid-connect/token`, `required_playback_smoke_host_header=127.0.0.1:28081`, and `required_playback_smoke_oidc_host_header=127.0.0.1:28180`. The token file is mode `0600` on the iMac. Do not put token or secret values in extra-vars.

The fresh-host workflow is two-stage because the PRIVATE playback fixture cannot exist before Identity, Camera, Stream and MediaMTX are deployed:

1. Deploy `.3` with `streaming_first_install_bootstrap=true`. The playbook starts dependencies, runs migrations and readiness checks, records playback as `PENDING`, and keeps the exact-release recovery journal. This option is guarded to a new, empty, dedicated remote project.
2. Using the new OIDC test identity, create a tenant, owner membership, Camera and PRIVATE Broadcast through the supported APIs. Start a bounded synthetic H.264 source on the private Compose network using the Agent image's FFmpeg; configure the Camera to read it with the dedicated MediaMTX read credential. No source or media service gets a host port. Obtain a protected OIDC viewer token and record only tenant/Broadcast IDs in the private smoke vars.
3. Rerun the same `.3` deployment through the lock wrapper with `streaming_recover_interrupted=true`, `streaming_first_install_bootstrap=false`, explicit migration compatibility acknowledgement, and the private token/IDs. Smoke runs on the iMac against loopback, verifies admission, playlist, segment and release, then clears the journal.

The exact locked Ansible invocation pattern is:

```sh
STREAMING_DEPLOY_LOCK_FILE=/secure/phase38f1/deploy.lock \
  scripts/run-streaming-deploy-locked.sh \
  /home/tatarino/.local/share/smart-surveillance/ansible-control-2.18.6/bin/ansible-playbook \
  -i /secure/phase38f1/imac.yml \
  deploy/ansible/deploy-streaming.yml \
  -e @/secure/phase38f1/deploy-vars.json \
```

The accepted target's passwordless sudo was verified, so deployment ran with Ansible `-b` and without `-K`. For another host that prompts for sudo, add `--ask-become-pass`; enter it interactively and never store it.

For the smoke-complete run, update only the protected extra-vars file with recovery mode and smoke fixture paths/IDs; preserve the same release version and source revision. If the journal does not match that exact `.3` release, stop and inspect state rather than bypassing recovery checks.

Phase 3.8F.2 exercised `.3` → `.7`, a complete `.7` reconciliation, and rollback to `.3` with the same lock, offline images, migration acknowledgement and encrypted-backup prerequisite. Measured elapsed times were 850 s, 564 s and 766 s. No database restore was performed; image rollback does not reverse migrations. Keep both release manifests and image sets. Repeated Kafka ACL provisioning can cause temporary healthcheck timeouts and long deployment time; the post-provision readiness gate recovered without a Kafka restart. The operator manually confirmed access through SSH forwarding, interactive authentication and working video playback. Continuous-playback interruption remains unmeasured; Kafka ACL optimization, backup restoration and capacity qualification are deferred.

## Physical-host acceptance record

The original deployment evidence and measured one-camera resources are recorded in [`PHASE_3_8F1_REPORT.md`](PHASE_3_8F1_REPORT.md); upgrade/rollback evidence is in [`PHASE_3_8F2_REPORT.md`](PHASE_3_8F2_REPORT.md) and the protected evidence directory. These measurements are not ten-Camera/twenty-viewer capacity claims. Preserve the VMware project and all of its data.
