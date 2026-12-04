# Phase 3.8B — CI/CD and single-host demonstration deployment

> **Phase 3.8C operating update:** the immediate target is a private local investor demo on the existing VMware host. Local build/deploy instructions live in [Local release procedure](../../LOCAL_RELEASE_PROCEDURE.md), [Local rehearsal runbook](../../LOCAL_DEPLOYMENT_REHEARSAL.md), [Release qualification](../../RELEASE_QUALIFICATION.md), and the [3.8C report](../../PHASE_3_8C_REPORT.md). GitHub jobs now require explicit repository variables and were not triggered or configured remotely.

## Current automation

`.github/workflows/video-ingest-agent.yml` has push/PR path triggers but its jobs run only when `STREAMING_CI_ENABLED=true`. This reversible default-off gate prevents CI work during local development without changing GitHub repository settings. It includes locked Rust checks/tests/Clippy, Stream Service tests, MediaMTX smoke, Camera/Identity/Gateway/WebSocket tests, frontend production build and deployment static checks. Workflow permissions are read-only. Enable only after owners decide to resume CI and set branch protection accordingly.

`.github/workflows/publish-streaming-release.yml` is manual only and its job additionally requires `STREAMING_RELEASE_ENABLED=true`. The disabled default prevents an accidental manual publication. Its original GHCR digest mode remains intact for future authorized use. No repository settings were changed.

The build targets `linux/amd64`. It does not publish on push/PR and was not run during this phase. GHCR packages, branch protection, Environment reviewers and external URL variables must be configured in repository settings before manual promotion.

Final application images are promoted by immutable digest and carry source/version OCI labels with BuildKit provenance/SBOM attestations. Dockerfiles still reference versioned upstream base tags rather than checked-in base-image digests. The release build records its resolved materials in provenance; reproducible rebuild qualification should pin and review upstream base digests before commercial release.

## Single-host deployment

The Ansible files under `deploy/ansible` retain the dedicated Ubuntu host path. Bootstrap can restart Docker and must not be run on the shared VMware host. The deployment playbook now also supports an explicitly isolated local mode bound to localhost, project-prefixed networks/volumes, loopback ports, a VM resource-cap overlay and local image-ID validation. Local mode never pulls application images or touches system Nginx.

The deploy playbook uses the existing production Compose overlay. It validates externally provisioned Redis ACL files, starts databases/broker/media dependencies, provisions Kafka topics/ACLs/DLT retention before application consumers, and starts Identity, Camera and Stream in migration/readiness order. Migrations run through the existing service startup Flyway behavior. Remote mode pulls digest-pinned images; local mode checks/pulls only missing infrastructure images and starts all services with `--pull never --no-build`. Optional monitoring uses the existing private Compose profile.

The host must have the following provisioned outside Git, with production values never passed as Ansible extra-vars:

- `/etc/smart-surveillance/streaming-production.env`, owned by root or the deploy account and mode `0600`. It contains the production secret/configuration values and infrastructure image digests. The seven application image variables are replaced from the approved release artifact in a separate mode-0600 per-release env file; the source file is not edited.
- The Redis ACL and exporter credential files must be generated and verified against that protected environment using the existing `scripts/generate-streaming-redis-acl.py` before deployment. The playbook validates them but does not rewrite live secret files before taking the pre-upgrade backup.
- `/etc/smart-surveillance/realm-streaming.json`, TLS `fullchain.pem` and `privatekey.pem`, monitoring/Redis files and preserved media encryption keys as required by the existing production secret validator.
- An encrypted, mounted off-host backup destination and GPG recipient/key. Upgrade fails closed if a project is already running and backup inputs are missing. The existing backup script is run with the active prior release's Compose files/environment.
- A synthetic or demonstration OIDC viewer token file on the Ansible controller, mode `0600`, plus a PRIVATE Broadcast ID and tenant ID for post-deploy playback smoke.
- Real domain resolution, host firewall/source boundary and certificate renewal. Ansible's Nginx template binds to loopback by default. Binding another interface requires `streaming_ingress_boundary_approved=true`; the playbook does not alter host firewall rules.

Keep the host firewall closed to ingress while bootstrapping and deploying. The package-provided Nginx default site is removed only when it is the expected Ubuntu symlink; a custom file at that path causes a safe failure. Open only the approved private ingress after the Nginx route, TLS, browser OIDC and playback checks pass.

Example invocation, with inventory and artifact paths supplied externally:

```sh
ansible-playbook -i /secure/inventory.yml deploy/ansible/bootstrap-streaming-host.yml
ansible-playbook -i /secure/inventory.yml deploy/ansible/deploy-streaming.yml \
  -e required_streaming_repo_url=SSH_OR_HTTPS_REPOSITORY \
  -e required_release_manifest_local=/secure/artifact/release-manifest.json \
  -e required_release_images_local=/secure/artifact/streaming-production-images.env \
  -e required_streaming_api_domain=api.example.invalid \
  -e required_streaming_player_domain=watch.example.invalid \
  -e required_streaming_identity_domain=id.example.invalid \
  -e required_playback_smoke_token_file=/secure/smoke/oidc-tokens.json \
  -e required_playback_smoke_tenant_id=TENANT_UUID \
  -e required_playback_smoke_broadcast_id=PRIVATE_BROADCAST_UUID
```

Use real values only in protected inventory/variable sources. Do not put secret values in shell arguments, inventory committed to Git, or CI logs. The Ansible deployment writes a secret-free current release/status record. The deployment status helper prints service state/health only.

### Upgrade and rollback behavior

Each source revision and rendered private environment is retained under a versioned directory. An upgrade requires a recorded release and successful encrypted backup whenever containers or project state already exist, before pulling or starting the new release. Identity, Camera and Stream Flyway migrations run once through the staged service startup. If a deploy fails, close ingress at the external firewall, then redeploy the previous manifest and matching protected configuration with `streaming_rollback_mode=true` and `streaming_migration_compatibility_acknowledged=true` only after reviewing schema/data compatibility. Restoring old images does not reverse database migrations. Restore database backups only through the established recovery procedure and with the matching encryption key. Preserve Kafka, PostgreSQL and other project volumes.

The playbook verifies internal readiness, validates Nginx, then runs a one-viewer OIDC PRIVATE HLS smoke through the configured HTTPS edge and records status. A missing DNS route, certificate, token, Broadcast or off-host backup blocks the corresponding deployment step. No public deployment was performed.

## Focused acceptance status

- Existing Phase 3.7F Compose, OIDC, secret, monitoring and private-edge evidence is reused. Phase 3.8A short-duration synthetic pilot (10 active Cameras/25 viewers, 0 playback request failures) is recorded in `acceptance-evidence/phase38a-20261204/evidence.jsonl`; it supports investor demonstration preparation, not extended production qualification.
- Static CI workflow and release/deploy automation were added. No GHCR publication, Ansible host bootstrap, Nginx reload, database migration, image build or deployment was run here.
- Local checks cover workflow/Ansible YAML parsing, shell syntax, Python helper compilation and three focused tests for digest merge, manifest consistency and player-origin mismatch rejection. These do not substitute for the external manual promotion gate or host deployment rehearsal.
- Required external acceptance remains: repository environment/reviewer configuration, GHCR permissions, host/bootstrap and SSH, DNS/TLS/firewall, production secrets and realm, synthetic viewer identity/Broadcast, off-host backup access, first deployment, upgrade rehearsal, and rollback rehearsal against compatible migrations.

## Static Kubernetes readiness: single-node K3s and Helm

Kubernetes migration is not part of this phase. For a later single-node K3s evaluation, likely workload types and risks are:

| Component | Candidate | Persistent state / migration notes |
|---|---|---|
| Gateway, Camera, Identity, WebSocket | Deployments | Stateless replicas after external/config secrets are mounted. Gateway rate limiting already uses Redis; keep it private. |
| Stream Service | One-replica Deployment with `Recreate` strategy initially | Preserve the PostgreSQL advisory-lock single-owner invariant; do not run overlapping active managers. A StatefulSet does not itself provide fencing. |
| Ingest Agent | One-replica Deployment initially | FFmpeg children and pipeline state need restart/reconcile acceptance. Agent must remain coordinated with the sole StreamManager and MediaMTX. |
| MediaMTX | One-replica Deployment initially | Callback peer-IP allowlisting is Compose-network-specific. Replace it with authenticated workload identity (for example mTLS) or narrowly verified pod identity before moving; do not trust arbitrary pod IPs. |
| Streaming and Keycloak PostgreSQL | StatefulSets with dedicated PVCs | Local-path storage on one node is not HA. Define backup/restore and storage-class behavior before migration. |
| Kafka | Single-replica StatefulSet and PVC | Preserve KRaft data, committed offsets, ACLs and topic retention; rolling/volume recovery needs a separate acceptance plan. |
| Redis limiter | Deployment, ephemeral state acceptable only by explicit policy | Restart resets in-memory token buckets. Keep authenticated service access, bounded memory and fail-closed Gateway behavior. |
| Keycloak | Deployment; its PostgreSQL remains StatefulSet | Preserve strict HTTPS hostname, issuer, proxy CIDRs, redirect/origin allowlist and realm import/config version. |
| Prometheus/Alertmanager/exporters | Deployments; PVC only where retention requires it | Replace Compose scrape targets, file secrets and host textfile collection with private service discovery and least-privilege credentials. |

Before a chart, define NetworkPolicies with an enforcing CNI: ingress may reach only player, Gateway's exact playback routes and Keycloak's public realm resources; management, actuator/metrics, callbacks, databases, Kafka, Redis and MediaMTX remain private. MediaMTX HLS and RTSP exposure and callback identity need explicit service policies. Single-node K3s still has a single host/storage/network failure domain and does not satisfy HA or production restore requirements.

Use Helm Deployments/StatefulSets, PVC templates, NetworkPolicies, Secrets sourced from an external secret process, and migration Jobs. Current Flyway migrations execute at application startup; split or serialize migration execution before scaling app pods. Keep StreamManager at one active owner, verify advisory lock behavior under pod rescheduling, and test Agent process recovery without duplicate pipelines. Retain the host Nginx edge initially or migrate it to one controlled ingress only after reproducing the exact Broadcast route allowlist, forwarded-header trust and query-free logs. Rework MediaMTX callback identity and TLS/keycloak proxy settings before considering the network migration complete.

## Shortest path to the investor demonstration

1. Review the local changes, obtain authorization for any commit, and use a clean source commit.
2. Prepare protected synthetic local secrets, realm and viewer token, then build the local seven-image release and verify its image-ID manifest.
3. Run isolated localhost Ansible syntax/preflight and deployment using `phase38c-rehearsal`, its own networks/volumes, and loopback ports; do not run bootstrap.
4. Pass readiness, OIDC login, PUBLIC/PRIVATE playback, route denial, recovery, secret/log checks and backup checks before the investor session.
5. Keep GHCR publication disabled until separately authorized; defer physical-server and public TLS deployment to its own gates.

The short Phase 3.8A result is sufficient to prepare the 10-Camera/10–20-viewer demonstration. Extended capacity qualification and the 24-hour soak remain deferred and should be scheduled before a commercial production claim.
