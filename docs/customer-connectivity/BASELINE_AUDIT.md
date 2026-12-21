# Customer Camera Connectivity: Baseline Audit

**Audit snapshot:** repository revision `2139d5e1fa5b22f2e82d628cf17d55d8a15b1fe4` (2026-12-20).
**Scope:** source and documentation inspection only. No code, deployment, database, container or volume was changed. No test or runtime command was run.

**Phase A.1 continuation:** tests used the available customer VM at `192.168.13.135` and isolated Compose project `customer-connectivity-phase-a1`, with synthetic H.264 and generated credentials. VMware-Ryzen MediaMTX endpoint was `192.168.13.128`. Direct media traffic used the same L2 `/24`, so NAT traversal remains unqualified; HTTPS egress confirmed upstream NAT. See [media spike](MEDIA_TRANSPORT_SPIKE.md), [matrix](MEDIA_TRANSPORT_TEST_MATRIX.md), and redacted artifacts in `../../acceptance-evidence/customer-connectivity-phase-a1/`. These results do not change the source-code baseline above.

## Evidence labels

- **Verified** means directly present in repository source/configuration or stated in existing acceptance documentation. It does not imply that every documented behavior was rerun during this audit.
- **Proposed** means a target capability that does not exist in the current implementation.
- **Assumption** means a design choice that needs product/security confirmation or a prototype.

## Current component baseline

| Area | Verified implementation | Customer-connectivity consequence |
| --- | --- | --- |
| Rust Video Ingest Agent | `agents/video-ingest-agent` runs an Axum HTTP API, owns FFmpeg pipelines, probes input/output with ffprobe, supports RTSP publishing and process-local reconnect. Pipeline requests are addressed by camera UUID and `commandId`; state is in memory. Its protected endpoints use a configured static bearer token. `/health` and `/ready` are unauthenticated. | Media functionality is reusable, but its control API is a platform-network API, not a customer enrollment/control protocol. A single shared API token does not isolate tenants or agent assignments. |
| Existing Edge Agent | `gateways/gateway-agent` is a Rust reverse-tunnel client. Its documented prototype authenticates with mTLS, uses an outbound WebSocket/Yamux connection, registers an installation, and lets the Gateway route HTTP streams to one fixed local upstream. | It proves reusable transport/session primitives for outbound connectivity. It is not a camera ingest agent, does not provide customer enrollment, and the accepted tunnel scope is a loopback prototype rather than a production WAN service. |
| External Gateway | `gateways/external-gateway` and `docs/external-gateway/*` implement the server side and deployment examples for installation-authenticated reverse HTTP routing. The browser ingress and Agent mTLS ingress are distinct. | Can inform control/API access and certificate operations. Its tunnel is HTTP request forwarding, not an accepted high-bitrate media plane. |
| Agent Manager | No dedicated Agent Manager service, enrollment API, agent registry or assignment model was found in the inspected service tree. `PipelineManager` is the local Rust FFmpeg pipeline manager, not a fleet/tenant manager. | A platform-side control-plane component and persistence model are new work. |
| Camera Gateway | `gateway/camera-gateway` is the Java browser/API Gateway with Streaming and legacy security configurations, allowlisted routes, OIDC and playback rate limiting. | It is not the External Gateway and should not become a general customer-network proxy. Preserve its user-facing authorization role. |
| Stream Service | `StreamController` performs tenant authorization and Camera ownership lookup; `StreamManager` coordinates leases and service-owned recovery; `IngestAgentStreamWorker` calls the agent HTTP API and reconciles local pipeline state. | Existing synchronous internal Agent client is not remotely routable and does not model agent ownership or edge availability. It remains useful orchestration code if its execution target becomes an assigned agent. |
| MediaMTX | Current platform receives normalized RTSP from the Ingest Agent and serves protected HLS. Scoped per-camera media credentials and a callback authorization endpoint exist; the media plane is private in maintained profiles. | Central publishing needs a new, narrowly scoped ingress path and credentials. Do not expose MediaMTX broadly or treat an existing local RTSP URL as secure WAN transport. |
| Camera registration and credentials | Camera API accepts RTSP URL/user/password; Streaming persists the password encrypted at rest and its internal connection response resolves a usable RTSP URL. Tenant-facing resource response redacts connection details. | Existing secret model explicitly sends usable source credentials to platform-side workers. Customer-only credentials require a separate secret-local registration mode and cannot use the present connection response unchanged. |
| Tenant and identity | Keycloak/OIDC authenticates users; platform-owned membership/role and resource-owner checks enforce tenant boundaries. Internal service workload tokens authenticate trusted service calls. | Customer Agent identity must be a separate machine identity with server-derived tenant binding. A customer-provided tenant header/claim is not sufficient authorization. |
| Redis/viewers | Redis is used for shared playback rate limiting and delivery telemetry; persistent viewer-session leases and quota decisions are database-backed. | Viewer count/session state can inform a desired-stream decision, but Redis telemetry is not a durable command queue or source of truth for agent/pipeline state. |
| Kafka | Kafka carries Camera/Stream lifecycle and application events; tenant routing and owner checks exist in consumers. No customer-agent command contract or edge ownership event was found. | New versioned, tenant-bound commands/events are required, or control should use a dedicated authenticated RPC channel. Do not send camera secrets through Kafka. |
| Recording/analytics | Surveillance Recording Service consumes streams independently; analytics/inference has separate worker flow. Architecture docs warn these consumers are not currently wired into Streaming tenant authorization. | Viewer demand cannot be the only lifecycle input. Consumer demand must be explicit and authorized before a pipeline is stopped. |
| Deployment/observability | Maintained Compose modes are Surveillance-compatible demo and OIDC Streaming. Agent metrics are camera-labeled but not tenant-labeled; process metrics and MediaMTX counters are documented. | Initial Compose/VMware validation fits the existing approach. Enrollment, remote agent health, command outcomes, secure transport and tenant attribution need new metrics and acceptance evidence. |

## Existing security and operational boundaries

The Video Ingest Agent README says to keep it private to the control-plane network because bearer authentication does not encrypt transport. Streaming explicitly requires a token; Surveillance compatibility permits an explicitly configured legacy unauthenticated mode. Those settings must remain unchanged for existing modes.

External Gateway documentation records mTLS leaf-certificate fingerprint authorization, installation registration consistency, fixed upstream selection, fail-closed routing and process-local stale-session fencing. Its own closure report says WAN/production integration, public enrollment, production certificate lifecycle and distributed generation fencing remain open. This is useful precedent, not proof that Customer Camera Connectivity already exists.

The Phase 3 roadmap was inspected before any phase naming. This audit does not assign a numerical phase identifier. The current Phase 3 roadmap marks public ingress and production-specific gates separately and keeps Surveillance compatibility as a constraint.

## Audit disposition

**Verified:** the platform already has most media pipeline mechanics, platform identity/tenant authorization, scoped MediaMTX credentials, a private HLS delivery path, and an outbound tunnel prototype.

**Not verified / absent:** Customer Edge Agent product mode, customer enrollment and revocation, tenant-agent-camera assignment persistence, remote command delivery, customer-side secret storage, secure high-bandwidth media ingress, edge-aware reconciliation, and a customer connectivity Compose/VMware acceptance profile.

See [target architecture](TARGET_ARCHITECTURE.md), [reuse analysis](REUSE_ANALYSIS.md), and [security model](SECURITY_MODEL.md) for proposed design.

## Phase A architecture refinements

**Approved in principle:** one proposed Spring Boot `agent-manager-service` containing logical registry, enrollment, assignment, control-session, dispatch and reconciliation modules; hosted PostgreSQL reused with isolated ownership/grants; separate Rust `customer-edge-agent` executable with future shared internal media core; CLI enrollment and local credentials; outbound-only mTLS WebSocket candidate; Kafka remains internal. HTTP/2/gRPC remain control alternatives. Direct hosted public-source ingest remains a separate SSRF-reviewed work package.

**Phase A.1 qualification result:** native FFmpeg 8.0.1/GnuTLS enforced RTSPS CA and hostname validation; FFmpeg 7.1.1 accepted both invalid identity tests. MediaMTX 1.13.1 enforced synthetic per-camera RTSPS/SRT identities, cross-tenant denial and targeted active session revocation through its private API. Both transports served H.264 from stream-copy. FFmpeg CLI credential argv/stderr leaks remain a product blocker. The customer VM and central endpoint shared an L2 subnet, so media NAT/CGNAT, UDP-blocked fallback, packet loss and reconnect are not qualified. No production deployment changed.
