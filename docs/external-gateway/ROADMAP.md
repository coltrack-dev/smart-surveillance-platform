# Provisional roadmap

Sequence is provisional pending transport prototype and route/OIDC audit.

| Phase | Scope | Exit evidence |
|---|---|---|
| 4.2A | Isolated comparison prototype: WebSocket+Yamux vs HTTP/2 reverse tunnel | Flow control, cancellation, ownership, slow consumer, limits, negotiation and repeatable resource measurements; see [transport plan](TRANSPORT_EVALUATION.md). Current workspace is scaffold only; decision is open. |
| 4.2B | Rust workspace; selected mTLS authenticated tunnel foundation; version negotiation, ownership, generation fencing, bounded multiplexing, health/reconnect | Architecture decision record from 4.2A, isolation and cancellation tests |
| 4.3 | HTTP, WebSocket and HLS byte forwarding | Route policy, Range/streaming, WS lifecycle and protected grant preservation |
| 4.4 | Installation enrollment and certificate renewal/revocation | Secure bootstrap, rotation, revoke/eviction and recovery evidence |
| 4.5 | Platform public origin and OIDC compatibility | Local/public issuer, redirect, cookie and tenant acceptance |
| 4.6 | Independent Compose deployment automation and rollback | Static validation, isolated rollout/rollback rehearsal |
| 4.7 | Security, recovery and capacity acceptance | Threat mitigations, failure recovery and qualified 10-camera/20-viewer target |
| 4.8 | Optional media delivery optimization | Separate proposal and authorization; caching is not assumed |

WebRTC, HLS caching, arbitrary TCP forwarding and production QUIC remain outside MVP.

## Phase 4.2B.5e.1 closure and deferred MVP items

The isolated MVP logging/remediation and pipeline-uniqueness gates passed for the demonstrated scope: Nginx raw error records are suppressed while query-free operational access fields remain; three Gateway interruptions preserved the single camera ingest pipeline and local HLS output. Historical Docker log entries from the prior unsafe Nginx error format remain restricted and must expire under approved retention after evidence-preservation requirements allow cleanup. They are not to be copied into later bundles.

Deferred MVP items remain open and are not acceptance claims: automatic retry of an already interrupted browser player (manual authenticated watch reload recovery was demonstrated), invitation acceptance while dev-link generation is disabled, WebSocket integration, and investigation of the previous external camera-registration HTTP 403. MediaMTX live-session enumeration also remains unavailable while its management API is disabled; current uniqueness evidence is process ownership/path based.

## Phase 4.2B.5f integration checkpoint and Phase 4.2B.6 preparation

The scoped final build/check regression and isolated HTTPS smoke passed. The accepted image tags, digests, active Compose files and RTSP fixture/network requirements are recorded in `ACCEPTANCE_PLAN.md`. Phase 4.2B.6 must make the currently temporary frontend/OIDC/stream configuration, canonical issuer and JWKS routing, and ingress TLS/query-safe logging settings reproducible through maintained deployment configuration. WAN deployment, capacity, full load/soak, historical grant-bearing log retention/cleanup, MediaMTX session enumeration and the 5e.1/5f deferred MVP items remain open; no production or unrestricted-SaaS readiness is claimed.
