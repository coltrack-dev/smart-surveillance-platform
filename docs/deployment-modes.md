# Deployment modes

Choose a deployment assembly explicitly. Both modes use the shared Camera, Stream, Gateway, ingest-agent, Kafka and MediaMTX implementation, but they have different identity, data and exposure boundaries. Never reuse databases, secrets, volumes or Compose project names between them.

## Supported Compose files

| File | Purpose | Status |
|---|---|---|
| `docker-compose.demo.yml` | Surveillance-compatible development/demo system, including recording and optional analytics/inference. PostgreSQL is externally configured. | Maintained compatibility baseline; controlled network only. |
| `docker-compose.streaming.yml` | OIDC-enabled Streaming development profile with dedicated app and Keycloak PostgreSQL, Kafka, Redis, MediaMTX, agent, Java services and player. | Maintained functional profile; defaults are development-oriented and loopback-bound. |
| `docker-compose.streaming.local.yml` | Resource-capped loopback overlay for local release/rehearsal. | Use only with its protected config and unique project/state paths. |
| `docker-compose.streaming.production.yml` | Opt-in single-host profile: immutable image refs, production Keycloak mode, TLS edge integration, scoped MediaMTX HTTP auth, authenticated Kafka/Redis, and optional private monitoring. | Configuration prepared and locally qualified; real host-specific deployment gates remain. |
| root `docker-compose.yml` | Earlier development stack. | Legacy; not an architecture or deployment baseline. |

The production overlay is Compose-based and single-host. It does not provide HA, automated failover, or public deployment authorization. The physical staging project `phase38c-imac18-2` runs `v3.8.0-local.3` with loopback bindings; operator browser access uses SSH port forwarding.

## Surveillance development/demo

This assembly preserves the established Surveillance behavior. It includes the Video Ingest Agent and MediaMTX live path, Recording Service, WebSocket Service and Camera Gateway. Analytics Service and the Python inference worker are opt-in profiles. The PostgreSQL service is not provisioned in this file: configure a dedicated development database before starting services that require it. MediaMTX and legacy management surfaces are not intended for untrusted or public networks.

Validate configuration before starting:

```sh
cp .env.example .env
docker compose -p surveillance-demo -f docker-compose.demo.yml config -q
```

After setting the required local values and confirming the selected database and ports, start only the needed services. For optional components, inspect profile declarations in `docker-compose.demo.yml`; the names are `container-analytics` and `inference`. Do not use a project name that matches an existing deployment.

## Streaming development

Streaming uses separate `streaming-*` data volumes and a dedicated Keycloak database. The development realm import contains no seeded user credentials. Gateway, player and Keycloak development HTTP bindings default to loopback; internal services, Redis, Kafka, MediaMTX and database ports are not host-published. OIDC uses Authorization Code + PKCE; tenant membership and role decisions are application-owned.

Create unique local credentials in a protected environment file, preserve the media credential encryption key between deployments, and set issuer, redirect and player origins consistently. Validate secret/configuration prerequisites before startup. Use [`LOCAL_DEPLOYMENT_REHEARSAL.md`](LOCAL_DEPLOYMENT_REHEARSAL.md) for an isolated release rehearsal rather than hand-starting the physical staging or other data-bearing project.

## Single-host local release and physical deployment

The local release builder creates seven Streaming application images sequentially and records release version, source commit, image tags and Docker image IDs. The manifest does not require registry RepoDigests. The physical-host flow exports application and pinned infrastructure images, verifies SHA-256 inventory, transfers/imports them over SSH, then deploys with Ansible and image pulls disabled.

- [Local release procedure](LOCAL_RELEASE_PROCEDURE.md)
- [Local deployment rehearsal](LOCAL_DEPLOYMENT_REHEARSAL.md)
- [Physical-host deployment and operations](REMOTE_HOST_DEPLOYMENT.md)
- [Release/upgrade/rollback automation](saas/phase-3.8/CI_CD_DEPLOYMENT.md)
- [Investor MVP status](MVP_STATUS.md)

Production configuration requires external secrets, certificates and host-specific values. The actual iMac uses independent staging identities and is not a production tenant host. Do not widen loopback bindings or alter host firewall/DNS as part of local development.

## Data, migration and recovery rules

- Streaming application data and Keycloak identity state use separate PostgreSQL databases and named volumes. Surveillance uses its own configured database and volumes.
- PostgreSQL image upgrades are data migrations; changing a tag is not sufficient for a major-version transition.
- Application image rollback does not reverse Flyway migrations. The Ansible deployment requires migration compatibility acknowledgement and a protected pre-deployment backup.
- Never remove volumes or run broad Docker cleanup to resolve a deployment failure. Confirm project, volume ownership, backup and release journal first.
- The physical-host pre-upgrade archive passed encrypted integrity validation, but physical-host database restore is deferred. Production off-host backup delivery and production-sized recovery remain open gates.

## Network and security boundary

Surveillance demo is a compatibility/development profile and is not approved for public ingress. Streaming exposes only intended entry services; MediaMTX, callbacks, databases, Kafka, Redis, service management and metrics remain private. PUBLIC Broadcast access is anonymous only for enabled PUBLIC resources. PRIVATE access requires a current authorized tenant member and short-lived playback grant.

Use the exact route allowlist and trusted-proxy settings in the production Nginx template and production overlay. Real DNS/TLS, firewall/source restrictions, secret provisioning, edge acceptance on the actual host, off-host backups, monitoring installation and capacity qualification must pass for the target deployment before public access.
