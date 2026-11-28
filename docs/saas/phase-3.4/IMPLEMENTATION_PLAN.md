# Phase 3.4 Implementation Plan

Phase 3.4A is documentation-only and closed. The following implementation is proposed, not authorized as completed.

## Order and scope

### 3.4B — Fail-closed agent authentication

Modify Rust config/API, Streaming Compose wiring only if required by implementation review, Java client configuration/tests and agent focused tests. Add explicit auth mode; required mode fails startup for missing/empty token and every pipeline command requires valid bearer. Preserve explicit legacy mode. Keep health probes private and define whether metrics/readiness require auth. No tenant request claim.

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
