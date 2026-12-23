# Customer Camera Connectivity: Acceptance Plan

**Status:** proposed test plan. No test was run as part of the audit.

**Historical A.1 update:** Phase A.1 ran on the provisioned customer VM and in isolated Compose. At that checkpoint the customer VM and `.128` endpoint shared an L2 subnet, so that run did not qualify media NAT. The later Phase A.3 controlled-NAT result is recorded below and in the [transport matrix](MEDIA_TRANSPORT_TEST_MATRIX.md).

**Phase A.3 final update (2026-12-23): PASS / CLOSED.** After the initial SSH access block, the approved iMac endpoint was used for a bounded controlled-NAT run. Receiver capture verified source translation; RTSPS/TCP, authenticated HLS decode, recovery, security negatives and cleanup passed. See the [final A.3 matrix](MEDIA_TRANSPORT_TEST_MATRIX.md#phase-a3--final-controlled-nat-qualification-2026-12-23) and sanitized runtime evidence. Recommend MVP implementation with RTSPS/TCP primary. ISP CGNAT remains unqualified.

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

## Phase A disposition

Phase A.1 established RTSPS CA/hostname validation on native FFmpeg 8.0.1, per-camera SRT/RTSPS MediaMTX auth, cross-tenant denial, authenticated HLS and targeted active session kick. FFmpeg 7.1.1 RTSPS identity verification failed. FFmpeg CLI argv and SRT failure diagnostics exposed synthetic credentials. Phase A.3 later qualified controlled laboratory NAT; real ISP CGNAT remains NOT RUN. Agent Manager implementation is authorized under work package D; Customer Edge Agent implementation remains deferred until manager identity/control contracts and local secret custody are ready.

## Phase A.1.2 gate

A.1.2's isolated MediaMTX 1.13.1 adapter passed 12 checks with real publisher sessions, including lease expiry/revoke under five seconds, fencing and recovery. The 90-second lease profile, Agent stop skew and full platform restart classification remain design targets. New publication failed closed during authorization outage; explicit server-side reconciliation removed active sessions without relying on Agent cooperation. Stale Stop/Kick used exact session identity and generation fencing. The Customer VM credential-store checks passed, including read-only runtime credentials and denial of an unrelated UID in the live unit mount namespace. Supplemental read-only inspection confirmed final cleanup; the recorded `unit_stop` was from a redundant stop after the transient unit had already unloaded. Phase A.1.2 is accepted. Proceed to Phase A.2 performance and network qualification; keep performance/network checks NOT RUN until that phase.

## Phase A.3 gate

**Gate result: PASS / CLOSED for the tested controlled laboratory topology.** The actual NAT path/source translation, outbound-only RTSPS/TCP, authenticated HLS decode, no-transcode profile, controlled interruption recovery, publisher termination/cleanup and mandatory security negatives passed. Prior A.1.1 secure publisher behavior was reused where unchanged and actively exercised over the NAT path. Do not describe this result as real ISP CGNAT qualification. SRT, UDP packet loss, long stability, optimization and capacity remain outside this phase.

## Agent Manager foundation acceptance (2026-12-23)

**Status: PARTIAL / FOUNDATION ONLY.** The management service and its H2/Flyway migration test pass. `AgentManagerServiceTest` covers tenant-scoped retrieval, one-time enrollment digest/expiry/replay, Ed25519 proof rejection, concurrent redemption, camera ownership, assignment and desired generation, disable/revoke and stale session epoch. `AgentManagerControllerTest` covers permission denial before service access and tenant resolution through membership. Existing `TenantWorkloadJwtTest` and `TenantPermissionsTest` cover the scoped workload issuer and `agent.read`/`agent.manage` permission rules. Camera Service's existing internal ownership endpoint remains the sole camera owner authority.

This recorded initial foundation result is historical and is superseded by the work-package D control-plane implementation entry below. It accurately describes the state at the time of that test run; it is not the current test status.

## Work package D secure Agent Manager control plane (2026-12-23)

**Implementation status: implemented; focused validation PASS.** The service now issues locally signed, short-lived client certificates after Ed25519 enrollment proof, validates certificate-to-agent key binding and persisted revocation, supports authorized renewal/rotation/revocation, and exposes an outbound-initiated mTLS WebSocket protocol at `/control/v1`. Version 1.0 supports session epochs, desired-state synchronization, durable commands, acknowledgements, reconnect reconciliation and heartbeat timeout fencing. Database-backed enrollment limits and migrations for certificate, outbox and tombstone state are included. PostgreSQL Testcontainers and focused protocol/API test classes passed; see `TEST_INVENTORY.md` for exact current counts. See `AGENT_MANAGER_SERVICE.md` for message contracts and `SECURITY_MODEL.md` for controls and operational caveats.

Production onboarding remains gated on deployed CA/server TLS key custody, configured PostgreSQL runtime grants and trusted proxy handling, command execution semantics, and Rust protocol interoperability. These limitations do not change Phase A statuses or reopen any transport qualification.

## Work package D.3 media grants and reconciliation (2026-12-23)

**Implementation status: implemented; focused tests and bounded MediaMTX runtime check PASS.** Existing Stream Service credentials now bind to tenant/agent/camera/path, assignment generation and control epoch. Manager-to-Stream routes are scoped by short-lived workload JWT. Control protocol 1.0 supports capability request, renewal, revoke and observed publication state. Stream Service owns 90-second publish-only leases, callback authorization and every-2-second reconciliation. Revocation/termination target is 5 seconds and restart-session classification target is 15 seconds.

The Stream test run executed only eight selected classes: PostgreSQL Testcontainers `AgentMediaCredentialPostgresTest` (3), `MediaCredentialServiceTest` (14), `AgentMediaReconcilerTest` (2), `MediaMtxAuthControllerTest` (4), `AgentMediaCapabilityControllerTest` (2), `MediaMtxAuthHttpSecurityTest` (3), `StreamingResourceSecurityConfigurationTest` (5), and hosted playback regression `BroadcastPlaybackHttpIsolationTest` (14). Total: 47 test cases, 0 skipped, 0 failures/errors. The Manager focused run covered its PostgreSQL service test and three protocol/API classes: 24 test cases, 0 skipped, 0 failures/errors. Exact commands/results are appended in `TEST_INVENTORY.md`.

A bounded isolated MediaMTX 1.13.1 test verified that a synthetic publisher connection resolves to the exact RTSP session ID, the private Control API kick returns success, and the exact session is then absent. No existing deployment was used. Remaining release gates: deploy-approved mTLS/CA and workload secrets, configured production PostgreSQL grants, Rust protocol interoperability, and an isolated end-to-end Stream+Manager+MediaMTX scenario proving the 5-second target under injected control-plane/network failures. No Phase A transport benchmark was repeated or reopened.
