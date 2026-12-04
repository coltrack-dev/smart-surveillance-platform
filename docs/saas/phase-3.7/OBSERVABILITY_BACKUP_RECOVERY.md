# Phase 3.7E — Monitoring, backup and operational recovery

## Private monitoring profile

The production overlay has an opt-in `monitoring` profile. Exporter and monitoring image release tags are pinned in the overlay. The exact RepoDigests of the pulled images are recorded in `acceptance-evidence/phase37e-20261203/evidence.jsonl`; digest-only references could not be used by Compose when creating these isolated containers. Lock those digests in the production image inventory and revalidate on promotion. Prometheus persists metrics in a Compose-project-scoped volume with 30-day and 4-GiB retention caps; the UI binds only to `127.0.0.1:9090` (or the configured loopback port), requires a private `web.config.file` with bcrypt basic-auth credentials, and has no TLS-edge route. Alertmanager is private, stores notification state in its own project volume, and reads a mode-0600 receiver configuration supplied outside the repository.

Start only after preparing the production host, secret files and production Keycloak realm. Prometheus health checks need the same operator password as the bcrypt entry, supplied separately as a protected file; the secret validator checks its format and presence, so operators must keep it synchronized when rotating the web-auth hash.

```sh
docker compose --project-name streaming-production \
  --env-file /etc/smart-surveillance/streaming-production.env \
  -f docker-compose.streaming.yml -f docker-compose.streaming.production.yml \
  --profile monitoring up -d prometheus alertmanager kafka-exporter \
  streaming-postgres-exporter keycloak-postgres-exporter redis-exporter \
  blackbox-exporter node-exporter
```

Create a confidential Keycloak client `streaming-prometheus` with service accounts/client-credentials enabled, exact internal token URL, no browser redirects, and a `streaming-api` audience mapper. Its client secret is mounted into Prometheus from a root/deployment-owned mode-0600 file. The Prometheus scrape uses OAuth client credentials to query the OIDC-protected Gateway and Stream Service actuator endpoints. Store the Agent's existing bearer token in a second mode-0600 file for the protected Agent `/metrics` endpoint. The production secret validator confirms that file matches `VIDEO_INGEST_AGENT_TOKEN`. Rotate the monitoring client secret and Agent token using the same coordinated procedure as their source credentials. Prometheus emits only metric samples; do not add viewer IDs, user subjects, Camera IDs or credentials as labels.

Production enables MediaMTX's private `:9998/metrics` endpoint. Prometheus scrapes OAuth-protected Gateway/Stream metrics, bearer-protected Agent metrics, MediaMTX, Kafka consumer lag and DLT offsets, both PostgreSQL databases, Redis, host CPU/memory/filesystem, and Keycloak `/health/ready` through the private blackbox exporter. Kafka uses a dedicated SASL principal with Describe on monitored topics/groups only; PostgreSQL exporters use dedicated `pg_monitor` roles; Redis uses a dedicated ACL principal and a scoped limiter default user. Exporters have no published ports. Node Exporter runs as `nobody` with all capabilities dropped and the host root mounted read-only for host metrics; it cannot access the host Docker socket. Prometheus has no Docker socket/API mount. Thresholds are initial operator-tunable values, not established SLOs.

Provisioning requirements: apply `scripts/streaming-kafka-provision.sh` to add monitoring ACLs; on existing database volumes run the two `docker/*-db-monitor-role.sql` scripts once as database administrators; create protected monitor password files matching protected environment values; and generate the Redis ACL plus exporter URI-password JSON with `scripts/generate-streaming-redis-acl.py ENV_FILE ACL_FILE EXPORTER_PASSWORDS_JSON`. The latter is a credential-bearing file and must remain outside the repository in a protected directory. Store the Prometheus bcrypt web config and Alertmanager receiver config outside the repository with mode 0600. Never route monitoring endpoints through the public edge. Choose explicit application/media-auth Docker subnets that do not overlap host, VPN or other Compose routes; the production overlay requires them to avoid relying on an exhausted daemon default pool.

### Container restart metrics

The production profile uses the Node Exporter textfile collector. Install `scripts/streaming-container-restart-metrics.sh` as `/usr/local/libexec/streaming-container-restart-metrics.sh`, install the supplied systemd service/timer under `/etc/systemd/system`, and create `/var/lib/smart-surveillance/node-exporter-textfile` as root-owned mode `0755`. Set `STREAMING_NODE_EXPORTER_TEXTFILE_DIRECTORY` to that directory in the protected production env file. Then run `systemctl daemon-reload` and enable `streaming-container-restarts.timer`. The oneshot scans only the Compose project `streaming-production`, reads service labels and Docker restart counts, and atomically writes a mode-0644 textfile. Node Exporter mounts the directory read-only. Prometheus receives metrics only; it has no Docker socket/API mount.

The host oneshot requires Docker access and therefore runs as root. Keep the script and units root-owned and non-writable by service users. The script does not execute container-provided values; it filters on the fixed project label and emits bounded service labels. This remains a trusted host integration: anyone able to change the script/unit or use the Docker socket already has host-level authority. `StreamingContainerRestart` fires on a counter increase; stale and missing-scan alerts catch an absent timer or failed scan. A manual collector run verified the textfile scrape and restart alert. The production host timer still must be installed and enabled.

### Health semantics

- **Liveness** answers whether the process can continue. Restart only for a process exit or a documented liveness failure; Docker does not automatically restart a container merely because its health status is `unhealthy`.
- **Readiness** reports whether an instance should receive work. Production Compose probes Spring `/actuator/health/readiness`; transient database/Kafka/Redis outages do not become process liveness failures.
- Focused live acceptance confirmed Gateway, Stream and WebSocket liveness/readiness responses. Camera Service returned 401 for both configured status probes despite the source permit rules and filtered security test; keep this runtime mismatch open and do not weaken API or metrics protection to mask it.
- PostgreSQL uses the image-provided `pg_isready`; Redis uses `redis-cli`; Kafka's production check authenticates and calls the broker API. Spring and Agent images install `curl`, used by their HTTP readiness checks. Keycloak's health feature is enabled and readiness is checked privately by blackbox exporter at `:9000/health/ready`. MediaMTX availability is observed through private metrics scraping.
- Compose startup dependencies gate Kafka consumers on broker health; they do not provide ongoing dependency recovery. Applications retain their own reconnect/retry behavior. Do not add `restart: always` on dependency health transitions.

## Alert triage runbooks

1. **Scrape unavailable:** compare Compose health and restart counts, then inspect only the affected service logs. For Gateway/Stream scrape failures, verify Keycloak discovery/token endpoint and monitoring client audience/secret. Never make actuator endpoints public to repair a scrape.
2. **Gateway latency or 5xx:** check Stream Service, PostgreSQL and Redis health, HLS upstream timeouts/saturation, and recent deployment/config changes. Keep auth and rate limiting enabled; roll back only the implicated change.
3. **Admission/rate-limit increase:** inspect bounded policy/outcome metrics and privacy-safe audit events; compare active viewer quota and Redis availability. Do not log viewer identity or token-bearing URLs.
4. **Agent failures:** inspect authorized pipeline status and sanitized logs, then isolate Camera reachability, FFmpeg progress and MediaMTX auth/path health. Restart only the affected Camera pipeline after recording the recovery point.
5. **Kafka DLT/lag, Redis memory, database or host resource alerts:** inspect the matching private exporter and follow the D and 3.4F.2 procedures. A scrape-down alert means metrics may be stale; use direct private diagnostics. Keep DLT records and the replay audit journal. For container restart alerts, compare the service label with Compose state and inspect only that service's logs.

Provisional pilot objectives pending approval and measurements: Gateway playback API monthly availability 99.5%; session admission/renewal p95 below 500 ms; playback API 5xx below 1%; HLS upstream timeout ratio below 0.1%; Agent output-ready success at least 99%; Kafka consumer lag below 60 seconds during steady state; PostgreSQL/Redis healthy; host CPU below 70% and memory below 80% over 15 minutes; disk warning at 75% and critical at 85%. These are planning thresholds, not measured guarantees. Define paging hours, maintenance windows, error-budget policy and notification destination with the operator before production launch.

## Encrypted backup and recovery

Planning objectives are **RPO 24 hours** and **RTO 2–4 hours**, subject to operator approval and a measured full restore. At least daily, create encrypted logical backups and retain them in encrypted off-host storage. Keep 7 daily, 5 weekly and 12 monthly generations as a starting retention proposal; confirm legal/tenant retention before adoption. Restrict access and record restore/key access. A second recovery path must be independent of the production host and its Docker volumes.

Prerequisites:

- Use a protected environment file that passes `scripts/validate-streaming-production-secrets.py` and a GPG recipient key controlled outside the host. Keep a separately protected, tested recovery copy of the recipient private key/passphrase; losing it makes every archive unreadable. The resulting archive includes that secret file and encryption keys, so treat it as a credential vault.
- Set `BACKUP_ENV_FILE`, `BACKUP_DESTINATION` to a mounted encrypted off-host target, `BACKUP_GPG_RECIPIENT` to the recipient fingerprint, and paths for `KEYCLOAK_REALM_IMPORT_FILE`, `STREAMING_DLT_AUDIT_FILE`, `STREAMING_DLT_OPERATORS_FILE`, `STREAMING_AGENT_METRICS_TOKEN_FILE`, `STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE`, `NGINX_TLS_DIRECTORY` and `STREAMING_NGINX_CONFIG_FILE`. Precreate a protected, persistent DLT journal and operator allowlist before enabling production replay.
- Ensure `pg_restore`, `gpg`, Docker Compose and the verified production project are available. Do not enable shell tracing.

Run from the repository root:

```sh
BACKUP_ENV_FILE=/etc/smart-surveillance/streaming-production.env \
BACKUP_DESTINATION=/mnt/offhost-encrypted/streaming \
BACKUP_GPG_RECIPIENT=RECIPIENT_FINGERPRINT \
STREAMING_AGENT_METRICS_TOKEN_FILE=/etc/smart-surveillance/agent-metrics-token \
STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE=/etc/smart-surveillance/prometheus-client-secret \
STREAMING_POSTGRES_MONITOR_PASSWORD_FILE=/etc/smart-surveillance/streaming-postgres-monitor-password \
STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE=/etc/smart-surveillance/keycloak-postgres-monitor-password \
STREAMING_REDIS_MONITOR_PASSWORD_FILE=/etc/smart-surveillance/redis-monitor-password \
STREAMING_KAFKA_MONITOR_PASSWORD_FILE=/etc/smart-surveillance/kafka-monitor-password \
STREAMING_PROMETHEUS_WEB_CONFIG_FILE=/etc/smart-surveillance/prometheus-web.yml \
STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE=/etc/smart-surveillance/prometheus-health-password \
STREAMING_ALERTMANAGER_CONFIG_FILE=/etc/smart-surveillance/alertmanager.yml \
STREAMING_REDIS_ACL_FILE=/etc/smart-surveillance/redis-users.acl \
STREAMING_REDIS_EXPORTER_PASSWORDS_FILE=/etc/smart-surveillance/redis-exporter-passwords.json \
KEYCLOAK_REALM_IMPORT_FILE=/etc/smart-surveillance/realm-streaming.json \
NGINX_TLS_DIRECTORY=/etc/nginx/tls/streaming \
STREAMING_NGINX_CONFIG_FILE=/etc/nginx/conf.d/streaming-edge.conf \
STREAMING_DLT_AUDIT_FILE=/var/lib/smart-surveillance/dlt-replay-audit.jsonl \
STREAMING_DLT_OPERATORS_FILE=/etc/smart-surveillance/dlt-operators.txt \
scripts/backup-streaming-production.sh \
  --project-name streaming-production \
  --env-file /etc/smart-surveillance/streaming-production.env \
  -f docker-compose.streaming.yml -f docker-compose.streaming.production.yml
```

The script uses the Streaming PostgreSQL bootstrap admin and the separate Keycloak database owner to create custom-format logical dumps. It snapshots Kafka topic descriptions, DLT retention, ACLs and consumer-group names, plus environment/configuration, realm, active Nginx/TLS files, monitoring credentials/configs, and the DLT replay journal/allowlist. It does not include Kafka records/offsets or Redis buckets; Redis buckets are intentionally ephemeral. Plaintext staging stays in a mode-0700 temporary directory; only the encrypted file is written to the destination. The script checks both PostgreSQL archive headers, its SHA256 manifest, GPG decryption and tar integrity, sets mode 0600, and removes private staging. It refuses a backup destination with group/other permissions. It is not a WAL/PITR backup.

Kafka recovery policy: topic/ACL/group metadata is not a record backup. For a consistent Kafka recovery point, quiesce producers and consumers, stop the single broker, take a consistent cold snapshot of the complete project Kafka data volume, encrypt and transfer it off-host alongside the logical metadata archive, then restore that volume before starting Kafka. Reapply/verify topics, ACLs and DLT retention before resuming consumers; reconcile group positions and the DLT replay journal before replay. If the cold-volume snapshot and off-host delivery path have not been tested, Kafka record/offset recovery remains unsupported and is a production gate.

The production Compose overlay explicitly sets `KAFKA_LOG_DIRS=/var/lib/kafka/data`; the Kafka image otherwise writes to a temporary container path, outside the declared data volume. Keep this setting when deploying. A local isolated test stopped the broker, copied the named volume, restarted from the copy, and verified synthetic records, committed offsets, ACLs and subsequent processing. This does not validate off-host delivery or a production-sized broker restore.

At least quarterly and after any key/config rotation:

1. Select a retained encrypted archive and verify its GPG signature/recipient and SHA256 manifest. Decrypt only to a new mode-0700 recovery directory on an isolated host. Do not restore over the live project.
2. Restore the Streaming and Keycloak dumps into fresh PostgreSQL databases with matching PostgreSQL major/minor policy, first restoring role/global prerequisites from the protected configuration bundle. Use `pg_restore --exit-on-error`; reject a nonempty target.
3. Verify dump checksums, successful schema/Flyway versions, Camera/Broadcast ownership and enabled state, viewer/lease state, and media credential row count/state. Mount the exact archived media encryption key; verify a synthetic/selected credential can be decrypted by the Stream credential code and that changing the key fails closed. Never print plaintext credentials.
4. Reapply/verify Kafka topics, ACLs and 30-day DLT retention using the D provisioning script; reconcile consumer offsets/replay decisions from broker data and the protected replay audit journal. Restoring only the Kafka metadata snapshot does not recover records or offsets.
5. Restore the Keycloak realm/configuration and verify issuer/client/redirect consistency. Start dependencies in order (PostgreSQL, Keycloak, Kafka provision, Redis, MediaMTX, Agent, services, Gateway, player), then run authorized PUBLIC/PRIVATE playback and scoped MediaMTX callback checks.
6. Record elapsed restore time, dump/checksum result, schema versions, preserved ownership/configuration, credential decryption result, playback recovery and any lost Kafka/Redis state. Delete the recovery database and decrypted staging only after sign-off, using exact isolated resource identifiers.

The proposed 24-hour RPO and 2–4-hour RTO remain qualification targets, not measured guarantees. Production off-host storage, host recovery, Kafka cold-volume backup and restore, and full deployment recovery remain open gates.

## Final local acceptance update (2026-12-04)

Gateway, Stream, Camera and WebSocket images were built with tags containing the SHA-256 fingerprints of their readiness-security source files. Gateway, Stream and WebSocket live status probes returned 200 while their metrics endpoints remained protected (401/403). Camera liveness/readiness still returned 401 in the live container; its focused MockMvc status-probe method passed, so local Phase 3.7E remains **PARTIAL / OPEN** pending resolution of this runtime discrepancy. No API/metrics boundary was relaxed.

The host textfile collector was scraped by the existing private Prometheus instance. A controlled synthetic process failure increased the restart series; `increase(...[15m])` evaluated above zero and `StreamingContainerRestart` reached `firing` after its configured hold period. The host timer files are supplied but not installed/enabled on this machine. Kafka cold-volume recovery passed on a separate synthetic broker using the production data path: two records and committed offset 2 survived a cold snapshot, the topic ACL remained, and a third record advanced the group offset to 3. The actual encrypted backup script archived a nonempty synthetic DLT journal; decrypted recovery matched it byte-for-byte with a valid checksum manifest and mode-0600 archive.

The primary project and cold-recovery volumes were preserved. Production off-host backup delivery, production-sized restore and measured RTO remain deployment gates. Earlier monitoring, alert notification, database restore and encrypted credential restore evidence was reused; their matrices were not repeated.

## Local runtime acceptance update (2026-12-04)

The isolated project `phase37e-ops-20261203` passed authenticated Prometheus access, all ten configured scrapes, presence checks for Kafka lag/DLT, Redis, PostgreSQL, Keycloak and host series, evaluation of the 21 loaded rules, and notification delivery to a receiver bound only to the Docker host-gateway interface. The actual encrypted backup script was exercised against the isolated deployment. Both database dumps passed checksum/catalog checks and were restored into new databases; a second measured restore of both small dumps took 1.601 seconds. The recovered Streaming data retained one synthetic tenant owner, Camera, PRIVATE enabled Broadcast, lease and two encrypted media credentials. Both credentials decrypted and their hashes matched with the archived key. Keycloak recovered 2 realms, 3 users and 16 clients. The DLT journal was empty but restored byte-for-byte; the archive includes Kafka topic/ACL/group listings and 30-day DLT retention configuration.

Operational corrections made from runtime evidence: use the Redis exporter's URI-keyed JSON password-file format, allow its narrowly required Redis client-name command, quote Kafka exporter regex arguments, disable PostgreSQL WAL-directory collection for `pg_monitor`, use authenticated Prometheus liveness probes, correct the Gateway histogram environment variable, and place the backup tar outside its staging directory. Compose and secret validation passed after these changes. Exact synthetic secret scans across 20 project containers found zero matches.

Local Phase 3.7E remains **PARTIAL / OPEN**. The four reused Phase 3.5D app image IDs returned 401/401/401/403 on configured readiness probes, despite successful OAuth/bearer Prometheus scraping. The current status-only source permits and focused tests are newer than those images; no app image rebuild was performed. Per-container restart metrics are also absent because the profile does not grant Docker socket/API access. Production off-host delivery and Kafka cold-volume snapshot recovery remain deployment gates. Preserve the disposable project state and use the evidence records for audit; the measured tiny fixture restore is not an RTO guarantee.

## Final Camera health-probe acceptance (2026-12-04)

The Camera 401 was caused by the absent `spring-boot-starter-actuator`: configured health URLs had no handlers, then the `/error` dispatch was denied by the catch-all security rule. The runtime JAR contained the same Camera security class as source; no stale-image discrepancy was involved. Actuator is now packaged, internal ERROR dispatches are allowed, and the production readiness group uses the available `readinessState,db` contributors. The attempted Kafka contributor was removed after the actual Camera context proved it is not present.

Focused regression: 2 cases passed, 0 failures/skips. Isolated project `phase37e-ops-20261203`: healthy liveness/readiness 200/200; during PostgreSQL outage 200/503; after recovery readiness 200. Unauthenticated `/actuator/prometheus`, `/api/cameras`, and direct `/error` each returned 401. Image, JAR and class fingerprints are recorded in the evidence JSONL. Local Phase 3.7E acceptance is **CLOSED**. Production host timer installation, off-host backup delivery, production-sized recovery and measured RTO remain deployment gates; prior monitoring, backup, restore and Kafka evidence was reused without rerunning those matrices.
