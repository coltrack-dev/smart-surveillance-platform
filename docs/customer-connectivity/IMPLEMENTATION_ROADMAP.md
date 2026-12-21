# Customer Camera Connectivity: Implementation Roadmap

This is a proposed sequence after architecture review. It intentionally does not assign a numeric Phase; inspect and update the project roadmap only after the architecture is accepted and scope is scheduled. No implementation is authorized by this document.

## Phase A disposition and order

The seven audit documents were refined under the in-principle decisions recorded in [Architecture Decisions](ARCHITECTURE_DECISIONS.md). Phase A.1 now verified native FFmpeg 8 RTSPS identity checks, SRT/RTSPS per-path MediaMTX authorization and active session kick. It also found FFmpeg CLI credential exposure. A customer VM exists, but its media route to the central endpoint was same-L2; NAT, UDP-block, loss and reconnect qualification remain open. Keep transport/network qualification ahead of implementation work. No numerical phase is assigned because `docs/saas/PHASE_3_ROADMAP.md` was reviewed and has its own current sequence; Customer Connectivity is not yet placed in it.

Phase A.1 and A.1.1 deliverables are recorded in [transport matrix](MEDIA_TRANSPORT_TEST_MATRIX.md). Phase A.1.2 passed 12 real-publisher MediaMTX lifecycle/fencing/outage checks and Customer VM encrypted credential storage. A read-only follow-up confirmed all temporary VM resources were absent; the original `unit_stop` was a redundant stop of an already-unloaded transient unit. A.1.2 is accepted and is ready to proceed to Phase A.2 performance and network qualification. Do not begin shared Rust media-core extraction or Agent Manager implementation until the architecture results receive review and explicit approval.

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

### E. Control service and reconciliation

- Add authenticated outbound session, heartbeat, command store/outbox, acknowledgements, generation fencing and offline status.
- Implement Start/Stop/Probe/Status with assignment checks, bounded execution and policy versioning.
- Reconcile Agent desired vs observed state after reconnect and restart.

**Exit:** duplicate, stale, delayed and replayed commands cannot change a newer state; offline transitions recover without manual database edits.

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
