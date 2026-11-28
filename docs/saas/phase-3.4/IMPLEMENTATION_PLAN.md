# Phase 3.4 Implementation Plan

Phase 3.4A documentation audit is closed. **Phase 3.4B code implementation is present; focused test execution and runtime acceptance are recorded separately in `docs/TEST_INVENTORY.md` and remain gates until explicitly marked passed.** Phase 3.4C onward is proposed, not implemented.

## Order and scope

### 3.4B — Fail-closed agent authentication — implemented, runtime acceptance pending

Rust config/API and deployment wiring now use explicit auth mode; required mode rejects missing/empty/whitespace token at config load, while legacy mode must be selected explicitly and may omit the token with a startup warning. Pipeline, metrics and local HLS routes are grouped behind one auth middleware; health/readiness return only status. Java client review confirmed it sends Bearer on POST/GET/DELETE whenever a nonblank configured token exists, so no Java change was needed. Focused Rust tests and static Compose validation passed; full formatting check reports existing unrelated differences. Runtime/container acceptance remains NOT RUN. No tenant request claim was added.

### 3.4C — Versioned event compatibility foundation

Define shared envelope/metadata and migration policy. Start with Camera and Stream lifecycle events, preserving consumer field compatibility. Remove RTSP credentials/URLs from contracts if unnecessary. Maintain owner lookup from persisted state, reject unknown/unassigned for tenant actions, preserve Surveillance global routing.

### 3.4D — Media path namespace and proxy mapping

Use trusted Camera ownership to form `tenantUUID/cameraUUID`; update publishing and protected HLS resolution together. Add a bounded compatibility resolver for current UUID paths. Keep PUBLIC/PRIVATE grant/revocation behavior and viewer quota checks unchanged. No direct public MediaMTX ingress.

### 3.4E — Credential isolation and rotation

Narrow principals/network access, document secret source, rotation overlap and rollback. If deployed MediaMTX cannot scope credentials per path, retain private-network + Stream Service proxy boundary and document residual shared principal scope. Validate no unrelated interruption.

### 3.4F — Async reliability and recovery

Define topic-specific retry/backoff, DLT creation/retention/alerts/replay ownership; add dedupe for non-idempotent side effects. Reconcile durable leases with agent state and test single pipeline through restart. Add distributed fencing only if deployment has multiple active managers.

## Preserved-owner policy

An event tenant ID is not authorization. For Camera/Broadcast/Stream mutations, consumers load persisted ownership through the signed internal lookup or tenant-qualified repository and compare/act using that result. Forged tenant, missing tenant, deleted/tombstoned and unassigned legacy cases remain negative test cases. Preserve Surveillance compatibility paths explicitly.

## Exit gates

All focused acceptance cases in `ACCEPTANCE_CRITERIA.md` pass in isolated environments. No broad suite, load test, migration against existing data, public exposure or live deployment operation is implied. Any schema migration requires separate reviewed migration/backup plan.
