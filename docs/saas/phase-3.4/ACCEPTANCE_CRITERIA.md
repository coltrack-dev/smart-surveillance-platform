# Phase 3.4 Acceptance Criteria

Phase 3.4A audit was documentation-only. Phase 3.4B implementation is now present; the criteria below remain acceptance gates until actual results are recorded. Criteria for 3.4C and later remain proposed.

## Agent authentication

- Streaming agent fails startup with missing or empty required token.
- Missing, malformed, incorrect, and revoked bearer are rejected for start/list/get/stop; correct bearer succeeds.
- Legacy Surveillance mode retains explicitly selected compatibility behavior.
- No token/source/publish secret appears in response, error, status, metrics or captured logs.
- `/metrics` and `/hls/**` reject missing/incorrect credentials in required mode; `/health` and `/ready` expose status only without credentials.
- An unauthorized start or stop request is rejected before endpoint extraction/manager operations and leaves pipeline state unchanged.

## Media namespace and credentials

- Two-tenant tests resolve canonical paths from persisted Camera owner and deny cross-tenant HLS/path access even when caller guesses UUID.
- Old UUID paths remain available only through reviewed compatibility path and are not newly published after migration.
- PUBLIC playback remains consent-gated; PRIVATE requires active membership and revocation; viewer quota is unchanged.
- Publish identity cannot read; reader cannot publish; permissions match only intended namespace where supported.
- Rotation with overlap keeps unrelated active streams healthy, then old credential is rejected. Measure interruption if republish is unavoidable.
- No MediaMTX host/public port is added.

## Lease, idempotency and recovery

- Parallel consumer acquisitions for same Camera create one StreamManager session and one agent pipeline; consumer release does not stop stream while another valid consumer remains.
- Repeated command ID is idempotent; different command while occupied conflicts; stop/restart race never leaves two FFmpeg children.
- Agent restart and Stream Service restart in isolated environment reconcile leases and agent state, recover active desired streams, and stop undesired streams.
- Tenant A release/deletion cannot release tenant B or other consumer leases; Surveillance legacy lease behavior remains compatible.

## Kafka and async processing

- Old and new contract versions deserialize during rollout; unknown future version is rejected or quarantined, not silently misrouted.
- Forged tenant claim, missing tenant, unknown Camera, unassigned legacy Camera, duplicate event and out-of-order event are covered; ownership always comes from persisted Camera state.
- Retry bounds, DLT topic, retained original metadata, alert visibility and authorized replay are proven for each changed listener.
- Duplicates do not duplicate externally visible work; DLQ replay is safe and redacts source URL/tokens.
- Correlation/causation identifiers remain linked across producer and consumer logs without secrets.

## Proposed focused tests

- Rust: exact auth handler/config startup cases, manager duplicate command and occupied-camera cases, stop/reap race, log redaction.
- Stream Service: `StreamManagerLeaseTest` exact lease sharing/release methods; agent worker lost-response and missing-pipeline recovery tests; HLS client path mapping tests.
- Camera/Identity: signed persisted ownership lookup and tenant-context validation; no event claim overrides ownership.
- WebSocket: tenant owner routing and redaction; Surveillance global destination historical behavior.
- Kafka consumers: forged/missing tenant, duplicate/out-of-order, retry-to-DLT behavior in isolated Kafka, and replay idempotency.
- Playback: existing PUBLIC/PRIVATE HTTP isolation methods focused to changed path-resolution code, plus quota enforcement.
- MediaMTX integration: isolated Compose project only, exact ACL/rotation and unrelated-stream continuity. This integration may be resource intensive and needs separate approval if broad; no existing deployment resources.

## Audit execution record

No tests or runtime checks were executed for Phase 3.4A by request. Historical PASS evidence remains in `docs/TEST_INVENTORY.md` and the roadmap; this document does not repeat or upgrade those results.
