# Phase 3.4 Implementation Plan

Phase 3.4A documentation audit is closed. **Phase 3.4B implementation and current-source AUTH-01—09 matrix pass; broader B closure remains open. Phase 3.4C implementation/focused tests are present; the C.3 acceptance harness ENV-01—10 passes, while application lifecycle/Kafka/DLT runtime acceptance remains open.** C1 fixed Search production compilation. C.3 added an isolated optional profile for later Search/Recording/OpenSearch work; that profile is statically validated but not runtime-tested. Phases after 3.4C remain proposed, not implemented.

## Order and scope

### 3.4B — Fail-closed agent authentication — implemented, runtime acceptance pending

Rust config/API and deployment wiring now use explicit auth mode; required mode rejects missing/empty/whitespace token at config load, while legacy mode must be selected explicitly and may omit the token with a startup warning. Pipeline, metrics and local HLS routes are grouped behind one auth middleware; health/readiness return only status. Java client review confirmed it sends Bearer on POST/GET/DELETE whenever a nonblank configured token exists, so no Java change was needed. Focused Rust tests and static Compose validation passed; full formatting check reports existing unrelated differences. Runtime/container acceptance remains NOT RUN. No tenant request claim was added.

### 3.4C — Versioned event compatibility foundation — implemented, runtime acceptance pending

Scope: `camera.events` Camera Registered/Updated/Deleted/StatusChanged, `stream.events` Stream Started/Stopped/Failed/Reconnecting, and their tenant-facing Camera/Stream WebSocket status fanout topics. Heartbeat, Recording, Analytics and other Kafka contracts are unchanged.

`common-kafka` creates/parses additive v1 Kafka headers (`eventId`, `eventType`, `schemaVersion`, `resourceId`, optional `tenantId`, `correlationId`, optional `causationId`, `eventCreatedAt`). Existing JSON payload records are unchanged; historic headerless (and correlation-only) messages remain legacy. Partial metadata is invalid; unsupported versions have a distinct safe exception. Existing bounded 1s × 3 retry and `.DLT` routing is retained. No registry, broker or topic change is introduced.

Streaming Camera events use persisted Camera ownership and reject mismatching payload/header tenant claims; missing tenant on v1 events is rejected. Stream events carry session tenant and correlation/causation context. WebSocket fanout compares v1 claims against persisted Camera owner and redacts status details. Legacy Surveillance keeps its existing global destinations. Search and Recording consumers receive unchanged JSON and ignore headers; they are not tenant-migrated here. Focused metadata, Stream tenant-consumer/session propagation, Camera status and WebSocket routing tests passed. Runtime Kafka rollout, broker DLT behavior and end-to-end correlation tracing remain NOT RUN. RTSP URL fields remain in Camera payload for compatibility and require a separate migration.

### 3.4C.3 — Reproducible runtime acceptance harness — implemented, ENV smoke PASS

Reusable scripts under `scripts/phase34-acceptance/` compose the maintained Streaming baseline with isolated overrides, content-fingerprinted image tags, synthetic API-provisioned tenants/users/Cameras, Kafka publish/read helpers, and an authenticated existing-route STOMP client. Final ENV-01—10 all passed on the final harness and Compose merge. Four isolated volumes and five unique app images were retained; generated containers/network were removed. The optional Search/Recording/OpenSearch group is statically validated but not built or started. The smoke does not constitute C lifecycle, tenant fanout, retry/DLT or Surveillance acceptance. Commands, evidence and limitations are in `RUNTIME_ACCEPTANCE_HARNESS.md`.

### 3.4C.4 — Application Kafka lifecycle and tenant-safe fanout acceptance — next

Use the C.3 harness and evidence schema to exercise legacy/v1 Camera and Stream lifecycle records, persisted-owner validation, correlation/causation, retry/DLT and authorized tenant-specific STOMP destinations. Keep the Search/Recording/OpenSearch group out of the required control-plane run unless the relevant compatibility scenario needs it. Preserve Surveillance compatibility and separate Phase 3.4B status; do not infer application event delivery from C.3 utility smoke.

### 3.4D — Media path namespace and proxy mapping

Use trusted Camera ownership to form `tenantUUID/cameraUUID`; update publishing and protected HLS resolution together. Add a bounded compatibility resolver for current UUID paths. Keep PUBLIC/PRIVATE grant/revocation behavior and viewer quota checks unchanged. No direct public MediaMTX ingress.

### 3.4E — Credential isolation and rotation

Narrow principals/network access, document secret source, rotation overlap and rollback. If deployed MediaMTX cannot scope credentials per path, retain private-network + Stream Service proxy boundary and document residual shared principal scope. Validate no unrelated interruption.

### 3.4F — Async reliability and recovery

Define topic-specific retry/backoff, DLT creation/retention/alerts/replay ownership; add dedupe for non-idempotent side effects. Reconcile durable leases with agent state and test single pipeline through restart. Add distributed fencing only if deployment has multiple active managers.

## Preserved-owner policy

An event tenant ID is not authorization. For Camera/Broadcast/Stream mutations, consumers load persisted ownership through the signed internal lookup or tenant-qualified repository and compare/act using that result. V1 claims are checked for consistency but never authorize. Headerless legacy events remain accepted on established compatibility paths; tenant-side effects still require persisted ownership. Forged tenant, missing v1 tenant, deleted/tombstoned and unassigned cases are negative cases. Preserve Surveillance compatibility paths explicitly.

## Exit gates

All focused acceptance cases in `ACCEPTANCE_CRITERIA.md` pass in isolated environments. No broad suite, load test, migration against existing data, public exposure or live deployment operation is implied. Any schema migration requires separate reviewed migration/backup plan.
# Phase 3.4C.1 checkpoint (2026-11-29)

- Search root cause: `SearchServiceApplication` imported `KafkaProducerConfig`, removed earlier in Git history, despite no regular Search producer use. Search DLT publication is independently configured by `KafkaErrorHandlerConfig`; retain it and remove only the stale import/registration. Search `compileJava` and `bootJar` passed.
- Isolated C1 infrastructure booted from `docker-compose.streaming.yml` under project `phase34c1-runtime`; only test DB schema migrations and service bootstraps touched its fresh database. Containers were stopped and volumes preserved.
- C1 did not publish lifecycle, poison, compatibility or WS records. Their status remains NOT RUN/BLOCKED in `ACCEPTANCE_CRITERIA.md`; no runtime acceptance is inferred from compile or service health.
- Follow-up ordering: (1) rebuild the Streaming agent image from current source and verify required-mode empty-token startup actually exits before bind; establish image provenance; (2) prepare repeatable test-only OIDC identities and two tenant-owned Cameras in a fresh isolated DB; (3) run real broker legacy/v1/malformed/tenant scenarios and capture records, group offsets, retry timing and DLT records; (4) start Search with an isolated OpenSearch-compatible endpoint and Recording where applicable; (5) exercise authorized STOMP clients and legacy Surveillance fixture; (6) record evidence and separately close B and C gates only when their own criteria pass.
