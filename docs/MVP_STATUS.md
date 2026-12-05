# Investor MVP status

**Current release:** `v3.8.0-local.3` on isolated physical host `iMac18-2`, Compose project `phase38c-imac18-2`. `.7` was deployed and rolled back as a qualification candidate; its images and manifest remain available. No public deployment is active.

The target is a repeatable single-host investor demonstration with up to 10 Cameras and approximately 10–20 concurrent viewers. These are planning targets, not production capacity claims.

## Readiness by capability

| Capability | Implementation | Evidence / current boundary |
|---|---|---|
| Camera, tenant and member administration | Implemented | OIDC browser application, application-owned tenant memberships/roles, Camera ownership and invitation/organization flows have focused and browser acceptance. |
| Live RTSP ingest and HLS playback | Implemented | Agent → FFmpeg → scoped MediaMTX → Stream proxy → Gateway/player. Isolated and physical staging playback passed; operator confirmed browser sign-in and playback on the iMac. |
| PUBLIC and PRIVATE Broadcasts | Implemented | Authorization and grant/session behavior passed local integrated acceptance; PRIVATE physical-host smoke passed during F.1/F.2. |
| Single-host local release and deployment | Implemented | Seven-image local release manifests include source revision and image IDs. Offline bundle import and Ansible deployment passed on the physical host. |
| Upgrade and application rollback | Verified | `.3` → `.7`, `.7` idempotent reconciliation and rollback to `.3` passed; the same persistent volumes and representative data remained. Image rollback does not reverse database migrations. |
| Repeatable health/readiness and basic monitoring | Implemented; local acceptance evidence exists | Private production-profile probes, Prometheus scraping, alert evaluation and container restart textfile metric passed in isolated local environments. Actual production monitoring installation remains open. |
| Recording and local/S3-compatible archive | Implemented in Surveillance assembly | Separate RTSP/FFmpeg recording pipeline, MKV segments, metadata, guarded cleanup, export/reconciliation. Not included in the current Streaming physical release and not tenant-qualified. |
| Analytics and inference | Implemented in Surveillance assembly; deployment-dependent | Python worker supports configured models and processing modes. GPU use requires compatible runtime/model setup; no GPU capacity claim is made. |
| Search | Implemented as a separate OpenSearch integration | Not included in the current primary Compose assemblies; operational acceptance for the MVP deployment is not claimed. |
| 10-Camera / 10–20-viewer capacity | Target; partially evidenced | A short synthetic 10-Camera/25-viewer, 60-second run recorded no request failures on a 6-vCPU VM. Sources were synthetic/looped and this is not physical-host or sustained capacity qualification. |

## Accepted evidence

- Phase 3.4 documented mandatory criteria: PASS / CLOSED; see [acceptance criteria](saas/phase-3.4/ACCEPTANCE_CRITERIA.md).
- Local Phase 3.5 integrated playback hardening: passed its local gates; production ingress and deployment-specific media sizing remain open.
- Phase 3.7E local monitoring/backup/Kafka acceptance: CLOSED. Production off-host delivery and production-sized recovery remain gates.
- Phase 3.7F local integrated release acceptance: PASS; production gates remain open.
- Phase 3.8A: short synthetic capacity pilot passed at 10 active Cameras/25 viewers for 60 seconds; not a capacity guarantee.
- Phase 3.8D: local seven-image build and isolated deployment passed.
- Phase 3.8E: local upgrade/rollback passed.
- Phase 3.8F.1: `.3` deployed on the physical iMac; OIDC and PRIVATE playback functional acceptance passed.
- Phase 3.8F.2: `.3` → `.7` upgrade, `.7` idempotency and rollback to `.3` passed. Operator confirmed physical-host browser access, interactive authentication, and working video playback. See [F.2 report](PHASE_3_8F2_REPORT.md).

## Remaining MVP work

Before relying on the deployment for a live investor session, prioritize operator-ready setup and recovery over additional architecture:

1. Confirm the demo Camera/source configuration, expected bitrate and playback profile; validate the exact scenario before the session.
2. Establish a repeatable protected backup and perform a restore drill on the physical host.
3. Reduce Kafka ACL provisioning time and avoid temporary health-check delays during routine reconciliation.
4. Capture playback interruption and error totals across a controlled upgrade/rollback, if uninterrupted availability is part of the demo requirement.
5. Verify host-local monitoring, backup destination, disk alerts and operator recovery instructions.

The first three are operational readiness priorities. Continuous playback measurement is deferred qualification evidence; it is not a claim of zero downtime.

## Production gates

- Real deployment DNS/TLS, trusted proxy/source CIDRs, firewall rules and certificate renewal.
- Production secret provisioning, least-privilege access and key recovery procedures.
- Encrypted off-host backups, restore validation, Kafka record/offset recovery policy and measured recovery times.
- Pilot capacity qualification on the final host using representative codecs, camera bitrates, segment sizes, viewer pattern and network egress.
- Monitoring timer/alerts and actionable operator notification delivery on the actual host.
- Review tenant qualification before adding Recording, Analytics or Search to a public multi-tenant deployment.

## Roadmap

- **Demonstration operation:** stabilize the physical `.3` release, demonstrate Camera administration and live playback, and complete backup/recovery preparations.
- **Deployment qualification:** close the deferred F.2 measurements and production host gates without changing the current release architecture unless evidence requires it.
- **Commercial readiness:** measure sustained pilot capacity, finalize bitrate/retention/egress sizing, close production security and recovery gates, and extend tenant isolation to any additional services selected for launch.
- **Future options:** multi-host scheduling, high availability, Kubernetes/Helm, broader analytics/search deployment, billing, and higher scale are future work, not MVP prerequisites.
