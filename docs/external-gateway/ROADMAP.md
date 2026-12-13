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

## Phase 4.2B.6a — Gateway component packaging

Release Dockerfiles and initial External Gateway/Customer Agent Compose role profiles are present under `gateways/` and `deploy/`. All three component images built and the packaged Gateway+Agent completed an authenticated mTLS tunnel smoke in an isolated internal network. These artifacts are not a qualified WAN deployment: provisioning/render workflow, key ownership checks for UID 10001, tunnel health monitoring, complete registry lifecycle, manifest promotion/rollback, capacity, WAN and load/soak remain open. See `PACKAGING.md` for executed results and operational boundaries.

## Phase 4.2B.6b — Unified release builder and manifest

The existing Phase 3.8 local builder, manifest validator, environment merger, Ansible schema gate and offline image-bundle helper now support a coordinated ten-image generation (seven customer streaming images plus External Gateway, Agent and Admin). Unified schema 3 captures clean source provenance, platform, build time, local image IDs, third-party image identities and registry digests when Docker reports them, compatibility inventory fingerprints and artifact checksums. Synthetic tests cover manifest generation/validation, missing images and incorrect local image identity. This is builder/manifest acceptance only; no complete ten-image release was generated in this phase. Production UID 10001 key ownership, bounded/query-safe logging and historical grant log retention, local HTTPS/OIDC operation, provisioning/update automation, WAN and capacity/load qualification remain operational requirements. See `PACKAGING.md` for commands and exact limits.

## Phase 4.2B.6b.1 — Clean checkpoint release build

Packaging was checkpointed as `3d307707b4165a5862102e20f9b8ae35e503f990`. A clean detached worktree at that exact revision built all ten first-party images for `linux/amd64` as `v4.2.6-demo.1`; the generated manifest validator, six third-party image identity checks, artifact checksums and three release-pinned Compose profiles passed. The release is a verified local build only. Installation, authenticated runtime checks, full migration compatibility review, production UID 10001 private-key permissions, bounded log retention enforcement, WAN/capacity and load/soak acceptance remain open. Full image IDs, sizes, hashes and disk measurements are in the [unified release run record](../saas/phase-3.8/UNIFIED_RELEASE_MANIFEST.md).

## Phase 4.2B.5e.1 closure and deferred MVP items

The isolated MVP logging/remediation and pipeline-uniqueness gates passed for the demonstrated scope: Nginx raw error records are suppressed while query-free operational access fields remain; three Gateway interruptions preserved the single camera ingest pipeline and local HLS output. Historical Docker log entries from the prior unsafe Nginx error format remain restricted and must expire under approved retention after evidence-preservation requirements allow cleanup. They are not to be copied into later bundles.

Deferred MVP items remain open and are not acceptance claims: automatic retry of an already interrupted browser player (manual authenticated watch reload recovery was demonstrated), invitation acceptance while dev-link generation is disabled, WebSocket integration, and investigation of the previous external camera-registration HTTP 403. MediaMTX live-session enumeration also remains unavailable while its management API is disabled; current uniqueness evidence is process ownership/path based.

## Phase 4.2B.5f integration checkpoint and Phase 4.2B.6 preparation

The scoped final build/check regression and isolated HTTPS smoke passed. The accepted image tags, digests, active Compose files and RTSP fixture/network requirements are recorded in `ACCEPTANCE_PLAN.md`. Phase 4.2B.6 deployment automation must make frontend/OIDC/stream configuration, canonical issuer and JWKS routing, and ingress TLS/query-safe logging settings reproducible. WAN deployment, capacity, full load/soak, historical grant-bearing log retention/cleanup, MediaMTX session enumeration and the 5e.1/5f deferred MVP items remain open; no production or unrestricted-SaaS readiness is claimed.
