# Phase 3.4E — Media Credential Implementation Plan

## Status and boundaries

**E.1 design complete; E.2 foundation and isolated callback/network acceptance PASS / CLOSED; E.3 scoped credential distribution and client integration PASS / CLOSED; E.4 isolated maintained-profile rollout and rollback PASS / CLOSED.** Phase 3.4E remains OPEN for E.5 rotation/recovery. The actual maintained deployment remains on internal auth and was not changed. This plan follows closed Phase 3.4D, does not start 3.4F, and preserves private MediaMTX, tenant-aware paths, Broadcast authorization, shared leases and Surveillance behavior. No zero-downtime claim is made.

**E.3 final checkpoint (2026-11-30): PASS / CLOSED for E.3 scope.** The former Keycloak blocker was a fixture mismatch: the imported `streaming-vue` SPA disables Direct Access Grants and is not the C.3 test CLI client; the old host port 18180 also collided with an unrelated running Keycloak. A fresh isolated Keycloak database and the established `phase34c3-acceptance-cli` public client pattern passed issuer/audience/role and authenticated API preflight. PostgreSQL first-use advisory-lock acceptance passed. Two authenticated tenant-owned Cameras acquired and reused separate PUBLISH/READ credentials, published and passed output-read probes on canonical MediaMTX paths, and fetched protected PUBLIC/PRIVATE HLS media through Broadcast. Shared legacy principals were denied, cross-tenant Stream and grant substitutions were rejected, grants revoked, and no duplicate Agent pipeline/credential generation or secret leak was observed. A runtime ownership mismatch also exposed a Stream API 500 when Camera returned 403; Stream now hides both 403/404 as 404, covered by one exact focused regression. The earlier Keycloak failure and source-fixture failures remain historical evidence in `acceptance-evidence/phase34e3-20261129/evidence.jsonl`. No auth bypass was used.

## Target architecture

Implement MediaMTX 1.13.1 external HTTP authentication in the existing Stream Service, with a private-only endpoint and per-Camera/per-action credentials. Resolve ownership from the signed Camera Service lookup and persisted Camera data; validate exact path/action/credential binding on every request. Keep the Stream Service's HLS proxy as the only public playback route. Fail closed on malformed path, unknown owner, expired/retired/revoked credential, or auth dependency/storage failure. Do not enable MediaMTX Control API or query-string JWTs.

E.2 implements verifier hashes plus authenticated encryption for secure credential delivery. The encryption key remains deployment configuration visible to Docker administrators; key rotation/recovery is still an E.5 decision. Keep media secrets out of ordinary Camera/Broadcast APIs and event payloads.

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

- Send one Camera-specific publish credential to the Ingest Agent and a distinct read-only output-probe credential.
- Send/resolve a Camera-specific read credential for Broadcast upstream requests after existing persisted Broadcast, grant, session and quota checks.
- Keep secret fields out of response/status DTOs, exceptions, logs, metrics labels, Kafka events and URLs. Audit all client retry and pipeline-status paths.
- Preserve StreamManager's one-session-per-Camera key and consumer leases. Credential versions do not become separate pipeline or lease identities.

**E.3 acceptance:** Focused source tests, PostgreSQL 16.13 concurrent first-use acceptance and the normal-operation two-tenant runtime matrix passed. Keycloak preflight succeeded with a dedicated test-only direct-grant client; MediaMTX 1.13.1 observed both publish paths and scoped reads; Agent output readiness passed; PUBLIC and authorized PRIVATE HLS master, media playlist and segment retrieval succeeded. Legacy shared publish/read principals received RTSP 401. Cross-tenant resource reads return hidden-resource 404, grant substitution and anonymous PRIVATE admission return 401, and released grants return 401. The exact focused Java test and JUnit XML contain only `StreamTenantAuthorizationTest.forbiddenCameraOwnershipLookupIsHiddenBeforeStreamManagerAccess`. See `TEST_INVENTORY.md` and the append-only evidence file. E.3 is closed; this does not close MEDIA-E-01—13 as a whole.

### E.4 — MediaMTX and compatibility rollout

- Change only the maintained Streaming profile from internal auth to HTTP auth after the callback is available and tested in an isolated project.
- Keep direct MediaMTX ingress private; keep API disabled. HTTP auth handler failure returns denial; never use `authHTTPExclude` for publish/read/playback.
- Enforce action grants and exact canonical `tenantUUID/cameraUUID` binding. Permit UUID-only compatibility only through a persisted Camera resolution and the same resource/action authorization. No UUID alias may create a second pipeline.
- Preserve `docker-compose.demo.yml` and legacy Surveillance path behavior. Define explicit separation so a Surveillance credential cannot authorize Streaming tenant paths.
- Roll out per Camera; do not bulk-restart production publishers or migrate Camera/Broadcast records automatically.
- MediaMTX 1.13.1 `authMethod` is process-wide. A shared instance cannot select internal auth for some Cameras and HTTP auth for others. The first deployment switch therefore requires a coordinated maintenance/reconnect window: stop/release active pipelines, switch MediaMTX and Stream Service together, then reacquire all active Camera pipelines with scoped credentials. Do not add a temporary second MediaMTX instance solely to claim per-Camera mode switching.

**E.4 integration checkpoint (2026-11-30): PASS / CLOSED for isolated maintained-profile rollout and rollback.** Stream Service and MediaMTX share one auth-mode selector; mismatched pairs fail startup and both default to `internal`. Scoped startup also fails closed without its valid 32-byte encryption key or numeric callback peer. Runtime acceptance used the maintained `docker-compose.streaming.yml` profile under a dedicated project, isolated PostgreSQL and synthetic tenants/Cameras. It first established internal-auth publishing and actual PUBLIC/PRIVATE master playlist, media playlist and segment retrieval. The subsequent `scoped`/`http` switch reused four exact ACTIVE generation-1 per-Camera PUBLISH/READ credentials, left Camera ownership and Broadcast identifiers/watch URLs unchanged, recovered two Agent pipelines, preserved the same four StreamManager lease rows, and denied shared legacy publish/read principals with RTSP 401. Scoped playback again returned actual playlists and nonempty segments. No MediaMTX host binding was present.

The measured stop/switch/reacquire/playback interval was 34.404s; rollback to `internal`/`internal` and playback recovery took 22.108s. These are isolated scenario durations, not a production outage estimate or a zero-downtime result. Disabling the synthetic Broadcasts during the controlled migration revoked old viewer sessions; fresh admissions worked after rollout and rollback. Existing viewer-quota semantics are reused from E.3/D evidence. Rollback preserved all four scoped credential rows, Camera ownership, Broadcast IDs/watch URLs and exact lease rows. The application default remains `internal`; no real maintained deployment, existing production Camera, active stream, recording or database was touched.

The runtime exposed a callback target defect: the maintained Compose default used the dual-homed service DNS name, which could route MediaMTX's callback over the ordinary app network and fail the exact peer-IP guard. The guard correctly denied the calls; Agent publishing received 401. The maintained Compose default now targets the configured Stream Service IP on the dedicated `media-auth` network. Runtime verified that address against MediaMTX's configured peer IP and both tenants then published successfully. A separate harness-only missing encryption key also correctly caused scoped startup to fail closed; the isolated harness now supplies a private synthetic 32-byte key. Earlier failed attempts remain in `acceptance-evidence/phase34e4-20261130/evidence.jsonl`.

`docker-compose.demo.yml` and `docker/mediamtx.yml` were unchanged, and the demo Compose model passed static validation. Surveillance uses its separate MediaMTX service/config; Streaming MediaMTX stays on its dedicated private network with no host binding, so no Surveillance media credential is configured as a Streaming principal. Existing focused Surveillance legacy-compatibility evidence was reused. Full Surveillance runtime remains optional and NOT RUN. The actual maintained deployment rollout and existing-stream migration remain release-gated and NOT RUN; the E.4 acceptance here covers only the authorized isolated synthetic rollout.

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
