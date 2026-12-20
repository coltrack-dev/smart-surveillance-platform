# User Data Migration

## Recommendation

Implement a versioned, application-aware export/import workflow for a clean target installation. A logical PostgreSQL dump is a valuable protected recovery artifact and a comparison source, but restoring whole databases and immediately starting the target release couples the migration to old schemas and can trigger incompatible Flyway or Keycloak upgrades. Copying selected tables is not sufficient: identity, encrypted credentials, external recording objects, Gateway trust and runtime reconciliation are outside that shortcut.

No export, import, migration, schema upgrade or credential operation was performed during this source investigation.

## Data that must be preserved

- Tenant, user UUID, membership, role, invitation/quota and authorization records, with stable foreign-key IDs.
- OIDC issuer/subject identity binding and the corresponding live Keycloak user/realm/client state, or a reviewed explicit subject mapping.
- Camera UUIDs, tenant ownership, configuration, category/location relations, `autoStart`, tombstones and idempotency records.
- Broadcast UUIDs, stable public IDs, Camera/tenant links, visibility, enabled/ownership policy and playback version.
- Active Camera credential ciphertext and encryption key, or plaintext-free controlled decrypt/re-encrypt using a reviewed export tool.
- Media credential UUID, Camera/tenant/action/generation/AAD attributes and ciphertext/key, or controlled re-encryption with regenerated valid credential states.
- Required Gateway installation-to-tenant mapping, authorized Agent certificate fingerprints, CA trust, TLS/Agent identities and rendered route configuration; alternatively reissue and re-enroll as a coordinated operation.
- Recording catalog and lifecycle/deletion metadata plus the referenced object-store bytes if Recording is in use.
- Analytics event history when required by audit/reporting. Pending jobs require explicit interruption/resume policy rather than blind replay.
- Application security settings, tenant policy and any non-secret configuration not already managed by the target release.

Viewer sessions, active Kafka offsets, Redis counters, worker heartbeats, WebSocket sessions, active MediaMTX paths and rolling HLS files are not portable user authority; expire/rebuild them.

## Logical database backup/restore versus application export

| Approach | Strengths | Risks / use |
|---|---|---|
| Logical PostgreSQL dump of streaming DB and separate Keycloak DB | Captures schema, data, sequence state, constraints and database-level objects in a consistent logical artifact; useful as encrypted rollback evidence and for rehearsing exact-version restores. | Preserves legacy schema and operational rows wholesale; target Flyway migrations then run against restored history and may not represent a clean target install. Does not contain Kafka, host secrets, S3 bytes or prove semantic consistency. Keycloak may upgrade its schema at startup. Use only in isolated scratch rehearsal until version compatibility is demonstrated. |
| Application-level export/import | Can define a stable versioned contract, retain only required state, validate foreign keys and tenant boundaries, rotate/re-encrypt secrets, omit transient sessions, and produce an import report. | No complete supported exporter/importer currently exists. Needs implementation, authorization, secret-handling, schema mapping, idempotency and recovery semantics before execution. |
| Table-by-table SQL copy | Sometimes useful as a controlled DBA technique after schema analysis. | Not sufficient as the migration design: misses non-DB state, constraints, identity continuity, encrypted credential AAD, sequencing and object-store dependencies. Not approved as a general procedure. |

The proposed export is a signed/versioned manifest plus encrypted payload files. It should include source release/schema identifiers, record counts, stable IDs, reference hashes, encryption-key identifiers (never key values), generated timestamps, artifact digests, feature flags and an explicit inventory of excluded transient state. Secret-bearing archives require restricted storage and expiry. Exported RTSP URLs must never be placed in ordinary logs or evidence.

## Identity and Keycloak procedure

1. Freeze user and tenant administration for the export window; capture tenant/user/membership and issuer-subject mapping counts.
2. Select one supported identity continuity path: (a) migrate the full Keycloak PostgreSQL database with exact compatible Keycloak release and reviewed upgrade path, preserving realm/client IDs and OIDC subjects; or (b) build explicit new-realm subject mapping and user re-enrollment/reset procedure, then update Identity issuer+subject mappings atomically.
3. A realm JSON import may bootstrap a clean Keycloak database, but must not be mistaken for live password, MFA, user-state or offline-token migration.
4. Never map by email alone. Validate each active identity maps uniquely to one Identity user and expected tenant memberships/roles.
5. Test login, token issuer/audience, subject stability, role claims and logout/session revocation before enabling traffic.

The exact Keycloak version and schema compatibility for the target release must be inventoried from the candidate artifacts. A Keycloak database must not be attached to two active versions concurrently. Rehearse upgrade against a disposable copy and retain a consistent pre-start snapshot for rollback.

## Encrypted credentials and keys

- Preserve the exact CAMERA_CREDENTIALS_KEY and STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY in protected secret storage if importing ciphertext unchanged. Validate length/version at preflight without printing values.
- Camera credential format uses AES-GCM, a 12-byte IV and a versioned `v1:` ciphertext envelope. Build a verifier that decrypts every exported value in memory and checks RTSP authentication against synthetic/test sources without logging secrets.
- Media credentials use AES-GCM associated data derived from credential ID, Camera ID, tenant ID, action and generation. Changing any of these fields requires decrypt/re-encrypt and consistent database state transitions.
- Keep key material out of database dumps, manifests, source control and evidence. Use a KMS/secret manager or tightly permissioned one-time transfer channel; record key identifiers and custody, not values.
- If keys are rotated, support dual-key read only during a bounded migration window, write with the new key, verify all rows, then revoke the old key according to a separately approved rotation plan.
- Confirm Gateway CA, Gateway server cert, Agent client cert/key, installation UUID SAN and authorized fingerprint state. Either migrate this set intact with custody controls or reissue Agent identity and update Gateway state before accepting the new Agent.

## Application data export/import contract

Required importer capabilities before implementation acceptance:

- Export stable tenant/user/camera/broadcast IDs and explicit ownership edges; include categories, locations, quotas and authorization state.
- Validate referential closure, uniqueness, valid status/enum values, tenant ownership, active owner invariants and schema version before writing.
- Preserve public broadcast IDs and playback policy; issue/revoke viewer session credentials separately.
- Import in dependency order: tenant/identity mapping, memberships/roles, lookup/config tables, Cameras and encrypted credentials, Broadcasts/media credential state, then optional recording/analytics records.
- Be idempotent under a stable migration-run ID; stage and validate before atomic per-domain commit or provide compensating recovery with a durable journal.
- Produce redacted counts and a hash-based source/target reconciliation report, including rejected rows and reason codes.
- Support dry-run, explicit target release/schema compatibility check, resume after interruption, and prevent writes to the known-good source.
- Provide a secure secret callback/streaming interface so plaintext credentials are not written to temporary files or logs.

## Recording and analytics

If recording is enabled, quiesce recording producers, verify no open recording session, inventory object keys and metadata, copy object bytes to isolated target storage, verify size/checksum and retention/legal-hold metadata, then import catalog rows. Do not enable retention cleanup against a partially copied target.

Analytics events are persisted after Kafka delivery. Drain the old event topic or export any unconsumed events through a reviewed contract; otherwise some results may be lost. Reconcile pending jobs explicitly. Import historical events only when schema compatibility and audit needs justify it. Mark old worker rows stale and issue new jobs only after Camera/tenant ownership validation.

## Schema compatibility and migration order

The clean-install path should create target-release schemas in dedicated databases from the target release's migrations. It should not first restore the old application database and call that a clean install. Map validated exported entities into target schemas through application/import code. For a logical dump rehearsal, restore into disposable isolated databases and let only the pinned target release perform its normal Flyway/Keycloak upgrade; capture migration history before/after and verify foreign keys, checksums and application behavior.

Before tool implementation, produce a version matrix for source release, target release, per-service Flyway schema versions, Keycloak version, event-contract compatibility and external object-store format. The rejected v3.8.0-local.8 is excluded from all in-place upgrade compatibility claims and from migration target selection unless independently requalified as a clean target artifact.

## Readiness

Architecture is sufficiently understood to implement a migration-tool prototype behind a dry-run interface. It is **not ready for production migration execution**: no complete application exporter/importer, cross-service reconciliation command, exact target-schema mapping, Keycloak compatibility proof, or credential-safe end-to-end rehearsal currently exists. Implement and acceptance-test those before any customer-data migration.
