# Customer Camera Connectivity: Implementation Roadmap

This is a proposed sequence after architecture review. It intentionally does not assign a numeric Phase; inspect and update the project roadmap only after the architecture is accepted and scope is scheduled. Phase A.2 limitations are accepted as inputs to MVP development. Phase A.3 is PASS/CLOSED for controlled laboratory NAT; proceeding to MVP implementation with RTSPS/TCP as the primary transport is recommended. This document does not approve a production release.

## Phase A disposition and order

The seven audit documents were refined under the in-principle decisions recorded in [Architecture Decisions](ARCHITECTURE_DECISIONS.md). Phase A.1 verified native FFmpeg 8 RTSPS identity checks, SRT/RTSPS per-path MediaMTX authorization and active session kick. It also found FFmpeg CLI credential exposure. At the A.1 checkpoint, the Customer VM media route to `.128` was same-L2 and NAT/reconnect qualification remained open; Phase A.3 later closed the controlled laboratory NAT gate. No numerical phase is assigned because `docs/saas/PHASE_3_ROADMAP.md` was reviewed and has its own current sequence; Customer Connectivity is not yet placed in it.

Phase A.1 and A.1.1 deliverables are recorded in [transport matrix](MEDIA_TRANSPORT_TEST_MATRIX.md). Phase A.1.2 passed 12 real-publisher MediaMTX lifecycle/fencing/outage checks and Customer VM encrypted credential storage. A read-only follow-up confirmed all temporary VM resources were absent; the original `unit_stop` was a redundant stop of an already-unloaded transient unit. A.1.2 is accepted. Phase A.2 has completed as a performance investigation; its measured limitations are accepted as inputs to MVP development, but its full performance qualification did not pass. See [Phase A.2 qualification](PERFORMANCE_QUALIFICATION.md) for results, deferred debt and release blockers. Production security requirements remain release gates. Keep MVP development separate from approval to deploy or release.

Phase A.3 was initially blocked by missing SSH access, then resumed with the approved iMac test endpoint. The final bounded test passed actual receiver-side source translation, outbound RTSPS/TCP publication, authenticated HLS decode, recovery, security negatives and cleanup. The controlled lab path observed source `192.168.50.238` at the iMac after Customer VM traffic routed through `.2`; this does not qualify ISP CGNAT. Proceed to MVP implementation with RTSPS/TCP primary. Keep production release gated on the existing Agent identity/assignment, credential integration, fencing/reconciliation and security review requirements.

## Work packages

### B. Architecture decisions and contracts

- Confirm Agent packaging boundary, supported source protocols, data residency, customer-secret custody, command transport and media transport.
- Define versioned Agent lifecycle/status model, assignment schema, enrollment/revocation semantics and resource limits.
- Threat-model direct public-source SSRF, local target abuse, supply chain, compromised Agent and media ingress.
- Map exact changes to maintained Streaming and Surveillance compatibility boundaries.

**Exit:** reviewed ADRs; no unresolved high-severity trust-boundary question.

### C. Shared Rust media core

- Extract or isolate ffprobe/FFmpeg supervisor and codec/output selection for reuse.
- Add adapters for local customer source and encrypted central publisher while retaining current RTSP/MediaMTX behavior.
- Add generation-aware command idempotency, constrained local credential references and redacted status.
- Build separate customer executable with outbound-only defaults and independent configuration.

**Exit:** existing Surveillance and Streaming behavior remains unchanged; focused Rust tests pass; customer mode has no inbound listener.

### D. Hosted Agent Manager (single service)

- Add pending enrollment, one-use bootstrap, machine identity issuance, agent registry, tenant binding, assignment/revocation, audit and API authorization.
- Derive tenant from authenticated membership and server-side enrollment record.
- Add per-agent/per-camera capability issuance and rotation.

**Exit:** tenant/agent/camera authorization matrix passes; enrollment replay/expiry/revocation tests pass.

**D.1 foundation implemented (2026-12-23):** Added the Spring Boot `agent-manager-service` within the existing hosted Java architecture. It now owns tenant-scoped agent enrollment/registry, agent-camera assignment, desired state, generation, connectivity projection, session epoch, disable/revoke lifecycle and redacted audit events. Enrollment is 256-bit, single-use, stored as a SHA-256 digest, expires within 15 minutes, and requires Ed25519 proof of possession. Camera ownership is checked through Camera Service's existing internal endpoint using a distinct, short-lived Agent Manager workload identity. Focused H2/Flyway tests cover migration, concurrent redemption, expiry/replay, invalid proof, tenant isolation, Camera ownership, assignment generation, lifecycle fencing and denied API permission. This completes the management foundation only; it does not close all of work package D.

**D.2 secure control plane implemented (2026-12-23):** Local Agent Manager PKI issues short-lived client certificates only after enrollment proof, with certificate public-key binding and tenant/agent SAN. Management operations support rotation with new-key proof-of-possession and revocation; admission checks the certificate fingerprint against current persisted identity and lifecycle. Enrollment creation and redemption have database-backed rate limits. `/control/v1` is outbound initiated and requires TLS client certificate validation; it carries authenticated heartbeat, desired-state snapshots, commands, acknowledgements and certificate renewal. PostgreSQL migrations add certificate, rate-limit and durable command-outbox state. PostgreSQL Testcontainers tests cover migration, constraints, rollback, scoped role grants, concurrent enrollment/sessions, expiry/revocation, assignment and command fencing. This is an implementation/test milestone; production PKI key custody, trusted TLS termination, operational grants/secrets, Stream Service capability integration and a Rust agent remain release gates.

**D.3 customer-edge media grants and reconciliation implemented (2026-12-23):** Existing Stream Service media credentials now bind edge grants to tenant, agent, camera, canonical publish path, assignment generation and Agent Manager session epoch. Version 1.0 control messages request, renew and revoke capabilities and report observed publication state. Stream Service validates current assignment through a scoped service JWT, owns 90-second leases and every-2-second reconciliation, and uses the private MediaMTX Control API to terminate exact publisher sessions. Migration V7 adds grant fencing and durable publisher-session observations. Focused PostgreSQL and bounded MediaMTX 1.13.1 runtime validation cover fencing, duplicate publishers, revoke/kick and API-failure recovery. See the D.3 acceptance entry and protocol contract in `AGENT_MANAGER_SERVICE.md`.

### E. Control service and reconciliation

- Add authenticated outbound session, heartbeat, command store/outbox, acknowledgements, generation fencing and offline status.
- Implement Start/Stop/Probe/Status with assignment checks, bounded execution and policy versioning.
- Reconcile Agent desired vs observed state after reconnect and restart.

**Exit:** duplicate, stale, delayed and replayed commands cannot change a newer state; offline transitions recover without manual database edits.

**E status:** Agent Manager control channel, heartbeat timeout, epoch fencing, durable command outbox, reconnect snapshot reconciliation and idempotent acknowledgements are implemented. Version 1.0 also supports media capability request/renew/revoke and observed publication reports; Stream Service owns grants and MediaMTX session reconciliation. Camera Start/Stop execution and production Rust interoperability remain future work.

**E.1 Rust Customer Edge Agent MVP implemented (2026-12-24):** Added standalone `agents/customer-edge-agent` without changing `video-ingest-agent`. It implements Ed25519 enrollment proof/certificate binding, host-encrypted systemd identity and local camera credential loading, mTLS WebSocket 1.0, heartbeats, session/assignment fencing, durable idempotent command acknowledgements, 90-second publish-only lease handling, renewal/revocation, reconnect and the qualified stdin-only libavformat publisher component with H.264-only stream copy. Focused Rust tests and builds validate code paths and Java wire fixtures. Release remains **blocked** until the native helper is built against the pinned libavformat development package and the live Java mTLS interoperability test passes. Current Agent Manager does not push outbox updates while the WebSocket stays open, so newly desired `START` work can wait for reconnect; server-side generation fencing still prevents stale publication.

### F. Secure media ingress

- Prototype RTSPS and SRT caller transport; select one primary and one documented fallback.
- Implement short-lived publish-only per-camera authorization and canonical tenant/camera path mapping.
- Forward privately to MediaMTX and verify existing protected playback remains isolated.
- Preserve stream-copy/remux where codecs are compatible; define explicit transcode limits.

**Exit:** encrypted media, no cross-path publish/read, rotation/revocation, reconnect and representative bandwidth stability pass.

### G. Camera registration and secret custody

- Add `PLATFORM_MANAGED` vs `CUSTOMER_EDGE` connection mode with explicit UI/API semantics.
- For customer-local credentials, store only custody reference/version and encrypted local secret; scrub platform request/event/audit data.
- Support RTSP first; add HLS and camera APIs only through reviewed adapters and protocol-specific policy.

**Exit:** synthetic secret canary never appears in platform DB, Kafka, logs, traces or metrics; Agent can reach only assigned endpoints.

### H. Demand and consumer lifecycle

- Combine persisted authorized viewer leases, recording, analytics, health windows and operator pins into desired pipeline state.
- Add debounce/grace periods and consumer leases with tenant ownership, quotas and reason codes.
- Preserve Surveillance independent consumers; separately gate tenant-scoped Recording/Analytics in Streaming.

**Exit:** viewer disconnect does not stop recording/analytics; stale consumers expire safely; playback demand starts and stops only the assigned pipeline.

### I. Deployment, observability and staged release

- Add isolated Compose profile for central synthetic environment and an Agent-only customer VM package.
- Qualify VMware NAT, CGNAT-like egress restriction, certificate rotation, time skew, upgrades/rollback and offline recovery.
- Add metrics/logs/alerts for enrollment, connectivity, command lag, media readiness, reconnect and quota without sensitive labels.
- Release behind an opt-in feature flag; retain Surveillance compatibility and rollback.

**Exit:** acceptance plan passes, operational runbooks and support boundaries approved, security review closed.

## Ordering and dependencies

Contracts/security decisions precede shared-core extraction. Enrollment identity and assignment precede remote command delivery. Media transport can be spiked in parallel with control protocol using synthetic IDs, but production integration depends on capability/path authorization. Customer-local credential mode depends on Camera API/domain decisions. Demand orchestration follows command/reconciliation state. Deployment qualification is required before any tenant pilot.

## Rollback approach

Keep existing Video Ingest Agent API, config defaults and Compose profiles operational. Customer connectivity remains opt-in and tenant assignments can be disabled centrally. Revoke media/control credentials and stop only explicitly assigned customer pipelines. Do not require schema rollback or modify Surveillance rows/volumes. Maintain tested version compatibility for Agent and control protocol during staged rollout.

## Phase A.1.2 — Authorization, Publisher Lease and Session Lifecycle Qualification

1. Extend the existing media authorization model with registered Agent identity, server-owned tenant membership, Agent-to-Camera assignment, publish-only action, generation, expiry and explicit revoke. Keep the MediaMTX callback fail-closed and reuse `MediaCredentialService`; do not introduce a new auth microservice.
2. Keep Agent Manager as owner of desired publisher state, session epoch and generation; keep 90-second/30-second media grants and lease reconciliation in the existing Stream Service. Agent stops locally at expiry, while the Stream Service reconciler lists MediaMTX sessions and performs exact-ID termination on expiry, revocation and recovery independently of Agent Manager.
3. Qualify same-path duplicate publication, rotation, stale IDs, delayed termination, revoke/reconnect races, auth/manager outages and restart recovery. Require exact match of epoch + generation + MediaMTX session ID before any kick or local stop is accepted.
4. Qualify a Linux local store on the Customer Edge VM with a dedicated non-login service identity, root-only encrypted host credential at rest, `LoadCredentialEncrypted=` runtime delivery and no plaintext in argv/environment/logs/diagnostics. Document host-root limitations and recovery/rotation policy.
5. Acceptance targets: 90-second lease, 30-second renewal, Agent stop within 5 seconds of lease deadline, new publish denial on revoke/outage, server revoke/expiry convergence within 5 seconds, reconciliation every 2 seconds, restart classification within 15 seconds. Record measured results separately from thresholds.

**Exit:** real-session security/lifecycle/fencing rows passed on isolated pinned MediaMTX, and customer VM encrypted credential storage passed with effective ACL, mount, service read/write and same-namespace unrelated-user evidence. Supplemental inspection confirmed cleanup. Phase A.1.2 is accepted. Stream Service outage plus Agent outage remains a production recovery limit documented for later design review. Proceed to Phase A.2 performance and network qualification; those checks remain NOT RUN here.

## Phase A.2 — Performance and Stability Qualification

1. Use pinned MediaMTX 1.13.1 and the A.1.1 secure libavformat publisher with synthetic 640×360 H.264 at 15 fps, 400 kbit/s, 2-second GOP; never transcode on the Customer Edge VM.
2. Run 1/1 and 5/5 profiles, 10/20 for 30 minutes, and 10/20 for 60 minutes; continuously fetch and validate actual HLS media. Measure publisher and VM resources, MediaMTX resources, throughput/overhead, continuity, latency, descriptors/sockets, memory growth and traffic cessation.
3. Apply the quantitative gates in [PERFORMANCE_QUALIFICATION.md](PERFORMANCE_QUALIFICATION.md). Estimate capacity only from passed measurements with a 25% reserve and do not extrapolate above ten measured cameras.
4. Compare SRT only if a previously qualified secure SRT publisher implementation exists. Do not use a credential-bearing CLI path. Keep NAT, CGNAT, UDP-block and packet-loss testing in A.3.

**Current status:** Phase A.2 is closed as a completed performance investigation. Its performance limitations are accepted for MVP development; this is not a passing full performance qualification or production performance approval. The latest smoke is `SMOKE_PASS` with first decodable HLS frame in 4.083 seconds and run-owned cleanup. All four runtime profiles completed and cleaned up. A2-S1 and A2-S5 are recorded in `runtime-ce51c007cf.json`; A2-S1 measured VM CPU p95 100% against the 85% threshold, while A2-S5 had three media-segment HTTP 404s. A2-S10 completed 1800 seconds and all 50 reconnects in `runtime-8c7f75263e.json`, with 20 media-segment HTTP 404s and a 2.133-second timestamp gap. A2-STABILITY completed 3600 seconds in `runtime-d18ece69cd.json`, with 0 segment/decode errors but a 2.4-second maximum timestamp gap. All 10-camera profiles measured VM CPU p95 100%. Publisher FD sampling remains unavailable because its secure non-dumpable mode blocks `/proc/<pid>/fd`; the complete resource gate is NOT RUN and observed CPU breaches are FAIL. Capacity estimate is NOT RUN. Deferred technical debt is HLS segment 404s during reconnect, timestamp gaps above 2 seconds, CPU p95 over threshold and unmeasured publisher FD stability. SRT comparison remains BLOCKED; routed/NAT/CGNAT/UDP-block/loss cases remain Phase A.3 work.

**Production release blockers:** implement and security-review Agent certificate enrollment/identity, server-derived tenant binding and persisted Agent-to-Camera assignment; integrate the production secure publisher credential interface with customer-side encrypted credential storage; enforce exact-session fencing, explicit active-session revocation/reconciliation and bounded local leases during control outages; and complete threat-model, failure-injection and security review. Follow [SECURITY_MODEL.md](SECURITY_MODEL.md). The CLI credential path remains prohibited. Acceptance of A.2 limitations does not waive these requirements.
