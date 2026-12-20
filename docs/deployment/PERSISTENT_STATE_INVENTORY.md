# Persistent State Inventory

## Scope and method

This inventory describes source and deployment state for the streaming deployment, with the isolated phase44c4d-upg2-20261219 Compose project used as a read-only runtime cross-check. No volume contents were read. Docker inspection confirmed four volumes for that project: `phase44c4d-upg2-20261219_streaming-db-data`, `phase44c4d-upg2-20261219_streaming-keycloak-db-data`, `phase44c4d-upg2-20261219_streaming-kafka-data`, and `phase44c4d-upg2-20261219_streaming-hls-data`. Prometheus and Grafana were not enabled and had no project volumes in that runtime. Production/monitoring Compose definitions additionally declare Prometheus, Alertmanager and Grafana volumes.

The accepted deployment baseline remains unchanged. Runtime inspection proves the declared resources existed; schema and ownership classifications below come from source, migrations and deployment configuration.

## Inventory

| Component / state | Classification | Must survive? | Notes and dependencies |
|---|---|---:|---|
| PostgreSQL streaming database: Identity schema | Authoritative user data and application configuration | Yes | Organizations/tenants, user UUIDs, OIDC issuer+subject mappings, memberships, roles, invitations, quotas. Membership and invitation rows reference tenant/user IDs; owner constraints apply. |
| PostgreSQL streaming database: Camera schema | Authoritative user data and application configuration | Yes | Camera UUID, tenant UUID, location/category references, number/name, RTSP template/format, processing mode, autoStart, tombstones and idempotency records. Keep IDs and foreign-key relationships. Current status/heartbeat fields are staleable runtime observations. |
| PostgreSQL streaming database: Stream schema | Authoritative application configuration and security-sensitive data | Yes, selectively | Broadcast UUID, stable public ID, Camera UUID, tenant UUID, enabled/visibility/ownership/playback version, plus active credential-generation records. Keep IDs and relationships. Revoke short-lived viewer sessions and reconstruct leases rather than importing stale sessions. |
| Encrypted Camera credentials | Security-sensitive data | Yes | Camera credentials are encrypted using AES-GCM with CAMERA_CREDENTIALS_KEY; the same 32-byte key is required for direct recovery. Alternatively decrypt and re-encrypt in a controlled tool. |
| Stream media credential records | Security-sensitive data | Yes | Credential UUID, Camera UUID, tenant UUID, action, generation, status, nonce and ciphertext are authenticated together. STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY is required to recover them. Preserve exact linked IDs and key version or explicitly re-encrypt. |
| Keycloak PostgreSQL database | Authoritative identity and security data | Yes, or explicitly remap | Live realm/client configuration, password hashes, MFA, roles/groups, user state and possibly offline tokens. Static realm JSON is bootstrap input and may be stale. OIDC issuer + subject must continue matching Identity rows; email matching is not a safe substitute. |
| Kafka journal and offsets | Recoverable application state / transient event transport | No, subject to gates | Contains lifecycle, status, analytics, recording and websocket notifications/commands and DLT copies. Some messages may be unprocessed business operations, so inspect and reconcile them before retiring the old journal. It is not a canonical database. |
| Redis playback rate limiter | Transient runtime state | No | Configured without persistence (save disabled, append-only disabled). Empty Redis resets counters and grants each key a fresh rate-limit window. |
| MediaMTX paths/sessions | Transient runtime state | No | Config is a read-only bind mount; active paths, publishers, readers and HLS state are rebuilt when Agent pipelines reconnect. No durable path registry was found. |
| Video Ingest Agent pipeline state | Transient runtime state | No | In-memory pipeline state; configured AGENT_DATA_DIR=/data, but streaming Compose does not persist the Agent's /data. Must be recreated only after old workers are fenced. |
| Stream Service HLS output (/data/hls) | Recoverable application state / transient runtime state | No | Compose persists it in streaming-hls-data; generated rolling output, not the recording archive or authority. New installation should start with a separate empty volume. |
| Recording catalog and sessions | Authoritative application data, historical/optional | Preserve if Recording is in use | recording_sessions, recording_objects, reconciliation and cleanup records preserve catalog, retention/deletion and S3 key state. These records depend on Camera/Tenant identities. |
| Recording media objects in S3/object storage | Authoritative user content, optional by feature | Preserve if Recording is in use | A PostgreSQL dump does not contain object bytes. Copy/verify objects and preserve keys, metadata and retention semantics before importing the catalog. |
| Analytics events | Historical/optional application data | Policy decision | Accepted events persist in PostgreSQL. Event IDs are deduplicated with saveIfAbsent; rows may refer to Camera/recording IDs. Historical rows can be retained separately or imported when audit/reporting requires it. |
| Analytics jobs | Application state / pending business operations | Reconcile; do not blindly replay | REQUESTED/RUNNING/RETRYING/STOP_REQUESTED rows can describe work in flight and may carry source configuration. Mark interrupted jobs explicitly and decide which to resume after validating tenant ownership and inputs. |
| Analytics worker rows | Recoverable application state | No | Heartbeat inventory with last-seen host/platform/GPU and active-job counts. Recreated by worker heartbeat. |
| Gateway Admin installations.state | Authoritative security configuration | Yes, or controlled re-enrollment | Maps installation UUID to tenant UUIDs and authorized Agent certificate fingerprints. Protected host-side file (mode 0600). Must agree with certificate SAN and tenant route policy. |
| Gateway/Agent CA and TLS private keys/certificates | Security-sensitive data | Yes, or rotate/reissue as a coordinated action | Host-mounted secrets, not Compose named volumes. Preserve protected key material for continuity, or issue new identities and update trust/registry together. Never copy or rotate casually. |
| Gateway and Agent rendered configuration | Authoritative application/security configuration | Yes/re-render | Includes installation identity, Gateway endpoint, upstream route, CA and certificate paths. Regenerate from reviewed inputs and ensure IDs, tenant mappings and certificate SAN agree. |
| Prometheus TSDB | Historical/optional data | Optional | Historical metrics. Monitoring Compose has its own data volume; not an application authority. Retain separately only when history is needed. |
| Grafana database | Historical/optional configuration | Optional | Users, preferences and UI state may be stored here; provisioned dashboards/data sources are rebuildable from deployment files. Preserve separately if operational accounts/history are required. |
| Alertmanager state | Recoverable/optional operational state | Optional | Silences and notification state may be transiently valuable; production Compose defines a separate volume. Monitoring config is source controlled. |
| Deployment manifests, certificates, secrets and release artifacts | Authoritative operational configuration / security-sensitive | Yes, under controlled secret handling | Independently verify release artifacts, retain manifest/checksum/provenance and securely provision environment secrets. Never include raw secret values in ordinary export archives. |
| WebSocket connections and viewer sessions | Transient runtime state / security-sensitive | No | Recreate sockets and issue new viewer credentials after cutover. Existing viewer-session hashes are short-lived and must be expired/revoked. |

## Identity and encryption dependency graph

```text
Keycloak (issuer, subject) --> identity.users (user UUID)
                                      |
                                      +--> tenant_memberships --> tenant UUID
                                                                    |
Camera UUID --> tenant UUID -----------------------------------------+
    |
    +--> Broadcast (broadcast UUID, public ID, tenant UUID)
    +--> media_credentials (Camera, tenant, action, generation)
    +--> analytics/recording rows and object keys
    +--> camera_credentials ciphertext
          +--> CAMERA_CREDENTIALS_KEY
media_credentials ciphertext + AAD (credentialId:Camera:tenant:...)
          +--> STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY
```

An import that changes tenant, Camera, broadcast, user or media-credential IDs can detach ownership, permissions or cryptographic AAD. Stable IDs are the default migration rule. Any remapping requires a complete, validated reference map and explicit decrypt/re-encrypt handling.

## Source and configuration references

- docker-compose.streaming.yml, docker-compose.streaming.production.yml, docker-compose.streaming.monitoring.yml, docker-compose.imac-monitoring.yml
- docker/streaming-db-init.sql, services/*/src/main/resources/db/migration/
- services/camera-service/src/main/java/com/coltrack/cameraservice/security/CameraCredentialsCipher.java
- services/stream-service/src/main/java/com/coltrack/streamservice/security/MediaCredentialCrypto.java
- services/recording-service/src/main/resources/db/migration/, services/analytics-service/src/main/resources/db/migration/
- gateways/gateway-admin/src/lib.rs, deploy/external-gateway/compose.yml, deploy/customer-gateway/agent.compose.yml
- docs/saas/phase-3.4/KAFKA_EVENT_INVENTORY.md

## Classification decision

Migration must preserve PostgreSQL authoritative entities, Keycloak identity continuity, application encryption keys or a reviewed re-encryption path, required Gateway/Agent trust state, and recording objects/catalog when used. Kafka history, HLS cache, MediaMTX sessions, Agent processes, Redis counters, WebSocket sessions and worker heartbeats are not migration authorities; they require replay avoidance and state reconciliation rather than copying.
