# Broadcast architecture and playback security

This document describes current Streaming behavior. Older phase reports elsewhere in the repository are dated acceptance snapshots; use [current MVP status](MVP_STATUS.md) and [Phase 3.5/3.8 evidence](saas/PHASE_3_ROADMAP.md) for the latest disposition.

## Pipeline and ownership

```text
Camera RTSP -> Stream Service desired state -> Rust Ingest Agent / FFmpeg
            -> tenant/Camera-scoped MediaMTX path -> protected HLS proxy
            -> Camera Gateway -> Broadcast Player
```

Stream Service owns Broadcast policy and the active stream-manager lifecycle. `stream_consumer_leases` represents durable desired consumers. Camera auto-start, Broadcast playback and legacy stream API consumers are separate lease owners; release stops a pipeline only when no lease remains. Acquisition is idempotent. The manager reconciles enabled Broadcasts and one Stream Service owner is supported; the lease table is not a multi-replica leader-election mechanism.

The Broadcast lease owner is `broadcast:{broadcastId}`; Camera auto-start uses `camera-auto-start`, while the compatibility Stream API uses `legacy-stream-api`. The legacy `/api/v1/streams/{cameraId}/start` and `/stop` operations acquire/release only that owner. A manager restart reconstructs persisted Broadcast/Camera desired consumers; transient legacy leases are not durable caller identities. Do not start overlapping Stream managers.

The Rust agent owns FFmpeg processes and in-memory pipeline state. It validates source reachability, publishes to MediaMTX, verifies output readiness and monitors stream progress. Stream Service reconstructs desired work after restarts; the agent's bounded health/reconnect loop recovers failed processes and media paths. Kafka carries versioned lifecycle/status events, not media payloads.

## Playback and authorization

Broadcast management is exposed through the Gateway and uses the configured security mode. In Streaming OIDC mode, browser requests authenticate with Keycloak; Identity Service resolves application membership and role from PostgreSQL. Camera ownership and permission checks use the validated tenant context. The selected tenant UUID is a selector, never authorization proof. Surveillance mode retains its legacy compatibility behavior.

Broadcast watch pages use permanent public IDs and contain no embedded media credentials. Broadcasts default to `PRIVATE`. Anonymous playback admission is allowed only for an enabled Broadcast explicitly set to `PUBLIC`. PRIVATE admission and renewal require a current member with playback permission. Short-lived grants and viewer sessions are distinct from OIDC tokens and MediaMTX credentials. When permission is removed, a viewer cannot renew, reuse a revoked grant, or obtain a new authorized admission. The viewer-session quota row may remain until expiry rather than being synchronously released by membership removal; this is a quota-accounting limitation, not continued playback authorization.

Stream Service validates the grant/session and current authorization for every proxied playlist, segment and key request. It rewrites media references through the protected route and rejects unsafe path references and redirects. Disablement, deletion, visibility change, permission removal, grant revocation or session termination prevents continued authorization on subsequent requests; a client may still have a small amount of already-buffered media. Grant revocation alone does not necessarily terminate the viewer session; see [playback semantics in the roadmap](saas/PHASE_3_ROADMAP.md).

The player renews grants and recovers from supported transient playback failures. Operator-confirmed physical staging browser access, interactive authentication and video playback passed. Exact continuous playback interruption during upgrade/rollback remains unmeasured.

## Media credential lifecycle

Camera RTSP source credentials stay server-side and are encrypted at rest by Camera Service using the configured preserved encryption key. Stream Service separately encrypts and manages scoped MediaMTX publisher/reader credentials. The production profile requires scoped HTTP authentication with Stream Service callback routing restricted to the private media-auth network. Enabling or rotating the process-wide MediaMTX auth mode requires a coordinated maintenance/reconnect window. Credential generation, rotation, rollback and incident termination guidance is in [Media Credential Architecture](saas/phase-3.4/MEDIA_CREDENTIAL_ARCHITECTURE.md), [Rotation](saas/phase-3.4/MEDIA_CREDENTIAL_ROTATION.md) and [production rollout](saas/phase-3.7/SCOPED_MEDIA_AUTH_ROLLOUT.md).

## API surface

The Stream Service Broadcast API supports `POST/GET /api/v1/broadcasts`, `GET /api/v1/broadcasts/{id}`, `PUT /api/v1/broadcasts/{id}/enabled`, `PUT /api/v1/broadcasts/{id}/visibility`, `GET /api/v1/broadcasts/{id}/playback`, and `DELETE /api/v1/broadcasts/{id}`. Streaming calls require an OIDC access token plus validated membership/permission; Surveillance compatibility mode retains its existing operator authorization. OIDC playback admission/renewal uses `POST /api/playback/{publicId}/session`, release uses `DELETE` on that session route, and proxied HLS resources use `GET /broadcast-play/{publicId}/{fileName}` with a short-lived grant. The legacy GET token route is not the OIDC flow. Exact Gateway route/method exposure is defined by the supported security policy, not by this summary.

## Rate limits and upstream bounds

Streaming Gateway uses Redis-backed distributed rate-limit buckets with bounded keys/expiry and fail-closed decision behavior. Policies separate session admission, grant issue/renewal, discovery/metadata and high-frequency HLS requests. Stream Service uses a per-instance semaphore for upstream HLS; concurrent replicas multiply this limit, so the supported deployment keeps one Stream manager. The proxy applies explicit connect/read/overall deadlines and bounded playlist/segment/init response sizes, including bounded reads when Content-Length is absent. It releases permits and upstream resources on exceptions, cancellation and timeout.

Current defaults and detailed component acceptance are maintained in the Stream Service configuration, tests and [Phase 3.5 roadmap record](saas/PHASE_3_ROADMAP.md). No distributed HLS semaphore is configured.

## Public and private route boundary

The only intended public application paths in OIDC Streaming mode are the exact Broadcast playback routes and the required player/OIDC browser routes configured by the supported edge. Generic `/media-hls/**` and `/hls/**`, internal camera/media-auth callbacks, actuator/metrics, acceptance routes, MediaMTX RTSP/HLS/API/metrics and databases are private. Keep Gateway and player behind the supported reverse proxy and ensure the proxy overwrites forwarded headers from trusted peers. The physical staging project binds selected services to loopback and is not publicly exposed.

Access logging must omit or redact the playback `token` query parameter. Do not log raw grants, JWTs, RTSP URLs, MediaMTX credentials, session secrets, or full credential-bearing URLs. Detailed production edge requirements and open deployment gates are listed in [Security Boundaries](saas/SECURITY_BOUNDARIES.md) and [Phase 3.7 release acceptance](saas/phase-3.7/RELEASE_ACCEPTANCE.md).

## Verified and open

- Phase 3.4 ownership, event ordering/recovery and single-pipeline ownership: PASS / CLOSED for documented criteria.
- Phase 3.5 isolated edge, abuse protection, upstream bounds, browser recovery and integrated local runtime gates: PASS; production edge and media sizing remain deployment-specific gates.
- Phase 3.7F local production-like acceptance: PASS; actual public DNS/TLS, production secrets/firewall and off-host backup remain open.
- Phase 3.8F physical host `.3` playback, `.7` upgrade, idempotency and rollback to `.3`: PASS. Operator confirmed browser sign-in and video playback.
- Physical-host continuous playback interruption measurement, Kafka ACL optimization, backup restoration and capacity qualification: deferred.

See [test inventory](TEST_INVENTORY.md) for the dated test evidence. No public deployment approval follows from local acceptance.
