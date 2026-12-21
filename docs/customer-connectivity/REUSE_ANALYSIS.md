# Customer Camera Connectivity: Reuse Analysis

This document separates reusable implementation from new behavior. Repository paths are source references; linked code is current implementation, not a claim that proposed customer-agent behavior exists.

## Reuse matrix

| Existing area | Reuse | Required adaptation / boundary |
| --- | --- | --- |
| Rust Video Ingest Agent `src/ffmpeg.rs`, `src/supervisor.rs`, `src/manager.rs` | **High:** ffprobe input inspection, codec selection, FFmpeg process lifecycle, progress-based readiness, stall detection, bounded probe concurrency, termination/reaping, reconnect backoff and status model. | Extract into an internal Rust library or shared crate. Make input/output adapters explicit. Do not expose local `/v1/pipelines` directly to WAN. Keep legacy app behavior unchanged. Customer-specific config must constrain outputs and camera IDs. |
| `src/model.rs`, metrics and process sampler | **Medium-high:** pipeline states, structured status, process accounting and bounded labels. | Extend status with desired/observed generation, agent identity and last command result. Do not put tenant IDs, URLs or credentials in metric labels. Avoid reusing camera UUID alone as fleet authorization. |
| Video Ingest Agent Axum API/auth | **Low as-is:** route patterns and health/readiness conventions can inform implementation. | Replace shared static bearer semantics for customer control with per-agent mTLS identity or short-lived asymmetric workload credentials, assignment checks and replay protection. Do not weaken current required/legacy settings. |
| `gateways/gateway-agent` mTLS, registration, WebSocket/Yamux, reconnect supervisor | **Medium:** identity from verified certificate, bounded handshake, backoff/jitter, heartbeats, owned shutdown and stale-session safety are sound patterns. | Reuse security primitives only after defining a media/control protocol. Existing registration is installation-oriented and prototype-scoped. Do not route arbitrary local addresses. |
| `gateways/external-gateway` registry and fixed upstream routing | **Medium for control APIs:** installation registry, fail-closed lookup and per-connection identity mapping are useful patterns. | Add persisted customer tenant/resource assignment. A tunnel selector is not user identity. Existing single HTTP upstream and HTTP framing controls are not a media-forwarding design. |
| Camera Gateway OIDC, route inventory and rate limits | **High for customer-facing UI/API:** preserve user auth, membership/role and route policy. | Add only platform API routes. Never turn the browser Gateway or customer tunnel into unrestricted local-network proxy. Keep end-user authorization independent of Agent mTLS. |
| Identity service membership/tenant model | **High:** tenant derives from authenticated membership, and resource ownership is checked server-side. | Add Agent principal/installation records and bindings. The Agent must not choose tenant identity; provisioning creates the binding and scoped credentials. |
| Camera Service ownership and internal connection API | **Medium:** Camera CRUD/ownership, encryption-at-rest, URL format resolution and existing health semantics provide domain references. | Add connection mode and credential custody metadata. For local-only mode, do not persist plaintext or a decryptable customer password in SaaS; do not call current `/internal` resolved-URL API from central workers. |
| Stream Service `StreamManager`, leases, worker and events | **High with a dispatch boundary:** current desired-state orchestration, idempotent command IDs, leases and status events can be extended. | Persist agent assignment, desired generation and command state. Dispatch commands only through an authenticated channel and enforce assignment on every action. Existing worker assumes a platform-reachable Agent. |
| Scoped MediaMTX credentials | **Medium-high for central publish authorization:** per-camera, action-scoped credential lifecycle and callback authorization are established patterns. | Design an agent/publisher principal with `PUBLISH` only to one canonical tenant/camera path and bounded validity/rotation. Ensure secret does not appear in command logs or telemetry. Existing credentials primarily support current platform-controlled pipelines. |
| Redis viewer tracking/rate limiting | **Medium for demand signals:** persistent viewer sessions can provide active playback demand and Redis tracking can support delivery observability. | Derive a durable desired consumer set from persisted viewer leases plus recording/analytics demand. Redis loss/lag must not strand or incorrectly stop media. Add grace periods and command reconciliation. |
| Kafka event conventions and tenant-aware consumers | **Medium:** schema versioning, tenant-aware status events, DLT practices and observability patterns. | Agent commands are low-latency, ordered per-agent/camera and need delivery acknowledgement, fencing and revocation. Prefer a dedicated control session or outbox-backed command API; if Kafka is chosen, agents must not connect to platform Kafka and a server relay is required. |
| Compose profiles and VMware acceptance | **High:** named isolated Compose projects, immutable artifacts, loopback/private bindings, explicit deployment profiles and evidence directories. | Add an isolated synthetic customer-edge profile and VMware VM acceptance. Never use or alter maintained Surveillance/Streaming data-bearing projects. |

## Existing repository references

- [Agent overview and API contract](../../agents/video-ingest-agent/README.md)
- [Pipeline API](../../agents/video-ingest-agent/src/api.rs), [configuration](../../agents/video-ingest-agent/src/config.rs), [FFmpeg wrapper](../../agents/video-ingest-agent/src/ffmpeg.rs), [supervisor](../../agents/video-ingest-agent/src/supervisor.rs), [manager](../../agents/video-ingest-agent/src/manager.rs)
- [Gateway Agent](../../gateways/gateway-agent/src/main.rs), [External Gateway](../../gateways/external-gateway/src/main.rs)
- [Tunnel protocol](../external-gateway/TUNNEL_PROTOCOL.md), [security model](../external-gateway/SECURITY_MODEL.md), [transport decision](../external-gateway/TRANSPORT_DECISION.md)
- [Stream orchestration worker](../../services/stream-service/src/main/java/com/coltrack/streamservice/worker/IngestAgentStreamWorker.java), [stream manager](../../services/stream-service/src/main/java/com/coltrack/streamservice/service/StreamManager.java), [viewer sessions](../../services/stream-service/src/main/java/com/coltrack/streamservice/service/ViewerSessionService.java)
- [Camera API](../../services/camera-service/src/main/java/com/coltrack/cameraservice/controller/CameraController.java), [credential cipher](../../services/camera-service/src/main/java/com/coltrack/cameraservice/service/CameraCredentialsCipher.java), [URL resolver](../../services/camera-service/src/main/java/com/coltrack/cameraservice/service/RtspUrlResolver.java)
- [Media credential architecture](../saas/phase-3.4/MEDIA_CREDENTIAL_ARCHITECTURE.md), [tenant boundaries](../saas/SECURITY_BOUNDARIES.md), [deployment modes](../deployment-modes.md)

## Alternatives

### Separate executable (recommended)

Create a customer-facing executable/package with the existing Rust media core as a shared library. It has a small outbound-only network surface, local encrypted credential store, explicit enrollment and assignment cache, and no platform databases/brokers. Separate config, identity and release lifecycle reduce accidental exposure of legacy local HTTP routes and allow a customer-safe upgrade/revocation policy.

### Additional mode in the existing Video Ingest Agent

This avoids duplicating FFmpeg and may reduce initial maintenance. It also combines deployment trust domains and risks changing Surveillance mode defaults, environment handling, routes and startup behavior. Acceptable only if the mode is isolated at compile/configuration boundaries, cannot bind an inbound listener in customer mode, and legacy regression guarantees remain explicit.

### Independent media engine

Use an existing edge media relay or a new SRT/WebRTC publisher without the current FFmpeg supervisor. This adds operational/runtime differences and duplicates tested process lifecycle. Choose only if required media transport cannot be supported safely by the shared core.

## Recommendation

Use a separate `customer-edge-agent` executable that imports a small shared Rust media library. Reuse FFmpeg process/probe code and selected Gateway mTLS/reconnect patterns. Build control and media adapters as distinct interfaces so transport changes do not leak into the pipeline supervisor. Do not reuse `gateway-agent` as the camera product binary.

## Phase A decisions and qualifications

- Put hosted registry, enrollment, assignment, control-session management, dispatch and reconciliation in logical modules of one proposed Spring Boot `agent-manager-service`. Share the platform PostgreSQL service with isolated ownership and grants. Do not create service boundaries without scaling evidence.
- The separate Rust customer binary and shared internal media library are approved in principle; extraction and product code are explicitly deferred until transport review.
- Outbound mTLS WebSocket is the first control candidate. Existing External Gateway mTLS and reconnect patterns are reusable precedents, but its current reverse HTTP tunnel is not a media transport and is not a production customer enrollment implementation.
- No dedicated Media Ingress Gateway is required by Phase A.1 evidence: direct MediaMTX 1.13.1 enforced per-camera synthetic identities and its private API kicked active SRT and RTSPS sessions. Dynamic platform-backed auth callback, credential expiry and routed NAT remain future gates. Add an adapter only if a specific requirement cannot be met directly.
- Require a native FFmpeg build with enforced RTSPS peer verification: FFmpeg 8.0.1/GnuTLS passed wrong-CA and wrong-host denial; pinned FFmpeg 7.1.1 accepted both. Do not rely on the latter build for public RTSPS.
- Do not pass production media credentials to FFmpeg CLI as URL/query parameters: both builds exposed argv, and native SRT auth errors included the secret. Investigate a libavformat API wrapper or another protected in-memory channel.
- Transport spike references: [media transport spike](MEDIA_TRANSPORT_SPIKE.md), [test matrix](MEDIA_TRANSPORT_TEST_MATRIX.md).
