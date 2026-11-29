# Phase 3.4 Target Architecture

## Principles

Retain Camera, Stream, Broadcast and Viewer Session models, StreamManager lease sharing, quota enforcement, current PUBLIC/PRIVATE grants, Kafka, MediaMTX and the Rust agent. Streaming stays private. Tenant identity comes from validated membership and persisted resource ownership. Surveillance remains on its existing path and mode.

## Media namespace options

| Option | Benefits | Costs / risks | Recommendation |
|---|---|---|---|
| Keep Camera UUID path | No migration; easy compatibility | No tenant namespace or path-level isolation | Keep only as a legacy alias during transition. |
| `{tenantUUID}/{cameraUUID}` path | Explicit tenant namespace; deterministic; no new service | Requires trusted mapping, MediaMTX ACL regex/config changes, dual-read during migration | Recommended incremental target. Resolve tenant from Camera Service, never from agent payload/UI. |
| Opaque random path | Hides IDs | Requires persisted mapping/rotation and additional DB lifecycle | Defer unless UUID disclosure becomes a demonstrated threat. |
| Per-tenant MediaMTX instances | Stronger blast-radius boundary | Operational and resource multiplication | Not justified at current scale; revisit only with isolation/compliance requirement. |

Canonical construction uses the persisted `Camera.tenantId` returned by the signed Camera Service internal connection API. OIDC acquisition checks that ownership before inserting a lease, then keeps the existing Camera UUID session key and consumer lease semantics. New OIDC publish output is canonical-only. For a tenant-owned Broadcast, playback authorization first validates the grant against the persisted Broadcast ID/version/tenant; only then does the internal proxy resolve media.

Compatibility resolution is deterministic and bounded: try canonical master `index.m3u8`; only a 404 permits one UUID-only master lookup. Non-404 failures do not fall back. The chosen path is used for the entire playlist/segment request, so missing canonical segments cannot be filled from stale UUID aliases. New publishers cannot write the UUID alias. UUID-only legacy Surveillance behavior remains unchanged. Malformed path construction is rejected; no request-supplied tenant or media path is accepted.

Deployment order: install the private MediaMTX ACL supporting canonical publish and canonical/legacy read, then deploy Stream Service and enable new OIDC streams. Existing active UUID streams remain read-compatible and switch on their normal restart. Rollback requires restoring the prior service and ACL together; canonical paths are unreadable if only the old ACL is restored. Do not migrate persisted resources or restart production streams automatically.

## Media credentials and rotation

Current shared read/publish principals are broad. First constrain publish principal to the ingest-agent workload and publish action. For reading, keep playback behind Stream Service proxy and limit MediaMTX network access to Stream Service. If MediaMTX supports path-specific principals in the deployed version, use scoped principals; otherwise prefer private-network ACL + proxy over an invented per-stream credential store. Rotate with old/new overlap: provision new credential, update agent/readers, republish only affected streams if required, observe readiness, revoke old credential. Prove unrelated streams remain available. Do not put credentials in HLS URLs or event payloads.

## Agent identity

Near term: mandatory shared bearer in Streaming, explicit compatibility mode in Surveillance, private Compose network, no public port. Restrict output host/path and keep camera source URL sourced only from authenticated Camera Service lookup. Later, if deployment becomes multi-host/untrusted, adopt mTLS or signed workload tokens with service identity and rotation. No tenant claim in command is authority.

## Async contracts

Phase 3.4C implements an additive Kafka-header metadata convention for Camera/Stream lifecycle and tenant-facing status fanout: event ID/type, schema version, resource ID, optional tenant claim, correlation ID, optional causation ID and creation time. JSON payloads and topic names remain unchanged so old Jackson consumers continue deserializing existing fields and ignore metadata headers. Headerless legacy events remain supported; partial header sets and unsupported versions are explicit failures handled by the existing bounded retry/DLT configuration. Keep tenant claim as a routing consistency hint only. Consumers must resolve resource owner from persisted state before side effects or tenant fanout. Existing idempotent behavior is preserved, but no universal dedupe/outbox or topic-specific retry redesign is introduced in this phase.

## Stream ownership and restart

Continue one shared `StreamManager` session per Camera and persist each consumer lease. On startup/reconcile, compare durable desired consumers with agent state, issue idempotent start/stop, and use a fencing generation if multiple Stream Service replicas are introduced. Current local single-process model is enough unless scaling requirements establish need. Recovery must not duplicate FFmpeg or release a tenant's lease because another tenant's consumer stops.

## Alternatives rejected for now

Kubernetes, Redis, a new Kafka replacement, and a separate media orchestration microservice add operational boundaries without evidence they solve a current need. If multi-host agent scheduling or distributed fencing becomes necessary, first assess existing PostgreSQL lease tables/transactions and deployment constraints.
