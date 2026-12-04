# Phase 3.7F — Production release checklist

## Disposition

Local integrated release acceptance passed on 2026-12-04 in isolated project `phase37f-release-20261204`, using synthetic secrets, synthetic TLS certificates, real Kafka/Redis/MediaMTX and one synthetic tenant/Camera. All published Compose ports were loopback-only; MediaMTX had no host port. This is not production acceptance or a capacity guarantee. The production-like run used a temporary Agent resource override because the local Docker host exposes six CPUs; the checked-in pilot resource profile was not qualified by that run.

Phase 3.8A later measured a short synthetic 10-Camera/25-viewer pilot with no playback request failures on the same six-vCPU/25-GiB local VM. That evidence supports preparation for the investor demonstration target of up to 10 active Cameras and 10–20 viewers; it is not a production capacity guarantee. Extended capacity qualification and the 24-hour soak are deferred, not waived. Phase 3.5 remains formally open for real production TLS ingress and deployment-specific bitrate/segment sizing.

## Before promoting a release

- Build from a reviewed commit in a clean checkout. Record the commit, source-context fingerprint, build toolchain and final image digest for every changed component. Verify especially the Ingest Agent fingerprint; reuse its verified image when unchanged.
- Push through the existing approved image registry/promotion path. Record registry `name@sha256:…` references. Use those immutable references for every `STREAMING_PRODUCTION_*_IMAGE`; the production secret validator rejects mutable application image tags. Production monitoring images are digest-pinned in the overlay.
- Run `scripts/validate-streaming-production-secrets.py` against the protected environment file. Keep secret/config files in a deployment-owned mode-0700 directory, use mode 0600 (or read-only 0444 within that private directory), and keep production values outside Git and acceptance artifacts.
- Preserve the Media credential encryption key and verify the protected backup can recover it. Confirm database runtime/migration role separation, Kafka principals/ACLs, 30-day DLT retention, Redis ACL generation, `noeviction`, memory cap and the two-second limiter deadline.
- Confirm the real DNS names, HTTPS issuer, redirect URI, browser origins, cookie policy and trusted proxy addresses agree. Restrict Gateway, player and Keycloak host bindings to the ingress interface and firewall them to the exact proxy source ranges. Keep Stream, databases, Kafka, Redis, MediaMTX, callback, metrics and acceptance endpoints private.
- Confirm host CPU/memory/disk/network budgets against the selected deployment plan. Keep 10 Cameras/25 viewers as a qualification target until the approved load and soak plan measures it. Confirm codec, resolution, frame rate, bitrate and segment duration for the real Camera fleet.
- Verify off-host encrypted backups, timer installation, retention, integrity checks and a restore rehearsal on the target host. Record measured recovery duration; the proposed 24-hour RPO and 2–4-hour RTO are targets, not guarantees.

## Image promotion and deployment

1. Promote only reviewed artifacts. Copy or pull each image by its recorded digest; do not rebuild on the production host and do not resolve deployment references through mutable tags.
2. Install the protected environment/configuration files and verify their ownership and permissions. Keep certificates, real domains, Kafka/Redis/database credentials and encryption keys external to the repository.
3. Validate the merged production Compose configuration. Provision Kafka topics, ACLs and retention before starting application consumers. Confirm Redis ACLs include only the scoped token-bucket keyspace and required Lua/token-bucket commands.
4. Take and verify the required encrypted off-host backup. Record current image digests, configuration version, Kafka topic/ACL state and the previous known-good release manifest.
5. Start dependencies and services in Compose health order, using the promoted images without building. Keep ingress closed until every service is ready.
6. Run the production acceptance matrix below from the intended trusted ingress, then open only the approved firewall path. Monitor alerts and error/latency dashboards through the deployment window.

## Upgrade and rollback

For an upgrade, first take and verify backups, record current digests/configuration, and confirm database migration compatibility with both current and previous application images. Deploy the new digest set during the approved maintenance window, apply reviewed migrations once, provision any reviewed Kafka ACL/topic changes, and wait for readiness before opening ingress. Run smoke checks for OIDC, PUBLIC/PRIVATE playback, HLS segments, health/metrics privacy, Kafka/Redis connectivity and alert delivery.

For rollback, close ingress, restore the previous immutable image manifest and matching external configuration, then restart services in dependency order. Preserve PostgreSQL, Kafka and Redis volumes and the Media credential encryption key. Do not use `docker compose down -v` or delete project data. Restore a database only when a reviewed migration/data compatibility decision requires it; restore it with the matching key and the documented database/Keycloak sequence. Verify ownership, leases, Broadcasts, encrypted credentials, Kafka topics/ACLs and DLT audit state before reopening traffic. Retain both release manifests and the incident/rollback record.

Scoped MediaMTX authentication is process-wide. Follow [`SCOPED_MEDIA_AUTH_ROLLOUT.md`](SCOPED_MEDIA_AUTH_ROLLOUT.md) for Camera inventory, credential/key preservation, maintenance/reconnect sequencing and rollback; do not change the maintained deployment outside that reviewed rollout.

## Final production acceptance matrix

| Gate | Required production evidence | Local 3.7F result |
|---|---|---|
| TLS ingress and source boundary | Real domain/certificate, firewall and source CIDRs; exact route allowlist; forwarded headers overwritten by the trusted edge | Loopback-only synthetic TLS passed. Production domain/firewall/source boundary pending. |
| OIDC and authorization | Production Keycloak mode, browser login, issuer/redirect/cookies, anonymous PUBLIC and authorized PRIVATE admission | Synthetic browser PKCE login and PRIVATE browser playback passed. PUBLIC admission and playback passed via the TLS edge. |
| Scoped media and HLS | Scoped callback, real MediaMTX playlist/segment, encrypted-key rejection, bounded recovery | Passed with synthetic Camera; hostile key returned 502 and local canary was not contacted; valid playback recovered. |
| Private route and privacy | Direct HLS/callback/admin/health/metrics denial, query-free edge logs, secret-safe responses/logs | Loopback edge route checks and query-token redaction passed; no known internal media credential was found in browser responses or operational logs. |
| Kafka and Redis | Authenticated apps, least-privilege ACLs, DLT retention, Redis ACL, limiter refill/outage and alerts | Services started with authenticated synthetic config; ACL provisioning and limiter playback passed. Prior focused ACL/limiter/alert evidence reused. |
| Monitoring and probes | Authenticated Prometheus, all targets healthy, alert delivery, readiness/liveness and private health | 10/10 targets `up`, anonymous Prometheus 401, authenticated query 200; Compose health passed. Prior synthetic notification delivery evidence reused. |
| Backups and recovery | Off-host encrypted delivery, timer, target-host restore of both databases/keys/Kafka state and measured RPO/RTO | Local backup/restore/Kafka evidence reused. Production off-host delivery, timer, production-sized recovery and measured RTO pending. |
| Capacity and media sizing | Deployment-specific workload and soak with CPU, memory, network, latency, playback failure and recovery measurements | Phase 3.8A synthetic 10-Camera/25-viewer short pilot passed with 0 request failures. It supports the investor demo scope only; extended qualification, representative transcoding load, production sizing and soak remain open. |

Production launch remains blocked until the production-only gates above are accepted. No public deployment, real DNS/certificate, real production secret, infrastructure purchase or 24-hour soak was performed for local 3.7F acceptance.
