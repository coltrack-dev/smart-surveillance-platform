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

Migration should publish canonical tenant path and retain old path as read alias only for active legacy sessions; switch URL generation after capability/config validation; stop old publish only after proxy transition. Never permit a request tenant to select another tenant namespace.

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
