# Phase 3.7D — Production Secrets, Kafka and Redis Security

## Scope and boundary

This procedure is for the opt-in single-host production Streaming profile. Preview and Surveillance Compose defaults remain unchanged. Production uses the existing single Kafka KRaft broker and Redis rate-limit service; it adds no service or cluster. Kafka's client listener is authenticated with separate Camera, Stream, WebSocket, DLT operator and broker-admin principals. KRaft `StandardAuthorizer` enforces default-deny ACLs. The controller listener binds only to broker loopback; the client listener is available only on the private Compose network. Kafka SASL/PLAIN traffic is not TLS-encrypted, so the Docker host and every workload attached to the broker network remain trusted. If that trust boundary changes, add TLS and validate it as a separate deployment gate.

The admin principal is the only Kafka superuser. The three application principals have topic and group ACLs provisioned by [`scripts/streaming-kafka-provision.sh`](../../../scripts/streaming-kafka-provision.sh). The replay operator has DLT read and allowlisted source write only; it still also requires the existing local OS allowlist and protected audit journal. Application ACLs do not permit topic creation or ACL changes.

## Secret file provisioning and validation

Use a root-owned or deployment-user-owned environment file outside the repository, for example `/etc/smart-surveillance/streaming-production.env`. Create it from the deployment secret store with mode `0600` and plain unquoted `NAME=value` entries; never put secret values in Compose YAML, shell history, tickets, evidence, or a committed `.env` file. Use cryptographically random values of at least 32 URL-safe characters for passwords and opaque tokens. Generate the three application encryption/HMAC keys as canonical Base64 encodings of exactly 32 random bytes. Keep every password, token and key unique. The operator and Docker daemon remain trusted: Compose injects these values into container environments, which privileged host/container administrators can inspect.

Required secret inventory includes:

- PostgreSQL bootstrap admin, each distinct application runtime role, each distinct Flyway migration role, and Keycloak database password.
- Keycloak bootstrap admin password and the external realm import/configuration.
- Kafka broker-admin, Camera Service, Stream Service, WebSocket Service and DLT operator passwords.
- Redis password; Ingest Agent token; internal service JWT secret; Camera credential key; scoped MediaMTX credential encryption key; MediaMTX publish/read rollback principals; Broadcast management and playback signing secrets.

Run `python3 scripts/validate-streaming-production-secrets.py /etc/smart-surveillance/streaming-production.env` before any production `docker compose` command. It checks file ownership/mode, duplicate/malformed lines, required variables, URL-safe minimum strength and all canonical 32-byte Base64 keys; diagnostics print variable names only, never values. Compose also requires every production Kafka password and rejects missing configuration at interpolation. Do not use preview defaults or synthetic acceptance credentials in a production file.

Back up the environment file using encrypted, access-controlled, offline backup with a separate recovery copy and logged access. Back up the three application keys together with the encrypted credential/database backup, preserving exact bytes and key version. Verify restoration in an isolated recovery environment. Do not regenerate an encryption key to recover a database encrypted under an earlier key. Rotate by provisioning a new random secret in the protected store, coordinating dependent service restarts, verifying health and authentication, then retiring the old secret after the rollback window. Media credential encryption-key rotation is not part of this procedure; preserve the existing key byte-for-byte.

PostgreSQL runtime and migration usernames/passwords stay distinct. Runtime roles must not receive schema migration privileges. Keep the bootstrap admin secret separate and use it only for database initialization/maintenance.

## Kafka topic and ACL provisioning

Do not run `docker compose up` for the whole stack before topics and ACLs are provisioned. First start only the production Kafka service; wait for the broker to report `Kafka Server started`, then run the provisioning command. Verify its exit status and the effective topic/ACL/retention state before starting any application producers or consumers. The command accepts the same `docker compose` project/file options as Compose, uses the authenticated broker-admin principal inside Kafka, writes its temporary client properties with mode `0600`, and emits no secrets:

```sh
scripts/streaming-kafka-provision.sh \
  --project-name streaming-production \
  --file docker-compose.streaming.yml \
  --file docker-compose.streaming.production.yml
```

The script creates the five existing source topics with three partitions and one replica: `camera.events`, `camera.heartbeat`, `stream.events`, `camera.websocket.events`, `stream.websocket.events`. It creates the four retry DLT topics with matching partition count and explicitly applies `retention.ms=2592000000` (30 days) per DLT. One replica reflects the single-broker topology; it is not HA or a durability guarantee. Review the event inventory before adding/removing topics or services. The production overlay disables auto-creation; the preview base retains its previous auto-create setting. If migrating a broker volume that already contains topics, adding the production default-deny authorizer blocks all non-superuser access until this ACL provisioning finishes.

ACL matrix:

| Principal | Topic permissions | Group permissions |
|---|---|---|
| `camera_service` | Write/Describe: `camera.events`, `camera.heartbeat`, `camera.websocket.events`; Read/Describe: `stream.events`; Write/Describe: `stream.events.DLT` | Read/Describe: `camera-service` |
| `stream_service` | Read/Describe: `camera.events`; Write/Describe: `stream.events`, `stream.websocket.events`, `camera.events.DLT` | Read/Describe: `stream-service` |
| `websocket_service` | Read/Describe: `camera.websocket.events`, `stream.websocket.events`; Write/Describe: their two corresponding DLTs | Read/Describe: `websocket-service-camera`, `websocket-service-stream` |
| `dlt_operator` | Read/Describe: all four DLTs; Write/Describe: the four corresponding source topics | Read/Describe: `streaming-dlt-operator` |
| `streaming_admin` | Bootstrap/provisioning only; sole superuser | Bootstrap/provisioning only |

Each producer receives only the cluster `IdempotentWrite` operation required by Kafka's idempotent producer mode. No application principal receives cluster Create, topic Create/Delete, group-wide access, or ACL administration. Provisioning is idempotent: it creates missing topics and adds the declared ACLs; verify topic partition counts, ACL listings and each DLT retention value after running it. Replay remains a local OS-authorized Gradle task with a protected single-host audit journal; Kafka ACLs are an additional broker boundary, not the replay authorization mechanism.

### Restart and rotation behavior

Kafka data and ACL metadata persist in the existing Kafka data volume. A single-broker restart interrupts producers/consumers; clients reconnect using the existing retry/listener behavior. No broker HA or zero-downtime claim is made. Keep DLT records and consumer offsets during recovery. Re-run the provisioning script after restoring a broker volume, then verify ACLs and retention before starting applications.

Kafka passwords are static broker PLAIN user entries. Rotate one service password by updating the protected env file, restarting the broker to load the new accepted password, and restarting that service with the new client secret in a planned window. For the admin password, coordinate broker JAAS and operator client configuration together; preserve a recoverable, access-controlled prior value until the new admin path is verified. Do not print configs or invoke shell tracing while handling these values.

## Redis rate limiter

Redis remains private and host-unpublished. The existing `requirepass`, authenticated health probe, 128 MiB `maxmemory`, `noeviction`, disabled persistence and application-level Lua `PEXPIRE` are preserved. Every bucket key is bounded by a policy TTL capped at one hour; state is atomic and keyed by bounded policy plus hashed client identity. The Gateway still fails closed with HTTP 503 when Redis errors or misses its existing two-second decision deadline. Redis restart loses in-memory buckets and starts fresh burst buckets after recovery; this temporary refill behavior must be monitored operationally. `noeviction` makes capacity exhaustion reject limiter writes, which fails closed at Gateway.

Rotate the Redis password in a maintenance window: update the protected env file, recreate Redis and Gateway together, verify the authenticated health probe and limiter acceptance, and confirm unauthenticated Redis commands fail. Do not remove Redis data or change the rate-limit decision deadline as part of password rotation. Redis monitoring and alert integration is carried into Phase 3.7E.

For other credentials, rotate the database role password in PostgreSQL and update the corresponding runtime or migrator secret as one planned change; restart only that dependent service and verify connectivity. Rotate Keycloak's database role with Keycloak together. The Keycloak bootstrap admin environment variable only seeds an initial administrator; change an existing admin account through the approved Keycloak admin procedure, then update the protected recovery record. Rotate the Agent API token in both Stream Service and Agent together; expect publisher reconnect. Rotate the shared internal JWT secret across its producers and consumers together. Rotate the Broadcast playback signing key in the Stream Service maintenance window; existing grants will no longer validate and viewers may need fresh admissions. Preserve the separate database runtime/migration roles and do not grant migration permissions to a runtime account.

## Acceptance and limitations

Use a unique project name, fresh project-scoped volumes, synthetic credentials and the already verified Kafka/Redis images. Verify authenticated producer/consumer access, wrong-password failure, topic and group ACL denials, DLT replay principal allow/deny, per-DLT retention, Redis authentication/TTL/limiter recovery, and secret-safe logs. Sanitized Phase 3.7D isolated results are recorded in [`acceptance-evidence/phase37d-20261203/evidence.jsonl`](../../../acceptance-evidence/phase37d-20261203/evidence.jsonl). Do not run these commands against the maintained project.

Kafka metadata and payload transport use SASL/PLAIN over the private single-host Compose network and are not encrypted in transit. Host administrators and attached workloads remain trusted. Production host firewalling, secret-store integration, backup restore, DLT operational alerting, and broader monitoring remain deployment requirements; monitoring/alert integration is Phase 3.7E.
