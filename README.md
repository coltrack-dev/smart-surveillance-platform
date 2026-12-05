# Smart Surveillance Platform

Smart Surveillance Platform is a self-hosted video operations platform for managing network cameras, viewing live video, retaining recordings, and processing video events. It combines a Vue web interface, Java services, a Rust ingest agent, FFmpeg, MediaMTX, Kafka, and PostgreSQL. The repository contains both a legacy-compatible Surveillance deployment and a separate OIDC-enabled Streaming deployment.

The current product objective is a repeatable investor demonstration on a single host. A physical staging host runs release `v3.8.0-local.3`; the operator has confirmed browser access, interactive sign-in, and working video playback. The demonstration target is up to 10 active Cameras and about 10–20 viewers. This is a target, not a qualified capacity guarantee.

## Current status

- **Implemented:** camera and Broadcast administration, tenant memberships and roles, protected PUBLIC/PRIVATE playback, single-host Compose profiles, versioned local release artifacts, and Ansible deployment/upgrade/rollback automation.
- **Verified:** isolated Streaming OIDC and media paths, seven-image release provenance, offline transfer to the physical staging host, functional upgrade from `.3` to `.7`, idempotent reconciliation, rollback to `.3`, and operator-confirmed playback on the physical host.
- **Partially qualified:** the Phase 3.8A synthetic 10-Camera/25-viewer run lasted 60 seconds with no request failures. It used mostly looped synthetic H.264 input and does not establish production capacity. The physical host was functionally checked at light workload.
- **Not complete:** continuous playback interruption measurement, Kafka ACL provisioning optimization, backup restoration on the physical host, production-sized recovery, and target-capacity qualification. External DNS/TLS, firewall boundaries, production secrets, off-host backups, and deployment-specific bitrate/segment sizing remain production gates.
- **Separate scope:** recording, analytics, inference, and search are present in the Surveillance development profile, but are not part of the current isolated Streaming staging release and are not tenant-qualified for a public multi-tenant launch.

See [MVP status and roadmap](docs/MVP_STATUS.md), [Phase 3 roadmap](docs/saas/PHASE_3_ROADMAP.md), and the [test inventory](docs/TEST_INVENTORY.md) for evidence and limitations.

## Capabilities

- Camera configuration, ownership, status, and stream lifecycle management.
- RTSP ingest through a Rust agent that owns FFmpeg pipelines, with readiness checks, bounded concurrency, and recovery reconciliation.
- HLS delivery through MediaMTX and an authenticated Stream Service proxy.
- OIDC sign-in with Keycloak, application-managed tenant memberships, role checks, and tenant-scoped Camera/Stream/Broadcast access in Streaming mode.
- PUBLIC and PRIVATE Broadcast policies. PRIVATE playback requires a current authorized tenant member; short-lived grants are checked during media requests.
- Upstream Camera credentials are encrypted by Camera Service; scoped MediaMTX publish/read credentials are encrypted and lifecycle-managed by Stream Service. Their separate encryption keys must be preserved and recovered independently. Rotation and revocation procedures are documented and acceptance-tested in isolated environments.
- Kafka-based lifecycle, recording, and analytics events; WebSocket/STOMP updates to the browser.
- Recording and archive management, S3-compatible export, inference jobs, and event review in the Surveillance profile. These capabilities remain outside the current tenant-qualified Streaming MVP.

## Architecture at a glance

```mermaid
flowchart LR
    Browser["Vue web applications"] --> Gateway["Camera Gateway"]
    Browser -->|"OIDC Authorization Code + PKCE"| IdP["Keycloak"]
    Gateway --> Identity["Identity Service"]
    Gateway --> Camera["Camera Service"]
    Gateway --> Stream["Stream Service and Broadcast API"]
    Gateway --> WebSocket["WebSocket Service"]
    Identity --> PG[("PostgreSQL")]
    Camera --> PG
    Stream --> PG
    Camera <--> Kafka[("Kafka")]
    Stream <--> Kafka
    WebSocket --> Kafka
    Stream -->|"authenticated control / media auth"| Media["MediaMTX"]
    Stream -->|"pipeline commands and reconciliation"| Agent["Rust Ingest Agent"]
    Agent -->|"FFmpeg RTSP publish"| Media
    CameraSource["Camera RTSP source"] -->|"RTSP pull"| Agent
    Media -->|"HLS through Stream and Gateway"| Browser
    CameraSource -->|"independent RTSP pull"| Recording["Recording Service · Surveillance profile"]
    Recording --> Archive["Local archive / S3-compatible storage"]
    Analytics["Analytics Service + Python worker"] <--> Kafka
    Analytics --> Archive
```

The diagram shows shared platform relationships; not every service runs in every Compose profile. The Streaming profile focuses on tenant administration and live Broadcast playback. The Surveillance profile also includes recording and analytics components. See [architecture overview](docs/ARCHITECTURE_OVERVIEW.md) for service boundaries and data flows.

## Components and technology

| Component | Responsibility | Main technologies |
|---|---|---|
| `frontend/` | Camera operations, event views, Streaming tenant/Broadcast UI, and player | Vue 3, TypeScript, Vite, Pinia, hls.js, STOMP |
| `gateway/camera-gateway/` | REST routing, playback proxy boundary, OIDC resource-server policy, WebSocket routing | Java 21, Spring Boot, Spring Cloud Gateway |
| `services/identity-service/` | Tenant, user membership, roles, organization and invitation APIs | Java 21, Spring Security, OIDC/JWT, PostgreSQL |
| `services/camera-service/` | Camera metadata, ownership, connection configuration, and status | Java 21, Spring Boot, PostgreSQL, Kafka |
| `services/stream-service/` | Stream lifecycle, Broadcast policy, viewer sessions/grants, media credential management and HLS proxy | Java 21, Spring Boot, PostgreSQL, Kafka, Redis client |
| `agents/video-ingest-agent/` | Authenticated pipeline API, FFmpeg process ownership, RTSP checks and recovery | Rust, Tokio, Axum, FFmpeg/ffprobe |
| MediaMTX | Private RTSP publish/read paths and HLS origin | MediaMTX |
| `services/websocket-service/` | Kafka event fanout to tenant-authorized browser subscriptions | Java 21, Spring WebSocket/STOMP |
| `services/recording-service/` | Independent RTSP recording, segmented files, archive catalog and export | Java 21, FFmpeg, PostgreSQL, S3-compatible API |
| `services/analytics-service/`, `workers/inference-worker/` | Job coordination, model inference, tracking and event generation | Java, Python, PyTorch, OpenCV, YOLO tooling, Kafka |
| `services/search-service/` | Camera search/indexing integration | Java, OpenSearch |

Infrastructure includes PostgreSQL/Flyway, Kafka in KRaft mode, Keycloak, Redis for distributed playback rate limits, and optional Prometheus/Alertmanager monitoring. Component versions and profiles are defined in the maintained Compose files; see [deployment modes](docs/deployment-modes.md).

## Video ingest and playback

For live Streaming, Camera configuration is fetched through an internal workload-authenticated API. Stream Service records desired consumers and controls a single active manager. The Rust agent starts FFmpeg, pulls the Camera source over RTSP, and publishes a tenant/Camera-scoped path to MediaMTX. Stream Service verifies readiness and proxies authorized HLS playlists, segments, and keys through the Gateway. Kafka carries control/status events; video bytes do not flow through Kafka.

Recording is a separate Surveillance path: Recording Service opens its own RTSP connection and FFmpeg process, writes segmented MKV files and catalog metadata, and can export to S3-compatible storage. The ingest agent does not feed the recording path. Analytics can process live sources or stored recordings via the Python worker; availability depends on the selected profile, model assets, and configured storage.

## Multi-tenancy and security

Streaming browser authentication uses OIDC Authorization Code with PKCE. Application membership, not IdP groups or a caller-provided tenant identifier, determines tenant access. Tenant selectors are validated against the authenticated user’s current membership. Camera, Stream, and Broadcast operations apply tenant ownership and role checks. Internal workload calls use signed service tokens; the ingest agent has a separate bearer identity.

PRIVATE playback requires current membership and permission; PUBLIC playback is anonymous only when explicitly enabled. Playback grants are short-lived and separate from OIDC credentials and MediaMTX credentials. Camera source credentials and scoped MediaMTX credential records are encrypted by their owning services using separate preserved keys; scoped credential rotation requires a coordinated maintenance/reconnect window. Sensitive access query parameters are redacted in the supported edge configuration.

The development Surveillance mode retains legacy trusted-network behavior. Neither that mode nor the current physical staging deployment is approved for unrestricted public exposure. Production TLS/DNS, actual host firewall/source boundaries, production secret provisioning, off-host backup delivery and recovery, and capacity qualification remain open. This repository does not claim a security certification.

## Deployment and quick start

The maintained configurations are:

- `docker-compose.demo.yml` — Surveillance-compatible development/demo profile. It uses an externally configured PostgreSQL database and is intended for a controlled environment.
- `docker-compose.streaming.yml` — isolated Streaming development profile with PostgreSQL, Keycloak, Kafka, Redis, MediaMTX and application services.
- `docker-compose.streaming.production.yml` — opt-in single-host production overlay with digest-pinned images, scoped MediaMTX auth, authenticated infrastructure, private monitoring, and production secret validation.
- `docker-compose.streaming.local.yml` — bounded loopback overlay for local release/rehearsal workflows.

The root `docker-compose.yml` is a legacy development configuration; do not use it as the current deployment baseline.

For a Surveillance-compatible developer setup, prepare `.env` with values appropriate to the selected services and an initialized PostgreSQL schema, then validate before startup:

```bash
cp .env.example .env
docker compose -p surveillance-demo -f docker-compose.demo.yml config -q
```

After confirming that the configured PostgreSQL database and schema are disposable development data, start the live-video and recording services plus the local RTSP fixture:

```bash
docker compose -p surveillance-demo -f docker-compose.demo.yml up -d --build \
  kafka mediamtx rtsp-test-publisher video-ingest-agent camera-service \
  stream-service recording-service websocket-service camera-gateway
```

The Gateway defaults to `http://localhost:8080`. To run the Vue development server in another terminal, configure `frontend/.env.local` with the local Gateway and WebSocket URLs, then run `cd frontend && npm ci && npm run dev`; open the Vite URL shown in the terminal. This demo profile preserves legacy trusted-network behavior and must remain on a controlled local network. Follow [deployment modes](docs/deployment-modes.md) for DB prerequisites, optional analytics/inference profiles, ports and operational cautions. For Streaming, use the isolated local release workflow and protected synthetic credentials; do not reuse Surveillance data or secrets. A fresh Keycloak development realm has no seeded user. Detailed procedures:

- [Local release build and verification](docs/LOCAL_RELEASE_PROCEDURE.md)
- [Isolated deployment rehearsal](docs/LOCAL_DEPLOYMENT_REHEARSAL.md)
- [Physical host deployment and offline image transfer](docs/REMOTE_HOST_DEPLOYMENT.md)
- [Release, upgrade, and rollback automation](docs/saas/phase-3.8/CI_CD_DEPLOYMENT.md)
- [Backup and recovery procedures](docs/saas/phase-3.7/OBSERVABILITY_BACKUP_RECOVERY.md)

Do not run setup commands against a maintained or data-bearing deployment without first confirming the Compose project, environment, volumes, and target host.

## Development

- Java services use the Gradle wrapper and Java 21 toolchain.
- The frontend uses npm scripts in `frontend/package.json`.
- The ingest agent uses Cargo; its local build and test guidance is in [agent README](agents/video-ingest-agent/README.md).
- The inference worker uses Python 3.12; setup is in [worker README](workers/inference-worker/README.md).
- Read [test inventory](docs/TEST_INVENTORY.md) and the relevant phase report before choosing a narrow check. Avoid broad regression, integration, or load tests unless explicitly planned and isolated.

## Current limitations

- The 10-Camera / 10–20-viewer demonstration is a target, not a physical-host capacity qualification. The short synthetic 10/25 run is not a production guarantee.
- Continuous playback interruption during the physical-host upgrade/rollback has not been measured. Kafka ACL provisioning caused temporary health-check delays and should be optimized before repeated operator deployments.
- Physical-host backup restoration, production-sized recovery, off-host backup delivery, and measured RTO remain open.
- Real production DNS/TLS, firewall boundaries, secret provisioning, and deployment-specific bitrate/segment sizing are not configured.
- Recording, analytics and search are not included in the current isolated Streaming release and lack completed tenant-scope qualification for public multi-tenant use.
- GPU inference requires compatible host hardware/runtime and configured model assets; GPU passthrough is not automatic.

## Detailed documentation

- [Architecture overview](docs/ARCHITECTURE_OVERVIEW.md)
- [MVP readiness and roadmap](docs/MVP_STATUS.md)
- [Phase 3 roadmap and acceptance evidence](docs/saas/PHASE_3_ROADMAP.md)
- [OIDC and identity architecture](docs/saas/IDENTITY_ARCHITECTURE.md)
- [Security boundary history and evidence](docs/saas/SECURITY_BOUNDARIES.md)
- [Broadcast playback architecture](docs/broadcast-mvp-architecture.md)
- [API notes](docs/api.md)
- [Phase 3.4 acceptance and media credential operations](docs/saas/phase-3.4/README.md)
- [Production secrets, Kafka and Redis](docs/saas/phase-3.7/PRODUCTION_SECRETS_KAFKA_REDIS.md)
- [Release acceptance](docs/saas/phase-3.7/RELEASE_ACCEPTANCE.md)
- [Test inventory](docs/TEST_INVENTORY.md)
