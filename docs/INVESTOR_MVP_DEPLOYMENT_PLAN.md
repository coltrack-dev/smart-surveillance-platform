# Investor demonstration deployment plan

## Current checkpoint

The isolated physical iMac staging host runs release `v3.8.0-local.3` in Compose project `phase38c-imac18-2`. Release `.7` was deployed, reconciled idempotently and rolled back to `.3`; the accepted images and manifests are retained. An operator confirmed access through SSH port forwarding, interactive authentication and working video playback. No public deployment is active.

The demonstration target is up to 10 active Cameras and approximately 10–20 viewers. Phase 3.8A recorded a 60-second synthetic 10-Camera/25-viewer run with no request failures on a 6-vCPU VM. It is short-duration synthetic evidence, not a physical-host capacity guarantee. The iMac has only light-workload functional acceptance.

## Demonstration path

1. Keep the accepted `.3` release and its four persistent volumes intact. Do not switch to `.7` as part of ordinary demo preparation.
2. Confirm the iMac is reachable with strict SSH host-key verification. Use the documented SSH local forwards to access the loopback player, Gateway and Keycloak from the operator workstation; choose local ports that are not already bound.
3. Sign in interactively using the independent staging OIDC realm and account. Do not place passwords or access tokens in shell history, documentation, screenshots or support logs.
4. Confirm the synthetic/approved Camera source is publishing and the enabled Broadcast is available before the session. Check playback from the same operator path the demo will use.
5. Record the release, host health, disk headroom and service status. Keep a protected backup and recovery operator available.

Use [`REMOTE_HOST_DEPLOYMENT.md`](REMOTE_HOST_DEPLOYMENT.md) for the exact host, release bundle and port-forward details. The development/demo alternative is described in [`deployment-modes.md`](deployment-modes.md); do not point it at staging data.

## Readiness priorities

1. Practice protected backup restoration on the physical host and document the measured duration.
2. Reduce Kafka ACL provisioning time, which caused temporary health-check delays during reconciliation.
3. Verify the exact Camera codec, bitrate, segment sizing and viewer mix planned for the demonstration.
4. If uninterrupted playback is a requirement, collect request failures and contiguous interruption across a controlled upgrade/rollback. Current F.2 evidence does not measure continuous playback interruption.
5. Confirm disk monitoring, service health, and a simple operator response procedure before the event.

Do not rebuild or redeploy solely to complete optional capacity work. Preserve the accepted `.3` runtime unless a reviewed defect or explicitly scheduled release requires a change.

## Resource and capacity notes

The iMac is a four-core Intel host with 16 GB RAM and ample HDD capacity. The F.1 one-Camera sample showed healthy playback and service readiness; it is not a sizing result for ten Cameras or twenty viewers. The earlier VM pilot used looped synthetic H.264 sources and ended after 60 seconds. Network egress, camera-specific bitrate, concurrent source decode/transcode, actual browser diversity, and long-duration recovery remain unqualified.

Use the [Phase 3.8A evidence](saas/PHASE_3_ROADMAP.md) only with these stated limitations and see the [MVP status](MVP_STATUS.md). Do not claim sustained capacity or zero downtime.

## Production deployment gates

- Deployment-specific DNS, TLS, firewall/source boundary, trusted proxy and certificate renewal.
- Production realm/accounts and protected secret provisioning; staging credentials are not production credentials.
- Encrypted off-host backups and restore tests, including explicit Kafka record/offset recovery policy.
- Measured production-sized recovery time and approved retention/RPO/RTO.
- Actual-host pilot capacity qualification using representative sources, codecs, bitrates, segments, viewers and network paths.
- Installed private monitoring and tested alert delivery on the target host.
- Tenant qualification for any Recording, Analytics or Search services added to Streaming.

The production Compose overlay and Ansible automation are prepared, but this does not imply a publicly reachable or production-ready service. Kubernetes is optional future work and is not required for this single-host demonstration.
