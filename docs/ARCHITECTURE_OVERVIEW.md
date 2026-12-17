# Platform architecture overview

This document describes the current repository implementation. Historical design decisions and dated acceptance snapshots remain in their original documents; where older text conflicts with this overview, use the latest status in [MVP status](MVP_STATUS.md), the [Phase 3 roadmap](saas/PHASE_3_ROADMAP.md), and [test inventory](TEST_INVENTORY.md).

## Deployment assemblies

The repository has two Compose assemblies over shared Camera, Stream, Gateway, ingest-agent, Kafka, and MediaMTX code:

| Assembly | Maintained configuration | Included responsibilities |
|---|---|---|
| Surveillance development/demo | `docker-compose.demo.yml` | Camera and live-stream control plus Recording, Analytics, inference worker, test publishers and WebSocket updates. PostgreSQL is externally configured. |
| Streaming | `docker-compose.streaming.yml`, with local or production overlays | Isolated PostgreSQL databases, Keycloak, Identity, Camera, Stream/Broadcast, Gateway, player, WebSocket, Kafka, Redis, MediaMTX and ingest agent. Recording, Analytics, inference and Search are not in this release assembly. |

The root `docker-compose.yml` is historical/legacy and is not the deployment baseline. The production overlay is single-host Compose automation, not a multi-host scheduler or high-availability configuration.

## Service boundaries

- **Camera Gateway** is the browser/API entry point. It routes REST and WebSocket traffic, applies the Streaming OIDC route policy, and forwards allowed playback requests to Stream Service. Supported production edge configuration is in the production overlay and Nginx template.
- **Identity Service** maps validated OIDC issuer/subject identities to application users, organizations, memberships, invitations, roles and permissions. PostgreSQL membership state is authoritative; Keycloak groups are not used as tenant authorization.
- **Camera Service** owns Camera records, tenant ownership, connection metadata and lifecycle/status APIs. OIDC responses omit source credentials and sensitive RTSP details.
- **Stream Service** owns desired stream consumers, Broadcast resources and visibility, viewer sessions and grants, encrypted media credentials, scoped MediaMTX authorization callbacks and the HLS proxy. It coordinates the single active manager and performs ownership/permission checks.
- **Video Ingest Agent** is a Rust service that owns FFmpeg child processes, performs RTSP/ffprobe validation, publishes normalized streams to MediaMTX, bounds local pipeline/probe concurrency, and exposes private health and metrics endpoints. The agent API uses a separate bearer token.
- **MediaMTX** accepts the agent's scoped RTSP publish path and provides RTSP read checks and HLS origin responses. It is private in the Streaming deployment; browser requests do not connect directly to it.
- **WebSocket Service** consumes Kafka events and delivers authorized tenant-scoped STOMP updates through the Gateway.
- **Kafka** carries versioned Camera/Stream lifecycle, recording, analytics and status events. Video bytes are not Kafka messages.
- **PostgreSQL** persists application state with service-owned schemas/migration histories. Streaming and Keycloak use separate databases and volumes.
- **Redis** backs distributed playback rate-limit decisions. It is private, authenticated, memory bounded, and Gateway enforcement fails closed on limiter decision failure.
- **Broadcast Player** serves the browser player and Streaming application. Vue uses OIDC Authorization Code with PKCE; playback grants remain distinct from OIDC tokens.
- **Recording Service** (Surveillance assembly) opens an independent RTSP connection and FFmpeg process, writes segmented MKV files, and stores recording metadata. It does not consume the agent's live pipeline.
- **Analytics Service and Python inference worker** (Surveillance assembly) coordinate jobs and process live sources or recordings, publishing results through Kafka. Model availability and GPU configuration are deployment-specific.
- **Search Service** integrates with OpenSearch but is not part of the current demo or Streaming Compose assemblies.

## Live video data path

```mermaid
sequenceDiagram
    participant UI as Vue browser/player
    participant KC as Keycloak
    participant GW as Camera Gateway
    participant ST as Stream Service
    participant CAMSVC as Camera Service
    participant AG as Rust Ingest Agent
    participant CAM as RTSP Camera
    participant MT as MediaMTX
    participant PG as PostgreSQL
    participant K as Kafka
    participant WS as WebSocket Service
    UI->>KC: OIDC Authorization Code + PKCE
    KC-->>UI: Access token
    UI->>GW: OIDC-authenticated Camera/Broadcast request
    GW->>ST: Authorized management or playback request
    ST->>PG: Validate active membership and permission
    ST->>CAMSVC: Resolve Camera and persisted tenant owner
    CAMSVC->>PG: Tenant-qualified lookup
    CAMSVC-->>ST: Camera owner / connection data
    ST->>PG: Persist Broadcast, lease, session/grant state
    ST->>AG: Authenticated pipeline command
    AG->>CAM: Pull RTSP input via FFmpeg
    AG->>MT: Publish scoped RTSP path
    AG->>MT: Verify published path readiness
    ST->>K: Publish lifecycle/status event
    K-->>WS: Versioned event
    WS-->>GW: Authorized tenant-scoped STOMP frame
    GW-->>UI: WebSocket update
    UI->>GW: HLS request with short-lived playback grant
    GW->>ST: Proxy allowed Broadcast media route
    ST->>MT: Validate grant and request private HLS origin
    MT-->>ST: Playlist/segment/key response
    ST-->>UI: Rewritten authorized HLS response
```

The browser addresses the Gateway/player origin, not MediaMTX. Stream Service validates each proxied media request, rewrites playlist references through the protected route, denies redirects, bounds upstream time and response sizes, and uses an instance-local concurrency semaphore. Redis distributes rate-limit state; it does not distribute the HLS semaphore.

Stream Service stores durable desired consumer leases and reconciles the live process after restart. Agent pipeline process state is in memory; recovery is driven by Stream Service desired state and Agent health/reconnect behavior. The deployment is qualified for one active Stream manager; overlapping replicas are unsupported.

## Identity and tenant authorization

The browser authenticates against Keycloak using OIDC Authorization Code + PKCE. Gateway and relevant services validate issuer, signature/JWKS, audience and token time claims. Identity Service owns application membership and role data in PostgreSQL; Camera and Stream Services validate current membership/permissions against that identity data and then use tenant-qualified resource lookups. A selected tenant ID is only a selector. Camera ownership is assigned from authenticated membership context, not a request body.

Internal calls use workload credentials/tokens rather than a caller-supplied tenant header. Camera/Stream event metadata carries versioned tenant context where defined; consumers resolve persisted ownership for event routing. STOMP subscription authorization checks current membership and tenant destination. Surveillance retains its compatibility mode and does not gain Streaming OIDC behavior by accident.

## Media credentials and playback

Camera source RTSP credentials are encrypted at rest by Camera Service with `CAMERA_CREDENTIALS_KEY`; scoped MediaMTX publish/read credentials are encrypted and lifecycle-managed by Stream Service with the separate `STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY`. Both keys must be preserved and recovered independently. Scoped MediaMTX mode uses tenant/Camera paths and separate publish and read roles; the production profile requires coordinated scoped HTTP authentication on Stream Service and MediaMTX. The mode switch requires a maintenance/reconnect window because MediaMTX authentication mode is process-wide. Revocation and rotation procedures are documented in [credential architecture](saas/phase-3.4/MEDIA_CREDENTIAL_ARCHITECTURE.md), [rotation operations](saas/phase-3.4/MEDIA_CREDENTIAL_ROTATION.md), and the [production rollout guide](saas/phase-3.7/SCOPED_MEDIA_AUTH_ROLLOUT.md).

Broadcasts default to PRIVATE. PUBLIC anonymous playback is allowed only for an enabled Broadcast explicitly configured PUBLIC. PRIVATE admission and renewal require current membership and playback permission. Grants are short-lived, audience/purpose constrained, and checked on each authorized proxy request; Broadcast disablement, visibility change, membership revocation or grant/session revocation prevents subsequent authorized access. Browser-visible media URLs contain playback grants for HLS compatibility, so supported edge logs redact query values and player responses avoid internal media credentials.

The Gateway's exact public Broadcast path allowlist is documented in [security boundaries](saas/SECURITY_BOUNDARIES.md). Direct HLS aliases, internal callback/management/metrics routes, acceptance endpoints and MediaMTX are private in Streaming profiles. The physical staging deployment binds its selected entry ports to loopback and is accessed by the operator through SSH forwarding.

## Recording and object storage

In the Surveillance assembly, Recording Service reads RTSP independently, writes MKV segments and tracks them in PostgreSQL. Local retention and S3-compatible export have preview, reconciliation and guarded cleanup APIs. Only verified object copies count as durable exports for cleanup decisions. Analytics jobs can block cleanup while they are active. Object-store credentials and retention settings are external configuration.

This recording/storage subsystem is implemented for the Surveillance-oriented use case; it is not wired into the current Streaming tenant authorization model or physical staging release. Do not treat it as tenant-isolated customer recording without additional scope and acceptance.

## Deployment and network boundary

Use [deployment modes](deployment-modes.md) for the correct Compose entry point. Local releases build seven application images and record source revision plus local Docker image IDs. The validated Ansible workflow transfers/imports offline images and can deploy, upgrade and roll back without registry access. Infrastructure images are pinned for the physical-host bundle. Releases use dedicated Compose project names, external protected configuration and persistent named volumes.

The production profile adds a reference Nginx TLS edge, strict OIDC host/proxy settings, authenticated Kafka/Redis, scoped MediaMTX authentication and optional private Prometheus/Alertmanager. Real DNS, certificates, production secrets, firewall boundaries and off-host backup delivery remain operator-provisioned deployment gates. The single-host stack has no HA guarantee.

Observability deployment has separate host boundaries. The iMac18-2 operational Streaming application remains pinned to its existing immutable release and Compose project. Its monitoring runs independently under project `streaming-monitoring`, with dedicated network, secrets and persistent monitoring volumes; it does not recreate application services. Grafana and Prometheus remain loopback-only and are reached through SSH forwarding. The VMware `phase44b-monitoring-smoke` project remains development/acceptance-only; none of its subnets, interfaces or secrets are production inputs. The public Gateway VPS remains limited to Gateway/Edge services and must not host Prometheus, Grafana, cAdvisor or application exporters. The monitoring implementation places a project-scoped Docker API route/response filter between its collector and the coarse socket proxy; cAdvisor receives no Docker or containerd socket. The route filter is pending a separately controlled rollout to the already-running iMac project. See [Phase 4.4B acceptance](observability/PHASE_4_4B_ACCEPTANCE.md) for runtime evidence and remaining gates.

## Related design and evidence

- [Broadcast playback architecture](broadcast-mvp-architecture.md)
- [OIDC identity architecture](saas/IDENTITY_ARCHITECTURE.md)
- [Security boundaries and acceptance history](saas/SECURITY_BOUNDARIES.md)
- [Kafka event contracts](saas/phase-3.4/KAFKA_EVENT_INVENTORY.md)
- [Media credential lifecycle](saas/phase-3.4/MEDIA_CREDENTIAL_ARCHITECTURE.md)
- [Physical-host deployment](REMOTE_HOST_DEPLOYMENT.md)
- [Test and acceptance inventory](TEST_INVENTORY.md)

# Observability

The Phase 4.4A repository audit and proposed implementation sequence are documented in [`docs/observability/BASELINE_AUDIT.md`](observability/BASELINE_AUDIT.md). The monitoring profile is optional and private; see the metric source inventory, traffic accounting boundaries, incident catalog and architecture plan in that directory. It does not introduce a telemetry microservice or route infrastructure metrics through Kafka.
