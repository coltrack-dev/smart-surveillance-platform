# Phase 3.4 Implementation Plan

Phase 3.4A documentation audit is closed. **Phase 3.4B is PASS / closed for its documented criteria. Phase 3.4C is PASS / closed for its defined C.3, C.4 and C.5 gates.** The final B runtime matrix found and fixed publish-credential exposure in the Agent's returned `outputUrl`; only the Ingest Agent was rebuilt. C2 AUTH-01—09, C3 ENV-01—10, C4 KAFKA-01—10 and C5 WS-01—03 remain valid and were reused. The optional Search/Recording/OpenSearch runtime profile is statically validated but NOT RUN. Broader media namespace/ACL work is 3.4D, credential isolation/rotation is 3.4E, and async deduplication/replay/operations are 3.4F; those do not belong to B or the scoped C gates. Overall Phase 3.4 remains open.

## Order and scope

### 3.4B — Fail-closed agent authentication — complete for documented B criteria

Rust config/API and deployment wiring use explicit auth mode; required mode rejects missing/empty/whitespace token at config load, while legacy mode must be selected explicitly and may omit the token with a startup warning. Pipeline, metrics and local HLS routes share auth middleware; health/readiness return only status. The current-source AUTH-01—09 results were reused. The final focused runtime matrix verified missing/malformed/incorrect/retired credentials across start/list/get/stop, authorized route success, unauthorized start/stop ordering and unchanged pipeline state, metrics/HLS protection, explicit legacy modes, and source/publish/token redaction in responses, errors, status, metrics and captured logs. It exposed a raw RTSP publish URL in `PipelineStatus.outputUrl`; `ffmpeg::output_url` now redacts credentials, covered by one focused Rust test. A unique Ingest Agent image was rebuilt and the matrix passed. Bearer retirement requires agent reconfiguration/restart; hot token revocation is not implemented. No Java change or tenant request claim was added.

### 3.4C — Versioned event compatibility foundation — complete for documented C gates

Scope: `camera.events` Camera Registered/Updated/Deleted/StatusChanged, `stream.events` Stream Started/Stopped/Failed/Reconnecting, and their tenant-facing Camera/Stream WebSocket status fanout topics. Heartbeat, Recording, Analytics and other Kafka contracts are unchanged.

`common-kafka` creates/parses additive v1 Kafka headers (`eventId`, `eventType`, `schemaVersion`, `resourceId`, optional `tenantId`, `correlationId`, optional `causationId`, `eventCreatedAt`). Existing JSON payload records are unchanged; historic headerless (and correlation-only) messages remain legacy. Partial metadata is invalid; unsupported versions have a distinct safe exception. Existing bounded 1s × 3 retry and `.DLT` routing is retained. No registry, broker or topic change is introduced.

Streaming Camera events use persisted Camera ownership and reject mismatching payload/header tenant claims; missing tenant on v1 events is rejected. Stream events carry session tenant and correlation/causation context. WebSocket fanout compares v1 claims against persisted Camera owner and redacts status details. Legacy Surveillance keeps its existing global destinations. Search and Recording consumers receive unchanged JSON and ignore headers; they are not tenant-migrated here. Focused metadata, Stream tenant-consumer/session propagation, Camera status and WebSocket routing tests passed. C3 ENV-01—10, C4 KAFKA-01—10 and C5 WS-01—03 passed in isolated environments; existing focused Surveillance global-route compatibility evidence was reused. The optional Search/Recording/OpenSearch runtime group remains NOT RUN. RTSP URL fields remain in Camera payload for compatibility and require a separate migration.

### 3.4C.3 — Reproducible runtime acceptance harness — implemented, ENV smoke PASS

Reusable scripts under `scripts/phase34-acceptance/` compose the maintained Streaming baseline with isolated overrides, content-fingerprinted image tags, synthetic API-provisioned tenants/users/Cameras, Kafka publish/read helpers, and an authenticated existing-route STOMP client. Final ENV-01—10 all passed on the final harness and Compose merge. Four isolated volumes and five unique app images were retained; generated containers/network were removed. The optional Search/Recording/OpenSearch group is statically validated but not built or started. The smoke does not constitute C lifecycle, tenant fanout, retry/DLT or Surveillance acceptance. Commands, evidence and limitations are in `RUNTIME_ACCEPTANCE_HARNESS.md`.

### 3.4C.4 — Application Kafka lifecycle and tenant-safe fanout acceptance — complete

The C.4 Kafka runtime matrix KAFKA-01—10 passed against a fresh isolated broker/database project. It covers legacy/v1 lifecycle processing, persisted-owner checks, malformed metadata, bounded retry/DLT identity and offset retention, and recovery. Evidence and retained artifacts are recorded in `ACCEPTANCE_CRITERIA.md`, `RUNTIME_ACCEPTANCE_HARNESS.md` and `acceptance-evidence/phase34c4-20261129/`. C.4 did not establish actual STOMP message delivery; this is the remaining C.5 scope. Do not rerun the ten scenarios unless a later change invalidates their evidence.

### 3.4C.5 — Tenant-safe WebSocket fanout runtime acceptance — complete

The final isolated run `phase34c5-20261129064055` passed WS-01—03. Initial runs exposed two acceptance setup issues (wrong Kafka topic and WebSocket runtime role unable to resolve persisted Camera ownership); both were corrected, and failed-run evidence is retained in the C.5 JSONL. V6 provides a pinned-search-path `SECURITY DEFINER` ownership function; the WebSocket runtime receives only schema USAGE and function EXECUTE, while the administrator bootstrap grants public-schema USAGE. Focused lookup test passed. Camera and WebSocket images were built once for their source changes and exact-fingerprint reused in the final run; other application images matched their preserved C.4 IDs. All final C.5 containers were stopped, unrelated container state remained unchanged, and the dedicated volumes and evidence were retained. See `ACCEPTANCE_CRITERIA.md`, `RUNTIME_ACCEPTANCE_HARNESS.md`, and `docs/TEST_INVENTORY.md`. Existing focused `WebSocketEventTenantRoutingTest.legacySurveillanceKeepsExistingGlobalDestinations` remains the Surveillance compatibility evidence. KAFKA-01—10 were not repeated; Search/Recording/OpenSearch were not started.

### 3.4D — Media path namespace and proxy mapping

**In progress; runtime acceptance remains required.** Camera Service's signed internal connection response now returns the persisted Camera owner. OIDC Stream Manager verifies that owner before recording a consumer lease, retains one session keyed by Camera UUID, and publishes only to canonical `tenantUUID/cameraUUID`. The media reader resolves the canonical master playlist first and selects one UUID-only compatibility alias only when that master returns 404. Once selected, it does not mix paths for a missing segment. Broadcast playback derives the owner from its persisted Broadcast row after grant authorization; tenant/path values are never request inputs. Streaming MediaMTX publish ACL is canonical-only; read ACL is canonical plus UUID-only compatibility. The publisher cannot read, the reader cannot publish, and MediaMTX remains private.

The compatibility period is bounded to two candidates, canonical first, UUID alias second. A missing canonical master permits one legacy master lookup; forbidden/upstream errors fail closed. A canonical master with a missing segment returns not found and cannot fall through to stale legacy bytes. New OIDC pipelines never publish to the UUID alias. Surveillance/demo keeps its existing UUID path behavior. No persisted resource migration or production stream restart is part of this implementation.

Migration: deploy the canonical publisher and ACL before enabling new OIDC streams; existing active UUID streams remain readable through the alias until their normal stop/restart, after which they publish canonically. Rollback: restore the prior Stream Service and Streaming Compose configuration together; canonical streams require the prior reader ACL to include the tenant path, so do not roll back only the ACL while canonical streams are active. No automatic Camera/Broadcast row migration is required.

Focused tests and Compose syntax validation pass. MEDIA-D-01 was attempted in isolated projects. Both tenant-owned canonical RTSP paths were observed publishing, but authorized HLS playback returned HTTP 401 before a playlist was served. The failure blocks the remaining live playback, cross-tenant rejection, PUBLIC/PRIVATE compatibility and revocation checks; do not close 3.4D until the issue is resolved and the complete scenario passes. Failed evidence is retained in `acceptance-evidence/phase34d-20261129/evidence.jsonl`.

### 3.4E — Credential isolation and rotation

Narrow principals/network access, document secret source, rotation overlap and rollback. If deployed MediaMTX cannot scope credentials per path, retain private-network + Stream Service proxy boundary and document residual shared principal scope. Validate no unrelated interruption.

### 3.4F — Async reliability and recovery

Define topic-specific retry/backoff, DLT creation/retention/alerts/replay ownership; define duplicate/out-of-order handling and add dedupe for non-idempotent side effects. Reconcile durable leases with agent state and test single pipeline through restart. Add distributed fencing only if deployment has multiple active managers.

## Preserved-owner policy

An event tenant ID is not authorization. For Camera/Broadcast/Stream mutations, consumers load persisted ownership through the signed internal lookup or tenant-qualified repository and compare/act using that result. V1 claims are checked for consistency but never authorize. Headerless legacy events remain accepted on established compatibility paths; tenant-side effects still require persisted ownership. Forged tenant, missing v1 tenant, deleted/tombstoned and unassigned cases are negative cases. Preserve Surveillance compatibility paths explicitly.

## Exit gates

Apply exit gates by subphase: B uses the Agent auth checklist; C uses ENV-01—10, KAFKA-01—10, WS-01—03 and the listed focused compatibility tests; D/E/F use their own path, credential and async reliability gates. Optional profiles and broad suites are not implicit gates. No production migration, public exposure or live deployment operation is implied. Any schema migration requires a separate reviewed migration/backup plan.
# Phase 3.4C.1 checkpoint (2026-11-29)

- Search root cause: `SearchServiceApplication` imported `KafkaProducerConfig`, removed earlier in Git history, despite no regular Search producer use. Search DLT publication is independently configured by `KafkaErrorHandlerConfig`; retain it and remove only the stale import/registration. Search `compileJava` and `bootJar` passed.
- Isolated C1 infrastructure booted from `docker-compose.streaming.yml` under project `phase34c1-runtime`; only test DB schema migrations and service bootstraps touched its fresh database. Containers were stopped and volumes preserved.
- C1 did not publish lifecycle, poison, compatibility or WS records. Their status remains NOT RUN/BLOCKED in `ACCEPTANCE_CRITERIA.md`; no runtime acceptance is inferred from compile or service health.
- Follow-up ordering: (1) rebuild the Streaming agent image from current source and verify required-mode empty-token startup actually exits before bind; establish image provenance; (2) prepare repeatable test-only OIDC identities and two tenant-owned Cameras in a fresh isolated DB; (3) run real broker legacy/v1/malformed/tenant scenarios and capture records, group offsets, retry timing and DLT records; (4) start Search with an isolated OpenSearch-compatible endpoint and Recording where applicable; (5) exercise authorized STOMP clients and legacy Surveillance fixture; (6) record evidence and separately close B and C gates only when their own criteria pass.
