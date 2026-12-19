# Clean Installation Migration Acceptance Plan

## Preconditions

Run these scenarios only in an isolated target Compose project with synthetic identities and sources until target release qualification is complete. Pin and record all image digests. Verify project name, Docker networks, database/Kafka/HLS/monitoring volumes and published ports before starting anything. Keep the accepted baseline and its volumes untouched. Do not attach new ingest workers to live cameras until controlled cutover.

Capture an encrypted, consistent source backup and export manifest; target-release schema and Keycloak version matrix; source/target row counts and reference checks; key identifiers; Kafka topic/group/DLT disposition; Gateway/Agent trust mapping; and object-storage inventory if Recording is enabled. No secrets belong in ordinary evidence.

## Scenarios

| ID | Acceptance scenario | Expected result / evidence |
|---|---|---|
| A01 | User authentication and identity continuity | Migrated user can authenticate through target Keycloak; issuer/subject map to exactly one original Identity user; role and tenant claims are correct; no email-only matching. Record sanitized subject mapping and token claim checks. |
| A02 | Tenant and role preservation | Tenant UUIDs, memberships, roles, owner invariants and quotas match export. Each migrated user has the same authorized tenant set. |
| A03 | Camera and broadcast configuration | Camera and broadcast UUIDs, tenant links, public broadcast IDs, visibility, enabled/ownership/playback settings, categories/locations and autoStart values match. Tombstone/idempotency semantics remain valid. |
| A04 | Encrypted credential recovery | Target decrypts imported Camera credentials using retained key or approved re-encryption; target media credential rows validate authenticated data and can issue scoped credential. No plaintext appears in logs/artifacts. |
| A05 | Cross-tenant access rejection | Tenant A cannot read or mutate tenant B Camera, Broadcast, media credential, viewer session or stream state through API, Gateway, WebSocket or playback admission. Test positive access for the owning tenant too. |
| A06 | PRIVATE HLS playback | Authorized user obtains a short-lived viewer session and reads private playlist/segments via target Gateway; unauthorized and expired/revoked sessions fail. Verify cleanup/release and tenant binding. |
| A07 | External Gateway connectivity | Target Agent presents valid client certificate with installation UUID SAN; Gateway validates fingerprint and tenant mapping; routes only to configured target upstream; health and reconnect work. No baseline route collision. |
| A08 | Empty Kafka startup | Start target with fresh empty broker and new consumer groups. Verify topic/ACL provisioning, offsets, no unexpected old records, and healthy services. Record topic/partition/group state. |
| A09 | State reconstruction | Camera initial probe refreshes availability; enabled broadcasts and autoStart Cameras create desired leases; Stream Manager starts exactly one intended pipeline; MediaMTX path/HLS appears; WebSocket clients receive a current snapshot; Agent heartbeat/registration repopulates. |
| A10 | Kafka event and pending-operation disposition | Compare pre-cutover topic lag/DLT export and DB state. Confirm analytics jobs and recording sessions have explicit resume/close disposition; no authoritative unconsumed analytics event is silently lost. |
| A11 | Absence of unintended duplicate processing | Observe Camera ID/path/publisher and old/new worker ownership. Prove old Stream Manager/Agent is fenced before target ingest; each Camera has at most one active pipeline and one expected event side effect. |
| A12 | Monitoring reset/continuity | Confirm new Prometheus/Grafana are isolated. If history is required, verify separately migrated TSDB/dashboard state; otherwise establish fresh scrape targets and alert rules. |
| A13 | Failed migration recovery | Inject a controlled failure in a disposable rehearsal (for example, validation rejection before commit); resume or restart from documented checkpoint; target remains consistent and importer idempotent; source is unchanged. |
| A14 | Pre-cutover rollback | Before traffic switch, route back to known-good baseline; verify its application and identity data, credentials and private playback remain available. Target is quarantined; no resource cleanup. |
| A15 | Post-cutover data consistency | Freeze writes at decision point; compare target export against source baseline plus accepted delta, check references/IDs/credential availability/recording objects, and choose documented rollback or forward-fix path. No stale snapshot overwrites new accepted changes. |

## Evidence and pass rules

For every scenario record a unique run ID, UTC timestamp, source/target release digests, project name, sanitized request/result, counts and pass/fail reason. Keep token, credential, RTSP URL, private key and raw Kafka/DLT payloads out of logs. Maintain separate counts for source test methods, executed invocations and assertions if automated tests are later added.

The migration gate passes only when all required scenarios A01-A11, A13-A15 pass; A12 passes according to the selected monitoring-history policy; all in-scope Kafka/DLT records have owner disposition; and source/target consistency is signed off. Optional Recording scenarios must be included if the feature is enabled. Any unexplained count/reference difference, decryption failure, unauthorized access, duplicate pipeline or unresolved event blocks cutover.

## Current evidence boundary

The accepted 2026-12-19 baseline recovery and private HLS smoke are documented in docs/PHASE_4_4C_4D_RELEASE_ACCEPTANCE.md. They are historical baseline evidence, not clean-install migration acceptance. No migration scenarios above have been executed; all require a separately qualified target release and implementation of export/import and reconciliation tooling.
