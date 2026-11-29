# Phase 3.4E — Media Credential Implementation Plan

## Status and boundaries

**E.1 design complete; E.2 foundation and isolated callback/network acceptance PASS / CLOSED; Phase 3.4E remains OPEN.** This plan follows closed Phase 3.4D and is bounded to credential isolation and rotation. It does not start 3.4F. Preserve private MediaMTX, Phase 3.4D tenant-aware paths, Broadcast authorization, shared leases and Surveillance behavior. No zero-downtime claim is made.

**E.3 implementation checkpoint (2026-11-29): IMPLEMENTED / ACCEPTANCE INCOMPLETE.** Per-Camera PUBLISH and READ credential resolution/reuse is connected to StreamManager and protected Broadcast HLS. Targeted Java and Rust tests pass, and the isolated Stream/Camera services start with scoped mode and V6. The mandatory normal-operation runtime gate is blocked before Camera creation: the fresh Keycloak acceptance realm cannot issue a token (`unauthorized_client` / `invalid_client`) for the synthetic client despite admin-CLI client and password correction. No auth bypass was used and no E.3 runtime behavior is claimed accepted. Preserve this failed attempt in `acceptance-evidence/phase34e3-20261129/evidence.jsonl`; E.3 remains open until the login fixture is corrected and the documented workload-to-playback matrix passes.

## Recommended target

Implement MediaMTX 1.13.1 external HTTP authentication in the existing Stream Service, with a private-only endpoint and per-Camera/per-action credentials. Resolve ownership from the signed Camera Service lookup and persisted Camera data; validate exact path/action/credential binding on every request. Keep the Stream Service's HLS proxy as the only public playback route. Fail closed on malformed path, unknown owner, expired/retired/revoked credential, or auth dependency/storage failure. Do not enable MediaMTX Control API or query-string JWTs.

Before committing to persistence details, decide whether the Stream Service will store verifier-only secrets plus reissue on recovery, or authenticated-encrypted secrets for secure re-delivery. Keep verifier/encryption key separate from the database and never return secret values through ordinary Camera/Broadcast APIs. Do not store secrets in event payloads.

## Bounded sequence

### E.1 — Design and threat model (this checkpoint)

- Record deployed version/config and the three supported auth options.
- Define tenant/Camera/action scope, legacy alias rules, revocation, session behavior, failure mode and rollback.
- **Status: DESIGN DELIVERED; no runtime checks run.**

### E.2 — Credential domain and authorization handler

- Add focused credential metadata/persistence with unique resource/action/version constraints, state/deadline and nonsecret audit fields.
- Implement issuance/activation/overlap/retirement/revoke operations behind authenticated internal Stream Service flows.
- Implement MediaMTX HTTP callback parsing and exact authorization. Reject missing/unknown fields, unsupported protocol/action, malformed canonical or legacy paths, tenant mismatch, action mismatch and owner lookup errors.
- Derive tenant only from persisted Camera ownership; MediaMTX path tenant and any other request value are comparison inputs, never authorization source.
- Define callback transport authentication/network policy so only MediaMTX can invoke the endpoint; use an internal workload credential or network identity and avoid open access from unrelated containers. Current implementation uses a dedicated internal Compose network plus an exact source-address check; no caller header is trusted.
- Do not add an Identity or media-auth microservice. Reuse Identity for user membership; keep resource media policy in Stream Service.

**Checkpoint (2026-11-29):** schema, JDBC repository, AES-GCM secret protection, lifecycle service, owner/path/action validation, callback peer check and isolated network configuration are implemented. V1–V6 were applied with Flyway in a fresh PostgreSQL 16.13 database; runtime privileges, relevant constraints, rollback, concurrent first issuance and concurrent activation were checked against PostgreSQL. Focused HTTP/security, Gateway, crypto and PostgreSQL tests pass. The historical 18 H2/service cases remain valid and were not repeated.

**Final checkpoint (2026-11-29): E.2 PASS / CLOSED.** PostgreSQL 16.13/Flyway V1–V6, constraints/privileges/rollback, concurrent issuance/activation, Spring MVC/Security, Gateway rejection and encryption configuration/tampering checks passed in prior isolated evidence. The final isolated runtime project used MediaMTX 1.13.1 and the existing Camera ownership endpoint. Both synthetic tenants published and read with distinct per-Camera/action credentials; RTSP frame reads and HLS playlist/segment reads passed. Incorrect secret, cross-tenant/action substitution, revoked credential, empty or wrong peer configuration, non-MediaMTX callers and unavailable callback/owner dependency were denied. The callback received the configured `.2` peer; only MediaMTX `.2` and Stream Service `.3` joined the internal media-auth network, and neither MediaMTX nor callback had host bindings. `MediaCredentialCrypto` constructor selection failed at the first live app startup; explicit Spring injection plus an exact focused context test corrected and covered it. Historical setup failures remain recorded in the evidence log.

This E.2 runtime gate did not switch the maintained Streaming profile: production MediaMTX remains on internal auth. It does not complete MEDIA-E-01—13 or E.3—E.5. Do not begin the next implementation sequence until separately planned; no Agent/Broadcast secret distribution, full rotation, established-session handling, performance acceptance or production stream change was part of E.2.

### E.3 — Credential distribution and client integration

- Send one Camera-specific publish credential to the Ingest Agent; send a distinct read-only probe credential only if the Agent's existing output-probe design still needs it.
- Send/resolve a Camera-specific read credential for Broadcast upstream requests after existing persisted Broadcast, grant, session and quota checks.
- Keep secret fields out of response/status DTOs, exceptions, logs, metrics labels, Kafka events and URLs. Audit all client retry and pipeline-status paths.
- Preserve StreamManager's one-session-per-Camera key and consumer leases. Credential versions do not become separate pipeline or lease identities.

**Implementation checkpoint:** Core integrations and focused tests are present. Scoped mode defaults off (`internal`), validates required callback/encryption configuration at startup, resolves ownership from the signed Camera Service response, serializes first-use provisioning in PostgreSQL, reuses active credentials, sends distinct publish/probe credentials to the existing Agent request, and resolves the Broadcast READ secret only after playback authorization. Runtime acceptance through normal authenticated Camera and Stream APIs is NOT RUN: isolated Keycloak could not issue an application token. Do not close E.3 or claim MEDIA-E-01—13 complete. The source-level behavior and exact test runs are recorded in `TEST_INVENTORY.md`.

### E.4 — MediaMTX and compatibility rollout

- Change only the maintained Streaming profile from internal auth to HTTP auth after the callback is available and tested in an isolated project.
- Keep direct MediaMTX ingress private; keep API disabled. HTTP auth handler failure returns denial; never use `authHTTPExclude` for publish/read/playback.
- Enforce action grants and exact canonical `tenantUUID/cameraUUID` binding. Permit UUID-only compatibility only through a persisted Camera resolution and the same resource/action authorization. No UUID alias may create a second pipeline.
- Preserve `docker-compose.demo.yml` and legacy Surveillance path behavior. Define explicit separation so a Surveillance credential cannot authorize Streaming tenant paths.
- Roll out per Camera; do not bulk-restart production publishers or migrate Camera/Broadcast records automatically.

### E.5 — Rotation, recovery and selective acceptance

- Implement the `prepared → active/overlap → retired` state machine, bounded two-version overlap, targeted rollback and interruption recovery from [`MEDIA_CREDENTIAL_ROTATION.md`](MEDIA_CREDENTIAL_ROTATION.md).
- Prove retired credential denial for new auth attempts. Separately measure an already-established RTSP session after retirement and document/implement targeted disconnect if the security objective requires it.
- Run only the mandatory focused tests and isolated runtime scenarios in `ACCEPTANCE_CRITERIA.md`. Reuse unaffected Phase 3.4D evidence and explicitly repeat only tests invalidated by credential/auth-path changes.
- Stop only isolated acceptance containers and preserve their dedicated volumes/evidence. Do not run full regression, unrelated services, production migration, public ingress, load/stress, or 3.4F checks.

## Components and likely change areas

These are investigation targets, not authorization to implement all listed modules:

- Stream Service: internal auth endpoint, credential lifecycle/persistence, Camera owner lookup, Broadcast HLS upstream credentials, secret redaction.
- Ingest Agent: secret provisioning/update/restart behavior, probe credential separation, response/log redaction.
- `docker-compose.streaming.yml` and `docker/mediamtx.streaming.yml`: HTTP auth mode, private handler address and secret/config wiring.
- Focused Stream Service, Agent and MediaMTX acceptance tests/harness; docs and evidence records.
- Identity Service is not expected to change unless the implementation proves Stream Service cannot perform its existing persisted ownership/membership duties. No new microservice is planned.

## Implementation gates and open design decisions

1. Confirm authoritative Camera owner lookup and update/delete invalidation semantics for each auth request without creating an unbounded Camera Service call per HLS segment. If a bounded cache is necessary, define staleness and revocation limits explicitly.
2. Select secret storage: encrypted re-delivery versus issue-new-on-agent-recovery. Identify key source/rotation mechanism; Compose environment alone is not a production secret vault.
3. Confirm MediaMTX 1.13.1 HTTP callback behavior under timeout/non-2xx and load with the actual RTSP and HLS paths; callback must fail closed.
4. Confirm the Agent's exact credential change semantics. Current start command embeds its output URL; do not assume in-place update or seamless republish.
5. Define numeric overlap based on configured Agent reconnect/readiness bounds and operational response objective.
6. Define how active RTSP sessions are stopped on emergency revoke and how ordinary retirement handles them.
7. Confirm UUID alias resolution matches the existing bounded canonical-first rule and does not permit arbitrary path fallback.

If HTTP callback performance/availability cannot meet the measured target, revisit JWT with a trusted per-resource/action issuer and short token lifetime, explicit issuer/audience, no HTTP query token, and documented revocation delay. Do not substitute JWT without its own focused claims, key overlap, cache and revocation acceptance.

## Completion rule

E remains open until every mandatory row in the credential acceptance matrix passes on current source and a pinned MediaMTX 1.13.1 isolated environment, evidence is scanned for secrets, rollback and Surveillance compatibility are verified, and documentation records the observed continuity/interruption. Passing compilation or successful publishing alone is insufficient. Do not mark E complete based on design or static checks.
