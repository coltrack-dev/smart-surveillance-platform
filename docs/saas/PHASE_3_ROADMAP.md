# Phase 3 — Roadmap after architecture review

## Phase 3.2D — Multi-tenant security acceptance (2026-11-24)

**Phase 3.2D acceptance: PASS. Public ingress: NOT APPROVED.** In an isolated two-tenant setup, the controller IDOR matrix passed; live Gateway-routed STOMP/Kafka checks passed, including anonymous rejection, tenant destination enforcement, persisted Camera owner routing despite a forged event tenant claim, redaction and active membership revocation. Live HLS playlists/segments passed PUBLIC/PRIVATE, cross-tenant, expiry, tampering, revocation, disable/delete and direct `/media-hls` denial checks. Fresh and legacy Flyway startup plus pre/post ownership backup/restore passed. The final encrypted-key URI guard also passed focused HTTP-boundary tests. No Surveillance containers or data were targeted.

Phase 3.2D.1 verified encrypted playlist and key retrieval. Phase 3.2D.2 used a valid HMAC playback grant and confirmed that an absolute external `EXT-X-KEY` URI is rejected with HTTP 502 after exactly one source-playlist request and no request to the referenced URI. Encoded traversal and upstream redirect tests also passed. The previous live 401 occurred before the upstream fetch/playlist rewrite in `authorizePlayback`; retained artifacts do not identify whether the generic authorization denial was expiry, playback-version/state mismatch or membership revocation. Browser decryption was NOT TESTED. Previously passing IDOR, Kafka/STOMP, Flyway, backup/restore, browser and load tests were not repeated. Keep Streaming loopback/private.

| Acceptance area | Current status | Next action |
|---|---|---|
| Camera/Stream/Broadcast route authorization, membership and unassigned rows | PASS (focused controller methods) | Before rollout, add full HTTP binding tests where request conversion/exception mapping is part of the risk. |
| Shared stream consumer lease acquire/release | PASS (tenant-bound controller delegation plus historical manager tests) | No separate viewer lease API exists; preserve one StreamManager session per Camera. |
| Gateway/STOMP/Kafka tenant isolation and revocation | PASS (live isolated) | Reuse prior Surveillance destination unit evidence; keep WebSocket service private. |
| Protected encrypted HLS authorization and SSRF controls | PASS (encrypted playlist/key, valid-grant external URI rejection, traversal and redirect tests) | Preserve focused regression coverage; browser AES-128 decode remains untested. |
| Flyway lifecycle and synthetic backup/restore | PASS (isolated) | Rehearse against supported schema snapshots, measure locks, and establish release migration/restore procedure before production. |
| Public ingress | NOT APPROVED | Independent security review, encrypted-key decision, TLS/host policy, rate limits and route allowlist remain prerequisites. |

Phase 3.2D security acceptance is complete. Public ingress remains NOT APPROVED until the separate route allowlist/security review, TLS/host policy and deployment rate-limit controls are completed. Recording, Analytics and other non-tenant-scoped consumers remain excluded from public SaaS access.

## Phase 3.2A result — OIDC foundation (historical; Phase 3.2B status follows)

Implemented: pinned Keycloak development service isolated to Streaming; realm import with public SPA client and PKCE S256; dedicated Keycloak database/volume; dedicated Streaming PostgreSQL database/volume; provider-neutral security interfaces and initial User/Tenant/Membership/Role schema; authenticated identity discovery and membership lookup endpoints; issuer/JWKS/audience JWT validation in gateway, stream-service and identity-service; authenticated Streaming management routes; Vue Keycloak login guard for protected routes; preserved Surveillance legacy security mode. The migration is additive and has not been run against any existing database. See `IDENTITY_ARCHITECTURE.md` and `SECURITY_BOUNDARIES.md`.

At the Phase 3.2A checkpoint these items were incomplete: tenant provisioning/onboarding, resource authorization/ownership, internal service identity, WebSocket authorization and private-member playback. Phase 3.2B progress and remaining gaps are listed below. Streaming remains loopback-only and is not approved for public ingress.

## Phase 3.2B — Tenant ownership and scoped APIs (implemented, validation incomplete)

Implemented in source: nullable owner columns via Camera V2 and Stream V3 additive Flyway migrations; tenant-scoped Camera CRUD/check/heartbeat; role-aware Camera, Stream and Broadcast API checks; Broadcast owner inherited from Camera; tenant-aware Stream leases and service-owned recovery; signed tenant workload JWT for Camera internal reads; Stream membership recheck for private playback; tenant-scoped Camera deletion event cleanup; legacy Surveillance paths retained. No migration has been executed and no existing row has been assigned a tenant.

Focused tests cover the role matrix, workload JWT validation/header forgery, Camera ownership service, Camera internal workload auth, Stream stop authorization/cross-tenant lookup, Broadcast tenant creation/lookup, private playback membership revocation and tenant-scoped Camera deletion cleanup. See the Phase 3.2B appendix in `docs/TEST_INVENTORY.md` for exact methods/results. No browser E2E, Docker, load, database migration or public-ingress test was run.

Before Phase 3.2C: complete Camera controller tests for list/update/delete/check/start; test anonymous PRIVATE playback and HTTP expiry/tamper/revocation; add Broadcast controller role/IDOR tests; add restart/lease recovery tests against an isolated migrated DB; add tenant context to Stream status Kafka events and WebSocket delivery; verify all OIDC configurations fail closed; decide LBS/category ownership; approve staged migration/backfill and DB grants. Keep Streaming private until these gates pass.

## Phase 3.1 result

Architecture and migration documentation only. No source code, Compose files, schemas, databases or tests were modified or run. The existing test inventory is 78 Java methods: 56 recorded PASSED and 22 NOT RUN; Python integration, Playwright and load evidence are listed separately in docs/TEST_INVENTORY.md. Do not rerun the 56 passed methods solely for confirmation.

## Dependencies

Vue/browser -> camera-gateway -> camera-service, stream-service, websocket-service.
stream-service -> internal Camera connection API -> Rust ingest-agent -> MediaMTX -> protected HLS.
Camera/Stream/Recording/Analytics services -> PostgreSQL.
Camera/Stream -> Kafka -> consumers/workers/WebSocket service.

Identity precedes tenant-scoped API authorization. Ownership columns precede scoped repositories. Tenant-aware Kafka events precede async tenant workers and WebSocket fanout. Playback policies depend on Broadcast ownership and membership. Recording/Analytics require explicit SaaS rollout gates. Media path isolation depends on trusted tenant-to-camera mapping.

## Phase 3.2 — Identity, ownership and cross-transport authorization

Implemented: Keycloak/OIDC JWT validation; application-owned memberships and role checks; nullable tenant ownership for Camera/Broadcast/Stream consumer leases; scoped management operations; workload-authenticated internal Camera lookup; tenant-bound stream leases; persisted-owner Kafka routing; STOMP tenant subscriptions; short-lived Broadcast playback grants and protected HLS proxy. Isolated service Flyway startup, legacy unassigned rows, two-tenant Gateway/STOMP/Kafka behavior and synthetic backup/restore have been exercised.

Remaining before public ingress (Phase 3.2 acceptance evidence is complete):

- Add full HTTP binding/controller-slice assertions for the management IDOR matrix where serialization and framework exception mapping matter; current new negative tests call controller methods directly.
- Add tenant provisioning, membership lifecycle administration and audit trails; the identity API discovers and resolves memberships but does not provision them.
- Separate runtime and migration database credentials; define supported schema-upgrade order, lock/latency limits, restore rehearsal and a post-assignment forward-repair procedure.
- Review Keycloak production hostname/TLS, browser origins, token/key rotation, session revocation and backups; development `start-dev` config is not production-ready.
- Keep Recording, Analytics, search and admin/debug surfaces unavailable to SaaS until ownership and authorization cover their full data lifecycle.
- Gate: encrypted key access when applicable, independent security review, route/port allowlist, TLS and explicit release authorization.

## Phase 3.3 — Remaining tenant data ownership

- Extend ownership to Recording, Analytics, search and other enabled services; keep them private until then.
- Prepare a read-only inventory and reviewed mapping for legacy rows; do not automatically assign a default tenant.
- Scope child resources, schedulers, exports, object storage and cleanup; enforce tenant on parent-child relations.
- Consider RLS only after transaction-local context, restricted runtime DB roles and pool-reset tests.
- Gate: cross-tenant tests for every enabled resource and untouched legacy Surveillance behavior.

## Phase 3.4 — Async and media isolation follow-up

**Current status (2026-12-03): Phase 3.4A–F.4 PASS / CLOSED for documented mandatory criteria.** The initial F.3 READ failure was an outdated Agent image; the final isolated baseline and all restart/reconciliation scenarios passed after correcting that fixture and two confirmed Stream Service recovery defects. Sanitized evidence is append-only at `acceptance-evidence/phase34f3-20261202/evidence.jsonl`. F.1's physical Kafka redelivery gate and F.2's retry/DLT/replay matrix passed in isolated project `phase34f2-20261202123238`. The maintained deployment remains unchanged on internal auth; MediaMTX remains private. Dated prior-phase checkpoint text below is historical.

### Phase 3.4F.1 — Streaming event idempotency and ordering (2026-12-02)

Streaming lifecycle handling uses current persisted Camera state for REGISTERED/UPDATED/DELETED reconciliation and stable lease/Agent command identities for repeated side effects. Camera status writes use a strict per-Camera source-time watermark in the same conditional database update; duplicates and stale events do not mutate status or publish another status snapshot. Focused unit/PostgreSQL tests passed. F.2 runtime acceptance then verified an uncommitted `stream.events` record was received, the Camera consumer process was SIGKILLed during the transient DB failure, and a restarted process resumed from the pending offset after Kafka's 45-second dead-member timeout, processed the record and committed the next offset. F.1 is PASS / CLOSED. Kafka/DB notification delivery remains at-least-once, not exactly-once.

### Phase 3.4F.2 — Kafka failure management and safe DLT replay (2026-12-02)

The four scoped lifecycle topics use a bounded one-second retry interval with three retries, then route to the matching `<source>.DLT` topic on the source partition. Runtime acceptance passed retry exhaustion, DLT routing/identity, rejection of unauthorized replay, normal-listener processing after dependency recovery, same-coordinate duplicate replay rejection, stale replay suppression, and continued processing of a later valid event. F.2 is PASS / CLOSED for its documented scope. Replay is an OS-authorized local JavaExec task; it preserves the source record and tenant metadata, runs through normal listener authorization, and writes a protected audit entry. It does not claim exactly-once delivery. Production DLT ACLs, retention and alert rules remain operational deployment requirements; the isolated Compose broker does not configure production policy.

### Phase 3.4F.3 — Stream recovery and reconciliation initial blocked attempt (2026-12-02; superseded)

The first isolated baseline reused an obsolete Agent image and is retained as a failed attempt in the append-only evidence. Its READ 401/playlist 404 did not represent the current E.3 Agent implementation.

### Phase 3.4F.3 — final recovery and reconciliation acceptance (2026-12-03)

**F.3 PASS / CLOSED at the F.3 checkpoint; superseded by F.4 below.** The pre-E.3 Agent image was replaced with the already verified E.5 Agent image; no Agent rebuild or source change was needed. Synthetic MediaMTX environment credentials were regenerated without changing the encryption key. Focused acceptance then confirmed a healthy baseline for two persisted tenant-owned Cameras, scoped READ/PUBLISH credentials and PUBLIC/PRIVATE nonempty HLS segment retrieval.

Runtime: Stream Service restart recovered in 14.58 s without changing pipeline identities or four persisted leases; Agent restart recovered in 20.54 s with identities/leases preserved; a missing pipeline recovered in 9.02 s using the same command identity; three reconciliation samples retained two pipelines/four leases; an Agent pipeline without desired demand was removed within 12 s while the other tenant's pipeline and lease remained; final lease removal left zero pipelines while ownership persisted. A confirmed startup-cleanup bug deleted tenant-owned `LEGACY` leases; deletion is now limited to unowned legacy rows. A confirmed Agent orphan gap was fixed by reconciling Agent inventory against desired leases. Focused tests passed: lease repository 1/1, StreamManager lease class 12/12. All 12 isolated project containers were stopped; volumes/evidence retained, unrelated environments unchanged, free space 28 GiB. See `acceptance-evidence/phase34f3-20261202/evidence.jsonl`. F.4 subsequently enforced one Agent-backed manager using a shared PostgreSQL session advisory lock; see below. Distributed fencing is deferred while deployment requires a single owner.

### Phase 3.4F.4 — Deployment ownership and final acceptance (2026-12-03)

Compose declares one Stream Service but permits scaling; before F.4, the single-owner rule was documentation only. Agent-backed Stream Service instances now acquire a PostgreSQL session advisory lock before startup lease cleanup. A competing instance fails startup. StreamManager lease/media lifecycle methods assert the lock, the Agent worker checks it before commands, and a lost owner stops without publishing stale failure state. The lock holder uses a dedicated connection and a 5-second ownership monitor. PostgreSQL 16.13 two-holder acceptance verified mutual exclusion and acquisition after owner release. Focused StreamManager lease tests passed 14/14, ownership lock tests 3/3, Agent worker tests 7/7. The F.3 Agent image was reused because Agent source was unchanged; Stream Service was rebuilt and its image context fingerprint matched current source. Viewer quota HTTP admission is separately tenant-scoped and remains multi-instance, reusing C.3C.3 acceptance. No service containers were started for F.4; the only temporary F.3 PostgreSQL container was stopped, and its volume retained. Root free space: 26 GiB.

No distributed fencing was introduced. This singleton guarantee requires all manager instances to use the same PostgreSQL database and does not invalidate an already in-flight external command during DB/network failure. Multiple active owners, independent DBs, or a strict stale-command rejection requirement trigger a separate fencing design gate. F.4 and Phase 3.4 are PASS / CLOSED for their documented mandatory scope. Evidence: `acceptance-evidence/phase34f4-20261203/evidence.jsonl`.

### E.5 resumed runtime update — historical checkpoint, superseded (2026-11-30)

The initial HLS failure was a harness parsing bug: the authorized response is a valid master playlist with a relative `.m3u8` rendition reference carrying a grant query; the child playlist likewise uses query-bearing segment URIs. Query-aware, same-origin traversal plus a focused `MediaHlsClient` parser fix now passes PUBLIC/PRIVATE master, media playlist and repeated nonempty segment retrieval for both synthetic tenants. MEDIA-E-06 READ overlap/path-binding and MEDIA-E-07 expired READ denial passed through actual MediaMTX HLS authentication. The pinned 1.13.1 private session kick returned 200 for Camera A, republished A and preserved Camera B's existing session; it did not establish automatic kick on credential revocation. PUBLISH overlap remains unproven because the current probe reuses the live Camera Agent identity and does not retain per-probe outcomes. Grant renew/revoke under rotation, interruption/rollback, dependency failure, full secret scan and sustained Camera B continuity remain pending. Evidence is append-only under `acceptance-evidence/phase34e5-20261130/`. Cleanup stopped 12 isolated containers, preserved dedicated volumes/images/evidence, removed the two temporary synthetic-credential files, and confirmed unrelated container states unchanged. Root free space after cleanup was 36 GiB. At this checkpoint E.5 was incomplete; later documented evidence closed E.5. The maintained deployment remains unchanged.

Implementation sequence:
1. Phase 3.4B and the scoped Phase 3.4C gates are closed. Reuse their evidence; do not repeat KAFKA-01—10 or WS-01—03 unless a later change invalidates it. The optional Search/Recording/OpenSearch group was not started.
2. 3.4D is closed on isolated MEDIA-D-01 evidence. Reuse its result; no production migration or stream restart was performed.
3. 3.4E: follow `docs/saas/phase-3.4/MEDIA_CREDENTIAL_IMPLEMENTATION_PLAN.md`. E.1–E.5 are PASS / closed for documented scope; reuse the retained MEDIA-E-01—13 evidence and do not repeat unaffected checks. The production Streaming deployment remains on internal auth; before its separate release, schedule a coordinated maintenance/reconnect window for the process-wide MediaMTX auth switch and republish all active Cameras with scoped credentials. Preserve MediaMTX privacy and Surveillance compatibility.

### Phase 3.4E.5 acceptance update — historical failed baseline, superseded (2026-11-30)

An isolated, dual-gated in-process rotation driver and private E.5 Compose override are implemented; focused isolation/lease tests and static configuration checks pass. The runtime stack reached readiness and created two authenticated synthetic tenant/Camera fixtures, pipelines and PUBLIC/PRIVATE Broadcasts. Protected playback returned HTTP 200 with `#EXTM3U` but the harness could not locate a media-playlist reference; the run ended before rotation. Therefore MEDIA-E-06—11 and E-13 remain NOT RUN, E.5 remains INCOMPLETE, and Phase 3.4E remains open. MEDIA-E-12 passes only its static isolated-topology check. Twelve E.5 containers were stopped, unrelated states were verified unchanged, volumes/images preserved, temporary env/token files removed, and free space was 40 GiB. Resume by inspecting the authorized HLS playlist shape without recording grant query values, then rerun actual playlist/segment retrieval before rotation. Do not proceed to 3.4F.
4. 3.4F.1–F.4: PASS / CLOSED. Duplicate/order semantics, retry/DLT/replay, restart reconciliation and singleton media-pipeline ownership are accepted. Distributed fencing remains deferred while deployment requires one shared-database owner; reconsider only if multiple active owners or independent databases are introduced.

The detailed scopes, gates and focused test proposals are in `docs/saas/phase-3.4/IMPLEMENTATION_PLAN.md` and `ACCEPTANCE_CRITERIA.md`. Keep shared StreamManager leases, existing domain models, quota enforcement, PUBLIC/PRIVATE playback semantics and Surveillance compatibility. Phase 3.4 mandatory implementation gates are closed. Production rollout remains a Phase 3.7 gate.

## Phase 3.5 — Playback and WebSocket production hardening

- Preserve explicit PUBLIC consent and PRIVATE membership policy; tested token issuance and HLS media fetch recheck current grant/membership.
- Extend the focused encrypted-key validator check through each supported edge/reverse-proxy configuration and verify token query redaction in those edge logs.
- Add distributed rate limits, audit events and operational log redaction beyond the current in-process limits.
- Keep direct `/media-hls/**` private; allow only reviewed public Broadcast token/media routes behind TLS.
- Gate: completed key-path review, renewal/revocation telemetry, abuse controls and public-route security review.

### Phase 3.5A — Playback edge security (2026-12-03)

**Disposition: focused code and component acceptance PASS; public TLS ingress remains NOT APPROVED and no maintained deployment was exposed.** The supported SaaS Streaming edge is `docker-compose.streaming.yml`, which publishes the Gateway on loopback by default. `frontend/nginx.conf` serves the player SPA only; it is not an API reverse proxy or TLS terminator. No TLS reverse-proxy configuration is checked in. The intended public topology is an existing organization-managed TLS ingress in front of the Gateway, restricted so only that trusted ingress can connect to the Gateway. Do not add a new proxy stack for this phase. The separate `docker-compose.demo.yml` Surveillance profile remains legacy trusted-network-only; its existing MediaMTX host bindings and `/media-hls/**` behavior were not changed and are not approved for public ingress.

For OIDC Streaming, the reviewed Broadcast paths are `POST` and `DELETE /api/playback/{publicId}/session`, plus `GET /broadcast-play/{publicId}/{fileName}` where the file name remains subject to the Stream Service safe-reference validator. `GET /api/playback/{publicId}/token` remains available only for legacy compatibility; OIDC mode returns 410. All other public playback path/method combinations are denied by the Gateway and require authentication. The shared Gateway retains `/media-hls/**` and `/hls/**` routes for Surveillance compatibility, but OIDC Gateway security denies both before routing, and Stream Service OIDC security also denies direct access. There are no Gateway routes for `/internal/**` or `/internal/acceptance/**`; the Stream media-auth callback also retains its exact MediaMTX peer-address check on the dedicated internal Compose network. In Streaming Compose, MediaMTX, Stream Service and acceptance driver ports are not published to the host.

In OIDC Streaming only, the Gateway ignores forwarded-header processing and strips caller-supplied `Forwarded` and `X-Forwarded-*` headers before proxying. The Surveillance legacy profile does not load this filter. The Streaming Compose profile sets `SERVER_FORWARD_HEADERS_STRATEGY=none`; the Gateway does not trust client-supplied forwarding metadata for its access record. A future ingress must overwrite forwarded headers, connect only across the trusted private boundary, and use query-free access logging. Gateway access records include method, path, status and duration, never the query string. The SPA Nginx access format uses `$uri`, not `$request`, and omits the Referer so query credentials are not recorded.

PUBLIC/PRIVATE policy and grant semantics are unchanged; reuse Phase 3.2D and Phase 3.3C.3 acceptance. Current focused tests verify exact Gateway route inventory/security, HLS and acceptance-route denial, query-free access logging and forwarded-header stripping; the existing valid-HMAC HTTP-boundary test still rejects an absolute external encryption-key URI. Docker runtime edge acceptance and Nginx syntax validation were NOT RUN: no service stack or public ingress was started, and no local Nginx binary is installed. The code/config tests do not prove a real external TLS ingress, its source-IP boundary, or its access-log behavior; those remain release checks before public ingress.

### Phase 3.5B — Distributed abuse protection and playback telemetry (2026-12-03)

**Implementation and focused acceptance: PASS; deployment gates remain open.** Gateway OIDC playback routes use atomic Redis token buckets shared across Gateway instances. The Redis service is private to `docker-compose.streaming.yml`, has no host-published port or persistence, uses a password, 128 MiB `noeviction` memory bound and TTL-limited client/policy keys. Redis errors fail closed with HTTP 503; there is no local fallback. This avoids a PostgreSQL write per HLS object request. The current Redis deployment is a single instance: it is not HA, and an empty/restarted Redis state permits a fresh configured burst. Do not expose the maintained deployment publicly.

Default token-bucket policies are separate: session admission 0.10 requests/s with burst 6; grant issuance/renewal 0.50/s with burst 10; authenticated Broadcast playback metadata 2/s with burst 20; HLS requests 10/s with burst 30; and session release 1/s with burst 10. The grant issuance/renewal bucket applies to OIDC session admission, which returns a grant, and renewal; the retired OIDC GET token route is rate-limited before returning 410. There is no unauthenticated Broadcast discovery endpoint. Session admission and renewal continue to use the existing tenant-locked PostgreSQL viewer quota transaction; no quota/session write was added per HLS request. OIDC limiter keys use HMAC-SHA256 of the socket peer IP, or of the resolved client IP when the immediate peer is in explicitly configured trusted proxy CIDRs. XFF is parsed right-to-left; a missing or malformed XFF chain from a trusted peer fails closed instead of grouping viewers under the proxy address. Caller forwarding headers are stripped before proxying, and `Forwarded` is not trusted. Configure the real ingress CIDRs and require it to overwrite XFF before deployment.

Playback admission, denial, renewal success/failure, grant issuance, expiration, revocation and rate-limit outcomes emit fixed-label metrics and privacy-safe audit records. Records exclude client IPs, grants, JWTs, session credentials and credential-bearing URLs. OIDC session/HLS controllers use the shared Gateway policies; Surveillance retains its legacy process-local controls and route behavior.

Focused verification passed: two independent Gateway limiter instances sharing Redis processed 32 concurrent HLS requests with burst 4 (4 allowed, 28 rejected), followed by a successful request after token refill; identity tests cover untrusted spoofed XFF and configured trusted-proxy chains; Gateway access-log tests cover query-grant redaction and downstream header stripping; Stream session/quota lifecycle and audit telemetry tests passed. The existing Phase 3.2D PUBLIC/PRIVATE authorization and Phase 3.3C.3 multi-instance quota evidence was reused; those matrices were not repeated. No full stack, maintained deployment or public ingress was started. External TLS ingress/source-boundary acceptance and live Phase 3.5A edge runtime checks remain mandatory deployment gates. Redis HA, load/soak testing, NAT/shared-IP fairness, IPv6 address rotation resistance, and deployment-specific trusted CIDR validation remain limitations. Phase 3.5C upstream resource bounds have not started.

### Phase 3.5C — HLS upstream resource protection (2026-12-03)

**Implementation and focused component acceptance: PASS; deployment runtime acceptance remains open.** Stream Service bounds each MediaMTX HLS request with a 2-second connect timeout and 6-second JDK request deadline covering response headers and body consumption. Responses are streamed through a bounded reader that rejects an over-limit Content-Length before reading and enforces the same byte ceiling while reading chunked/unknown-length bodies. Defaults are 1 MiB for playlists, 4 MiB for initialization MP4 objects, and 8 MiB for media segments; they are configurable under `stream.hls.proxy.*` with validation ceilings of 4 MiB / 50 MiB / 50 MiB. Eight MiB covers a two-second segment at approximately 32 Mbit/s; deployments with longer segments or higher bitrates must set an appropriate value within the validated cap. The rewritten playlist is checked against its playlist cap too.

The existing 32-request per-Stream-Service semaphore remains the upstream concurrency bound; it is configurable from 1 to 128. Current supported Streaming deployment has one Stream Service owner and no documented multi-replica HLS proxy topology, so a distributed semaphore is not justified. At defaults, maximum simultaneous media response buffers are approximately 256 MiB, plus bounded playlist/init responses and framework overhead. Redirect following remains disabled. Failures/timeouts close response streams, map to bounded gateway/upstream errors, and release the permit in `finally`. Fixed-label metrics count timeout, saturation and rejection categories without URLs or credentials. PUBLIC/PRIVATE grant authorization and token propagation are unchanged; Phase 3.2D and 3.3C.3 evidence is reused.

Focused checks passed: `BroadcastPlaybackHttpIsolationTest` (14 executions, including declared-length and chunked oversize rejection, timeout and client cancellation permit recovery, valid responses, and redirect denial); `BroadcastPlaybackControllerTest` (5 executions, including all 32 permits occupied, excess request rejected and recovery); and `MediaHlsClientTest` (5 executions for bounded readiness reads). The classes were run separately. No application containers or maintained deployment were started; no full regression was run. Runtime validation against MediaMTX for slow/large responses, and production sizing against actual peak bitrate/segment configuration, remain deployment acceptance. Limits are per Stream Service instance; raising replica count multiplies aggregate upstream concurrency and memory ceilings.

### Phase 3.5D — Integrated playback hardening acceptance (2026-12-03)

**Disposition: local isolated acceptance partially PASS; Phase 3.5 remains OPEN.** Exact project `phase34d-20261203044427` and state `/tmp/phase35d-20261203` were used. Before start, all saved image IDs/labels and source fingerprints, especially Ingest Agent, matched the manifest; the Agent image was reused. The isolated stack used OIDC, scoped MediaMTX auth, two Gateways, shared Redis, actual MediaMTX and synthetic Cameras. All host bindings were loopback-only. No maintained deployment or public ingress was exposed.

The live route matrix passed: allowlisted Broadcast playback reached authorization, while direct HLS, internal callbacks, acceptance paths, unmatched routes, wrong methods and anonymous PRIVATE playback were denied. PUBLIC and owner-authorized PRIVATE master playlists, media playlists and MediaMTX segments returned 200; a PUBLIC grant did not authorize PRIVATE media. PUBLIC and PRIVATE segments measured 66,740–101,896 bytes under the 8 MiB cap. Two Gateways shared a rate bucket: across two concurrent HLS bursts with changing caller-supplied forwarded headers, the observed outcomes were 32×200/4×429 and 35×200/1×429, with one HLS bucket key. After a rejected burst, an HLS request through the other Gateway returned 200 after refill. Existing focused trusted-proxy chain and viewer-quota evidence was reused.

The first Redis outage exposed a defect: a pending limiter decision waited for Lettuce reconnect and later admitted the request after Redis recovered. The Gateway now bounds each Redis decision to two seconds and fails closed. Its exact filtered outage test passed. Only the Gateway image was rebuilt; repeat runtime outage admission returned 503 in 2,027 ms and normal admission recovered with 200 in 30 ms. Cross-Gateway PRIVATE renewal preserved the session and rotated the grant. Revocation returned 204, and the second Gateway rejected the revoked grant with 401. Isolated logs showed admission, renewal, expiry and revocation audit event classes. Scanning 15 exact-project container logs found no configured fixture-secret matches; 32 access-log lines contained no query strings.

Browser playback decoded real PUBLIC HLS, continued across session/grant renewal and recovered after interrupting/restarting the synthetic Camera source. Revoking a session returned 204; buffered media continued briefly, and the old grant was rejected with 401. A renewal using the revoked viewer credential returned 409 `PLAYBACK_SESSION_INVALID`; the player had cached that now-invalid grant for its “Try again” action. The frontend now rotates the viewer credential and makes one new admission, which still passes current server authorization, and clears cached authorization on explicit retry. Focused browser retest resumed playback after the authorized re-admission. Browser-visible URL/response/console scan found no internal media credential or session credential exposure. Grant query values were present only in the expected HLS resource requests. Permission removal was verified to reject the old grant, renewal and fresh admission (401); Broadcast disable rejected the old grant (401) and new admission (410). Buffered playback is therefore not evidence of continued authorization. Permission removal does not proactively revoke the stored viewer-session row; its quota seat remains until expiry, while fresh authorization is denied.

A controlled hostile absolute `EXT-X-KEY` URI through the actual Gateway-to-Stream path returned 502 and the external-target canary recorded zero requests. Synthetic valid playlist and segment retrieval returned 200. Under 33 concurrent direct Stream requests, exactly 32 reached the origin and one was rejected (429); a deliberately slow upstream returned 504 at the six-second request bound, and the next valid segment returned 200, demonstrating permit recovery. A valid OIDC bearer accessed the existing private Stream Prometheus endpoint (200) without changing its security; `hls_upstream_requests_total` was present. The unauthenticated host probe remains 401. Focused component evidence for declared-length and chunked oversize, malformed/interrupted response handling and cancellation is reused. The temporary synthetic origin was removed from Stream configuration, and real MediaMTX playback returned 200 afterward.

A temporary TLS shim with a synthetic certificate bound only to loopback verified TLS, the Broadcast allowlist reaching authorization, direct HLS/internal route denial, forwarded-header overwrite, and query-free access logging. The final scan covered 15 exact-project container logs: no exact configured-secret matches; 336 edge access records had no query strings and the TLS query sentinel was absent. The shim is not a supported deployment edge and proves no production source-IP boundary. No supported TLS proxy configuration/image is present in the repository or local cache. Actual external TLS ingress, trusted source boundary and deployed edge logging therefore remain NOT RUN and mandatory deployment gates. Deployment-specific bitrate/segment sizing also remains open.

**Mandatory deployment gates remain OPEN:** external production TLS ingress and its trusted source boundary/operational logs, plus deployment-specific bitrate/segment sizing. Local loopback TLS simulation, edge route/log checks, browser recovery, hostile-key rejection, upstream saturation/deadline/permit recovery and authorized metrics access passed for their isolated scope. The 3.5C component tests and Phase 3.2D/3.3C.3 authorization/quota evidence were reused without repeating completed matrices. The exact isolated project was stopped after acceptance; its volumes, images and evidence were retained. No unrelated environment was changed and no Docker data was deleted. No full regression ran.

## Phase 3.6 — Recording and Analytics

Only enable these services for SaaS after tenant ownership covers parent/child rows, object storage, background cleanup, export and deletion. Otherwise keep their APIs private/inaccessible in Streaming.

## Phase 3.7 — Production readiness

Mandatory production-release checklist carried forward from Phase 3.4:

- Configure and verify per-topic Kafka ACLs, owner/operator DLT access, 30-day DLT retention, and alerts for new DLT/retry exhaustion, growing triage lag/record age and storage pressure. Preserve the bounded OS-authorized replay process and protected audit journal.
- Plan a coordinated maintained Streaming rollout from internal to scoped/http MediaMTX auth. Inventory active Cameras, confirm encrypted per-Camera PUBLISH/READ credentials and callback peer settings, switch the process-wide mode with a maintenance/reconnect window, verify publishers and protected HLS, and retain the tested rollback. The maintained deployment has not been switched.
- Keep MediaMTX, Control API and auth callback private; check dedicated-network subnets and peer assignments. Restrict host/container administration and process inspection. Measure callback capacity/latency and define operating limits.
- Track established RTSP session behavior: retired/revoked credentials reject new connections, while active sessions persist until reconnect or exact operator kick. Define incident response if immediate revocation becomes policy.
- Complete TLS and cookie/domain policy, secrets/key rotation, distributed rate/abuse limits, audit retention, quota operations, tenant suspension/deletion/export, backup/restore, observability, SLOs and incident response. Public ingress remains a separate explicit release gate.

These are deployment and production-readiness requirements, not open Phase 3.4 implementation acceptance. Phase 3.5A–3.5D checkpoints are recorded above. Phase 3.5 remains open until all mandatory runtime and production ingress gates are satisfied.

## Phase 3.3A — Organization and membership management

Identity-service now provides authenticated organization CRUD/read, member listing, role change, removal, leave, invitation create/list/revoke and invitation acceptance. Tenant creation atomically assigns the creator OWNER. Invitation tokens are one-time random values with only their SHA-256 hashes persisted; verified JWT email must match. V2 adds invitation constraints/indexes and deferred active-OWNER guards. Gateway routes are on the Streaming path; Surveillance composition is unchanged.

**Implementation status:** code and focused controller, role-policy and PostgreSQL persistence tests are present. Phase 3.3A.1 persistence acceptance passed against the isolated PostgreSQL 16.13 target; see the follow-up section. Dashboard development can integrate the current contracts. Production onboarding/security gates remain.

### Phase 3.3A.1 — Identity persistence and concurrency acceptance

**PASS for PostgreSQL 16.13 (2026-11-24).** Flyway V1 and V2, V1 fixture upgrade preservation, owner integrity triggers, organization transactions, and invitation lifecycle passed in the explicitly selected `identity_test_db`. Two concurrent OWNER removals and two concurrent self-demotions each yielded one success and one rejection while retaining an active OWNER; concurrent acceptance was single-use. See `IdentityPersistenceAcceptanceTest` and the evidence matrix in `docs/TEST_INVENTORY.md`.

**Database gate:** PostgreSQL 16.13 is the declared Streaming target, and the guarded acceptance passed on it. Phase 3.3B frontend development can proceed against the API; production rollout still needs ordinary release/security gates. Do not change an existing database image/version without a separately reviewed data transition plan.

### Phase 3.3B — Vue Streaming SaaS Dashboard

The existing Vue SPA now includes OIDC-only `/app` routes for organization overview, Cameras, Broadcasts, members/invitations and invitation acceptance. It reuses Keycloak PKCE and the shared Axios client; selected tenant is a request selector and server membership remains authoritative. Surveillance routes and anonymous PUBLIC `/watch/{publicId}` are preserved. PRIVATE watch authorization can retry with an authenticated token and tenant selector.

**Implementation status:** `frontend/npm run build` and the principal isolated OIDC, organization, invitation, Camera/Broadcast and PUBLIC/PRIVATE flows passed. Final remaining browser checks and acceptance decision are recorded in Phase 3.3B.2 below. Public ingress remains disabled.

### Phase 3.3B.1 — SaaS Dashboard browser acceptance: historical preflight

The initial blocked preflight is retained as a historical record in `SAAS_DASHBOARD.md`; it was superseded by a later isolated live run. No Surveillance resources were changed.

### Phase 3.3B.1 — SaaS Dashboard browser acceptance: checkpoint before 3.3B.2

**Status: PARTIAL PASS; Phase 3.3B.1 remains open (2026-11-24).** Browser acceptance used project `phase33b1-saas-acceptance`, isolated PostgreSQL 16.13, Keycloak 26.8.2 and loopback-only host services. Chromium verified PKCE login, organization and invitation flows, Camera/Broadcast management, anonymous PUBLIC and authorized PRIVATE HLS decoding, iframe playback, cross-tenant denials, member revocation, and logout. A callback return-path defect on PRIVATE watch URLs was fixed and checked by the live private flow. Exact outcomes and evidence are listed in `SAAS_DASHBOARD.md` and `../TEST_INVENTORY.md`.

Those remaining checks were completed or classified during Phase 3.3B.2 below. The full Surveillance deployment was not started; its existing containers and volumes were untouched.

### Phase 3.3B.2 — Final SaaS Dashboard acceptance

**Status: PASS; Phase 3.3B is closed for the agreed MVP scope (2026-11-24).** Chromium verified expired-access-token renewal, logout and server-side OIDC session invalidation without redirect loops; private HLS continued across distinct playback grants and expired grants returned HTTP 401; permanent watch and invitation links copied without credentials; Dashboard/player layouts fit desktop, tablet and mobile viewports; and legacy frontend routes worked with `VITE_AUTH_MODE=legacy` without Keycloak. Detailed evidence and exact limitations are in `SAAS_DASHBOARD.md` and `../TEST_INVENTORY.md`.

Direct PRIVATE watch access before sign-in has no in-player login prompt and is deferred UX: viewers authenticate through `/app` before using the permanent PRIVATE link. Full Surveillance backend/media runtime was not started by design; the legacy frontend route check is isolated and does not claim deployment playback. Public ingress remains disabled. At this 2026-11-24 checkpoint, Phase 3.3C had not started.

### Phase 3.3C — Usage & Quotas

#### Phase 3.3C.1 — Plan and quota foundation

**Foundation and PostgreSQL acceptance: PASS (2026-11-25); enforcement had not started at this C.1 checkpoint.** Identity V3 defines the initial plan catalog, per-organization plan assignment and nullable per-metric overrides. Fresh V1→V3 migration and V2→V3 upgrade passed on isolated PostgreSQL 16.13, including transaction rollback and OWNER/membership preservation. Newly created organizations receive the configurable default plan in the organization transaction; existing organizations are not backfilled and resolve through that default. Identity exposes the effective limits to active members at `/api/v1/organizations/{organizationId}/quotas`. The plan catalog defaults are illustrative only. Camera/Broadcast usage and current usage/remaining values were not exposed at that checkpoint. See `USAGE_QUOTAS.md` for later enforcement status and evidence.

#### Phase 3.3C.2 — Atomic Camera and Broadcast quotas

**Implementation status: PASS for focused implementation and isolated PostgreSQL 16.13 acceptance; not production-ready.** Camera Service now counts persisted tenant Camera rows and admits creation inside its own transaction. Tenant creates require an `Idempotency-Key`; a keyed HMAC fingerprint and resulting Camera reference commit atomically. Stream Service serializes enabled-state transitions, counts persisted `enabled=TRUE` Broadcasts, and commits desired state before calling StreamManager. Disable/delete remain available above a lowered quota. Both resource owners use a transaction-scoped PostgreSQL advisory lock keyed by tenant UUID and read effective quota configuration from the shared Identity schema. No Identity HTTP call is made on resource creation or HLS playback.

The owning services expose tenant-authorized no-store usage endpoints, and the Dashboard shows used/limit plus an at-limit message. Backend checks remain authoritative. Isolated PostgreSQL 16.13 tests passed two-transaction last-slot races for Camera and Broadcast, rollback, deletion/deactivation release, lowered limits preserving existing rows, and Camera Flyway V1–V4 with legacy unassigned row preservation. Exact test methods and caveats are in `USAGE_QUOTAS.md` and `../TEST_INVENTORY.md`.

The focused Phase 3.3C.2B acceptance below verified distinct least-privilege DB roles and live media recovery. Before production use, require future plan/override writers to coordinate on the same advisory lock, and complete out-of-band quota update coordination and query/index performance review. If Camera and Stream move to separate databases, replace shared PostgreSQL locking/counts with atomic quota reservations plus idempotency, outbox, reconciliation and compensation. Add audit-controlled quota administration and grandfathering policy for lowering limits below usage. Billing remains out of scope.

#### Phase 3.3C.2B — Runtime acceptance resume

**Status: PASS; closed for focused acceptance (2026-11-25).** The previously passed Camera and Broadcast multi-instance HTTP races, Camera idempotent/conflicting retries, cross-tenant isolation, fail-closed quota-provider outage behavior, Dashboard quota messages, and persisted Broadcast lease reconciliation were retained as historical evidence and not repeated. New isolated PostgreSQL 16.13 acceptance verified separate restricted runtime roles, fresh Flyway startup and an existing-schema synthetic upgrade, and successful live HLS recovery after a failed RTSP start/source restoration and Stream restart. Exact grants, results and limitations are in `USAGE_QUOTAS.md` and `../TEST_INVENTORY.md`.

The isolated role model uses separate `identity_runtime`, `camera_runtime`, `stream_runtime`, and `websocket_runtime` identities plus three per-service migrators. Runtime roles have no superuser/database/role/DDL privileges or cross-service table DML. Identity migrator's database CREATE and Camera/Stream migrators' `public` schema CREATE are narrowly required for existing migrations; application roles have neither. The synthetic RTSP source recovered to playable HLS after a restart, and deactivation released its lease without duplicate slots or orphan processes. No protected deployment was modified; isolated synthetic data and PostgreSQL volumes were preserved. Temporary application/media services were stopped. Out-of-band quota-writer coordination, query/index performance and production rollout remain future work; full regression, public ingress and load/stress testing were not run.

#### Phase 3.3C.3 — Persistent viewer sessions and concurrent viewer quotas

**Implementation and focused acceptance: PASS.** Stream Service persists logical player sessions in `public.viewer_sessions`, admits/renews under the shared tenant transaction advisory lock, binds session grants to tenant/Broadcast/user, validates sessions for every HLS request, and expires/revokes sessions without counting playlist/segment/key fetches. PUBLIC anonymous and PRIVATE membership-bound playback are supported. The Dashboard exposes tenant-scoped viewer usage and a quota-exceeded response. Schema/grants, lifecycle rules, exact tests and runtime evidence are in `USAGE_QUOTAS.md` and `../TEST_INVENTORY.md`.

Acceptance used isolated PostgreSQL 16.13 and synthetic media, including a bounded simultaneous two-instance last-slot race and real browser HLS playback through grant renewal. Disable/delete/visibility changes revoke sessions; bounded cleanup is restart-safe and expires sessions without requiring an explicit browser close. User policy for cross-device identity, distributed anti-abuse limits, plan/override audit UI, and query/index performance review remain future work. Public ingress, billing and payment processing remain out of scope.

## New focused test plan

- Identity: issuer/audience/signature, expired/not-before/wrong-audience, unknown key, user mapping by issuer+subject, disabled users, rotation and revocation.
- Membership: user in multiple tenants, invalid tenant selector, every role, suspended/revoked membership, permission-change propagation.
- Camera IDOR: tenant A cannot list/get/update/delete/check/start tenant B camera; compare response with unknown UUID.
- Broadcast IDOR: create only for owned Camera; get/list/enable/disable/delete/playback details remain tenant scoped; parent tenant mismatch denied.
- Playback: PUBLIC only after explicit consent; PRIVATE anonymous denied; membership/invite access; token scope, audience, expiry, renewal and revocation on disable/delete/privacy or membership change.
- WebSocket: unauthenticated CONNECT, cross-tenant SUBSCRIBE, origin, one-use browser ticket, membership revocation and no cross-tenant event fanout.
- Async: missing/forged tenant, Kafka schema version, resource mismatch, retries/DLQ/scheduler context, executor context leakage.
- Media: malformed path, traversal, tenant A publisher/read denied for tenant B, missing agent token fails Streaming startup, no RTSP credential in event/log/browser.
- Database: composite foreign keys, constraints, RLS absent-context and pooled connection tenant switch.
- Surveillance: isolated legacy fixture verifies current camera CRUD, auto-start, Stream leases, recording, analytics and demo routes. Do not touch production volumes/data.

These are future tests, not executed in Phase 3.1. Keep Java methods, parameterized invocations and assertions as separate counts in reports.

## Pilot exit criteria

Every management/internal route authenticates; every tenant resource operation checks owner/membership; unknown data is quarantined; PUBLIC requires owner consent and PRIVATE denies anonymous; WebSocket and Kafka are tenant-aware; media credentials/path are scoped; no RTSP secret reaches Kafka/browser/logs; rate limits/audit/backup recovery are proven; Surveillance behavior and data remain unchanged; security review approves an exact public route/port allowlist.
# Phase 3.2C cross-transport gate (2026-11-23)

**Status: BLOCKED; Phase 3.2 is not complete and Streaming is not approved for public ingress.** Focused tests now cover tenant-bound STOMP sessions, membership revocation on outbound frames, persisted-owner Kafka routing, spoofed Camera deletion tenant claims, protected HLS proxy behavior with a mocked upstream, and unassigned legacy ownership rows on isolated PostgreSQL. Additive SQL application and manual reverse DDL rollback with all ownership values NULL passed in the disposable database. Legacy Surveillance unit compatibility and both Compose static configurations passed.

The remaining gate is evidence, not a feature expansion: controller-level IDOR coverage is incomplete for Camera update/delete/list/status, Stream start/read/list, Broadcast list/read/delete/playback-info and lease operations. Live STOMP/Kafka delivery, real MediaMTX HLS token expiry/revocation/cross-tenant denial, Flyway startup/history and rollback after ownership assignment are unverified. Do not expose Streaming publicly or claim Phase 3.2 completion until these checks pass in an isolated environment.

Next sequence:

1. Complete the remaining focused controller tests and run each affected Gradle `Test` task separately with exact filters.
2. Add a small isolated two-tenant Kafka + WebSocket integration scenario and verify active-session membership revocation.
3. Add isolated Gateway-to-MediaMTX HLS tests for PUBLIC/PRIVATE, tenant mismatch, expired/tampered grant, disable/delete, membership revocation, segments and keys.
4. Validate Flyway startup/history and restore behavior against disposable databases seeded from supported legacy schema snapshots; only manual pre-assignment reverse DDL has been verified. Do not run migrations on Surveillance/production databases.
5. Review all non-Streaming consumers and internal service credentials before enabling SaaS deployments; Recording, Analytics, search and admin/debug surfaces must remain private until tenant-aware.
6. Only after evidence matrix is all PASS, conduct a separate security review and explicit deployment approval.

### Phase 3.4E.5 final runtime continuation (2026-11-30)

**E.5 remains INCOMPLETE; Phase 3.4E remains open.** MEDIA-E-01—05 and focused E.2—E.4 evidence remain reusable. The HLS playlist traversal defect and the earlier PUBLISH probe attribution problem were corrected in the acceptance harness / HLS client; actual active and overlap PUBLISH authorization, expiry/retirement/revocation denial, both action-substitution directions, cross-Camera and cross-tenant denial, READ overlap, PUBLIC/PRIVATE HLS and grant revocation now have individual runtime evidence. The pinned MediaMTX 1.13.1 targeted RTSP session-kick endpoint was verified in the isolated private Control API and affected only the selected synthetic Camera.

E.5 is not closed: an established session was not observed continuously across retirement/revocation (one kick attempt used an already-absent session ID and returned 404; a separate exact kick returned 200); rotation-specific callback dependency outage remains inconclusive; and sustained unrelated-Camera continuity did not pass because synthetic Camera A intermittently returned an authorized-route HLS master 404 while Camera B remained healthy. Agent state for A was observed STARTING with 78 restarts; the causal relationship to rotation was not established. Lease rows and Broadcast identifiers remained unchanged. The private runtime secret scan found no configured secret values, JWT/Bearer patterns, unmasked RTSP userinfo or grant values in evidence/logs; one Agent log value was the existing `***` redaction. Gateway callback route returned 404 with a valid synthetic tenant token; MediaMTX and Stream Service had no host bindings. Existing Surveillance compatibility evidence is reused; full Surveillance runtime remains optional and NOT RUN. See the E.5 acceptance matrix, runtime harness and `TEST_INVENTORY.md`. No E.5 changes were committed; the maintained deployment stayed on internal auth.

Next bounded work: diagnose and stabilize the isolated synthetic Camera A source/pipeline, repeat only the continuity measurement with an established healthy baseline, and make a controlled established-session retirement/revocation observation against MediaMTX 1.13.1. Resolve or explicitly disposition the E.5 callback-outage acceptance. Do not begin 3.4F until the mandatory E.5 rows are all evidenced.


### Final E.5 remaining-gates acceptance (2026-12-01)

**MEDIA-E-08: PASS.** On MediaMTX 1.13.1 an established synthetic D publisher session remained present through credential retirement; a new attempt using the retired PUBLISH credential was `AUTH_REJECTED`. Explicit revocation likewise left the established session present immediately, while a new authentication attempt was rejected. The private `POST /v3/rtspsessions/kick/{sessionId}` returned HTTP 200 and removed only the selected session. Existing criteria make automatic revoke-to-kick conditional on an immediate-termination objective; no automatic production hook was added.

**MEDIA-E-10: PASS.** The isolated Stream Service container was independently confirmed exited. A real MediaMTX HLS authentication request with a synthetic invalid principal hit the explicit eight-second client bound (curl exit 28) and returned no media. A `finally` path restored Stream Service to healthy, and a subsequent active READ callback probe returned authorized. This is fail-closed timeout evidence, not an HTTP 401 response. The probe was read-only and made no lifecycle/database changes.

**MEDIA-E-13: PASS.** After a three-sample healthy A/B baseline, synthetic Camera D was rotated through bounded overlap and retirement, then rotated and rolled back. Eight samples covered overlap/retirement and five covered rollback. At each sample both unrelated Cameras returned authorized PUBLIC/PRIVATE master playlists, media playlists and three nonempty segments. Their Agent command IDs and restartCount=4 remained unchanged; the exact A/B lease rows were unchanged. This is sampled continuity evidence and does not claim uninterrupted playback between samples. The historical 78-restart observation coincided with FFmpeg RTSP ANNOUNCE 401 rejection; the synthetic RTSP source was readable, making source instability an unsupported explanation. The old probe's live Agent identity reuse could collide with the owned pipeline; the historical per-attempt secret/generation was not retained, so no more specific credential value is inferred. After service recovery the A/B baselines and full sampled continuity were healthy. No production code correction was necessary.

A value-free scan of all 12 isolated E5 container logs and retained evidence found zero configured-secret values, JWTs, or unmasked RTSP userinfo. Four Agent log RTSP userinfo matches were the existing `***` mask. Previous valid MEDIA-E-01—07 and E-09—12 evidence was reused; historical failed/inconclusive rows remain. All isolated E5 containers were stopped; dedicated volumes, verified images and evidence were preserved; unrelated containers were unchanged. Root filesystem free space: 34 GiB. No application tests or image rebuilds were run for these harness-only scenarios.

Residual limitations: established RTSP sessions survive retirement/revocation until the client reconnects or an operator targets the exact session; automatic revoke-to-kick is not implemented because it is not mandatory in the current criteria. Docker/OS administrators and the MediaMTX workload remain trusted; callback peer identity is IP/topology based. Agent process arguments can expose media URLs to privileged host/container inspectors. The maintained deployment remains on internal auth and needs a coordinated maintenance/reconnect rollout. Full Surveillance runtime remains optional and NOT RUN.

**Historical E.5 disposition (2026-12-01):** E.5 and E closed after the remaining mandatory gates passed. F.1–F.4 subsequently closed; see the current Phase 3.4 status above.
