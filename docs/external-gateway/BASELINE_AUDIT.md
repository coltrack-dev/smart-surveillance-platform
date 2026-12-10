# Baseline audit

## Evidence and status

Audited maintained `docker-compose.demo.yml`, `docker-compose.streaming.yml`, `docker-compose.streaming.production.yml`, latest Phase 3.8F2 report, `docs/TEST_INVENTORY.md`, API and architecture docs, relevant source/configuration, and recent Git history. Current HEAD at audit: `bb90188` (“docs: refresh project documentation and MVP deployment guides”). Phase 3.4 is documented PASS/CLOSED for its mandatory criteria; Phase 3.5 playback edge/security acceptance is PASS for its stated scope. Phase 3.8F2 release/upgrade evidence exists, but no single evidence statement proves all product behavior. External TLS ingress is explicitly NOT RUN. Do not infer deployed public access or full regression.

Working tree contained modified `AGENTS.md` and unrelated untracked acceptance evidence, data, script, and model files. None were changed. Root `docker-compose.yml` was not used as baseline.

## Current responsibilities and ports

In the demo profile, frontend Nginx serves Vue and proxies local API paths to the existing API Gateway. Broadcast player is separately served in Streaming Compose; production overlay sets `VITE_API_URL` and `VITE_OIDC_ISSUER_URI`. Existing Gateway remains the REST security/routing edge and must retain authentication, route allowlists, playback grants, rate limits, and forwarded-header policy. It is not the proposed public tunnel service.

Compose host port mappings vary by profile and environment. Demo exposes several development services for local use; Streaming has Gateway, frontend/player and selected operational mappings that production overlay narrows/overrides. Agent must not publish additional local ports. Gateway deployment should expose only public TCP 443 (plus narrowly controlled health/metrics operations if separately bound); databases, Kafka, MediaMTX RTSP/HLS/control, and service ports remain private. Exact effective bindings depend on env/overlay and require static config review during deployment design; no containers were inspected or modified.

## Integration inventory

| Concern | Existing integration point | Design consequence |
|---|---|---|
| API Gateway | `gateway/camera-gateway/src/main/java/com/coltrack/gateway/security/StreamingSecurityConfiguration.java`; route YAML/config under `gateway/camera-gateway/src/main/resources`; legacy policy in `LegacySecurityConfiguration.java` | Forward only to this fixed origin. Preserve Gateway authorization; do not route around it. |
| OIDC | `docker-compose.streaming.yml` `STREAMING_OIDC_ISSUER_URI` → `APP_SECURITY_OIDC_ISSUER_URI`; player `VITE_OIDC_ISSUER_URI`; production overlay requires public HTTPS issuer | Issuer is an absolute identity, not a tunnel-relative URL. Browser, services, redirects and discovery metadata must agree. |
| REST | `/api/**` via Gateway; playback admission `GET /api/playback/{publicId}/token`, `POST/DELETE /api/playback/{publicId}/session`; broadcasts under `/api/v1/broadcasts/**` | Forward exact method/path/query/body and status/headers, including streaming bodies. Keep anonymous routes limited to existing explicit policies. |
| WebSocket/STOMP | `services/websocket-service/src/main/java/com/coltrack/websocketservice/config/WebSocketConfig.java`, `TenantStompSecurityInterceptor.java`; Gateway comments identify authenticated STOMP CONNECT and tenant routing | Preserve Upgrade/Connection semantics and bidirectional frames; tenant authorization remains in WebSocket service. Verify exact endpoint path in config before implementation. |
| Protected HLS | Gateway `StreamingSecurityConfiguration` permits explicit Broadcast token/session and `/broadcast-play/{publicId}/{fileName}` while denying direct `/media-hls/**` and `/hls/**`; `BroadcastPlaybackController.java` and service in Stream Service | Public access must use existing public/private authorization, grants, quota and proxy. No direct MediaMTX exposure/cache. |
| Archive/download | Recording controllers: `RecordingPlaybackController`, `RecordingPlaybackResourceController`, `RecordingSourceController`; routes/config in Recording Service | Full route and Range behavior must be inventoried before adding public ingress; tunnel must preserve Range, disposition and long-lived bodies. |
| Tenant boundaries | Identity membership; Camera persisted ownership; Gateway/Stream Broadcast authorization and viewer sessions; WebSocket tenant interceptor | Installation ID only selects a tunnel. It is not a tenant claim or permission. Existing authenticated subject/membership checks remain authoritative. |
| Media credentials | Stream Service media credential lifecycle, `MediaMtxAuthController`, encrypted credential storage, scoped publish/read credentials; MediaMTX private | Gateway never receives RTSP credentials. Browser receives existing short-lived app grant, not media credential. |
| Deployment | `scripts/streaming-deploy-preflight.py`, `run-streaming-deploy-locked.sh`, `publish-streaming-release.sh`, backup/restore and rollback docs/scripts; Phase 3.8F2 evidence | Reuse operational patterns only after validating them for independent profiles. No deployment action in 4.1. |

Exact route inventory, active issuer/redirect configuration, and recording download Range semantics are implementation blockers to be closed by source-level focused audit in 4.2/4.5. Legacy/demo unauthenticated routes must not become public by broad proxying.
