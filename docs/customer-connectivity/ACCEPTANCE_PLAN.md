# Customer Camera Connectivity: Acceptance Plan

**Status:** proposed test plan. No test was run as part of the audit.

## Test environment

- Use a new, uniquely named Docker Compose project, network and volumes with synthetic tenant, synthetic Cameras, synthetic credentials and synthetic media.
- Use a VMware VM as the customer site. Agent VM installs only the Edge Agent and its local secret/config storage; no Keycloak, Kafka, PostgreSQL or Redis.
- Exercise direct publicly reachable synthetic source, private LAN source, NAT and CGNAT-like outbound-only network, and a firewall that blocks UDP.
- Central services use an isolated test platform namespace/project. Never point tests at maintained Surveillance/Streaming databases, containers, volumes, keys or real cameras.
- Capture evidence with tokens, passwords, full URLs and private customer addressing removed.

## Acceptance matrix

| Area | Required evidence |
| --- | --- |
| No inbound customer ports | VM firewall/listener inspection shows no customer-facing listener; control and media sessions originate from Agent outbound connections. |
| Minimal customer footprint | Agent-only package starts without Keycloak, Kafka, PostgreSQL or Redis and contains no platform credentials. |
| Enrollment and binding | One-use enrollment binds generated Agent identity to exactly one server-selected tenant; invalid, expired, replayed and cross-tenant attempts fail. |
| Authorization | Two-tenant matrix covers unassigned Agent, Camera, Start/Stop/Probe/Status, publish path, reassignment, suspended tenant, disabled Agent and stale certificate. All cross-boundary attempts fail without existence leak. |
| Customer secret custody | Secret canary is absent from all platform DB rows, Kafka records, command store, logs, traces, metrics, crash reports and HTTP responses. Agent disk permissions/encryption are verified. |
| Public-source SSRF | Deny loopback, RFC1918, CGNAT, link-local, IPv6 local, metadata, DNS rebinding, redirects, unusual ports, encoded parser tricks, Docker/service DNS, protocol confusion and internal canary destinations. Validate allowed public synthetic endpoints. |
| Local target scope | Agent accepts only assigned protocol/host/port; attempts to scan LAN, connect to metadata/platform services, use arbitrary HTTP or act as a proxy fail. |
| Media confidentiality | Packet capture confirms encryption in transit. Unauthorized, expired, revoked, wrong-path, wrong-tenant, READ and duplicate publisher attempts fail. Valid publisher cannot read or publish other paths. |
| Codec and resources | Compatible H.264 stream is forwarded without transcode; incompatible codec follows explicit configured policy. Measure CPU/RSS/network and enforce probe, pipeline, bitrate and queue limits. |
| Start/Stop/Probe/Status | Commands are acknowledged, idempotent, ordered per Camera and generation-fenced. Expired/replayed/stale commands are rejected. Status does not reveal URL/credentials. |
| Viewer lifecycle | Multiple viewers share one pipeline; viewer churn observes grace period; no-viewer stop occurs only when no recording/analytics/operator demand remains. |
| Recording/analytics | Each consumer is an explicit authorized lease. Viewer departure cannot stop active work; consumer expiry and failure reconcile safely. Surveillance independent behavior remains covered by historical/current relevant evidence. |
| Reconnect/reconciliation | Drop control, media and platform separately; restart Agent and platform control service; verify bounded backoff, fresh auth, snapshot reconciliation, stale command rejection, path cleanup and no orphan pipeline. |
| Observability | Tenant-safe status/metrics and alerts cover offline Agent, command lag/failure, media readiness and reconnect. No URL/token labels. Redis loss does not become authoritative for Agent state. |
| Upgrade and rollback | Upgrade isolated Agent and platform protocol versions, rotate identity/media credentials, then rollback; verify assignment, desired state and existing Surveillance mode remain valid. |

## Required evidence per test

Record repository revision, immutable image IDs, Compose project name, VM OS/network role, synthetic IDs, exact command/test selector, expected/observed outcome, timestamp, redacted logs/metrics and cleanup confirmation. Never include real secret material. Capture negative security evidence, not only happy-path playback.

## Gates

1. **Unit/component:** Rust process supervisor and protocol validation; Java tenant/assignment authorization, command state machine and viewer-demand reducer; schema/contract compatibility.
2. **Isolated Compose:** control, enrollment, media ingress, MediaMTX, Stream Service and synthetic tenant matrix.
3. **VMware network:** outbound-only, NAT/CGNAT-like, UDP-blocked, DNS changes, clock skew, certificate rotation and process/host restart.
4. **Security review:** SSRF, tenant isolation, local target restriction, credential custody, mTLS lifecycle, media authorization, logs and supply chain.
5. **Pilot gate:** capacity limits, support/runbooks, customer deployment/upgrade/rollback process, privacy/data retention and explicit product approval.

Do not run broad integration/load/soak work before isolated functional and security gates pass. Capacity and high-concurrency tests require explicit approval under repository policy.
