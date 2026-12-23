## Phase 3.4F.4 — Deployment ownership and final acceptance (2026-12-03)

- **PASS — real PostgreSQL singleton lock:** `StreamManagerOwnershipLockPostgresAcceptanceTest.onlyOneStreamManagerOwnsThePostgresSessionLockUntilRelease`, one filtered method/1 execution on the isolated Streaming PostgreSQL 16.13 target. Two independent lock holders could not own the media-manager lock concurrently; after release, the second acquired it. No schema/data mutation was performed.
- **PASS — ownership unit tests:** `StreamManagerOwnershipLockTest`, 3 executions, 0 failures/errors/skips. Covers competing owner rejection, loss of the dedicated DB connection and rejection of subsequent manager work, plus owner check/release.
- **PASS — StreamManager integration:** `StreamManagerLeaseTest`, 14 executions, 0 failures/errors/skips. Verifies lock acquisition before startup lease cleanup and refusal before lease mutation when ownership is unavailable, alongside existing shared lease behavior.
- **PASS — Agent worker guard:** `IngestAgentStreamWorkerTest`, 7 executions, 0 failures/errors/skips. On ownership loss, no Agent start/find command and no stale failure event is emitted. One initial test attempt failed because the test incorrectly expected the worker to propagate an error; the corrected test asserts the intended fail-closed worker behavior. No product defect was found from that test failure.
- **PASS — image provenance:** Stream Service was rebuilt after current F.4 source changes. Image ID `sha256:1334ebefbf48e08a31e0d45e7d07df491a672a588c7092e87b6c46ccac619f50`, tag `surveillance/phase34f2-stream-service:db39e958e00fb44b`; the image's context hash equals the freshly computed source-context hash `db39e958e00fb44b89c63a0444df2e01517ec64f2f104ad7e8448d99d6fcfaf1`. Agent source was unchanged; existing image ID `sha256:a783131076da26a77c445e69b5ad2d2402bc813fbe4fb2ff1a010cb4621c196d`, context `27e18f514747ffb276f2ce127fee46a0f86e42b90a9a4f818526ad8164bc7fd9`, was reused with a matching manifest label.
- **REUSED — multi-instance viewer quota:** Phase 3.3C.3 acceptance verified two Stream instances racing for the last tenant viewer slot returned `[200, 429]`, with persisted usage exactly at limit. No viewer quota code changed; this HTTP admission guarantee is distinct from singleton media pipeline ownership.
- **Topology and cleanup:** Maintained Compose permits service scaling, but Agent-enabled Stream Service startup now obtains the shared PostgreSQL session advisory lock before lease cleanup; a competing owner is rejected. No services were started for F.4. Only the verified `phase34f2-20261202144703` isolated PostgreSQL container was stopped; its dedicated volume and all earlier evidence/images were retained. No unrelated containers were modified. Root free space after the build: 26 GiB.
- **Limits/deferred work:** the advisory session lock is not a fencing token and depends on all instances sharing the same database. An already in-flight external Agent command cannot be canceled by lock loss. Production Kafka/DLT ACLs, retention and alerts, scoped-auth activation, callback capacity, host/container trust, TLS/abuse controls, audit, backup/restore and operations are carried to Phase 3.7. No full regression or completed B/C/D/E/F1–F3 acceptance matrix was repeated.

**Disposition:** F.4 and Phase 3.4 PASS / CLOSED for documented mandatory criteria. Broader historical C1 runtime rows remain NOT RUN/BLOCKED outside the accepted C3–C5 gates; full Surveillance, Search/Recording/OpenSearch, full regression, public ingress and load/stress checks also remain NOT RUN/out of scope.

## Phase 3.5A — Playback edge security (2026-12-03)

Focused acceptance for the supported Gateway edge and Stream Service OIDC route boundary. No Docker services or public ingress were started. `docker compose --env-file /tmp/phase35a-streaming-compose.env -f docker-compose.streaming.yml config -q` passed with dummy interpolation values. The Gateway route inventory is parsed from its checked-in YAML configuration; the SPA Nginx configuration is source-reviewed because no Nginx binary is installed.

- **PASS — Gateway route inventory:** `StreamingRouteInventoryTest.gatewayKeepsLegacyMediaRoutesButOnlyBroadcastPathsArePublicInStreaming`; exact token/session and single-file Broadcast route patterns exist, legacy `/hls/**` and `/media-hls/**` routes remain for Surveillance compatibility, and no internal route is configured.
- **PASS — Gateway access log and forwarded-header boundary:** `StreamingEdgeAccessLogFilterTest.accessRecordOmitsPlaybackQueryAndStripsUntrustedForwardedHeaders`; synthetic playback query grant and spoofed `Forwarded` / `X-Forwarded-*` values are absent from emitted access records and downstream request headers.
- **PASS — Gateway public/private route policy:** `StreamingSecurityConfigurationTest`, 5 executions, 0 failures/errors/skips; PUBLIC playback policy paths reach the controller, while direct HLS, internal callback, acceptance and unmatched playback paths are denied. Session admission/release paths are method-specific.
- **PASS — Stream Service route policy:** `StreamingResourceSecurityConfigurationTest`, 4 executions, 0 failures/errors/skips; exact playback lifecycle methods reach policy controllers, while direct `/hls/**`, `/media-hls/**` and acceptance routes are denied.
- **PASS — encrypted-key rejection:** reused `BroadcastPlaybackHttpIsolationTest.validHmacGrantReachesValidatorAndRejectsAbsoluteEncryptionKeyUri`; one exact source method, 1 case per invocation, executed twice to retain a separate JUnit XML report; both invocations passed with 0 failures/errors/skips. A valid HMAC grant reaches the playlist validator, which rejects the absolute external key URI before any request to that target.
- **REUSED — prior behavior:** Phase 3.2D live PUBLIC/PRIVATE and Gateway HLS/key retrieval plus Phase 3.3C.3 viewer-session renewal, expiry, revocation and multi-instance quota evidence were not repeated.

**Phase 3.5D runtime update:** the exact Gateway public route was exercised through two loopback Gateway instances; direct HLS, internal callbacks, acceptance routes, wrong methods and unmatched routes were denied. The hostile encrypted-key playlist was not injected through the live Gateway-to-Stream path. External TLS ingress remains unavailable and NOT RUN. No maintained deployment was exposed.

## Phase 3.5B — Distributed abuse protection and playback telemetry (2026-12-03)

- **PASS — Gateway client identity:** `PlaybackClientIdentityResolverTest`, 3 cases, 0 failures/errors/skips. Forged XFF from an untrusted peer does not change identity; a configured trusted proxy chain resolves to the original client; missing/malformed XFF from a trusted proxy fails closed rather than collapsing clients into the proxy-IP bucket. Keys contain no raw address.
- **PASS — distributed rate enforcement and recovery:** `DistributedPlaybackRateLimitRedisAcceptanceTest.twoIndependentGatewayLimitersShareAtomicBucketsAndRecoverOnRefill`, 1 test execution against a disposable loopback Redis 8.12 instance. Two independent limiter instances/connections shared one token bucket: with burst 4, 32 concurrent HLS requests yielded 4 HTTP 200 and 28 HTTP 429, the fixed-label counters matched those outcomes, key TTL was positive and at most one hour, and an additional request succeeded after refill. A session POST consumed both the separate admission and grant issuance/renewal policies. Redis used no volume and no deployment network; the container was stopped and auto-removed after acceptance. The pulled Redis image remains cached.
- **PASS — dependency failure:** `DistributedPlaybackRateLimitRedisAcceptanceTest.returnsServiceUnavailableWhenRedisIsUnreachable`, 1 execution against a closed loopback port; the playback request returned 503 and emitted only a fixed policy label.
- **PASS — query-safe edge logging:** `StreamingEdgeAccessLogFilterTest`, 1 case, 0 failures/errors/skips. Playback query grant and spoofed forwarding headers were absent from access output/downstream headers.
- **PASS — session, quota lifecycle and telemetry:** `ViewerSessionServiceTest` 7 executions, `BroadcastQuotaLifecycleTest` 5 executions and `PlaybackTelemetryTest` 1 execution; all 13 passed without skips/failures/errors. Covers admission, successful/failed renewal telemetry, quota-preserving lifecycle, reasoned session/grant revocations, bounded metric labels and credential-free audit output.
- **PASS — compile/static config:** Gateway and Stream Service `compileJava` succeeded. `docker compose --env-file /tmp/phase35a-streaming-compose.env -f docker-compose.streaming.yml config -q` passed with a synthetic Redis password value. No application containers or maintained environments were started.
- **REUSED — prior authorization/quota evidence:** Phase 3.2D PUBLIC/PRIVATE playback authorization and Phase 3.3C.3 two-instance viewer quota/session renewal, expiry and release acceptance were not repeated. No full regression ran.

**Initial attempts:** first Stream test invocation could not clear protected historical binary reports; rerouted reports to `/tmp`. An intermediate lifecycle-test run failed because mocks still expected the previous repository method signature; expectations were updated for reason labels and the final run passed. One intermediate compile attempt used an HTTP servlet-only IP matcher in the reactive Gateway; replaced it with numeric CIDR matching and both production modules compiled. The first TTL assertion did not match Spring Data Redis's `Duration` return type; corrected before the passing runtime run.

**Phase 3.5D runtime update:** two isolated Gateways sharing Redis processed a concurrent 36-request HLS burst with spoofed forwarding headers; 32 returned 200 and 4 returned 429, with one shared HLS bucket key. Normal admission recovered after refill. The first Redis outage run exposed an unbounded Lettuce reconnect wait (request completed as 200 after Redis recovered). A 2-second Redis decision deadline was added; the focused Gateway test passed, only the Gateway image was rebuilt, and a repeat outage returned 503 in 2,027 ms; admission recovered with 200 in 30 ms. PUBLIC and owner-authorized PRIVATE HLS playlists and segments returned 200 through real MediaMTX; cross-tenant grant use and anonymous PRIVATE admission were denied. Cross-Gateway renewal rotated the grant while preserving the session; release returned 204 and a second Gateway rejected its grant with 401. Runtime audit logs included admission, renewal, expiry and revocation event classes. Exact fixture-secret scan found no matches; 32 operational access log lines had no query strings.

**NOT RUN / remaining gates:** Redis HA and load/soak; real production trusted-proxy CIDRs and external TLS ingress; hostile encrypted-key URI through the live Gateway-to-Stream path; real upstream saturation (component semaphore evidence is reused); and browser-visible credential scan. Browser playback decoded live HLS and continued across renewal, recovered after a synthetic Camera interruption, and accepted session revocation; the expected offline overlay did not appear because the player continued/re-admitted, so post-revocation UI recovery remains unverified. The Stream metrics HTTP endpoint returned 401 from the isolated host probe; audit event logs were verified, but runtime scrape access was not. No full regression ran.

# Smart Surveillance Platform — реестр тестов

## Phase 3.5C — HLS upstream resource protection (2026-12-03)

- **PASS — bounded proxy reads and failures:** `BroadcastPlaybackHttpIsolationTest`, 14 executions, 0 failures/errors/skips. Covers valid playlist/segment proxying, redirect denial, over-limit Content-Length and chunked bodies, slow upstream timeout, and permit recovery after oversize, timeout and client cancellation. The fixtures use isolated loopback HTTP servers.
- **PASS — upstream concurrency:** `BroadcastPlaybackControllerTest`, 5 executions, 0 failures/errors/skips. All 32 configured permits were occupied, the next request was rejected, and a subsequent request succeeded after release. Its loopback fixture now uses a concurrent server executor so the test exercises the controller semaphore.
- **PASS — readiness-client reads:** `MediaHlsClientTest`, 5 executions, 0 failures/errors/skips; bounded HLS playlist and segment readiness behavior.
- **REUSED — authorization and grants:** Phase 3.2D PUBLIC/PRIVATE HLS authorization, grant enforcement/propagation and Phase 3.3C.3 viewer-session/quota lifecycle evidence. These acceptance matrices were not repeated.
- **Phase 3.5D runtime update:** actual MediaMTX PUBLIC and PRIVATE master playlists, media playlists and segments were retrieved through Gateway under the configured bounds. Stopping the synthetic publisher produced bounded HLS failure; restarting it restored browser playback. Segment bodies measured 66,740–101,896 bytes against the 8 MiB limit. Focused slow/oversized/chunked/interrupted response and 32-permit/release evidence above was reused rather than repeated.
- **NOT RUN:** full regression, real upstream saturation, load/soak, multi-replica aggregate concurrency and deployment bitrate/segment-size qualification.

## Phase 3.5D — Integrated playback hardening acceptance (2026-12-03)

- **PASS — isolated provenance/topology:** reused verified identity and Ingest Agent images; Agent source and image fingerprints matched. Rebuilt Camera, Stream, WebSocket and Gateway for the current runtime context; after the Redis deadline correction, rebuilt only Gateway. Used OIDC, scoped MediaMTX authentication, shared Redis, actual MediaMTX and synthetic Cameras. All host ports were loopback-only; no maintained deployment was exposed.
- **PASS — Gateway route/authorization boundary:** exact public Broadcast route accepted policy validation; direct HLS, internal callback, acceptance, wrong-method, unmatched and anonymous PRIVATE requests were denied. PUBLIC and owner-authorized PRIVATE HLS master/media playlists and real segments succeeded; PUBLIC grants did not authorize PRIVATE playback.
- **PASS — distributed rate limit and Redis failure:** two Gateway instances shared one Redis bucket. Across concurrent spoofed-XFF/Forwarded bursts, one observed 36-request sample returned 32×200/4×429 and a later sample returned 35×200/1×429; one HLS bucket key was present. After the rejected burst, an HLS request through the other Gateway returned 200 after refill. After correcting the Redis wait, outage admission returned 503 in 2,027 ms and normal admission recovered in 30 ms.
- **PASS — lifecycle and audit evidence:** cross-Gateway renewal preserved the session and rotated the grant; revocation returned 204 and the other Gateway rejected the revoked grant with 401. Logs contained admission, renewal, expiry and revocation event classes. The exact configured fixture-secret scan found zero matches. 32 access log lines contained zero query-bearing paths.
- **PASS — real playback/recovery:** MediaMTX segments measured 66,740–101,896 bytes (8 MiB cap); PUBLIC and PRIVATE paths returned HTTP 200. Browser playback decoded, continued across grant renewal and recovered after synthetic source interruption. Playback credentials remained in session scope.
- **NOT RUN / PARTIAL:** no production TLS ingress existed, so external ingress source boundary and operational edge logs remain mandatory open gates. Hostile encrypted-key rejection was not exercised through a live Gateway-to-Stream response. Runtime HLS saturation was not repeated; the focused 32-permit component test is reused. Browser post-revocation offline/retry behavior was not verified because the player continued/re-admitted without showing its offline overlay; browser-visible credential scanning consequently did not complete. Stream metrics scrape from the isolated host returned 401, though privacy-safe audit event logs were observed. Exact isolated project containers were stopped at completion; its volumes, images and evidence were retained. Unrelated environments were preserved; no Docker data was deleted.

**Initial attempt:** the first concurrency fixture used HttpServer's single-thread executor and could not have 32 handlers blocked upstream simultaneously. The fixture now uses a cached worker pool; the focused class passed with the corrected setup. No application behavior was changed to accommodate the fixture.

## Phase 3.4F.3 — Stream recovery and reconciliation (2026-12-03)

- **PASS — READ baseline diagnosis:** F.3 reused the pre-E.3 Ingest Agent image, which ignored per-pipeline `outputProbeUrl` and `requireOutputProbeCredentials`; ffprobe therefore used PUBLISH credentials for READ and MediaMTX correctly returned 401. The E.5-verified Agent image was reused. No Agent source change or image rebuild was required. Synthetic MediaMTX environment credentials were regenerated without replacing the encryption key; persisted ciphertext remained decryptable and its verification hash matched.
- **PASS — startup lease cleanup regression:** `StreamConsumerLeaseRepositoryTest.restartCleanupRemovesOnlyUnownedLegacyLeases`, 1 JUnit execution, 0 failures/errors/skips. Startup removes only unowned `LEGACY` rows and preserves tenant-owned OIDC leases and Broadcast rows.
- **PASS — Agent reconciliation behavior:** `StreamManagerLeaseTest`, exact filtered class, 12 executions, 0 failures/errors/skips. Includes removing an Agent pipeline without demand, retaining one with demand, and not stopping pipelines when Agent inventory is unavailable.
- **PASS — healthy runtime baseline:** two scoped Cameras owned by distinct tenants had exactly one output-ready Agent pipeline each; both had active generation-1 PUBLISH/READ credentials. PUBLIC and authorized PRIVATE HLS master/media playlists and three nonempty segments each returned HTTP 200.
- **PASS — Stream Service restart:** 14.58 s to convergence, stable command IDs, four lease rows unchanged, and no Agent pipeline restart.
- **PASS — Agent restart:** 20.54 s to convergence, same two command identities and leases.
- **PASS — missing pipeline:** recovery in 9.02 s with the same command identity.
- **PASS — repeated reconciliation:** three samples retained exactly two pipelines and four leases.
- **PASS — orphan and final-demand cleanup:** a Camera with no demand was removed from the Agent within the 12 s observation bound while the other tenant's pipeline/lease remained. Normal removal of the last demand then left zero Agent pipelines and preserved ownership.
- **Confirmed corrections:** startup cleanup had deleted every `LEGACY` consumer row, including tenant-owned OIDC leases; it now deletes only rows with no tenant owner. Stream Service lease reconciliation did not inventory Agent pipelines surviving its downtime; it now compares Agent inventory with desired leased Cameras and stops only orphans. Agent inventory errors fail closed and are retried at the next interval.
- **Secret scan and cleanup:** 12 exact-project container logs (~4.24 MB), retained evidence and synthetic configured secret values were scanned in memory. Corrected scan found zero configured-secret, JWT/Bearer, grant-query or unmasked RTSP-userinfo matches. An initial broad scan's one match was the nonsecret `KEYCLOAK_ADMIN_USERNAME`. The exact 12 containers were stopped; volumes/state/images and evidence were preserved, unrelated environments unchanged, free disk 28 GiB.
- **Historical failure retained:** the initial old-image READ 401 / HLS 404 and early orphan cleanup failure are preserved in the append-only evidence. No B/C/D/E or F.1/F.2 matrices or full regression suite were repeated. F.4 and distributed fencing were not started.

## Phase 3.4F.1 — Streaming event duplicate and ordering behavior (2026-12-02)

- **PASS — Camera status handling:** `CameraStatusTenantEventTest`, one filtered Gradle invocation; JUnit XML: 6 executions, 0 failures/errors/skips. Covers persisted tenant ownership, no mutation/publication for equal/older timestamps or a deleted Camera, accepted source event time, and the Camera DB mutation remaining transactional.
- **PASS — event timestamp propagation:** `StreamEventConsumerOrderingTest.forwardsSourceTimestampSoStatusPersistenceCanRejectRedeliveryAndStaleEvents`, one exact method; 1 execution, 0 failures/errors/skips.
- **PASS — stale lifecycle events:** `CameraEventsConsumerTenantTest.staleRegisterAndUpdateAfterDeletionCannotRecreateAutoStartLease`, one exact method; 1 execution, 0 failures/errors/skips. Current persisted DELETED tombstone suppresses stale auto-start work.
- **PASS — repeated reconciliation:** `StreamManagerLeaseTest.duplicateAutoStartReconciliationReusesPipelineAndStableLeaseIdentity`, one exact method; 1 execution, 0 failures/errors/skips. It verifies the stable auto-start lease identity and same active Camera session.
- **PASS — PostgreSQL ordering/transaction acceptance:** `CameraStatusOrderingPostgresAcceptanceTest.staleAndDuplicateUpdatesCannotOverwriteNewerStateAcrossTransactions`, one exact opt-in method on isolated PostgreSQL 16.13; 1 execution, 0 failures/errors/skips. Independent transactions raced old/new timestamps; newer state won, committed redelivery was a no-op, and rollback left an event eligible for retry. The production tenant-scoped JPQL guard is asserted by the test. The test's synthetic table was removed afterward.
- **Semantics:** REGISTERED/UPDATED/DELETED are current-state reconciliation requests, deduplicated by authoritative owner/tombstone and stable lease/Agent identities. Stream status DB mutation and `lastStatusChangedAt` watermark are one conditional update; no separate event inbox is required. Notifications remain at-least-once snapshots. No exactly-once guarantee is claimed.
- **PASS — actual Kafka process-restart redelivery:** isolated F.2 Kafka 3.9.1/Camera runtime acceptance observed a fresh listener receipt while the source offset remained uncommitted, SIGKILLed the Camera consumer during the isolated PostgreSQL outage, restored PostgreSQL, waited through Kafka's 45-second dead-member timeout and verified the pending record was received again and the group offset advanced from 27 to 28. The runner also verified resulting state. See F.2 evidence below.
- **NOT RUN:** broader Agent-vs-lease restart reconciliation; multi-manager fencing; B/C/D/E matrices; full regression. No exactly-once guarantee is claimed; notification delivery remains at-least-once.
- Stream Service's first filtered invocation could not clear older `nobody`-owned Gradle result files and therefore executed no test. A task-local Gradle init script redirected results to a fresh Phase 3.4F.1 output directory; the exact test then passed. Existing generated result files were not chmodded or deleted.

## Phase 3.4F.2 — Kafka retry, DLT and replay acceptance (2026-12-02)

- **PASS — focused tests:** `StreamingKafkaRetryPolicyTest`, 2 cases; `StreamingDltReplayTest`, 4 cases; both filtered common-kafka runs passed. Camera, Stream and WebSocket `compileJava` tasks passed separately. Python syntax compilation and `git diff --check` passed. No full regression was run.
- **PASS — actual broker retry/DLT:** isolated Camera Service on Kafka 3.9.1 retried a transient PostgreSQL failure three times at the documented one-second interval and routed the record to `stream.events.DLT` with the expected partition/origin and event/tenant metadata.
- **PASS — operator replay:** unauthorized OS identity was rejected without appending to the source topic. After DB recovery the authorized replay was broker-acknowledged and applied by the normal Camera listener. Replaying the same DLT coordinate was rejected and did not append another source record.
- **PASS — stale replay/follow-up:** replay of an older event left the newer OFFLINE Camera status unchanged; the later valid event continued through the listener.
- **PASS — physical redelivery (closes F.1 runtime gate):** event was observed before SIGKILL while group offset was still at its source offset; after PostgreSQL recovery and Kafka's 45-second membership timeout the new Camera process re-read the pending record and committed offset 28 (from 27). The final harness asserted a fresh pre-kill receipt, post-restart receipt, monotonic offset advancement and resulting Camera state.
- **Harness corrections:** preserved failed attempts exposed an insufficient retry wait, incorrect external advertised listener, non-volume-backed Kafka log directory, Kafka group output column mismatch and too-short post-SIGKILL rebalance timeout. The final tail-only run reused prior valid broker/replay evidence rather than rerunning those passing scenarios.
- **Secret scan:** six exact-project container logs (~4.25 MB) and retained evidence had zero JWT/Bearer, RTSP userinfo or exact credential-secret matches. A first broad scan matched the nonsecret Keycloak admin username by name; the corrected scan excludes usernames and found zero secrets. No values were retained in evidence.
- **Evidence and cleanup:** append-only `acceptance-evidence/phase34f2-20261202/evidence.jsonl` includes historical failed attempts and final PASS rows, is mode 0600 and 9.6 KB. Only project `phase34f2-20261202123238` was used; all its containers were stopped, volumes/images preserved, and unrelated states unchanged. Root free space: 31 GiB.
- **Disposition:** F.1 and F.2 PASS / CLOSED for documented scope. Production Kafka DLT ACL, 30-day per-topic retention and alert rules remain deployment/operator requirements and were not applied to the maintained broker. F.3 and broader Agent/lease reconciliation were not started.

## Phase 3.4E.5 resumed HLS and selective runtime acceptance (2026-11-30)

- **PASS — HLS parser regression:** `MediaHlsClientTest`, one filtered class invocation; JUnit XML: 5 tests, 0 failures, 0 errors, 0 skipped. Covers query-bearing rendition and segment references, credential propagation, bounded legacy alias, external/traversal rejection and nonempty segment readiness. `python3 -m py_compile scripts/phase34-acceptance/phase34e5-rotation.py` also passed after removing a shadowed obsolete helper.
- **Confirmed HLS baseline blocker:** the authorized root playlist is a valid master playlist containing `#EXT-X-STREAM-INF` and a relative `.m3u8` URI with a grant query. Its child media playlist has `#EXTINF` and `.ts` segment references with grant queries. The first harness treated the entire reference (including query) as its filename suffix. The revised traversal parses `urlsplit(reference).path`, follows only same-Gateway-origin relative URLs and requires three nonempty segment responses. Both synthetic tenants then passed PUBLIC/PRIVATE playlist and segment retrieval. Historical failed attempt remains in the evidence log.
- **PASS — scoped READ overlap subset:** real MediaMTX 1.13.1 HLS master/child-playlist/range-segment requests accepted both READ generations during overlap and rejected Tenant A’s credential on Tenant B’s path. Existing PUBLIC A and authorized PRIVATE B playback each returned three nonempty segment samples during this READ rotation.
- **PASS — expired READ subset:** after the overlap elapsed and the old row was RETIRED, a real MediaMTX-backed HLS readiness request using the old credential was denied while the active generation succeeded. This does not prove RTSP publish/read expiry behavior.
- **PARTIAL — established RTSP session termination:** MediaMTX 1.13.1 accepted `POST /v3/rtspsessions/kick/{sessionId}` with HTTP 200 for the exact synthetic Camera A publisher session. Agent republished Camera A and Camera B's original session remained. This manual kick was not triggered by credential retirement/revocation; established-session persistence after retirement/revocation is still NOT RUN.
- **INCOMPLETE — PUBLISH overlap:** the runtime driver's aggregate old/new/cross-tenant assertion failed. Inspection found its same-Camera probe reuses the live Camera ID and does not persist each probe's outcome, so it cannot attribute authorization to the candidate credential generation without risking interference with the owned pipeline. No conclusion that the product denied valid overlap is drawn; PUBLISH overlap/cross-action runtime acceptance remains unproven. The prior failed attempt is preserved.
- **PARTIAL — secret scan:** scanned the E.5 evidence JSONL and three hours of logs for JWTs, bearer values, RTSP userinfo, grant-query values and exact Compose secrets. Evidence matches: 0. Logs: 0 JWT/bearer/grant-query values, 0 exact Compose-secret matches; two RTSP-userinfo patterns were both the literal redaction mask. Agent status checks also required the output URL to be masked. Full API/playlist/log scan during every failure and revocation scenario remains NOT RUN.
- **NOT RUN / pending:** PUBLISH overlap and retired RTSP denial; established-session behavior after retirement/revocation; grant renew/revoke during READ rotation; dependency failure; interruption at activation/switch/retirement and rollback; sustained unrelated-Camera observation across PUBLISH rotation/recovery; full MEDIA-E-11 scan matrix. MEDIA-E-12 remains limited to private isolated topology/static deployment checks; full Surveillance runtime remains optional and NOT RUN.
- **Reused:** prior E.2–E.4 and MEDIA-E-01—05 evidence, PostgreSQL preparation concurrency, focused rotation lifecycle tests and the three corrected worker tests. None were repeated. No full regression, load/stress or unrelated acceptance suite was run.
- **Cleanup complete:** stopped only the dedicated `phase34e5-20261130094701` project (12 containers); dedicated volumes/images and append-only evidence preserved, unrelated container states unchanged. Removed only the mode-0600 temporary `harness-state.json` and `compose.env` that held synthetic acceptance credentials. Other state files and the dedicated volume remain. Root free space after cleanup: 36 GiB.

E.5 and Phase 3.4E remain **INCOMPLETE**. Next action: correct or replace the PUBLISH probe so authorization is measured without reusing or disrupting the live Camera pipeline, then complete the remaining documented MEDIA-E-06—13 scenarios.

## Phase 3.4E.5 isolated rotation driver and runtime attempt (2026-11-30)

- **PASS — focused driver isolation:** `MediaCredentialRotationAcceptanceControllerTest`: 5 JUnit executions, 0 failures/errors/skips. Verified absence without the profile, absence without the enable property, wrong-token rejection, and no raw credential in prepare/read-probe responses.
- **PASS — focused StreamManager lease behavior:** exact `publisherRotationKeepsCameraSessionAndLeasesWhileRequestingOnlyThatPipelineStop`: 1 JUnit execution, 0 failures/errors/skips.
- **PASS — harness syntax/static Compose:** Python bytecode compilation passed for `runtime.py` and the E.5 driver; isolated Compose `config -q` passed. Gateway has no `/internal/acceptance/rotation` mapping; E.5 override removes Stream Service host bindings and enables Control API only in the isolated internal network.
- **PASS — isolated setup only:** 12 dedicated containers were started and later stopped. Keycloak/Identity fixtures for two synthetic tenants and Cameras were created through APIs; authenticated pipeline acquisition and PUBLIC/PRIVATE Broadcast creation succeeded.
- **FAIL — baseline protected HLS:** first admission playback response was HTTP 200 with `#EXTM3U`, but no media-playlist reference matched the harness parser. Rotation was not started. This remains a runtime acceptance blocker; it is not MEDIA-E-06 PASS evidence. Sanitized attempt and cleanup records: `acceptance-evidence/phase34e5-20261130/evidence.jsonl`.
- **NOT RUN:** MEDIA-E-06 through E-11 and E-13 runtime scenarios, including actual overlap/new-vs-old callback authentication, expiry/revocation, established RTSP session/Control API kick, grant/quota continuity under READ rotation, dependency failure, interrupted rotation/rollback and sustained unrelated Camera observation. MEDIA-E-12 is PASS only for static private Compose topology and isolated no-host-binding configuration; full Surveillance runtime remains NOT RUN/optional.
- **Cleanup:** only the dedicated `phase34e5-20261130094701` project was stopped (12 containers); unrelated container states were unchanged; dedicated volumes and verified image were preserved. Temporary env and acceptance-token files were removed. The isolated volume retains only synthetic encrypted credential rows, with all services stopped. Root available space: 40 GiB.
- **Not repeated:** completed B/C/D and E.2–E.4 matrices, 3 corrected worker methods, PostgreSQL preparation concurrency, and the already-passing focused E.5 lifecycle tests. No full regression or load/stress testing.

E.5 and Phase 3.4E remain INCOMPLETE. Next action is to inspect the authorized HLS response format and make only the justified parser or playback correction, then resume mandatory rotation runtime checks.

## Phase 3.4E.4 scoped-auth rollout and rollback (2026-11-30)

**PASS / CLOSED for isolated E.4 scope.** This used the maintained Streaming Compose profile in dedicated project `phase34e4-20261130065123`, synthetic persisted Cameras for two tenants, verified local images, isolated PostgreSQL/Keycloak/Kafka and a synthetic RTSP source. The actual maintained deployment and all existing Surveillance/production resources remained unchanged.

- **REUSED —** exact filtered Java method `MediaCredentialPropertiesTest.scopedAndInternalModesRequireMatchingMediaMtxAuthentication` passed previously (one method/one execution, zero failures/errors/skips). It validates matching `internal`/`internal` and `scoped`/`http`, rejects mismatches, and requires scoped encryption/peer configuration. It was not rerun because Java configuration code was unchanged in this runtime task.
- **PASS —** `python3 -m py_compile scripts/phase34-acceptance/runtime.py scripts/phase34-acceptance/phase34e4-rollout.py` after harness changes; no broad tests ran.
- **PASS —** maintained Streaming Compose static validation in internal and scoped modes, including callback target `http://10.248.1.3:8094/internal/media-auth/authorize`; no MediaMTX host binding. `docker compose -f docker-compose.demo.yml config -q` passed and `docker-compose.demo.yml` plus `docker/mediamtx.yml` were unchanged.
- **PASS — internal baseline —** two owner-bound Cameras/pipelines, PUBLIC/PRIVATE Broadcasts, exact four shared lease rows, actual master playlist/media playlist/nonempty segment (HTTP 200), Camera ownership, Broadcast IDs and watch URLs recorded.
- **PASS — scoped rollout —** actual MediaMTX 1.13.1 callback through the dedicated network; exact callback peer mapping; four ACTIVE generation-1 per-Camera PUBLISH/READ credentials reused; two pipelines RUNNING; owner/Broadcast/watch URL/lease rows unchanged. PUBLIC and authorized PRIVATE master playlist, media playlist and nonempty segment all returned HTTP 200. Shared legacy publish and read credentials each returned explicit RTSP 401 for both tenant paths. MediaMTX had zero host bindings.
- **PASS — rollback —** same image restored `internal`/`internal`; two pipelines and actual HLS playback recovered. Scoped credentials, Camera owners, Broadcast IDs/watch URLs and lease rows persisted.
- **MEASURED —** isolated stop/switch/reacquire/playback 34.404s; rollback 22.108s. These are scenario durations, not a production outage estimate or zero-downtime claim. Controlled Broadcast disable revoked previous synthetic viewer sessions; new session admissions/playback worked afterward. Existing grant/quota behavior evidence was reused, not repeated.
- **SURVEILLANCE — PASS for static configuration/separation; full runtime NOT RUN (optional).** The demo Compose model remains valid and unchanged; Surveillance has its own MediaMTX service/config and no principal is configured as a Streaming tenant credential. Existing focused legacy Surveillance compatibility evidence remains applicable.
- **EVIDENCE —** `acceptance-evidence/phase34e4-20261130/evidence.jsonl` is append-only, mode 0600, 23,740 bytes, 36 JSONL records. It retains failed setup/runtime attempts plus final PASS records and sanitized root-cause/Surveillance/secret-scan rows. Secret scan found zero RTSP userinfo, bearer values, JWTs or password/secret assignments. No large generated artifact was retained.
- **CLEANUP —** all 11 project containers stopped, dedicated volumes preserved, unrelated container states unchanged; root free space 41 GiB.

## Phase 3.4E.5 scoped credential rotation implementation (2026-11-30)

**IMPLEMENTED IN PART / INCOMPLETE.** E.4 was committed as `116d0195e7207f074ef151e9c699acff478cb750` before this checkpoint. Changes reuse `media_credentials` and its existing constraints/locking; no new migration, API endpoint, secret mechanism, MediaMTX configuration change, or maintained-deployment switch was made.

- PASS — filtered `MediaCredentialServiceTest` class: 13 JUnit executions, zero failures/errors/skips. Covers existing lifecycle/path behavior plus bounded overlap and transactional rollback success/expired-predecessor rejection.
- PASS — exact `MediaCredentialServiceTest.prepareRotationRequiresOneActiveGenerationAndCreatesOnlyOnePreparedReplacement`: 2 executions, zero failures/errors/skips.
- PASS — exact `IngestAgentStreamWorkerTest.scopedStartCommandCarriesSeparateCameraBoundPublishAndProbeCredentials`: 1 execution, zero failures/errors/skips; also verifies stable Camera/generation desired-state ID.
- PASS — filtered `IngestAgentClientRotationTest`: 2 executions, zero failures/errors/skips; a stale scoped Agent command is stopped and replaced for the same Camera, while a matching generation is reused.
- Harness correction — the first `IngestAgentClientRotationTest` run failed both cases because the fixture left the Agent base URL at its default localhost value. The fixture now sets `http://agent.test`; the two intended request-flow tests then passed. No production code change was made for this fixture failure.
- PASS — fresh local PostgreSQL 16.13 temporary cluster: the filtered Flyway acceptance applied V1–V6 to the isolated database; the filtered `MediaCredentialPostgresAcceptanceTest.concurrentRotationPreparationSerializesToOnePreparedVersionInPostgres` passed (1 execution, zero failures/errors/skips). Two independent transactions raced preparation; exactly one produced generation 2 PREPARED while generation 1 remained the sole ACTIVE row. The cluster was stopped after the checks; no existing database, volume or container was used.
- BASELINE ISOLATION — the three previously failing methods were run separately at detached E.4 commit `116d0195e7207f074ef151e9c699acff478cb750`, with JDK 21.0.13 and Gradle 8.14.2. All three failed there too (one execution each, zero skips/errors): `retriesAfterTemporaryAgentCommunicationFailure` and `recreatesMissingPipelineWithTheSameCommandId` expected `started`, but the mock saw only `reconnecting` and `stopped`; `doesNotPublishRunningBeforeHlsIsReady` stubbed/verifies `isReady(cameraId)`, while the E.4 worker calls `isReady(tenantId, cameraId)` (tenant was null). The shared test helper used this stale one-argument overload, causing the recovery tests' readiness to remain false. This is a pre-existing test-fixture defect, not an E.5 production regression.
- FIXTURE CORRECTION / PASS — only the affected test stubs/verifications now target `isReady(null, cameraId)`. Each of the three exact methods was rerun separately on the E.5 tree; each produced one JUnit execution, zero failures/errors/skips. No production worker behavior changed. This resolves the worker-test blocker and validates the internal-mode recovery assertions against the actual overload. The detached worktree was removed after recording the results.
- Compilation passed as part of filtered Gradle test tasks. Gradle's default report directory contained stale binary reports owned by `nobody`; focused runs used a temporary `/tmp` results directory and did not delete or alter those prior reports.
- NOT RUN — concurrent activation/rollback interruption beyond reused E.2 PostgreSQL activation-lock evidence; real MediaMTX 1.13.1 old/new credential overlap and retired RTSP/HLS request rejection; established RTSP session survival/targeted termination; PUBLIC/PRIVATE playback during READ rotation; dependency failure and interruption recovery runtime; unrelated Camera continuity; runtime secret scan. Existing E.2/E.3/E.4 evidence is reused only for unchanged callback, grant, quota, topology and lease guarantees.
- Runtime preparation — an isolated `phase34e4-20261130090803` state was prepared with synthetic credentials, and only the changed Stream Service image was built successfully. No runtime container was started. The existing E.4 harness has no invocation path for E.5's non-public `StreamManager.rotateMediaCredential` / rollback hooks; there is intentionally no credential-management route or operator command. Direct DB lifecycle edits would bypass the logic under test and would not provide valid runtime evidence. The isolated state contains no persisted evidence; its generated credentials are temporary and are removed after this run. No existing container or volume was changed.

E.5 therefore remains open. The two-minute default overlap uses the scoped Agent worker's five-second maximum reconnect delay, HLS readiness timeout (30s), and a 60s margin, with a five-minute hard cap. The cap needs focused MediaMTX runtime acceptance before it can be treated as operationally validated. The current exact worker reliability tests pass after correcting the pre-existing overload mismatch in their fixture.

Earlier failures are historical, not acceptance results: Docker automatic address-pool exhaustion; placeholder image tags; a false positive on intentionally redacted `user:***@`; missing isolated encryption-key input (application failed closed correctly); callback routing through a dual-homed DNS target (actual publish 401); and harness assumptions about already-persisted scoped credentials/viewer sessions. Corrections were limited to the isolated helper or the justified callback default in the maintained Streaming Compose profile; the peer guard was not weakened. The process-wide MediaMTX mode means a real single-instance deployment switch needs a coordinated maintenance/reconnect window. The actual deployment remains in internal mode. E.5 rotation, established-session behavior and Phase 3.4F were not run.

## Phase 3.4E.3 scoped credential distribution and integration (2026-11-30)

- **PASS / CLOSED for E.3 scope.** Implementation connects persisted-owner per-Camera credential issuance/reuse to StreamManager, sends separate PUBLISH and output-probe READ values to Agent, and resolves Broadcast READ credentials only after existing grant/resource/session/quota checks. Internal mode remains the default; scoped mode validates required config and does not fall back to shared credentials. StreamManager retains its Camera UUID key and consumer lease identity.
- Reused historical implementation verification: 11 targeted Java invocations/cases and 2 focused Rust `per_pipeline` cases passed (27 filtered). The Java scopes were active credential reuse (1); URL construction/validation (2); deployment-mode config (3); Agent publish/probe command separation and redaction (1); HLS READ on master/media/segment (1); authorization ordering and playlist-secret exclusion (1); and StreamManager acquire reuse/scoped lease identity (2). No E.2 or B/C/D regression matrix was repeated.
- PASS — isolated PostgreSQL 16.13 exact filtered method `MediaCredentialPostgresAcceptanceTest.concurrentFirstResolutionReturnsOneActiveCredentialPerCameraAction`; independent transactions resolve one same ACTIVE generation-1 credential with no duplicate issuance. Only the selected method executed.
- PASS — Keycloak 26.8.2 preflight: dedicated `phase34c3-acceptance-cli` client, expected issuer/audience/email claims and normal authenticated Camera API access for both synthetic tenants. The previous failure was a fixture mismatch: imported `streaming-vue` disables Direct Access Grants; host port 18180 was also occupied by an unrelated Keycloak. Fresh dedicated project/volume and port 18181 corrected it without changing application security.
- PASS — normal tenant-scoped Camera registration and persisted owner resolution; StreamManager acquired two tenant-owned Cameras. PostgreSQL has exactly 4 ACTIVE generation-1 credentials (PUBLISH and READ per Camera), 2 canonical owner paths, and one Broadcast lease per Camera. Repeated starts retained the Agent command IDs and exactly two pipelines.
- PASS — real MediaMTX 1.13.1 publishing for both tenants and per-Camera read-probe authorization. Two publish events and 144 read events were recorded. The deployment's legacy shared publisher and reader principals each received RTSP 401.
- PASS — PUBLIC A and authorized PRIVATE B fetched protected Broadcast master playlists, media playlists and nonempty media segments (all HTTP 200; 32,317 bytes each). Cross-resource grant substitution and anonymous PRIVATE admission returned 401. Session release returned 204 and invalidated both grants (old HLS requests returned 401).
- PASS — a real cross-tenant owner lookup initially surfaced 403 from Camera as Stream HTTP 500. Stream now maps both Camera 403 and 404 to hidden-resource 404. Exact test `StreamTenantAuthorizationTest.forbiddenCameraOwnershipLookupIsHiddenBeforeStreamManagerAccess` passed; JUnit XML contained one selected method, zero failures/errors/skips, and verified no manager side effects. Owner API reads returned 200 and wrong-tenant Stream reads returned 404 for both fixtures.
- PASS — runtime secret review: Agent status user/password are `***`; no unredacted RTSP URL userinfo was found in captured service logs; HLS content contained no internal media credentials; sanitized evidence scan found 0 matches for 26 candidate secrets, no URL userinfo and no large generated artifacts. Evidence file is mode 0600.
- Runtime harness correction: synthetic source MediaMTX had `path: all`, which is a literal path in pinned 1.13.1; this caused source publisher and Agent input 401s. The fixture alone now uses an empty any-path value; actual tenant publish/read and playback then passed. Historical failures are preserved in the append-only JSONL.
- Build/runtime: only Stream Service was rebuilt after the focused ownership mapping correction. Reused verified Camera, Agent, PostgreSQL, Keycloak, MediaMTX and FFmpeg images. The maintained Streaming profile stayed on internal auth. Isolated containers were stopped; dedicated PostgreSQL/Keycloak volumes and images were retained.
- Reused existing evidence: all 11 Java/2 Rust E.3 focused cases before runtime, E.2 PostgreSQL schema/crypto/callback/network evidence, D canonical paths, protected playback/quota/revocation/lease evidence, and B/C AUTH/Kafka/WebSocket matrices. No AUTH-01—09, ENV-01—10, KAFKA-01—10, WS-01—03 or MEDIA-D-01 reruns occurred.
- **Still NOT RUN / pending:** E.4 maintained Streaming profile rollout; E.5 overlap rotation, retired credential/established RTSP session behavior and unrelated active Camera continuity; full regression, load/stress, optional Search/Recording/OpenSearch and 3.4F. E.3 closure does not complete the full MEDIA-E-01—13 matrix or Phase 3.4E.

## Phase 3.4E.1 media credential design (2026-11-29)

- **DESIGN ONLY; no application source changed, no tests or runtime acceptance executed.** Reviewed the pinned MediaMTX 1.13.1 auth configuration, Streaming/demo Compose wiring, Stream Service playback/ownership and Agent publish/probe credential flow, plus existing Identity membership capabilities.
- Deliverables: `docs/saas/phase-3.4/MEDIA_CREDENTIAL_ARCHITECTURE.md`, `MEDIA_CREDENTIAL_ROTATION.md`, `MEDIA_CREDENTIAL_IMPLEMENTATION_PLAN.md`; acceptance matrix and roadmap/risk register updates are in their existing documents.
- The existing MEDIA-D-01 and focused 3.4D results remain historical evidence for unchanged path, Broadcast grant, quota, lease and private-ingress behavior. They do not count as credential-scope, HTTP callback, overlap, retirement or established-session acceptance. Do not repeat D scenarios unless E changes the covered behavior; run only the new mandatory E matrix for changed guarantees.
- Phase 3.4E.1 design documents are committed at `79d909473b076860ce630a63e8332a68ab75814a`.
- **NOT RUN at E.1:** all credential runtime scenarios, MediaMTX reload/session experiments, performance/load checks, application tests/builds, Compose operations and container actions. E.1 was design only; E.2 implementation began in the following checkpoint.

## Phase 3.4E.2 scoped credential foundation (2026-11-29)

- Implemented Stream Service credential persistence/lifecycle and a dormant OIDC-only MediaMTX HTTP authorization endpoint. MediaMTX remains configured for internal auth; no containers or databases were started and migration V6 was not applied outside the isolated H2 test fixture.
- PASS — `:services:stream-service:compileJava` (one production compile task; dependencies up-to-date).
- PASS — one filtered `:services:stream-service:test` invocation with only four selected classes: `MediaCredentialCryptoTest` (2 cases), `MediaCredentialServiceTest` (9), `MediaMtxAuthControllerTest` (2), and `MediaCredentialRepositoryTest` (5); **18 cases total, 0 failures, 0 errors, 0 skipped**. JUnit XML contained only those four classes. Coverage includes AES-GCM/verifier and secret-safe serialization, persisted owner/action/path binding, lifecycle transitions, auth callback decisions, H2 constraints, expiry/revocation lookup and transaction rollback.
- PASS — `docker compose -f docker-compose.streaming.yml config --no-interpolate -q`; no deployment or MediaMTX auth configuration was changed.
- PASS — `git diff --check`.
- Initial attempts: test compilation first failed because runtime-only H2's datasource class was imported at compile time; corrected to Spring `DriverManagerDataSource`. The next run had three fixture/verification failures, then one serialization expectation failure; corrected tests passed in the final run. No production defect was indicated by those failed fixture attempts.
- **NOT RUN / OPEN:** apply and validate V6 against an isolated PostgreSQL database; actual HTTP route/security test through the web stack; MediaMTX-to-callback request; caller isolation from other containers on the shared Compose network; Agent/HLS distribution; runtime rotation; all MEDIA-E-01—13. Phase 3.4E remains OPEN, and E.2 is not closed pending the migration and callback isolation checks.

### E.2 acceptance follow-up — PostgreSQL, callback boundary and focused HTTP stack (2026-11-29)

- PASS — `MediaCredentialFlywayPostgresAcceptanceTest.flywayAppliesExistingStreamMigrationsThroughV6OnPostgres`: one filtered test used a fresh isolated PostgreSQL 16.13 database and the actual Flyway library; V1–V6 were recorded successful. An initial test attempt used an incorrect filesystem location, which loaded zero migrations; its explicit V6 assertion failed, the location was corrected to `classpath:db/migration`, and the final run passed.
- PASS — direct PostgreSQL 16.13 probes verified generated table/indexes, action/state/timestamp constraints, generation uniqueness, one ACTIVE and one OVERLAP per Camera/action, Stream runtime CRUD on `media_credentials`, no runtime read of Flyway history, and rollback. The intended absence of a Camera FK across service ownership is recorded. See `acceptance-evidence/phase34e2-20261129/evidence.jsonl`.
- PASS — `MediaCredentialPostgresAcceptanceTest` (2 tests) against the isolated PostgreSQL DB: concurrent first issuance with both transactions seeing an empty scope left exactly one generation-1 PREPARED row and failed the competing request safely; concurrent activation serialized to one ACTIVE, one OVERLAP and one PREPARED credential. One initial run had an assertion after test-row cleanup; the assertion was moved before cleanup and the final filtered run passed.
- PASS — one filtered Stream Service invocation executed only `MediaMtxAuthControllerTest` (3 cases), `MediaMtxAuthHttpSecurityTest` (3 cases) and `MediaCredentialCryptoTest` (3 cases): **9 cases, 0 failures/errors/skips**. MockMvc exercised the actual Spring Security and MVC mapping. It checked the trusted source address, peer rejection before credential lookup, successful canonical publish and read-only legacy forwarding, invalid credential/path/action/protocol and dependency-failure denial, and response secrecy. The service is mocked in HTTP tests; existing service/repository tests provide the underlying owner/action/lifecycle checks. The first WebMvc slice setup failed because `JdbcTemplate` was not mocked for imported quota configuration; after fixture correction the final run passed.
- PASS — `:gateway:camera-gateway:test --tests 'com.coltrack.gateway.MediaAuthGatewayIsolationTest'`: one actual Gateway application-context request with an authenticated synthetic JWT returned 404 for `/internal/media-auth/authorize`; no public route matches.
- PASS — crypto focused class (3 cases) verifies missing/invalid/wrong-length key configuration, wrong decryption key, ciphertext tampering, AAD binding, verifier and secret-safe serialization. PASS — `docker compose -f docker-compose.streaming.yml config --no-interpolate -q`, `git diff --check`.
- Callback isolation change: Compose now attaches only MediaMTX and Stream Service to a dedicated internal network; Stream Service checks the exact configured source IP and denies when unset/mismatched. Default subnet and peer addresses can be overridden. This does not rely on callback headers. Static topology and application checks passed; live container-network reachability was **NOT RUN at this checkpoint** and is superseded by the final runtime acceptance below. Gateway route rejection passed.
- **At this checkpoint (historical): NOT RUN / OPEN** — actual MediaMTX 1.13.1 callback/runtime and live container-network peer isolation; external auth was then out of scope. This status is superseded by the final runtime acceptance below. Agent/HLS credential distribution, rotation and MEDIA-E-01—13 remain pending. No B/C/D scenarios or 18 historical E.2 cases were repeated.
- First PostgreSQL activation-test assertion failed because the test queried its row after cleanup; after correction both PostgreSQL tests passed. An early unquoted SQL constraint-probe command failed in shell parsing before executing SQL; a prepared SQL file ran all four probes successfully. These harness issues are preserved as historical notes; no migration defect was observed.

### E.2 final MediaMTX callback/runtime acceptance (2026-11-29)

**E.2 foundation: PASS / CLOSED. Phase 3.4E remains OPEN.** A dedicated `phase34e2-final-20261129` project used isolated PostgreSQL 16.13 state, verified MediaMTX 1.13.1, the existing Camera Service image and a uniquely tagged Stream Service image built from the changed Stream Service only. Only PostgreSQL, Camera Service, Stream Service and MediaMTX ran; Search, Recording, Analytics, OpenSearch, Gateway and unrelated environments were not started. Credentials and synthetic owner fixtures were mode 0600 under `/tmp`; no credential values were retained in evidence.

- PASS — Stream Service V1–V6 and the reused Camera Service image's V1–V5 migrations applied in the isolated DB. Two synthetic Camera rows persisted Tenant A/B ownership. The focused fixture helper used the actual signed Camera ownership endpoint plus `MediaCredentialService.issue/activate`; it generated separate publish/read credentials for each Camera. The helper's single source test method executed once for issuance and once for revoke; both runs passed. Revocation left the A publish credential `REVOKED`; remaining synthetic state was two ACTIVE read credentials and one ACTIVE B publisher. Stream lease and Broadcast row counts remained zero.
- PASS — actual MediaMTX RTSP publish for Tenant A and Tenant B on canonical tenant/Camera paths. Actual read authorization for both tenants decoded one frame using their distinct read credentials. Both tenants also retrieved an HLS playlist and one segment with HTTP 200 from the private MediaMTX listener.
- PASS — MediaMTX explicitly logged authentication errors for five attempted RTSP authorizations: wrong secret, cross-tenant publisher path, cross-tenant reader path, publisher credential used to read, and reader credential used to publish. A new publish with the revoked credential was denied. Tenant A's reader request to Tenant B HLS returned HTTP 401. These were real MediaMTX requests; direct controller tests were not used as substitutes.
- PASS — the UUID-only read alias request returned 404 from MediaMTX because no synthetic publisher existed at the alias path, rather than 401 authentication denial; it did not create a publisher or alias pipeline.
- PASS — valid-credential callback requests from an ordinary application-network container and a non-MediaMTX peer on `media-auth` both returned 403 even with `X-Forwarded-For` set to the trusted `.2` address. Live MediaMTX `.2` succeeded against Stream `.3`; the network contained only those two service containers. Deliberately wrong and blank configured peer addresses caused actual MediaMTX reads to return RTSP 401. No host bindings existed for MediaMTX or Stream Service; the public Gateway 404 evidence from the earlier focused Gateway test was reused.
- PASS — with Stream Service stopped, a new read attempt failed closed; with Camera ownership unavailable, a new read attempt also failed closed. The controller response remained opaque. Stream/MediaMTX/Camera logs contained zero exact occurrences of the four synthetic credential values.
- PASS — `MediaCredentialCryptoContextTest.springSelectsTheProductionConstructor`: 1 source test method, 1 executed test case, 0 failures/errors/skips. It covers the constructor-selection defect exposed by the initial live Spring startup. `:services:stream-service:bootJar` then passed and only the Stream Service image was updated for runtime. No other historical E.2 tests were repeated.
- PASS — final isolated Compose config validation. Containers were stopped after acceptance; the project-specific PostgreSQL volume and all verified images were retained. Root filesystem had 44 GiB free before stop/cleanup.

Historical setup attempts retained: the first minimal DB fixture omitted `camera_runtime`/`stream_runtime` role names required by existing migrations; the first app startup exposed ambiguous Spring constructor selection, fixed with explicit injection and the focused test above; the first RTSP publisher used UDP against a TCP-only MediaMTX configuration (461), then passed using TCP; the initial long-GOP source did not produce early HLS segments, then passed after using one-second keyframes; a host-run fixture could not reach Docker loopback ports, so the same filtered fixture test ran from a temporary container on the isolated application network. The first revoke invocation was marked Gradle `UP-TO-DATE` and did not execute; the exact filtered test was forced and passed. These are setup/correction history, not acceptance passes.

**Not run / pending:** Agent or Broadcast credential delivery, PUBLIC/PRIVATE Broadcast runtime with scoped credentials, grant renew/revoke/quota regression under the new client wiring, complete MEDIA-E-01—13, rotation overlap/retirement/session continuity, callback performance/load, full regression and production deployment enablement. Existing Phase 3.4B/C/D evidence was reused where unchanged; no AUTH-01—09, ENV-01—10, KAFKA-01—10, WS-01—03 or MEDIA-D-01 scenario was repeated.

## Phase 3.4D focused media path checks (2026-11-29)

Scope was limited to path derivation, ownership validation before lease side effects, bounded UUID compatibility, HLS proxy path selection, Camera internal ownership, Agent output probes and the protected playback runtime. No full regression was run.

- PASS — Stream Service filtered Gradle invocation: 21 test cases across `MediaPathTest` (5), `IngestAgentPropertiesTest` (1), `MediaHlsClientTest` (4), `BroadcastPlaybackHttpIsolationTest` (9), `StreamManagerLeaseTest.forgedTenantIsRejectedBeforeLeaseOrPipelineSideEffects` (1), and `IngestAgentStreamWorkerTest.publishesToCanonicalPathDerivedFromPersistedTenant` (1).
- PASS — Camera Service `CameraInternalWorkloadSecurityTest` (2 test methods) verifies signed workload authorization and persisted owner response. Its WebMvcTest slice now supplies the required quota-guard mock.
- PASS — Stream Service authorization regression slice: `BroadcastTenantOwnershipTest` (6), `ViewerSessionServiceTest` (6), and `PlaybackTokenServiceTest` (2), 14 executed cases total; JUnit XML reported 0 failures/errors/skips and only the three selected classes. These verify PUBLIC/PRIVATE grant issuance, binding/revocation/tenant ownership and token validation.
- PASS — exact `StreamingResourceSecurityConfigurationTest.permitsPlaybackPolicyRoutesAndRequiresTheirOwnGrant`; verified the playback REQUEST policy and ERROR-dispatch correction.
- PASS — exact `StreamManagerLeaseTest.concurrentAcquireCallsReuseTheSameActiveSession` and `StreamManagerLeaseTest.releasingBroadcastLeaseDoesNotStopStreamWhileLegacyConsumerRemains`; each separate Gradle filtered invocation executed only the named method, with one test and zero failures/errors/skips in JUnit XML.
- PASS — `CARGO_BUILD_JOBS=1 cargo test --locked output_probe_`; 3 Rust cases passed, 0 failed, 24 filtered out. Covers reader credential use without publisher URL changes, no-config legacy behavior and refusing to send probe credentials to a different output host.
- PASS — `docker compose ... config -q` for Streaming plus acceptance overlays; canonical-only publish ACL and canonical/legacy read ACL are syntactically valid.
- PASS — isolated MEDIA-D-01 in `acceptance-evidence/phase34d-20261129/evidence.jsonl`. Both canonical tenant paths published; both tenants fetched protected master playlists, child media playlists and nonempty media segments (HTTP 200, 347,048 bytes each). PUBLIC A and authorized PRIVATE B succeeded. Anonymous PRIVATE, cross-tenant grant substitution and revoked grant each returned 401. Viewer usage after B revocation was A=1/B=0; UUID-only aliases for new OIDC streams returned 404; publisher read and reader publish returned 401; MediaMTX had zero host bindings.
- Historical failed attempts remain in the same JSONL: the first 401 was Spring Security's denied `/error` ERROR dispatch masking the underlying controller/upstream failure. TRACE proved `/broadcast-play/**` external REQUEST authorization had passed. After allowing only ERROR dispatches, the unavailable output was traced to Agent readiness/health ffprobe reusing a publish-only MediaMTX credential. The fix uses a separate reader-authenticated probe URL only for the configured MediaMTX authority; ACLs were not weakened. Harness-only rerun defects (old in-memory source URL and `.m3u8?token=...` parsing) were corrected without production code changes.
- Reused historical evidence — Phase 3.2D PUBLIC/PRIVATE, HLS proxy/grant, membership/revocation, quota and lease tests; Phase 3.4B AUTH-01—09; C3 ENV-01—10; C4 KAFKA-01—10; C5 WS-01—03. No authentication/Kafka/WebSocket matrix was rerun.
- NOT RUN — browser E2E (not required by current 3.4D criteria), full regression, load/stress, production migration or production stream restart. No AUTH-01—09, ENV-01—10, KAFKA-01—10 or WS-01—03 scenarios were repeated.

## Phase 3.4B final auth and secret-redaction acceptance (2026-11-29)

**Phase 3.4B: PASS / closed for its documented criteria.** Existing current-source AUTH-01—09 evidence was reused: required startup rejects missing/empty/whitespace tokens; required and explicit legacy startup behavior passed on the C2 image. The Rust auth configuration and middleware were unchanged. One real status-redaction gap was found in the final review: `PipelineStatus.outputUrl` exposed the RTSP publishing URL. `ffmpeg::output_url` now uses the existing URL redactor.

| Check | Scope / count | Result |
|---|---|---|
| `CARGO_BUILD_JOBS=1 cargo test --locked ffmpeg::tests::publish_credentials_are_redacted_from_pipeline_status_url` | 1 source method, 1 final executed test case, 3 assertions; first assertion expectation was corrected after URL percent-encoding was observed | **PASS**; 0 failed in the final exact run |
| `docker build --tag surveillance/video-ingest-agent:phase34b-final-20261129 --file Dockerfile .` | Only Ingest Agent; reused Docker layer cache; image `sha256:726b1856a06d61218aaa89c56b2254d00a8e66044945676b10b48e95c235aadb` | **PASS** (`cargo build --release --locked`) |
| `python3 scripts/phase34-acceptance/agent_auth_runtime.py` | Fresh loopback-only containers; missing/malformed/incorrect Bearer for start/list/get/stop; body/path extractor ordering; start/stop side effects; metrics/HLS; status-only probes; retired token after reconfiguration; both explicit legacy modes; marker scans | **PASS** on final complete runs; statuses and booleans only in `acceptance-evidence/phase34b-auth-20261129/evidence.jsonl` |
| Runtime evidence credential-pattern scan | 12 retained rows, including superseded harness attempts | **PASS**, no credential-pattern matches |
| `git diff --check` | Current source/docs/scripts changes | **PASS** |

The evidence file retains one superseded harness failure: its first pass read the accepted pipeline's initial status before the supervisor filled `outputUrl`. The helper was corrected to wait for that field; the final publish-secret redaction check passed. No raw responses, source/publish URLs, tokens or password values were written. Generated test containers were stopped and removed; they used no volumes. Startup AUTH-01—03, C3 ENV-01—10, C4 KAFKA-01—10 and C5 WS-01—03 were reused and not repeated. No full regression, Java test, optional Search/Recording/OpenSearch runtime, Surveillance deployment, public ingress, migration, browser or load/stress check ran.

## Phase 3.4C.5 tenant-safe WebSocket fanout (2026-11-29)

**Final focused runtime matrix WS-01—03: PASS** in fresh isolated project `phase34c5-20261129064055`. Valid v1 `camera.websocket.events` status reached the persisted owner's authenticated STOMP destination exactly once; the other tenant received zero messages and the sensitive reason was redacted. A forged tenant claim generated no delivery to either tenant. A headerless legacy event was resolved using persisted ownership and delivered to the owner only with reason redacted. Ten project containers were stopped, unrelated container state was unchanged, and dedicated volumes were retained. All five image IDs were verified; C.4 images were reused for unchanged services, and Camera/WebSocket images were built for the V6 migration and lookup-code changes.

| Check | Scope / count | Result |
|---|---|---|
| `:services:websocket-service:test --tests 'com.coltrack.websocketservice.security.CameraTenantLookupTest'` | 1 source method; 1 executed case; 1 JUnit assertion and 1 Mockito interaction verification; XML contained only the selected class | **PASS**, 0 failures/errors/skips |
| `python3 -m py_compile scripts/phase34-acceptance/runtime.py scripts/phase34-acceptance/kafka_utility.py` | Static syntax validation | **PASS** |
| `node --check scripts/phase34-acceptance/stomp-smoke.mjs` | Static syntax validation | **PASS** |
| `git diff --check` | Patch whitespace validation | **PASS** |
| C.5 final runtime | WS-ENV-00—04 and WS-01—03 in isolated final project | **PASS** |

Earlier C.5 attempts are retained in `acceptance-evidence/phase34c5-20261129/evidence.jsonl` and include superseded failures: the first helper published to the lifecycle topic instead of the WebSocket topic; the next exposed missing `public` schema USAGE for `websocket_runtime`. A mistakenly unfiltered first image-helper invocation also built an extra Identity image (`surveillance/phase34c3-identity-service:0545e1bf5a4fbfd5`, ID `sha256:9195048075b222627eb6fd381abe3ac2b2d4e4033b5d548e1920f52a94a53fe8`); it was not used, was retained, and did not replace the verified C.4 Identity image. Final C.5 used the original C.4 ID for Identity. The fixture evidence line that temporarily included tokens was sanitized; a credential-pattern scan of the final C.5 evidence returned no matches. The corrective V6 security-definer lookup and administrator role-bootstrap schema grant were applied only to fresh C.5 resources. C.4 KAFKA-01—10, ENV-01—10, AUTH-01—09, full regression, Search/Recording/OpenSearch, Surveillance runtime and load/stress scopes were **NOT RUN** for C.5.

## Phase 3.4C.4 Kafka runtime acceptance (2026-11-29)

Historical partial checkpoint: KAFKA-01—06 and KAFKA-08—10 passed; initial KAFKA-07 DLT matching was unresolved. The partial fixture intentionally omits correlationId; the matcher incorrectly required it. A follow-up parser correction accounted for Kafka's multiline formatter, where DLT position and eventId header are printed separately from later original-offset headers. The corrected harness checks the unique eventId header, DLT partition/offset and `kafka_dlt-original-offset` against the source `stream.events` offset. KAFKA-07 passed at source partition 0/offset 16 and DLT partition 0/offset 6; DLT cause was `KafkaEventMetadata$InvalidEventMetadataException`, consumer group `camera-service`, with three one-second retry seeks. The persisted Camera status and owner were unchanged. A valid v1 recovery record at source offset 17 changed its isolated Camera from ONLINE to ERROR with ownership unchanged. Final C.4 matrix KAFKA-01—10: **PASS**. No production source changed during resolution, so no Java tests or app images were rerun/rebuilt. Earlier in C.4 the exact focused `CameraStatusTenantEventTest.metadataStatusMutationIsTransactionalForKafkaListenerPath` passed after the Camera transaction fix. No full regression, previous focused Kafka tests, AUTH matrix or ENV smoke was repeated. Python AST checks and `git diff --check` passed. Evidence and commands are in `docs/saas/phase-3.4/RUNTIME_ACCEPTANCE_HARNESS.md` and `acceptance-evidence/phase34c4-20261129/`. C.4 completion did not itself close Phase 3.4B, 3.4C overall or 3.4; the independently scoped C.5 result is recorded above.

## Phase 3.4B — fail-closed Ingest Agent authentication (2026-11-29)

**Implementation present; focused Rust verification: PASS; Phase 3.4C.2 runtime matrix AUTH-01—09: PASS.** Required auth is the default. Config parsing tests cover missing, empty and whitespace-only tokens, invalid mode, valid required mode, explicit legacy mode and token enforcement configuration. Axum tests cover missing/incorrect/correct Bearer, rejected unauthenticated start/stop/get/list, protected metrics/HLS, unchanged empty pipeline state after rejected start, legacy open mode without a token, legacy token enforcement, and status-only public health.

| Filtered command | Source methods | Executed test cases | Assertions | Result |
|---|---:|---:|---:|---|
| `CARGO_BUILD_JOBS=1 cargo test --locked config::tests` (from `agents/video-ingest-agent`; historical 2026-11-29) | 4 | 4 | 7 | **PASS** |
| `CARGO_BUILD_JOBS=1 cargo test --locked api::tests` (from `agents/video-ingest-agent`; historical 2026-11-29) | 4 | 4 | 18 | **PASS** |

No Rust parameterized tests were used. `rustfmt --check --edition 2021 src/api.rs src/config.rs` **PASS**. Full `cargo fmt --check` **NOT PASS** due existing formatting differences in `ffmpeg.rs`, `manager.rs`, `supervisor.rs` and an unrelated existing block in touched `supervisor/tests.rs`; no whole-file formatter was applied, per `agents/video-ingest-agent/AGENTS.md`. Static `docker compose ... config -q` validation **PASS** for demo; `config --no-interpolate -q` **PASS** for Streaming and the agent integration Compose file. At this 2026-11-29 focused-test checkpoint, no containers were started; C2 runtime evidence below supersedes the earlier NOT RUN statement for agent authentication. No media integration smoke tests, Java suites or Phase 3.3 acceptance tests were run. Java client source review confirmed its shared authentication callback adds Bearer to POST/GET/DELETE calls when configured; Java source is unchanged.

### Phase 3.4C.2 — current-source runtime authentication acceptance (2026-11-29)

**Current-source image built successfully; AUTH-01—09: PASS.** Source revision: `4bab602b034958aac28948e76d8163415e262437` (no uncommitted changes under `agents/video-ingest-agent`). Dockerfile: `agents/video-ingest-agent/Dockerfile`. Unique tag: `surveillance/video-ingest-agent:phase34c2-acceptance-20261129`; image ID `sha256:a1528a81d61010eda2e3238e5d1268c1a1c4e23ddc427c43fd724698da966156`; image Created timestamp `2026-11-29T02:14:58.23892543+07:00`. Builder ran `cargo build --release --locked`. No source changes were required.

Previous C1 evidence: `surveillance/video-ingest-agent:streaming` was image `sha256:fc72e52693da265f148b520b69007df13ca721500614bdebb560caf687945e36`, created `2026-11-24T22:40:19+07:00`, five days before auth implementation commit `723435a` (2026-11-29). That old image predates current fail-closed source. Its `--rm` one-off container is gone, so the effective token value and post-start container state cannot now be independently inspected. The previous command passed `-e AGENT_API_TOKEN=`; Compose CLI environment overrides the service environment with an explicit empty value, and the current source has no alternate token file/default. The stale binary is the confirmed explanation for the startup log; there is no evidence the current source bypassed validation.

| ID | Configuration / action | Expected | Observed evidence | Result |
|---|---|---|---|---|
| AUTH-01 | `AGENT_AUTH_MODE=required`, `AGENT_API_TOKEN` absent | Nonzero exit before listener | Container state `exited`, exit 1; message says token required; no port bindings (`--network none`) | PASS |
| AUTH-02 | Required mode, empty token | Nonzero exit before listener | Container state `exited`, exit 1; message rejects empty token; no port bindings | PASS |
| AUTH-03 | Required mode, whitespace-only token | Nonzero exit before listener | Container state `exited`, exit 1; message rejects whitespace-only token; no port bindings | PASS |
| AUTH-04 | Required mode, synthetic nonempty token | Startup successful | Named container state `running`; then stopped/removed | PASS |
| AUTH-05 | GET protected `/v1/pipelines`, no Bearer | 401 | HTTP 401 | PASS |
| AUTH-06 | GET protected endpoint, invalid Bearer | 401 | HTTP 401 | PASS |
| AUTH-07 | GET protected endpoint, correct Bearer | 200 | HTTP 200 | PASS |
| AUTH-08 | GET `/health` and `/ready` without Bearer | Public, status only | Both HTTP 200 | PASS |
| AUTH-09a | Explicit `legacy`, no token | Legacy unauthenticated compatibility | `/v1/pipelines` HTTP 200; startup warning states endpoints are unauthenticated | PASS |
| AUTH-09b | Explicit `legacy`, token configured | Authentication still enforced | Missing Bearer HTTP 401; correct Bearer HTTP 200 | PASS |

Test credentials were synthetic and never recorded. The three rejected-start containers had no network or port bindings and were removed after their exit state was captured. Required/legacy HTTP containers were bound only to loopback and stopped/removed after checks. No volumes or existing deployments were used. Historical focused Rust config/API tests above remain the relevant source-level PASS; they were not repeated because no Rust source changed. No Kafka tests were run.

## Phase 3.2D multi-tenant acceptance results (2026-11-24)

**Phase 3.2D acceptance: PASS. Public ingress: NOT APPROVED.** Phase 3.2D.1 verified live encrypted playlist and AES-128 key retrieval through Gateway. Phase 3.2D.2 used a valid HMAC playback grant to verify absolute external-key URI rejection, redirect blocking, and encoded traversal rejection at the Stream HTTP boundary. No prior IDOR, Kafka/STOMP, Flyway, backup/restore, browser or load test was repeated.

### Phase 3.2D.1 — Encrypted HLS key HTTP evidence (2026-11-24)

Environment: Compose project `phase32d-accept-20261123`, isolated Streaming PostgreSQL and Keycloak, loopback Gateway `127.0.0.1:18082`, Stream service `127.0.0.1:18094`, synthetic HLS upstream `127.0.0.1:18088`. Source was an original short H.264 HLS output with `#EXT-X-KEY:METHOD=AES-128,URI="aes.key"` and a 16-byte key. No Docker image was built, no Surveillance resource was operated, and no Gradle task was run. Playback token TTL was 15 seconds for expiry checks. A browser was not used; segment decryption is **NOT TESTED**.

| HTTP scenario | Status / result | Evidence |
|---|---|---|
| Tenant A obtains PRIVATE playback grant (`GET /api/playback/{publicId}/token`, validated bearer and `X-Tenant-ID`) | 200 | Grant was accepted by the Gateway-routed media proxy. |
| Authorized encrypted playlist (`GET /broadcast-play/{publicId}/index.m3u8?token=…`) | 200 | `#EXT-X-KEY` key reference was rewritten to `/broadcast-play/{publicId}/aes.key?token=…`; raw `aes.key` URI and upstream host were absent from returned playlist. |
| Authorized key (`GET /broadcast-play/{publicId}/aes.key?token=…`) | 200 | Response was exactly 16 bytes and matched the generated key; SHA-256 `8df375a7b8d7d2dab7b92a5232d54e5aeb6ac2c5673428e98178d26cb116d8cb`. |
| Missing or empty playback grant | 401 / 401 | Both rejected by the HTTP media route. |
| Modified or forged grant | 401 / 401 | Key requests rejected. |
| Expired 15-second grant | 401 | Key request after 16 seconds. |
| Tenant B requests Tenant A PRIVATE playback grant | 401 | Cross-tenant grant denied. |
| Key after Tenant A membership revocation | 401 | Membership was restored immediately after this isolated check. |
| Key after Broadcast disable / delete | 401 / 404 | Disable management request returned 200; delete returned 204. |
| Malformed encoded key resource path | 400 | Rejected at HTTP boundary. |
| Authorized playlist with absolute external `EXT-X-KEY` URI | **PASS** | `BroadcastPlaybackHttpIsolationTest.validHmacGrantReachesValidatorAndRejectsAbsoluteEncryptionKeyUri`: real `PlaybackTokenService` issued an unexpired HMAC grant; real `BroadcastService.authorizePlayback` accepted it; MockMvc HTTP GET fetched only the expected synthetic source playlist and returned 502 from the URI validator for `https://outside.invalid/key`; `MockRestServiceServer.verify()` confirmed no request to that URI. |
| Captured application/proxy log scan | PASS (bounded) | No access/playback token, key bytes, key Base64 or key SHA-256 match in captured Stream/Gateway/upstream logs. No raw upstream URL appeared in playlist. |

**Decision:** the encrypted-key and hostile-URI Phase 3.2D acceptance items are **RESOLVED**. The Phase 3.2D security evidence matrix is **PASS**. Public ingress remains **NOT APPROVED** pending a separate route allowlist/security review and deployment controls. No browser AES decoding was tested. No previously passed IDOR, Kafka/STOMP, Flyway, backup/restore, browser or load tests were repeated.

An auxiliary re-enable request used while sequencing the synthetic disable/delete checks returned HTTP 500 because the minimal isolated stack did not include Camera service for stream reacquisition. The synthetic row was then removed; the two pre-existing synthetic Broadcast enabled flags and their two lease rows were restored from the saved pre-test snapshot. This is an environment limitation observed during fixture handling, not accepted as evidence that the normal full Streaming stack cannot re-enable a Broadcast.

### Phase 3.2D.2 — HLS URI SSRF boundary (2026-11-24)

The prior live request's 401 was produced before the source playlist fetch: `BroadcastPlaybackController.file` calls `BroadcastService.authorizePlayback` first, and only then fetches/re-writes the playlist. The retained live artifacts did not capture the grant expiry, persisted playback version, enabled state and membership snapshot at that instant. Thus the precise authorization subcondition is **UNKNOWN**; possible privacy-preserving 401 causes include invalid/expired signature, revoked membership, disabled Broadcast or stale playback version. This was a test-fixture observability gap, not evidence that URI validation returned 401.

Focused executions, each in a separate invocation with `--no-daemon --no-parallel --max-workers=1`, one `:services:stream-service:test` task and one exact `--tests` filter:

| Full test method | Result | Observed evidence |
|---|---|---|
| `com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.validHmacGrantReachesValidatorAndRejectsAbsoluteEncryptionKeyUri` | **PASSED** | Signed, unexpired HMAC grant verified by the real service; request reached the source playlist mock; response was 502 on external key URI; exactly the expected source request was verified and no external request was made. |
| `com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.encodedTraversalAndUnrecognizedUriAttributesFailClosed` | **PASSED** | Rejected percent/double-percent encoded traversal, encoded separators, query/fragment suffixes, case-variant absolute URI and unquoted URI attribute. |
| `com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.playbackProxyRejectsUpstreamRedirectWithoutContactingRedirectTarget` | **PASSED** | Local upstream 302 returned 502; local redirect target got zero requests and no Authorization header. |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rewritesPlaylistSegmentsAndEncryptionKeyToProtectedUrls` | **PASSED** | Existing direct rewrite test rerun because the parser changed; current JUnit XML confirms one test, zero failures/errors/skips. |

Commands (run separately, one method per Gradle invocation):

```bash
./gradlew --no-daemon --no-parallel --max-workers=1 :services:stream-service:test --tests 'com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.validHmacGrantReachesValidatorAndRejectsAbsoluteEncryptionKeyUri'
./gradlew --no-daemon --no-parallel --max-workers=1 :services:stream-service:test --tests 'com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.encodedTraversalAndUnrecognizedUriAttributesFailClosed'
./gradlew --no-daemon --no-parallel --max-workers=1 :services:stream-service:test --tests 'com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.playbackProxyRejectsUpstreamRedirectWithoutContactingRedirectTarget'
./gradlew --no-daemon --no-parallel --max-workers=1 :services:stream-service:test --tests 'com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rewritesPlaylistSegmentsAndEncryptionKeyToProtectedUrls'
```

The `BroadcastPlaybackHttpIsolationTest` XML was replaced by subsequent single-filter Gradle invocations; each run reported `BUILD SUCCESSFUL` and its exact one-method XML was inspected immediately after execution. The current persisted XML is for the final `BroadcastPlaybackControllerTest` invocation. Two initial invocations stopped at Java compilation (incorrect Spring request-factory import and a lambda parameter name collision); those compile errors were corrected before test execution, and no test assertion failed. No Docker, live Gateway, broad regression or load test was run in Phase 3.2D.2; the decisive URI test is a controller-level HTTP integration test with a valid signed grant and an upstream request mock.

### Source inventory at this snapshot

The current Java source scan finds **153 methods annotated `@Test`**. This is a source count, not the number of tests executed in Phase 3.2D; parameterized invocations and assertions are not expanded.

| Module | `@Test` methods in current sources |
|---|---:|
| camera-gateway | 6 |
| analytics-service | 24 |
| camera-service | 17 |
| identity-service | 5 |
| notification-service | 1 |
| recording-service | 24 |
| search-service | 1 |
| stream-service | 53 |
| websocket-service | 9 |
| common-security | 13 |
| **Total** | **153** |

The previous Phase 3.2C published snapshot listed 136 methods. The current scan is against the changed Phase 3.2D worktree; it must not be confused with the 15 unique focused methods executed below. The old snapshot was not a baseline for recomputing this changed tree. Earlier per-method historical statuses remain in the following inventory sections.

### Focused Java tests executed

| Full test method | Status | Evidence / note |
|---|---|---|
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.tenantCameraListUsesMembershipScopedRepositoryPath` | PASSED | Selected in the initial focused Phase 3.2D controller run; tenant-scoped service path only. |
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.absentMembershipDeniesListAndCameraMutationsBeforeAnyLookup` | PASSED | Selected in the initial focused Phase 3.2D run; no Camera/monitoring service access without membership. |
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.crossTenantCameraMutationsUseScopedLookupsAndReturnNotFound` | PASSED | Selected in the initial focused Phase 3.2D run; update/delete/heartbeat/check-stream use scoped operations and hide the row. |
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.crossTenantCameraGetIsHiddenWithoutUnscopedFallback` | PASSED | Exact filtered method in Phase 3.2D; cross-tenant GET returns 404 and does not call the unscoped lookup. |
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.unassignedLegacyCameraIsHiddenByTenantScopedReadAndMutationRoutes` | PASSED | Final exact rerun passed after fixing its missing mocked `findById(id, tenant)` result; the first attempt failed in the fixture with NPE, not in application code. |
| `com.coltrack.streamservice.controller.StreamTenantAuthorizationTest.missingMembershipDeniesEveryStreamRouteBeforeResourceLookup` | PASSED | Selected in the initial focused Phase 3.2D run; management/read/list/HLS routes are denied before service access. |
| `com.coltrack.streamservice.controller.StreamTenantAuthorizationTest.crossTenantStartReadUrlAndRemoveAreHiddenBeforeStreamManagerAccess` | PASSED | Selected in the initial focused Phase 3.2D run; cross-tenant camera resolution returns hidden 404 before manager calls. |
| `com.coltrack.streamservice.controller.StreamTenantAuthorizationTest.streamListsUseTenantScopedLeaseViews` | PASSED | Selected in the initial focused Phase 3.2D run; list and available-camera views use selected tenant. |
| `com.coltrack.streamservice.controller.StreamTenantAuthorizationTest.unassignedLegacyCameraCannotStartReadStatusOrReleaseAStreamLease` | PASSED | Exact filtered method in Phase 3.2D; unassigned record cannot start/read/status/stop/remove a stream. |
| `com.coltrack.streamservice.controller.StreamTenantAuthorizationTest.authorizedStartAndStopUseTenantSpecificConsumerLeaseOperations` | PASSED | Exact filtered method in Phase 3.2D; start/stop delegate only to tenant-bound lease operations. |
| `com.coltrack.streamservice.controller.BroadcastControllerTenantAuthorizationTest.missingMembershipDeniesBroadcastReadDeleteAndPlaybackInfoBeforeServiceCalls` | PASSED | Selected in the initial focused Phase 3.2D run; no service lookup occurs without membership. |
| `com.coltrack.streamservice.controller.BroadcastControllerTenantAuthorizationTest.crossTenantBroadcastReadsDeleteAndPlaybackInfoUseScopedServiceMethods` | PASSED | Selected in the initial focused Phase 3.2D run; get/list/delete/playback-info use tenant-scoped methods only. |
| `com.coltrack.streamservice.controller.BroadcastControllerTenantAuthorizationTest.unassignedLegacyBroadcastIsHiddenFromTenantListReadDeleteAndPlaybackInfo` | PASSED | Exact filtered method in Phase 3.2D; unassigned Broadcast is absent and mutations/details use scoped methods. |
| `com.coltrack.websocketservice.security.WebSocketHttpSecurityTest.oidcPermitsUpgradeButDeniesUnrelatedHttpRoutes` | PASSED | Exact filtered OIDC HTTP security method; WebSocket upgrade allowed for STOMP auth; unrelated HTTP route denied. |
| `com.coltrack.websocketservice.security.LegacyWebSocketHttpSecurityTest.legacyPermitsTrustedUpgradeButDeniesUnrelatedRoutes` | PASSED | Exact filtered legacy HTTP security method; trusted Surveillance upgrade remains available. |

Each Gradle `Test` task was invoked separately with `--no-daemon --no-parallel --max-workers=1` and a focused `--tests` filter; the follow-up tests added in this turn used exact method filters. No previously passed test was repeated solely for confirmation. The only method rerun in this phase was the new Camera method whose test fixture failed on its first attempt; the fixture was corrected and the same method then passed.

### Live isolated integration evidence

Environment: Compose project `phase32d-accept-20261123`; isolated PostgreSQL 17, Kafka, Keycloak, MediaMTX 1.13.1, Rust ingest-agent and service JARs. Host-facing test ports were loopback-only: Gateway 18082, WebSocket service 18096, PostgreSQL 25440, Keycloak 18180, Kafka 19092, MediaMTX RTSP 18554 and HLS 18888. Browser/test origin was `http://localhost:15173`. Two synthetic tenants and three Camera/Broadcast rows were used; the RTSP publisher generated 640×360 H.264 at 10 fps. No public ingress or load test was used.

| Scenario | Status | Exact result |
|---|---|---|
| Gateway STOMP CONNECT: anonymous, Tenant A, Tenant B | PASS | Anonymous socket closed without CONNECTED; A and B each received CONNECTED. |
| STOMP SUBSCRIBE destination isolation | PASS | A-to-B tenant topic and invalid `/topic/streams` both returned STOMP ERROR. |
| Kafka owner routing and forged claim | PASS | A Camera event carrying forged Tenant B reached only A through Gateway; internal HLS URL and diagnostic detail were redacted. |
| Membership revocation on active socket | PASS | After isolated membership status changed to REVOKED, a later Camera event was not delivered to A; membership was restored to ACTIVE. |
| PUBLIC/PRIVATE playback token policy | PASS | PUBLIC anonymous and A-authenticated grants returned 200; PRIVATE anonymous and Tenant B grant for A's Broadcast returned 401; A PRIVATE grant returned 200. |
| Protected MediaMTX playlists and segments | PASS | PUBLIC and PRIVATE playlists returned 200 `#EXTM3U`; referenced HLS segments returned 200 (about 1.9 KiB and 2.2 KiB). |
| Token expiry and modification | PASS | 15-second grant returned 401 at 17.0 seconds; modified grant returned 401 in the earlier isolated probe. |
| Membership revocation, disable/delete | PASS | Existing PRIVATE grant and renewal were denied on revocation; fresh grant was denied after disable; renewal returned 410; delete returned 204, playback-info 404 and previous grant 404. |
| Direct `/media-hls/**` bypass | PASS | Anonymous request 401; authenticated request 403. |
| Live encryption key fetch in original Phase 3.2D run | NOT RUN (historical snapshot) | That synthetic playlist had no `EXT-X-KEY`; superseded by the Phase 3.2D.1 live key retrieval evidence above and the Phase 3.2D.2 valid-grant URI validator test. |
| Surveillance WebSocket compatibility | PASS (historical unit only) | Reused `WebSocketEventTenantRoutingTest.legacySurveillanceKeepsExistingGlobalDestinations`; no Surveillance stack was started. |

### Flyway and data restore

| Scenario | Status | Exact evidence |
|---|---|---|
| Fresh database service migrations | PASS | Identity V1; Camera baseline 0 + V1–V3; Stream baseline 0 + V1–V3, all history rows `success=true`. |
| Populated pre-ownership schema backup/restore | PASS | Isolated `pg_dump -Fc`/`pg_restore` restored one Camera, one Broadcast and one lease (`1:1:1`); restored schema had no `tenant_id` columns before upgrade. |
| Service Flyway upgrade and no automatic ownership | PASS | Camera/Stream histories reached V3; legacy Camera/Broadcast `tenant_id` remained NULL and tenant-qualified queries returned `0:0`; five tenant indexes present. Stream startup later cleared the ephemeral `LEGACY` lease through existing orphan cleanup. |
| Post-ownership backup/restore | PASS | Synthetic Camera/Broadcast/lease IDs and owner UUID were identical after restore. |
| Destructive rollback after assignment | NOT RUN | Prohibited for assigned ownership data; no down migration. Backup/restore was tested instead. |

### Explicitly not run

- Playwright/Chromium page/iframe E2E: historical PASS from `docs/broadcast-integration-tests.md` reused; not repeated because player code was unchanged.
- Load/stress/soak or high-concurrency viewer test: NOT RUN by scope. The historical four-viewer and 32-slot tests are not new Phase 3.2D evidence.
- Existing Surveillance service/container/data operations: NOT RUN.
- Public ingress or production migration: NOT RUN.
- Live encrypted HLS key request: BLOCKED as noted above.

## Phase 3.2C cross-transport additions and execution record (2026-11-23)

The previous Phase 3.2B source snapshot was 118 Java test methods. A current source scan finds **136 methods** across the repository (`@Test` methods; parameterized invocations and assertions are not expanded). Current source counts: camera-gateway 6, analytics-service 24, camera-service 12, notification-service 1, recording-service 25, search-service 1, stream-service 42, websocket-service 7, identity-service 5, common-security 13. The full per-method table and historical statuses below remain the Phase 3.2B snapshot; do not interpret it as a current 136-method execution report. Exact results for this phase are listed separately.

### Exact Phase 3.2C test results

| Full test method | Result | Evidence |
|---|---|---|
| `com.coltrack.identity.security.TenantWorkloadJwtTest.decoderRejectsModifiedSignatureAndMissingTenant` | PASSED | JUnit XML, 2026-11-23 |
| `com.coltrack.identity.security.TenantWorkloadJwtTest.ownershipLookupTokenHasNarrowScopeAndNoTenantClaim` | PASSED | JUnit XML, 2026-11-23 |
| `com.coltrack.identity.security.TenantWorkloadJwtTest.signedWorkloadTokenCarriesValidatedTenantContext` | PASSED | JUnit XML, 2026-11-23 |
| `com.coltrack.cameraservice.security.CameraInternalWorkloadSecurityTest.internalConnectionRequiresSignedWorkloadAndUsesSignedTenantInsteadOfHeader` | PASSED | JUnit XML, 2026-11-23 |
| `com.coltrack.cameraservice.security.CameraInternalWorkloadSecurityTest.ownershipLookupRequiresDedicatedServiceScopeAndReturnsPersistedOwner` | PASSED | JUnit XML, 2026-11-23 |
| `com.coltrack.cameraservice.service.CameraStatusTenantEventTest.streamingDoesNotMutateOrPublishStatusForUnassignedCamera` | PASSED | JUnit XML, 2026-11-23 |
| `com.coltrack.cameraservice.service.CameraStatusTenantEventTest.streamingStatusMutationUsesPersistedCameraOwner` | PASSED | JUnit XML, 2026-11-23 |
| `com.coltrack.websocketservice.security.TenantStompSecurityInterceptorTest.activeSubscriptionStopsReceivingFramesAfterMembershipRevocation` | PASSED | Final JUnit XML, 2026-11-23 |
| `com.coltrack.websocketservice.security.TenantStompSecurityInterceptorTest.authenticatedMultiTenantUserMayConnectPerTenantButCannotSubscribeAcrossTenant` | PASSED | Final JUnit XML, 2026-11-23 |
| `com.coltrack.websocketservice.security.TenantStompSecurityInterceptorTest.connectRequiresJwtAndValidatedMembershipForSelectedTenant` | PASSED | Final JUnit XML, 2026-11-23 |
| `com.coltrack.websocketservice.consumer.WebSocketEventTenantRoutingTest.cameraStatusRoutesUsingPersistedOwnerAndRedactsReason` | PASSED | Final JUnit XML, 2026-11-23 |
| `com.coltrack.websocketservice.consumer.WebSocketEventTenantRoutingTest.legacySurveillanceKeepsExistingGlobalDestinations` | PASSED | Final JUnit XML, 2026-11-23 |
| `com.coltrack.websocketservice.consumer.WebSocketEventTenantRoutingTest.streamStatusRoutesFromPersistedOwnerAndDoesNotForwardInternalMediaDetails` | PASSED | Final JUnit XML, 2026-11-23 |
| `com.coltrack.websocketservice.consumer.WebSocketEventTenantRoutingTest.unassignedAndUnknownKafkaResourcesAreNotBroadcast` | PASSED | Final JUnit XML, 2026-11-23 |
| `com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.privateGrantRevokedBeforeHttpProxyDoesNotReachMediaMtx` | PASSED | Filtered stream-service run; upstream mocked |
| `com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.authorizedHttpPlaylistProxyRewritesEveryMediaReference` | PASSED | Filtered stream-service run; upstream mocked |
| `com.coltrack.streamservice.controller.BroadcastPlaybackHttpIsolationTest.privateTokenHttpEndpointDoesNotIssueAnonymousGrant` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.controller.BroadcastControllerTenantAuthorizationTest.viewerCannotEnableOrCreateBroadcastAndCannotAcquireBroadcastLease` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.controller.BroadcastControllerTenantAuthorizationTest.managementMutationUsesSelectedValidatedTenantForObjectLookup` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.creatingBroadcastChecksCameraThroughTenantDelegationAndPersistsOwner` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.privatePlaybackIsRevokedWhenMembershipIsRevoked` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.crossTenantBroadcastLookupUsesTenantQualifiedQueryAndReturnsNotFound` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.creationDoesNotClaimUnassignedLegacyBroadcast` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.unassignedPublicBroadcastIsNotPlayableInStreamingMode` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.privatePlaybackGrantFromAnotherTenantIsRejected` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.consumer.CameraEventsConsumerTenantTest.streamingIgnoresUnscopedCameraDeletionEvents` | PASSED | Filtered stream-service run |
| `com.coltrack.streamservice.consumer.CameraEventsConsumerTenantTest.streamingScopesCameraDeletionCleanupByTenant` | PASSED | Initial run exposed only a Mockito verification assertion; the corrected test method was run alone and passed |
| `com.coltrack.gateway.security.StreamingSecurityConfigurationTest.deniesLegacyMediaAndAllowsWebSocketHandshakeForStompLayerAuthorization` | PASSED | Filtered Gateway XML |

Run scope: common-security 3 methods; camera-service 4 methods; websocket-service 7 methods; stream-service 13 methods across four selected classes (12 passed initially; the one corrected assertion method then passed on its exact rerun); Gateway 1 method. Compile-only checks passed for websocket-service, camera-service, stream-service, camera-gateway and recording-service. Each Gradle invocation contained one module `Test` task and used `--no-daemon --no-parallel --max-workers=1` with `--tests`. No full regression, live broker, browser, HLS pipeline, load test, or existing deployment was run.

Static validation: both `docker compose ... config -q` commands for demo and streaming passed, as did `git diff --check`. Migration SQL was applied via `psql` to an isolated PostgreSQL 17 tmpfs container, not through service Flyway startup. Synthetic legacy Camera/Broadcast/lease rows remained unassigned and tenant-qualified lookup returned zero. Flyway history/startup and rollback remain BLOCKED. See `docs/saas/SECURITY_BOUNDARIES.md` for the security evidence matrix.

## Phase 3.2B additions and execution record (2026-11-23)

На последнем снимке перед Phase 3.2B реестр содержал 98 Java test methods. Добавлено 20 методов; текущее число исходных Java методов — **118**. Считаются методы, а не assertions или parameterized invocations.

| Module | Полное имя метода | Результат Phase 3.2B |
|---|---|---|
| common-security | `com.coltrack.identity.security.TenantPermissionsTest.ownerAndAdminCanManageResources` | **PASSED** |
| common-security | `com.coltrack.identity.security.TenantPermissionsTest.operatorCanOperateButViewerCannotModifyResources` | **PASSED** |
| common-security | `com.coltrack.identity.security.TenantWorkloadJwtTest.signedWorkloadTokenCarriesValidatedTenantContext` | **PASSED после исправления**; первая попытка падала из-за невалидного issuer формата URI. |
| common-security | `com.coltrack.identity.security.TenantWorkloadJwtTest.decoderRejectsModifiedSignatureAndMissingTenant` | **PASSED** в том же запуске, где первый метод упал. |
| camera-service | `com.coltrack.cameraservice.service.CameraTenantOwnershipTest.tenantLookupHidesUnknownAndOtherTenantCameras` | **PASSED** в фильтрованном запуске; XML был заменён последующим фильтрованным запуском. |
| camera-service | `com.coltrack.cameraservice.service.CameraTenantOwnershipTest.legacyLookupRemainsUnscopedForSurveillance` | **PASSED** в фильтрованном запуске; XML был заменён последующим фильтрованным запуском. |
| camera-service | `com.coltrack.cameraservice.service.CameraTenantOwnershipTest.streamingCreateTakesOwnerOnlyFromVerifiedServiceArgument` | **PASSED** в фильтрованном запуске; XML был заменён последующим фильтрованным запуском. |
| camera-service | `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.createAssignsTenantFromMembershipContext` | **PASSED** |
| camera-service | `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.missingMembershipDoesNotFallBackToUnscopedCameraLookup` | **PASSED** |
| camera-service | `com.coltrack.cameraservice.security.CameraInternalWorkloadSecurityTest.internalConnectionRequiresSignedWorkloadAndUsesSignedTenantInsteadOfHeader` | **PASSED после исправления fixture**; первый WebMvc slice не имел KafkaProperties bean. |
| stream-service | `com.coltrack.streamservice.controller.StreamTenantAuthorizationTest.viewerCannotStopCameraStream` | **PASSED** |
| stream-service | `com.coltrack.streamservice.controller.StreamTenantAuthorizationTest.tenantMemberCannotStopAnotherTenantsCamera` | **PASSED** |
| stream-service | `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.creatingBroadcastChecksCameraThroughTenantDelegationAndPersistsOwner` | **PASSED** |
| stream-service | `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.creationDoesNotClaimUnassignedLegacyBroadcast` | **PASSED**; exact-method run and directly related owner-create test both passed. |
| stream-service | `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.unassignedPublicBroadcastIsNotPlayableInStreamingMode` | **PASSED**; unassigned PUBLIC rows have no token path in OIDC mode. |
| stream-service | `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.privatePlaybackIsRevokedWhenMembershipIsRevoked` | **PASSED** |
| stream-service | `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.crossTenantBroadcastLookupUsesTenantQualifiedQueryAndReturnsNotFound` | **PASSED** |
| stream-service | `com.coltrack.streamservice.consumer.CameraEventsConsumerTenantTest.streamingIgnoresUnscopedCameraDeletionEvents` | **PASSED** |
| stream-service | `com.coltrack.streamservice.consumer.CameraEventsConsumerTenantTest.streamingScopesCameraDeletionCleanupByTenant` | **PASSED** |
| stream-service | `com.coltrack.streamservice.service.BroadcastServiceTest.legacySurveillanceStillAllowsEnabledPublicBroadcastPlayback` | **PASSED**; legacy constructor still supports enabled PUBLIC playback. |

### Повторно выполненные существующие методы

| Полное имя метода | Результат и причина |
|---|---|
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rewritesPlaylistSegmentsAndEncryptionKeyToProtectedUrls` | **PASSED**; изменился constructor fixture контроллера из-за TenantAuthorization. |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rejectsExternalPlaylistReferences` | **PASSED**; Gradle запускал выбранный класс целиком. |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rejectsUnrecognizedKeyUriSyntaxInsteadOfLeavingItUnprotected` | **PASSED**; Gradle запускал выбранный класс целиком. |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.capsConcurrentUpstreamRequestsAt32AndReleasesSlotsAfterCompletion` | **PASSED**; уже имел исторический PASS, но попал под class filter вместе с затронутым playback controller. Этот повтор был лишним и зафиксирован прозрачно. |
| `com.coltrack.identityservice.service.RolePermissionEvaluatorTest.deniesPermissionWhenTenantMembershipDoesNotExist` | **PASSED**; evaluator теперь использует общую permission matrix. |
| `com.coltrack.identityservice.service.RolePermissionEvaluatorTest.viewerCanViewPlaybackButCannotManageBroadcasts` | **PASSED**; evaluator теперь использует общую permission matrix. |
| `com.coltrack.streamservice.service.BroadcastServiceTest.privateBroadcastDoesNotReceiveAnonymousPlaybackToken` | **PASSED**; rerun by exact method because private playback authorization changed. |
| `com.coltrack.identity.security.TenantWorkloadJwtTest.decoderRejectsModifiedSignatureAndMissingTenant` | **PASSED**; exact-method rerun after correcting issuer format confirmed tampering is rejected. |
| `com.coltrack.streamservice.service.BroadcastTenantOwnershipTest.creatingBroadcastChecksCameraThroughTenantDelegationAndPersistsOwner` | **PASSED**; rerun alongside the new unassigned-row test after create logic was hardened. |

Каждый Gradle запуск содержал одну `Test` задачу одного модуля, с `--no-parallel --max-workers=1`; полный regression, Docker, браузерные, нагрузочные тесты и миграции не запускались. Фильтрованные Gradle запуски очищали XML предыдущего invocation этого модуля, поэтому часть ранее полученных поимённых XML больше не лежит на диске; таблица сохраняет зафиксированный вывод запуска и явно отмечает этот факт. Compile-only проверки `common-security`, `camera-service`, `stream-service`, `identity-service` прошли. Статическая проверка `docker compose ... config -q` для demo и streaming прошла; контейнеры не запускались.

### NOT RUN в Phase 3.2B

Camera list/update/delete/check-stream controller permutations; Broadcast management endpoint role/IDOR matrix; HTTP-level public/private token, expiry/tamper/revocation; PUBLIC/PRIVATE browser playback; миграции даже на изолированной БД; recovery с настоящими PostgreSQL/Kafka; WebSocket tenant authorization/fanout; Recording/Analytics isolation; широкие regression/integration suites. Исторические PASS не заменяют эти проверки.

Актуальность реестра: исходники и XML на 2026-11-23, а также исторические результаты в `docs/broadcast-test-progress.md` / `docs/broadcast-integration-tests.md`. Текущие Phase 3.2B дополнительные методы и запуски перечислены выше; предыдущие статусы остальных методов сохранены как исторические. Docker-сервисы не запускались.

## Метод подсчёта

- Java-реестр содержит один ряд на метод с `@Test`, с полным именем класса и метода. Assertions внутри метода отдельными тестами не считаются. Параметризованные случаи также не разворачиваются в отдельные методы. В найденных Java test sources аннотаций `@ParameterizedTest` нет.
- Статус `PASSED`, `FAILED` или `SKIPPED` берётся из JUnit XML либо сохранённых исторических отчётов. 24 исходных stream-service метода получили PASS в ограниченном повторном запуске Phase 3.2A; при последующем узком запуске XML был заменён отчётом только по новому security test class. 22 ранее NOT RUN метода других модулей повторно не запускались.
- `NOT RUN` означает, что среди доступных отчётов и журналов не найдено надёжного результата для метода. Это не утверждение, что метод никогда не запускался.

## Сводка Java/JUnit по модулю

| Модуль | Методов в исходниках | PASSED | FAILED | SKIPPED | NOT RUN |
|---|---:|---:|---:|---:|---:|
| camera-gateway | 6 | 6 | 0 | 0 | 0 |
| analytics-service | 24 | 22 | 0 | 0 | 2 |
| camera-service | 9 | 7 | 0 | 0 | 2 |
| notification-service | 1 | 0 | 0 | 0 | 1 |
| recording-service | 24 | 8 | 0 | 0 | 16 |
| search-service | 1 | 0 | 0 | 0 | 1 |
| stream-service | 36 | 36 | 0 | 0 | 0 |
| common-security | 12 | 12 | 0 | 0 | 0 |
| identity-service | 5 | 5 | 0 | 0 | 0 |
| **Всего** | **118** | **96** | **0** | **0** | **22** |

На диске JUnit XML для нескольких затронутых модулей заменены последовательными фильтрованными запусками; точный текущий охват и утраченные отчёты описаны в Phase 3.2B execution record выше. Сводная таблица объединяет сохранённые исторические PASS, новые подтверждённые PASS и 22 NOT RUN; это не означает, что все 93 PASS были выполнены в текущем запуске.

## Полный список Java/JUnit методов

### camera-gateway

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.gateway.GatewayApplicationTests.contextLoads` | **PASSED** |
| `com.coltrack.gateway.security.LegacySecurityConfigurationTest.preservesUnauthenticatedTrustedSurveillanceGatewayAccess` | **PASSED** |
| `com.coltrack.gateway.security.StreamingSecurityConfigurationTest.requiresAuthenticationForManagementRoutes` | **PASSED** |
| `com.coltrack.gateway.security.StreamingSecurityConfigurationTest.authenticatedJwtCanReachManagementRoutes` | **PASSED** |
| `com.coltrack.gateway.security.StreamingSecurityConfigurationTest.deniesLegacyMediaAndWebSocketRoutes` | **PASSED** |
| `com.coltrack.gateway.security.StreamingSecurityConfigurationTest.permitsPublicPlaybackRoutesToReachBroadcastPolicy` | **PASSED** |

### analytics-service

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.analyticsservice.AnalyticsServiceApplicationTests.contextLoads` | **PASSED** |
| `com.coltrack.analyticsservice.dto.AnalyticsJobResponseTest.hidesStandardRtspPassword` | **PASSED** |
| `com.coltrack.analyticsservice.dto.AnalyticsJobResponseTest.hidesXmRtspPassword` | **PASSED** |
| `com.coltrack.analyticsservice.handler.AnalyticsEventHandlerRegistryTest.shouldDispatchEventToMatchingHandler` | **PASSED** |
| `com.coltrack.analyticsservice.handler.AnalyticsEventHandlerRegistryTest.shouldRejectDuplicateHandlerRegistration` | **PASSED** |
| `com.coltrack.analyticsservice.handler.AnalyticsEventHandlerRegistryTest.shouldRejectUnsupportedEventType` | **PASSED** |
| `com.coltrack.analyticsservice.handler.ObjectDetectedEventHandlerTest.shouldHandleObjectDetectedEvent` | **PASSED** |
| `com.coltrack.analyticsservice.handler.ObjectDetectedEventHandlerTest.shouldSupportObjectDetectedEvents` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.realtimeStopMustTargetTheRunningJobId` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldAllowProgressUpdatesWhileRunning` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldCompleteRequestedStopWithStoppedStatus` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldCreateRecordingJobBeforePublishingIt` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldIgnoreCompletedWhileStopIsRequested` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldIgnoreRunningStatusAfterCompletion` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldResolveRealtimeSourceFromCameraServiceWhenOverrideIsEmpty` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldReturnConflictWhenDatabaseRejectsSecondActiveJob` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldReturnEmptyOptionalWhenRealtimeJobDoesNotExist` | **NOT RUN** |
| `com.coltrack.analyticsservice.service.AnalyticsControlServiceTest.shouldReturnEmptyOptionalWhenRecordingJobDoesNotExist` | **NOT RUN** |
| `com.coltrack.analyticsservice.service.AnalyticsEventServiceTest.shouldFindEventsForRecordingJob` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsEventServiceTest.shouldFindPageContainingFirstEventAtVideoTime` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsEventServiceTest.shouldReturnRecordingEventsForTimeline` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsEventServiceTest.shouldSaveNewEvent` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsEventServiceTest.shouldSkipEventInsertedConcurrently` | **PASSED** |
| `com.coltrack.analyticsservice.service.AnalyticsEventServiceTest.shouldSkipExistingEvent` | **PASSED** |

### camera-service

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.cameraservice.CameraServiceApplicationTests.contextLoads` | **PASSED** |
| `com.coltrack.cameraservice.service.CameraCredentialsTest.resolvesStandardUrlWhenOptionalUsernameIsMissing` | **PASSED** |
| `com.coltrack.cameraservice.service.CameraCredentialsTest.encryptsAndDecryptsPassword` | **NOT RUN** |
| `com.coltrack.cameraservice.service.CameraCredentialsTest.resolvesXmTemplateWithoutPersistingPlaintextPassword` | **NOT RUN** |

### notification-service

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.notificationservice.NotificationServiceApplicationTests.contextLoads` | **NOT RUN** |

### recording-service

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.recordingservice.RecordingServiceApplicationTests.contextLoads` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingPlaybackServiceTest.refusesPlaybackWhenOnlyMissingS3CatalogRowsRemain` | **PASSED** |
| `com.coltrack.recordingservice.service.RecordingQueryServiceTest.protectsRecordingAndReportsHybridStorage` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingQueryServiceTest.rejectsInvalidTimeRange` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingQueryServiceTest.reportsMissingWhenOnlyUnverifiedCatalogRowsRemain` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingQueryServiceTest.reportsStorageCapacityAndCatalogedSize` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStorageCleanupServiceTest.excludesLegacySharedDirectory` | **PASSED** |
| `com.coltrack.recordingservice.service.RecordingStorageCleanupServiceTest.excludesLocalOnlyRecordingByDefault` | **PASSED** |
| `com.coltrack.recordingservice.service.RecordingStorageCleanupServiceTest.previewsExpiredHybridRecordingWithoutDeletingIt` | **PASSED** |
| `com.coltrack.recordingservice.service.RecordingStorageCleanupServiceTest.reportsCleanupRequiredWhenDiskThresholdIsBreachedWithoutCandidates` | **PASSED** |
| `com.coltrack.recordingservice.service.RecordingStorageGuardTest.permitsRecordingBelowLimits` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStorageGuardTest.rejectsNewRecordingAtLocalLimit` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStoragePostgresIntegrationTest.advisoryLockRejectsConcurrentCleanupAcrossConnections` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStoragePostgresIntegrationTest.migrationCreatesStorageSchemaAndRejectsDuplicateActiveS3Keys` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStorageServiceTest.deletesOnlyDirectoryInsideConfiguredStorageRoot` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStorageServiceTest.rejectsOverlappingThresholds` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStorageServiceTest.resolvesHealthFromConfiguredThresholds` | **NOT RUN** |
| `com.coltrack.recordingservice.service.RecordingStorageServiceTest.snapshotMeasuresFilesRecursively` | **NOT RUN** |
| `com.coltrack.recordingservice.service.S3ReconciliationServiceTest.verifiesCatalogObjectsAndDetectsMissingObject` | **PASSED** |
| `com.coltrack.recordingservice.service.S3StorageManagementServiceTest.excludesHybridRecordingByDefault` | **NOT RUN** |
| `com.coltrack.recordingservice.service.S3StorageManagementServiceTest.previewsExpiredS3OnlyRecording` | **NOT RUN** |
| `com.coltrack.recordingservice.service.S3StorageManagementServiceTest.refusesDeletionUntilExplicitlyEnabled` | **NOT RUN** |
| `com.coltrack.recordingservice.service.S3StorageServiceTest.deletesEveryVersionAndDeleteMarker` | **PASSED** |
| `com.coltrack.recordingservice.service.S3StorageServiceTest.skipsPutWhenCatalogAndRemoteObjectAlreadyMatch` | **PASSED** |

### search-service

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.searchservice.SearchServiceApplicationTests.contextLoads` | **NOT RUN** |

### stream-service

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.streamservice.client.MediaHlsClientTest.rejectsExternalAndParentReferences` | **PASSED** |
| `com.coltrack.streamservice.client.MediaHlsClientTest.selectsMediaPlaylistAndLatestSegment` | **PASSED** |
| `com.coltrack.streamservice.config.IngestAgentPropertiesTest.buildsMediaMtxPublishAndPublicHlsUrls` | **PASSED** |
| `com.coltrack.streamservice.config.RtspStreamPropertiesTest.hasSafeNvrDefaults` | **PASSED** |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.capsConcurrentUpstreamRequestsAt32AndReleasesSlotsAfterCompletion` | **PASSED** |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rejectsExternalPlaylistReferences` | **PASSED** |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rejectsUnrecognizedKeyUriSyntaxInsteadOfLeavingItUnprotected` | **PASSED** |
| `com.coltrack.streamservice.controller.BroadcastPlaybackControllerTest.rewritesPlaylistSegmentsAndEncryptionKeyToProtectedUrls` | **PASSED** |
| `com.coltrack.streamservice.service.BroadcastServiceTest.enablingBroadcastAcquiresIndependentLeaseForExistingStream` | **PASSED** |
| `com.coltrack.streamservice.service.BroadcastServiceTest.privateBroadcastDoesNotReceiveAnonymousPlaybackToken` | **PASSED** |
| `com.coltrack.streamservice.service.BroadcastServiceTest.streamSessionJsonDoesNotExposeSourceRtspCredentials` | **PASSED** |
| `com.coltrack.streamservice.service.PlaybackTokenServiceTest.acceptsOnlyMatchingUnexpiredBroadcastToken` | **PASSED** |
| `com.coltrack.streamservice.service.StreamManagerLeaseTest.concurrentAcquireCallsReuseTheSameActiveSession` | **PASSED** |
| `com.coltrack.streamservice.service.StreamManagerLeaseTest.lastConsumerReleaseRequestsExactlyOneStop` | **PASSED** |
| `com.coltrack.streamservice.service.StreamManagerLeaseTest.legacyStopReleasesOnlyLegacyLease` | **PASSED** |
| `com.coltrack.streamservice.service.StreamManagerLeaseTest.releasingBroadcastLeaseDoesNotStopStreamWhileLegacyConsumerRemains` | **PASSED** |
| `com.coltrack.streamservice.worker.CameraStreamWorkerTest.emptyOrHeaderOnlyPlaylistIsNotReady` | **PASSED** |
| `com.coltrack.streamservice.worker.CameraStreamWorkerTest.playlistCannotReferenceFileOutsideStreamDirectory` | **PASSED** |
| `com.coltrack.streamservice.worker.CameraStreamWorkerTest.playlistIsNotReadyUntilReferencedSegmentExists` | **PASSED** |
| `com.coltrack.streamservice.worker.CameraStreamWorkerTest.usesWallclockTimestampsForRtspInput` | **PASSED** |
| `com.coltrack.streamservice.worker.IngestAgentStreamWorkerTest.doesNotPublishRunningBeforeHlsIsReady` | **PASSED** |
| `com.coltrack.streamservice.worker.IngestAgentStreamWorkerTest.mapsExistingVideoModesToAgentContract` | **PASSED** |
| `com.coltrack.streamservice.worker.IngestAgentStreamWorkerTest.recreatesMissingPipelineWithTheSameCommandId` | **PASSED** |
| `com.coltrack.streamservice.worker.IngestAgentStreamWorkerTest.retriesAfterTemporaryAgentCommunicationFailure` | **PASSED** |
| `com.coltrack.streamservice.security.StreamingResourceSecurityConfigurationTest.requiresAuthenticationForManagementRoutes` | **PASSED** |
| `com.coltrack.streamservice.security.StreamingResourceSecurityConfigurationTest.permitsPlaybackPolicyRoutesAndRequiresTheirOwnGrant` | **PASSED** |

### common-security

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.security.OidcJwtValidatorsTest.acceptsTokenWithExpectedIssuerAudienceAndLifetime` | **PASSED** |
| `com.coltrack.security.OidcJwtValidatorsTest.rejectsWrongIssuer` | **PASSED** |
| `com.coltrack.security.OidcJwtValidatorsTest.rejectsMissingAudience` | **PASSED** |
| `com.coltrack.security.OidcJwtValidatorsTest.rejectsExpiredToken` | **PASSED** |
| `com.coltrack.security.OidcJwtValidatorsTest.rejectsTokenBeforeNotBeforeTime` | **PASSED** |
| `com.coltrack.security.OidcJwtSignatureTest.validatesRsaSignatureAndRejectsModifiedSignature` | **PASSED** |
| `com.coltrack.identity.security.MembershipResolverTest.tenantSelectorDoesNotCreateMembership` | **PASSED** |
| `com.coltrack.identity.security.MembershipResolverTest.resolvedTenantContextComesFromMembership` | **PASSED** |

### identity-service

| Полное имя теста | Статус |
|---|---|
| `com.coltrack.identityservice.controller.IdentityControllerSecurityTest.rejectsAnonymousIdentityDiscovery` | **PASSED** |
| `com.coltrack.identityservice.controller.IdentityControllerSecurityTest.returnsMembershipsForValidatedJwtPrincipal` | **PASSED** |
| `com.coltrack.identityservice.controller.IdentityControllerSecurityTest.returnsDiscoveredUserFromAuthenticatedIdentity` | **PASSED** |
| `com.coltrack.identityservice.service.RolePermissionEvaluatorTest.deniesPermissionWhenTenantMembershipDoesNotExist` | **PASSED** |
| `com.coltrack.identityservice.service.RolePermissionEvaluatorTest.viewerCanViewPlaybackButCannotManageBroadcasts` | **PASSED** |

## Python integration tests

Это standalone сценарии/скрипты, а не JUnit методы; проверки внутри скрипта не суммируются как отдельные методы. По существующим журналам и документации:

| Сценарий | Статус | Зафиксированный результат |
|---|---|---|
| `scripts/broadcast-integration-test.py` | **PASSED** | Регистрация камеры, отказ неавторизованного management доступа, идемпотентное создание, private-by-default, постоянные watch/embed URLs, tamper/expiry/revocation токена, безопасные пути, защищённые playlist/segments, совместное использование Broadcast и legacy Stream lease, disable/enable/delete. |
| `scripts/broadcast-mediamtx-auth-check.py` | **PASSED** | HTTP HLS/RTSP allow/deny; отсутствующие/неверные credentials отклонены; publisher может publish, reader не может; секреты не обнаружены в просмотренных логах. |
| `scripts/broadcast-recovery-test.py` | **PASSED (до перезагрузки хоста)** | Поочерёдный recovery после рестартов stream-service, ingest-agent, MediaMTX и PostgreSQL; защищённый HLS восстановился, по одному FFmpeg на source. |
| Отдельный camera network disconnect/reconnect | **NOT RUN** | Документация отмечает, что это не тестировалось независимо от перезапуска publisher/MediaMTX. |
| Recovery из состояния после host reboot | **UNKNOWN / NOT RUN** | После загрузки изолированная PostgreSQL была остановлена, camera-service перезапускался; post-boot playback не проверялся. |

## Playwright browser E2E

| Сценарий | Статус | Зафиксированный результат |
|---|---|---|
| `frontend` — `npm run test:broadcast:e2e` (Chromium, Playwright) | **PASSED** | Страница watch и защищённый iframe декодировали H.264 640×360; воспроизведение продвигалось через 90-секундный интервал обновления токена; старый токен получил 401; disable показал offline и запретил обновление токена; FFmpeg PID остался прежним; утечки токена в Referer/проверенных логах не обнаружены. |
| Четыре одновременных браузерных viewers | **PASSED** | В составе браузерного прогона; отдельный HTTP load результат ниже. |

## Нагрузочные и concurrency сценарии

| Сценарий | Статус | Измеренный/зафиксированный результат |
|---|---|---|
| 4 viewers, HTTP load, 30.23 секунды | **PASSED** | 128 запросов, 0 ошибок, 125080 байт; p50 6.56 ms, p95 11.04 ms, throughput 4.04 KiB/s. CPU/RAM именно финального запуска не записаны. |
| Live batches 32 / 33 / 96 сегментных запросов | **COMPLETED, INCONCLUSIVE** | Последние статусы: 32×200, 33×200, 96×200; предыдущие перемешанные 200/429 не доказывают насыщение semaphore. |
| `BroadcastPlaybackControllerTest.capsConcurrentUpstreamRequestsAt32AndReleasesSlotsAfterCompletion` | **PASSED** | Детерминированный unit-тест удерживал 32 upstream вызова, отклонял следующий запрос и принимал новый после освобождения слота. Запущен один фильтрованный метод; Gradle 8.14.2, один worker, без parallel; BUILD SUCCESSFUL, 1m25s. Этот сценарий уже выполнен и здесь не повторялся. |

## Почему 55, 78 и 23 — разные числа

Это арифметика более раннего снимка реестра, а не текущий подсчёт. Тогда в исходниках было **78 Java test methods**, а сохранённый прежний stream-service suite содержал **23 PASS**. Разность `78 − 23 = 55` обозначала все остальные исходные методы, не количество запусков и не число PASS. Затем Phase 3.2A добавила методы и довела снимок до 98; Phase 3.2B добавила ещё 17, поэтому сейчас в исходниках 115 методов.

На снимке после Phase 2.1 весь реестр оценивался как 56 PASS и 22 NOT RUN. В историческом Phase 3.2B снимке сводка составляла **96 PASSED, 0 FAILED, 0 SKIPPED, 22 NOT RUN**; это не актуальный сводный пересчёт после Phase 3.3A/3.3B. В текущей Camera module table добавлен один новый подтверждённый метод ниже. Не суммируйте этот старый агрегат с последующими фазовыми таблицами без повторного полного inventory-подсчёта.

## Источники и ограничения

- Исходники: `*/src/test/java/**/*.java` в gateway, common и сервисных модулях.
- Текущие XML: `*/build/test-results/test/TEST-*.xml`; точечные запуски Phase 3.2B заменили результаты XML в изменённых модулях, поэтому полный текущий per-test XML снимок недоступен. Статусы из запусков сохранены выше; исторические результаты помечены отдельно.
- Исторический прогресс и отдельные интеграционные/браузерные/нагрузочные результаты описаны в `docs/broadcast-test-progress.md` и `docs/broadcast-integration-tests.md`. Их утверждения здесь приведены как сохранённые результаты, повторной проверки не было.
- `NOT RUN` в таблицах отражает только отсутствие надёжного результата в просмотренных артефактах.

## Phase 3.3A — Organization Management focused validation (2026-11-24)

Current source test inventory gains two methods in `OrganizationControllerSecurityTest`, three methods in `OrganizationRolePolicyTest`, one method in `OrganizationManagementServiceTest`, and one method in `LegacySecurityConfigurationTest`. The previously recorded 153-method source snapshot therefore becomes 160 `@Test` methods, without counting parameterized invocations or assertions. These are new/currently affected source methods and are **not** part of historical Phase 3.2 totals above.

| Full test method | Current result | Evidence |
|---|---|---|
| `com.coltrack.identityservice.controller.OrganizationControllerSecurityTest.rejectsAnonymousOrganizationCreation` | **PASSED** | Filtered `:services:identity-service:test`; HTTP POST to organization creation returned 401 without JWT. |
| `com.coltrack.identityservice.controller.OrganizationControllerSecurityTest.createsWithTheValidatedOidcPrincipalAndNoStoreResponse` | **PASSED** | Same filtered test task; verified issuer, subject, email and `email_verified` principal extraction, 201 and `Cache-Control: no-store`. |
| `com.coltrack.identityservice.service.OrganizationRolePolicyTest.adminCanOnlyManageOperatorAndViewerMemberships` | **PASSED** | Exact filtered `:services:identity-service:test`; verifies ADMIN cannot manage ADMIN/OWNER or assign elevated roles. |
| `com.coltrack.identityservice.service.OrganizationRolePolicyTest.adminCanInviteOnlyOperatorAndViewer` | **PASSED** | Same exact filtered class; ADMIN cannot invite ADMIN/OWNER. |
| `com.coltrack.identityservice.service.OrganizationRolePolicyTest.ownerCanManageAndInviteAllSupportedRoles` | **PASSED** | Same exact filtered class; verifies OWNER policy across all fixed roles. |
| `com.coltrack.identityservice.service.OrganizationManagementServiceTest.lastActiveOwnerCannotBeRemoved` | **PASSED** | Exact filtered service test; mocked persistence returns one active OWNER, service returns 409 and does not revoke membership. This is unit evidence only, not a concurrency or PostgreSQL trigger test. |
| `com.coltrack.gateway.security.LegacySecurityConfigurationTest.deniesSaaSOrganizationRoutesInLegacySurveillanceMode` | **PASSED** | Filtered `:gateway:camera-gateway:test`; both new SaaS paths returned 401 anonymously, while the same class confirmed existing unauthenticated Camera routing still returns 200. |

Commands were run separately:

```bash
./gradlew --no-daemon --no-parallel --max-workers=1 :services:identity-service:test --tests 'com.coltrack.identityservice.controller.OrganizationControllerSecurityTest'
./gradlew --no-daemon --no-parallel --max-workers=1 :services:identity-service:test --tests 'com.coltrack.identityservice.service.OrganizationRolePolicyTest'
./gradlew --no-daemon --no-parallel --max-workers=1 :services:identity-service:test --tests 'com.coltrack.identityservice.service.OrganizationManagementServiceTest'
./gradlew --no-daemon --no-parallel --max-workers=1 :gateway:camera-gateway:test --tests 'com.coltrack.gateway.security.LegacySecurityConfigurationTest'
```

Successful JUnit reports were inspected immediately: controller class had 2 tests, policy class had 3, service class had 1, and legacy Gateway class had 2; each final report had 0 failures/errors/skips. Later filtered invocations replace earlier XML on disk. An initial identity attempt failed during Java compilation on two implementation errors before tests executed; both errors were corrected. The first Gateway assertion expected 403, while Spring Security returned 401 for anonymous `denyAll`; the expectation was corrected and the focused class passed. No unrelated test was repeated. PostgreSQL V2 migration/trigger behavior, concurrent last-OWNER changes, invitation persistence/replay/expiry, and Surveillance runtime containers remain **NOT RUN**; there is no isolated database validation evidence for this phase yet.

## Phase 3.3A.1 — Identity Persistence & Concurrency Acceptance (2026-11-24)

**Overall: PASS on the declared PostgreSQL 16.13 target `identity_test_db`.** Read-only preflight verified database `identity_test_db`, role/owner `identity_test_user`, endpoint `127.0.0.1:5432`, PostgreSQL 16.13, empty `identity` schema and absent Flyway history. Disk/memory before the focused integration run: 19 GiB free and 23 GiB available. Older PostgreSQL 17 runs recorded elsewhere are historical evidence, not a target-version requirement.

The current source inventory is 171 JUnit `@Test` methods at this snapshot: the Phase 3.3A count of 160 plus these 11 database acceptance methods. This is a method count; assertions are not counted as tests.

Migration evidence: Identity Service Flyway startup with target version 1 applied V1; one synthetic V1 tenant/user/active-OWNER fixture was inserted and read back. Normal Identity Service startup then applied V2. Flyway history shows schema creation, V1 and V2 successful, zero failed migrations. The V1 fixture's tenant, user identity/email and active OWNER membership remained unchanged after upgrade. Catalog inspection confirmed invitation table constraints, token-hash and pending-email uniqueness, expiry/list indexes, membership role index and two `DEFERRABLE INITIALLY DEFERRED` OWNER constraint triggers. No ownerless tenants or temporary test helper functions remained after test execution.

Focused execution (one module task, one class filter, one worker):

```bash
IDENTITY_ACCEPTANCE_TARGET=identity_test_db \
IDENTITY_ACCEPTANCE_JDBC_URL=jdbc:postgresql://127.0.0.1:5432/identity_test_db \
IDENTITY_ACCEPTANCE_DB_USER=identity_test_user \
./gradlew --no-daemon --no-parallel --max-workers=1 \
  :services:identity-service:test \
  --tests 'com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest'
```

Final JUnit XML: `IdentityPersistenceAcceptanceTest`, 11 tests, **11 passed, 0 failed, 0 errors, 0 skipped**. The class is opt-in and asserts the exact database, role and PostgreSQL 16.13 version before each test. It is safe only when the test target variables are deliberately set; test-created tenant/user/membership/invitation rows are retained in this dedicated database. Final counts: 28 tenants, 14 users, 38 memberships and 8 invitations. All are test data; the DB was empty before V1 setup except for the fixture inserted by this acceptance.

| Test method | Status | Verification |
|---|---|---|
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.flywayV1UpgradeToV2PreservesExistingSyntheticTenantAndMembership` | **PASSED** | V1/V2 history and original pre-V2 synthetic membership preserved. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.organizationAndFirstOwnerCommitTogetherAndTenantRenameIsScoped` | **PASSED** | First OWNER committed with tenant; rename and membership resolution work; cross-tenant get is 404. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.databaseRejectsCommittedTenantWithoutActiveOwner` | **PASSED** | Deferred constraint rejected commit with SQLSTATE 23514; tenant absent afterward. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.ownerInsertFailureRollsBackOrganizationCreation` | **PASSED** | Synthetic OWNER insert trigger failed; service transaction rolled back tenant/user creation. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.duplicateSlugReturnsConflictAndDoesNotCreateSecondTenant` | **PASSED** | Duplicate returns 409; one tenant remains for that slug. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.deferredConstraintRejectsRevokingLastOwnerDirectly` | **PASSED** | Direct SQL status revocation failed at commit with SQLSTATE 23514; OWNER remains active. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.concurrentRemovalOfTwoOwnersCannotRemoveBoth` | **PASSED** | Separate concurrent transactions: one removal succeeded, the other was rejected; at least one active OWNER remained. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.concurrentOwnerSelfDemotionCannotRemoveBothOwners` | **PASSED** | Separate concurrent transactions: one self-demotion succeeded, the conflicting operation was rejected; OWNER remained. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.invitationStoresOnlyHashRequiresVerifiedMatchingEmailAndRejectsReplay` | **PASSED** | Stored 32-byte SHA-256 matched raw token hash; missing, unverified and mismatched email denied; valid accept succeeded; replay returned 410. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.concurrentAcceptanceIsSingleUseAndMembershipRevocationIsImmediate` | **PASSED** | Concurrent accepts yielded exactly one success/one 410; cross-tenant invitation list returned 404; revocation removed next membership resolution. |
| `com.coltrack.identityservice.service.IdentityPersistenceAcceptanceTest.expiredAndRevokedInvitationsAreRejected` | **PASSED** | Expired invitation became EXPIRED and returned 410; revoked token returned 410. |

The first integration attempt recorded 11 test-method context-load errors before the bodies ran because the mock web context omitted `HttpSecurity`; no DB assertions/writes occurred. The next attempt had 8 method failures: invitation inserts exposed a real JDBC bug (PostgreSQL could not infer a type for `Instant` in expiry), and test cleanup conflicted with the deferred OWNER trigger. Expiry binding now uses `Timestamp.from(Instant)`. Test rows are retained instead of disabling or bypassing the invariant for cleanup. After fixes, the exact filtered class passed; it was run once more after adding the missing-email assertion, and the final XML above is authoritative. The original mocked unit, Broadcast, Kafka/STOMP, browser and HLS suites were not repeated.

PostgreSQL 16.13 is the current target and its focused acceptance passed. PostgreSQL 17 is not an acceptance requirement for Phase 3.3A or later.

## Phase 3.3B — Vue Streaming SaaS Dashboard

| Check | Status | Evidence |
|---|---|---|
| `frontend` `npm run build` | **PASSED** | Vue `vue-tsc -b` passed and Vite 8.3.8 generated the production bundle after adding SaaS routes, API client, tenant selection handling and PRIVATE player authorization retry. Vite emitted a chunk-size advisory for the main chunk (~630 kB minified); build succeeded. |
| Dashboard browser E2E (snapshot before Phase 3.3B.1 live run) | **NOT RUN at that time** | Historical status only; superseded by the later isolated browser run below. |

No Java tests, Docker, database migration, Surveillance operations or regression/browser suites were run for this phase. The build is static/type validation only and does not establish live API compatibility or playback behavior. See `docs/saas/SAAS_DASHBOARD.md` for remaining browser scenarios.

## Phase 3.3B.1 — SaaS Dashboard browser acceptance: initial blocked preflight (2026-11-24)

This is a historical preflight record. The later isolated live acceptance below supersedes its blocked status; the outcomes are preserved to show that no service was started before the initial Docker/volume safety review.

**Overall status: BLOCKED. No real Chromium/OIDC/API browser flow was observed.** Exact environment evidence:

- Preflight: 19 GiB free disk; 23 GiB RAM available.
- `psql --version`: PostgreSQL client 16.13.
- `pg_isready -h 127.0.0.1 -p 5432`: no response; no database writes/migrations occurred.
- Read-only Docker inspection (`docker ps -a`, images, volumes, `docker system df`): Docker daemon unavailable/not running. Existing container, image and volume inventories could not be obtained. The daemon was not started.
- Playwright Chromium: found in `/home/tatarino/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`; launched successfully for a local legacy frontend routing smoke check. No browser was installed.
- Static validation: `docker compose -p surveillance-demo -f docker-compose.demo.yml config -q` **PASS**. Streaming `docker compose -p dashboard-it -f docker-compose.streaming.yml config -q` **PASS** with dummy validation-only values for required variables. These commands did not start services and do not verify runtime DB-volume isolation.

| Scenario | Status | Evidence |
|---|---|---|
| Verify existing Docker resources and PostgreSQL volume major versions | **BLOCKED** | Daemon unavailable; no container/volume inspection possible. No PostgreSQL volume was mounted. |
| Isolated PostgreSQL 16.13 startup and tenant fixture | **BLOCKED** | No local server response; no database created or modified. |
| OIDC PKCE login, callback, app return, reload, logout, expiry, anonymous route denial | **BLOCKED** | No live Keycloak/Gateway; browser cannot complete OIDC without those services. |
| Organization create/OWNER, switching, rename, multiple organizations and state isolation | **BLOCKED** | No isolated Identity API/DB or browser. |
| Invitation issue/copy, matching/mismatched verified email, role change/removal, last OWNER, revoke/expiry | **BLOCKED** | No synthetic users or membership records created. |
| Camera create/list/edit and credential non-disclosure | **BLOCKED** | No Camera API or browser session. |
| Broadcast create, visibility, enable/disable, watch URL and iframe | **BLOCKED** | No Stream API or browser session. |
| PRIVATE anon denial, authorized playback, cross-tenant denial and revocation renewal | **BLOCKED** | No playback API or synthetic HLS upstream invoked. |
| PUBLIC anonymous playback in the new UI | **BLOCKED** | Prior public-player result is historical and not evidence for this integration. Not repeated. |
| Legacy frontend route smoke (`VITE_AUTH_MODE=legacy`) | **PASSED (frontend only)** | Local build + loopback Vite preview in Chromium: `/app` redirected to `/`, SaaS shell absent, `/watch/{syntheticId}` remained accessible and rendered one video element. API calls were blocked by the test; playback was not asserted. |
| Full Surveillance deployment compatibility | **BLOCKED (runtime)** | Demo Compose config passed, but daemon unavailable; no deployment container was started. |

No screenshot was saved during this preflight. Unrelated Broadcast E2E, Gradle regression, Kafka/STOMP and load tests were deliberately not run.

## Phase 3.3B.1 — SaaS Dashboard browser acceptance: isolated live run (2026-11-24)

**Status: PARTIAL PASS; Phase 3.3B.1 remains open.** Environment: Compose project `phase33b1-saas-acceptance`; isolated PostgreSQL 16.13, Keycloak 26.8.2 and Kafka 3.9.1 containers with fresh project-scoped volumes; Identity/Camera/Stream/Gateway JARs, Vite and synthetic HLS server on loopback. Only four containers in that project were running. No Surveillance, `broadcast-it` or `phase32d` data/containers/volumes were modified. Disk/RAM preflight was 18 GiB free and 20 GiB available at resume. See `docs/saas/SAAS_DASHBOARD.md` for ports, exact evidence and limitations. Current Java source inventory at this snapshot contains 172 test methods; browser scenarios and assertions are reported separately below.

| Scenario (browser scenario count; not JUnit method count) | Status | Evidence |
|---|---|---|
| Authorization Code + PKCE, callback, protected routes, reload persistence, logout | **PASSED** | Chromium completed synthetic OWNER/VIEWER login; `/app` callback and reload remained authenticated; no access token in localStorage; logout returned outside `/app`. Session expiry was not tested. |
| Organization create/OWNER, rename, second organization/switch and clearing tenant state | **PASSED** | Synthetic OWNER managed two organizations; switching did not retain previous tenant Camera/Broadcast collections. |
| Invitations, verified email, expiration, revocation, single use | **PASSED** | Matching verified email accepted (200); mismatch (403); expired/revoked (410); valid link was single-use. |
| Role changes, member removal, last OWNER invariant | **PASSED** | VIEWER↔OPERATOR, removal; last OWNER demotion/leave returned 409. |
| Camera create/edit and credential secrecy | **PASSED** | Synthetic Camera UI/API did not reveal RTSP credentials. Related focused `CameraCredentialsTest.resolvesStandardUrlWhenOptionalUsernameIsMissing()` was 1/1 PASS; JUnit XML had 0 failures/errors/skips. |
| Broadcast create/state/visibility/permanent watch and iframe | **PASSED** | Create and enable/disable/re-enable worked; PUBLIC/PRIVATE changes worked; stable URL had no playback grant, iframe HTML was copied and contained no grant. Plain watch URL clipboard copy was not checked. |
| PUBLIC anonymous HLS and iframe | **PASSED** | Chromium decoded synthetic H.264 from anonymous PUBLIC playback and from the PUBLIC iframe. |
| PRIVATE anonymous denial, authenticated playback and iframe | **PASSED** | Anonymous token request 401; active member's HLS decoded synthetic H.264; authorized PRIVATE iframe decoded. |
| Cross-tenant Camera/Broadcast/playback | **PASSED (denied)** | Camera 403; Broadcast 404; PRIVATE grant for the other selected tenant 401. Detailed comparison of Camera response body with a random unknown UUID was not separately asserted. |
| Membership revocation during playback | **PASSED** | Subsequent grant renewal 401; fresh player request rendered private/unavailable status. Existing already-downloaded segments are not retroactively revoked. |
| Responsive viewport, OIDC session expiry, long-duration playback-token renewal | **NOT RUN** | No viewport/device matrix or timed expiry test in this run. |
| Direct PRIVATE watch before prior OIDC sign-in | **NOT RUN** | Tested flow signs into `/app` then opens the permanent player URL; fresh anonymous in-player login prompting remains unverified. |
| Invitation URL clipboard copy and plain watch URL clipboard copy | **NOT RUN** | The invitation acceptance used a one-time URL from the OWNER creation response/status; permanent URL was inspected and iframe HTML copied, but these two plain-link clipboard actions were not separately clicked/asserted. |
| Full Surveillance runtime compatibility | **NOT RUN** | Existing Surveillance resources were deliberately left untouched; only previous static/legacy route smoke is historical evidence. |

**Relevant defect/fix:** During private playback, anonymous grant returned 401 and Keycloak `check-sso` callback redirected from the player to `/`, where router navigation moved to `/app`. `frontend/src/auth/oidc.ts` now preserves `/watch/{publicId}` plus its tenant selector as the initialization callback only on watch routes. Chromium then completed authorized PRIVATE grant and video decoding without leaving the player.

**Executed current browser command:** from `frontend/`, with synthetic environment loaded from the permission-restricted `/tmp/phase33b1.env`:

```bash
DASHBOARD_RESUME_FROM_BROADCAST=true \
DASHBOARD_RESUME_FROM_PRIVATE=true \
DASHBOARD_RESUME_AFTER_PRIVATE_GRANT=true \
node tests/saas-dashboard-browser-acceptance-resume.mjs
```

It reported 5 resumed scenario passes: reusing recorded authorized HLS/cross-tenant evidence, anonymous PRIVATE denial, PRIVATE iframe decoding, member role/removal/revocation and logout. A preceding targeted run actually decoded PRIVATE HLS and issued the cross-tenant calls; it stopped because the harness expected Camera 404 while the API returned 403. The harness expectation was changed to accept the API's 403 or 404 denial. The already successful private HLS decode and preceding cross-tenant calls were not repeated after that correction. The failed check was a test expectation mismatch, not an authorization allow.

`npm run build` passed after the watch callback correction (Vue typecheck + Vite production build; main chunk warning ~630 kB). `node --check` and `git diff --check` passed. No Java regression, full Broadcast E2E, Kafka/STOMP, load test, full RTSP/MediaMTX suite or Surveillance operation was run. Historical PASS tests in other phases were not repeated.

Source inventory, executed browser scenarios and assertions are separate counts: the frontend acceptance script is not a JUnit test method, and the video-width/progress assertions are not additional tests. No screenshots were saved. This was the Phase 3.3B.1 checkpoint; the remaining checks and final decision are recorded below.

## Phase 3.3B.2 — Final SaaS Dashboard acceptance (2026-11-24)

**Status: PASS; Phase 3.3B is closed for the agreed MVP browser acceptance scope.** The existing `phase33b1-saas-acceptance` project was checked read-only and reused. Its two PostgreSQL servers reported 16.13; Keycloak reported 26.8.2. Four project containers were already Up, all published ports were loopback-only. No Docker lifecycle operation, image build, Surveillance/broadcast-it/phase32d operation, or production database operation was performed. Disk/RAM preflight: 18 GiB free, 20 GiB available. Host application services were reused on loopback.

### OIDC access-token expiry/session cases

| Scenario | Status | Exact observed result |
|---|---|---|
| Valid session refresh after actual access-token expiry | **PASSED** | Isolated Keycloak realm lifespan temporarily 45 seconds; captured token lifetime was <=47s. After `exp`, Camera refresh returned 200 with a changed bearer token. |
| Logout and `/app` protection | **PASSED** | Logout invalidated the browser session; `/app` showed one Keycloak login prompt and no SaaS shell, without redirect loop. |
| Expired token with server-side session revoked | **PASSED** | Synthetic user session revoked using isolated Keycloak admin API; after token expiry, management requests were rejected/aborted, no replacement token appeared, and browser stayed at one login prompt. No management success response was observed. |
| Isolated Keycloak test setting restoration | **PASSED (verified separately)** | First run's admin token expired before cleanup, so the runner exited nonzero after scenario assertions. Fresh admin authentication restored lifespan to 300s; a follow-up realm GET confirmed 300s. The test helper now refreshes its admin token in cleanup; assertions were not repeated. |

### Playback authorization renewal

| Scenario | Status | Exact observed result |
|---|---|---|
| PRIVATE HLS continues across grant renewal | **PASSED** | Synthetic HLS: 70 segments / 140s, 320×180 H.264; grant configuration PT90S. Chromium progressed past 40s with two distinct grants; observed protected media responses were HTTP 200. |
| Old grant rejected after actual expiration | **PASSED** | At the first grant's actual expiry, Gateway request to its protected playlist URL returned HTTP 401. Current playback continued beyond 80s. |
| Permanent watch/iframe URLs contain no playback grant | **PASSED (reused)** | Prior browser clipboard evidence already checked the stable watch URL and iframe. No grant/credential was present; not repeated. |

The short VOD was generated with one FFmpeg thread in `/tmp`; the original synthetic HTTP fixture playlist was restored and verified by the test's `finally`. This was not an RTSP ingest, MediaMTX suite or load test. Tokens were held in memory and never printed.

### Responsive layouts and clipboard

| Viewport/scenario | Status | Evidence |
|---|---|---|
| 1440×900 desktop: Overview, Cameras, Broadcasts, Members, playback | **PASSED** | No document horizontal overflow; organization switcher visible. |
| 768×1024 tablet: Overview, Cameras, Broadcasts, Members, playback | **PASSED** | No document horizontal overflow; organization switcher visible. |
| 390×844 mobile: Overview, Cameras, Broadcasts, Members, playback | **PASSED** | No document horizontal overflow; tables scroll within their wrappers. |
| Copy permanent PRIVATE watch URL | **PASSED** | Actual browser clipboard held stable path plus tenant selector, no JWT/grant/RTSP credential. |
| Copy invitation link | **PASSED** | Actual clipboard held one-time synthetic invite URL with no JWT/media grant/internal credential; invitation was revoked after checking. |
| Copy iframe HTML | **PASSED (reused)** | Actual clipboard and no-grant/referrer-policy assertion passed during Phase 3.3B.1; deliberately not repeated. |

The test initially found mobile overflow: workspace selector intrinsic width expanded the sidebar and Camera form grid expanded the page. `StreamingApp.vue` now constrains the mobile sidebar and selector, and the shared stack grid uses a shrinkable single column. Post-fix targeted viewport runs passed; desktop sections affected by the shared grid and tablet breakpoint sections were rechecked. Mobile tables retain an internal horizontal scroller. Members uses inline role selection and native browser `window.confirm`, not a custom dashboard modal.

### Legacy Surveillance frontend configuration

**PASS (frontend routes only).** A separate Vite instance on `127.0.0.1:5175` was launched with `VITE_AUTH_MODE=legacy`. Chromium verified the root Surveillance shell, `/app` redirect to `/` without SaaS shell, zero Keycloak requests, and public `/watch/{syntheticId}` route with a video element. Gateway requests were blocked by the test; this is not backend or media playback evidence. No Surveillance container was started.

### Commands and reporting boundaries

Focused browser commands, from `frontend/` with synthetic variables sourced from the protected `/tmp/phase33b1.env`:

```bash
node tests/saas-dashboard-session-acceptance.mjs
node tests/saas-dashboard-playback-renewal.mjs
node tests/saas-dashboard-final-acceptance.mjs
DASHBOARD_LAYOUT_ONLY=true DASHBOARD_VIEWPORT=mobile DASHBOARD_SECTION_ONLY=cameras node tests/saas-dashboard-final-acceptance.mjs
DASHBOARD_LAYOUT_ONLY=true DASHBOARD_VIEWPORT=mobile DASHBOARD_SECTION_ONLY=broadcasts,members node tests/saas-dashboard-final-acceptance.mjs
DASHBOARD_LAYOUT_ONLY=true DASHBOARD_VIEWPORT=desktop,tablet DASHBOARD_SECTION_ONLY=cameras,broadcasts,members node tests/saas-dashboard-final-acceptance.mjs
DASHBOARD_LAYOUT_ONLY=true DASHBOARD_VIEWPORT=tablet DASHBOARD_SECTION_ONLY=overview node tests/saas-dashboard-final-acceptance.mjs
node tests/saas-dashboard-legacy-compat.mjs
```

Some targeted layout runs were split to avoid repeating already passed viewport sections after the CSS correction. One earlier clipboard run failed because the harness read clipboard before async copy completed; it was corrected to wait for UI confirmation and then passed. One early legacy harness run accidentally aborted `/src/api/*.ts` through an overly broad route glob; the glob was removed and the final legacy smoke passed. These were harness defects, not product test failures.

The first playback-renewal attempts also stopped before acceptance assertions: one login helper checked for the OIDC redirect too early, and one `waitForFunction` timeout was passed in Playwright's argument position instead of its options position. The helper and timeout signature were corrected; the final run reached playback, observed renewed grants and verified expired-grant rejection. The synthetic fixture playlist was restored in every run's `finally`.

`npm run build` passed after UI/CSS changes (Vue typecheck + Vite; ~630 kB main-chunk advisory remains). `node --check` for the focused browser scripts and `git diff --check` passed. The OIDC session scenario itself passed, but its first runner exit status was nonzero only because the 300-second admin token expired before realm restoration; the isolated setting was then independently restored and verified. The helper was fixed to reacquire an admin token during cleanup. This cleanup-only correction did not change scenario behavior and the PASS cases were not repeated.

Tests deliberately not repeated: existing Java regression, Broadcast E2E, MediaMTX authentication, Kafka/STOMP, Flyway, full RTSP/ingest integration, load/stress tests, and previously passed Phase 3.3B.1 OIDC/org/membership/Camera/Broadcast/PUBLIC/PRIVATE iframe scenarios. Browser scenario counts are separate from source JUnit methods and assertions; no screenshots were saved.

### Closure and known limits

All five Phase 3.3B.2 scenario groups passed. The signed-out direct PRIVATE watch route does not show an in-player login control; viewers sign in through `/app` before reopening that permanent link. This is deferred UX and remains fail-closed. Full Surveillance backend/media runtime was not started; only its frontend configuration/routing was verified. Public ingress remains disabled. At this 2026-11-24 checkpoint, Phase 3.3C had not started.
## Phase 3.3C.1 — Usage and quota foundation

New focused tests added:

- `OrganizationQuotaServiceTest.returnsEffectivePlanAndOverridesOnlyForActiveMember` — verifies tenant-scoped effective plan/override resolution.
- `OrganizationQuotaServiceTest.doesNotRevealQuotaForNonMember` — verifies inaccessible organizations return 404 without querying quota data.
- `OrganizationQuotaServiceTest.rejectsMissingAuthenticatedPrincipal` — verifies absent identity is rejected.
- `OrganizationQuotaServiceTest.failsClosedWhenTheConfiguredPlanCannotBeResolved` — verifies unavailable plan configuration returns 503.
- `OrganizationQuotaControllerSecurityTest.rejectsAnonymousQuotaRead` — verifies the quota endpoint is authenticated.
- `OrganizationQuotaControllerSecurityTest.returnsNoStoreEffectiveQuotasForAuthenticatedMember` — verifies response fields, no-store policy and validated principal delegation.
- `OrganizationCreationQuotaAssignmentTest.assignsConfiguredDefaultPlanDuringOrganizationCreation` — verifies the configured default plan is assigned during the organization creation service transaction.

Focused execution results (current run):

| Module task | Test methods executed | Result |
|---|---:|---|
| `:services:identity-service:test --tests 'com.coltrack.identityservice.service.OrganizationQuotaServiceTest'` | 3 | **3 PASSED**, 0 failed, 0 skipped; verified from the matching JUnit XML report. |
| `:services:identity-service:test --tests 'com.coltrack.identityservice.controller.OrganizationQuotaControllerSecurityTest'` | 2 | **2 PASSED**, 0 failed, 0 skipped; verified from the matching JUnit XML report. |
| `:services:identity-service:test --tests 'com.coltrack.identityservice.service.OrganizationCreationQuotaAssignmentTest.assignsConfiguredDefaultPlanDuringOrganizationCreation'` | 1 distinct method | **PASS on corrected run**; initial run failed in test-only Mockito vararg capture, then the fixture was corrected and this one method passed. Final matching JUnit XML: 1 test, 0 failures/errors/skips. |
| Repeat `OrganizationQuotaServiceTest` after adding fail-closed 503 behavior | 4 | **4 PASSED**, 0 failed, 0 skipped; this class was rerun because its service behavior changed. |

Source methods: 7. Distinct methods with a final passing result: 7. Test attempts: 11 (the service class ran once for 3 methods and again for 4 after its behavior changed; the controller class ran once for 2 methods; the default-assignment method ran twice because its first test fixture failed and was corrected). Ten attempts passed and one initial test-fixture attempt failed; no product-code test remains failing. No parameterized invocations or assertion counts are included. At this initial implementation checkpoint, Identity Flyway V3 had not yet been applied; the later Phase 3.3C.1B database acceptance follows. No previous OIDC, HLS, Broadcast, Kafka/STOMP, load, or Surveillance tests were selected or repeated. Usage aggregation and quota enforcement remain NOT RUN.

## Phase 3.3C.1B — Identity quota PostgreSQL acceptance (2026-11-25)

Test executed: `IdentityQuotaPersistenceAcceptanceTest` in `:services:identity-service:test`, filtered to that class and run with `--no-daemon --no-parallel --max-workers=1` against a new isolated PostgreSQL 16.13 cluster. The exact acceptance database and role were checked in every test setup. Flyway V1, V2 and V3 were applied sequentially to the fresh schema. A second fresh database was migrated to V2, seeded with a synthetic tenant, user and OWNER membership, then upgraded to V3.

| Test method | Result | Evidence |
|---|---|---|
| `freshFlywayAppliesV1ThroughV3AndSeedsConstrainedPlanCatalog` | **PASS** | SQL migration history V1/V2/V3 successful; catalog values FREE 2/1/3, PRO 10/5/25, BUSINESS 50/25/200; 8 quota check constraints; existing deferred active-OWNER triggers remain. |
| `organizationCreationAssignsDefaultAndLegacyOrganizationFallsBackWithoutBackfill` | **PASS** | New organization assigned FREE with one ACTIVE OWNER; removing the explicit assignment resolved the configured default without recreating/backfilling it. |
| `effectiveQuotaUsesPlanAndNullablePerMetricOverrides` | **PASS** | PRO limits resolved and only `max_cameras` override changed the effective limit; other override fields remained SQL NULL. |
| `organizationRollbackLeavesNoQuotaAssignmentAndOwnerInvariantIntact` | **PASS** | Synthetic OWNER insert trigger forced rollback; tenant and quota assignment were both absent afterward. |
| `unknownPlanAndMissingConfiguredDefaultFailClosedAndMembershipIsRequired` | **PASS** | Unknown plan rejected by FK; invalid configured fallback returned 503; non-member received 404. |
| `quotaHttpResponseIsAuthenticatedMemberScopedAndNotCacheable` | **PASS** | Anonymous request 401; active member received 200, `Cache-Control: no-store`, and effective limits; unknown subject received 404. |
| `v2SchemaUpgradeToV3PreservesSyntheticTenantAndDoesNotAssignPlan` | **PASS** | Flyway V2→V3 successful; synthetic tenant and OWNER membership preserved; no plan assignment or overrides backfilled. |

JUnit XML: 7 tests, 0 failures, 0 errors, 0 skipped. Two earlier clean-scratch attempts found the missing SQL bind parameter and exposed test assumptions about Flyway's schema-creation history row and read-only user discovery; fixes were made and the final run used a third, fresh cluster. Those initial attempts are not counted as passing results. Previously passing quota unit/controller tests and unrelated OIDC/HLS/Broadcast/Kafka/STOMP/browser/load suites were not repeated.

**Phase 3.3C.1 is closed for its foundation and PostgreSQL persistence acceptance.** Camera/Broadcast quota enforcement, authoritative usage aggregation, viewer sessions, and production rollout are not part of this closure.

## Phase 3.3C.2 — Camera and Broadcast quota enforcement (2026-11-25)

This phase adds 16 Java source test methods: 2 in `common-security`, 11 in Camera Service (2 admission unit tests, 7 PostgreSQL quota acceptance tests, 1 Flyway test, 1 usage controller test), and 3 Stream Service tests (2 lifecycle tests and 1 usage controller test). Three existing controller methods were directly updated for tenant-scoped usage and Camera idempotency handling. Exact method results follow; these are method counts, not assertions or parameterized invocations.

| Full test method | Status | Evidence |
|---|---|---|
| `com.coltrack.identity.quota.TenantQuotaGuardTest.rejectsAtLimitAfterAcquiringOrganizationLock` | **PASS** | Matching JUnit XML: 1 test, 0 failures/errors/skips; verifies machine-readable rejection after the tenant-scoped transaction lock. |
| `com.coltrack.identity.quota.TenantQuotaGuardTest.databaseLookupFailureFailsClosed` | **PASS** | Matching JUnit XML; simulated Identity/quota-schema JDBC failure returns the fail-closed exception before resource count. |
| `com.coltrack.cameraservice.service.CameraQuotaAdmissionTest.repeatedCreateWithSameKeyAndPayloadReturnsTheSameCameraWithoutSecondAdmission` | **PASS** | Matching JUnit XML: 1 test, 0 failures/errors/skips; same logical create returns prior Camera and makes one quota admission/write. Final Gradle result was restored from cache for this unchanged exact input. |
| `com.coltrack.cameraservice.service.CameraQuotaAdmissionTest.atLimitCameraCreationDoesNotPersist` | **PASS** | Matching JUnit XML: 1 test, 0 failures/errors/skips; checks that quota denial precedes Camera persistence. |
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.createAssignsTenantFromMembershipContext` | **PASS** | Matching JUnit XML: 1 test, 0 failures/errors/skips; validated tenant and idempotency key are delegated to Camera Service. |
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.cameraUsageIsMembershipScopedAndNotCacheable` | **PASS** | Matching JUnit XML; active tenant Viewer receives usage with `Cache-Control: no-store`. |
| `com.coltrack.cameraservice.controller.CameraControllerTenantAuthorizationTest.absentMembershipDeniesListAndCameraMutationsBeforeAnyLookup` | **PASS** | Directly updated and rerun; usage request is denied with 404 before service access. |
| `com.coltrack.streamservice.controller.BroadcastControllerTenantAuthorizationTest.broadcastUsageIsMembershipScopedAndNotCacheable` | **PASS** | Matching JUnit XML; active tenant Viewer receives usage with `Cache-Control: no-store`. |
| `com.coltrack.streamservice.controller.BroadcastControllerTenantAuthorizationTest.missingMembershipDeniesBroadcastReadDeleteAndPlaybackInfoBeforeServiceCalls` | **PASS** | Directly updated and rerun; usage request is denied with 404 before service access. |
| `com.coltrack.streamservice.service.BroadcastQuotaLifecycleTest.activationReservesBeforePersistingEnabledState` | **PASS** | Matching JUnit XML: 1 test, 0 failures/errors/skips; capacity check precedes desired-state write. |
| `com.coltrack.streamservice.service.BroadcastQuotaLifecycleTest.quotaDenialLeavesBroadcastDisabled` | **PASS** | Matching JUnit XML: 1 test, 0 failures/errors/skips; quota refusal performs no enabled-state update. |
| `com.coltrack.cameraservice.service.TenantQuotaPostgresAcceptanceTest.concurrentCameraCreatesSerializeAtOneRemainingSlot` | **PASS** | Isolated PostgreSQL 16.13; exactly 1 of 2 concurrent admissions succeeded; tenant Camera count ended at 3. |
| `com.coltrack.cameraservice.service.TenantQuotaPostgresAcceptanceTest.concurrentBroadcastActivationsSerializeAtOneRemainingSlot` | **PASS** | Isolated PostgreSQL 16.13; exactly 1 of 2 concurrent admissions succeeded; exactly 1 Broadcast ended enabled. |
| `com.coltrack.cameraservice.service.TenantQuotaPostgresAcceptanceTest.rollbackDoesNotConsumeCameraCapacityAndDeletionReleasesIt` | **PASS** | Isolated PostgreSQL 16.13; rolled-back create left count unchanged and physical deletion freed capacity. |
| `com.coltrack.cameraservice.service.TenantQuotaPostgresAcceptanceTest.loweringQuotaBelowUsagePreservesRowsAndRejectsOnlyFurtherCreation` | **PASS** | Isolated PostgreSQL 16.13; existing two Cameras remained when override was lowered to one; additional create rejected. |
| `com.coltrack.cameraservice.service.TenantQuotaPostgresAcceptanceTest.disablingBroadcastReleasesItsActiveSlot` | **PASS** | Isolated PostgreSQL 16.13; disabled Broadcast released the count and the same Broadcast could then be admitted again. |
| `com.coltrack.cameraservice.service.TenantQuotaPostgresAcceptanceTest.concurrentCameraCreateAndDeleteNeverExceedLimit` | **PASS** | Isolated PostgreSQL 16.13, two transactions; either ordering ended at or below the one-Camera limit. |
| `com.coltrack.cameraservice.service.TenantQuotaPostgresAcceptanceTest.concurrentBroadcastEnableAndDisableNeverExceedLimit` | **PASS** | Isolated PostgreSQL 16.13, two transactions; enabling while another Broadcast disables never exceeded one active row. |
| `com.coltrack.cameraservice.service.CameraQuotaMigrationPostgresAcceptanceTest.cameraV1ThroughV4ApplyAdditivelyAndPreserveLegacyCameraRow` | **PASS** | Flyway V1–V4 plus baseline 0 succeeded in a separate fresh PostgreSQL 16.13 database; synthetic legacy Camera stayed unassigned and V4 idempotency schema existed. |

Database environment: new local PostgreSQL 16.13 cluster under `/tmp`, loopback port 56439; test databases `quota_acceptance_phase33c2` and `quota_acceptance_migrations`. The opt-in acceptance fixtures require a loopback URL and `quota_acceptance_*` DB name. No Docker containers, production/Surveillance/preview databases, volumes or data were used. No Docker service was started.

During implementation, an initial live lock attempt exposed an incorrect `JdbcTemplate` callback assumption (the tenant row was falsely treated as missing). That implementation defect was fixed by switching to an explicit `ResultSetExtractor`; the Camera race then passed. Other initial failed attempts were limited to a test fixture expectation (Mockito assertion), an omitted Flyway baseline version 0 in the expected list, and a compilation error before a test ran. Each directly affected method was corrected and its final passing result is shown above; no final failure remains.

The final test evidence verifies the quota guard transaction pattern, but not concurrent HTTP requests through multiple live service instances, process-crash recovery between Broadcast DB commit and media lease side effect, deployed least-privilege DB role grants, or coordination with out-of-band plan/override edits. Usage is a direct owner-table snapshot, not a reconciled ledger. Cross-tenant API authorization behavior was unchanged and existing historical controller IDOR tests were not repeated. OIDC/HLS, Kafka/STOMP, browser, load/stress and broad regression suites were deliberately NOT RUN.

**Status:** focused implementation and PostgreSQL transaction/migration acceptance **PASS**. Production rollout remains gated on role-grant review, multi-instance HTTP acceptance and crash/reconciliation checks. `MAX_CONCURRENT_VIEWERS` remains **NOT IMPLEMENTED**.

## Phase 3.3C.2B — Resumed runtime acceptance (2026-11-25)

Previously completed Phase 3.3C.2B runtime scenarios remain historical PASS and were deliberately not repeated: multi-instance Camera/Broadcast HTTP concurrency, Camera idempotency/conflicting retry, cross-tenant quota isolation, quota-provider outage, Dashboard indicators/messages, and persisted Broadcast lease reconciliation. Existing Phase 3.3C.2 focused/PostgreSQL results above also remain historical PASS. New checks used isolated PostgreSQL 16.13, synthetic data and loopback-only services under project `phase33c2b-lp-media`. Protected preview, `phase33b1-saas-acceptance`, demo and Surveillance resources were not targeted. Runtime evidence is separate from JUnit source methods and assertions.

### Current runtime results

| Scenario | Result | Recorded outcome |
|---|---|---|
| Fresh PostgreSQL and service startup | **PASS** | Identity V1–V5, Camera V1–V5, Stream V1–V4 applied on PG 16.13. Identity/Camera/Stream connected under distinct runtime usernames; WebSocket has a separate limited role. |
| Synthetic existing-schema upgrade | **PASS** | Clone simulated old shared ownership and pre-security Flyway histories; role bootstrap, ownership transfer and migrations succeeded. Existing counts remained 1 tenant, 2 Cameras, 1 Broadcast. |
| Restricted role flags and grants | **PASS** | All seven runtime/migrator roles have NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOBYPASSRLS. App roles have no database/schema CREATE. Identity runtime cannot modify resource tables; Camera/Stream are limited to their named owner tables. Runtime access to Flyway histories is revoked. |
| Scoped cross-schema access and quota lock | **PASS** | Camera/Stream have schema USAGE and EXECUTE only on named quota/membership helper functions, not direct Identity table SELECT. Actual runtime connections resolved tenant/quota helpers and acquired `pg_try_advisory_xact_lock`. WebSocket has helper execution only and no table DML. |
| Flyway migration identities and future grants | **PASS** | Migration identities own their service objects. Default ACLs give owned runtime DML on future service tables and USAGE/SELECT on future sequences. Identity helper execution defaults are revoked from runtime and PUBLIC. `identity_migrator` alone has DB CREATE for existing Identity V1; Camera/Stream migrators have `public` schema CREATE for legacy unqualified migrations. |
| RTSP failure, restoration, and HLS recovery | **PASS** | Synthetic source initially returned RTSP 404; Broadcast remained enabled with one lease and agent retried without a PID. After Stream restart and source restoration, agent reached RUNNING; HLS returned 200 and FFprobe decoded H.264 320×180 through the playback route. |
| Reconciliation, deactivation, and orphan check | **PASS** | Desired Broadcast and lease stayed exactly 1/1 across retry/restart. Deactivation cleared desired state and lease, removed media session, and left zero agent/test-source FFmpeg processes. A second available-source activation also reached playable HLS and deactivated cleanly. |

The synthetic upgrade preserved existing fixture counts and current data. Temporary application/media services were stopped after acceptance and the PostgreSQL container was stopped after documentation; isolated PostgreSQL volumes/data were retained. No existing deployment credentials, owners, grants, roles or volumes were altered.

Focused Java checks: `JdbcTenantMembershipResolverTest` executed 2 methods/test cases and `TenantQuotaGuardTest` executed 2 methods/test cases; all 4 passed with zero failures/errors/skips in matching JUnit XML reports. This is not an assertion count. Serial Docker image builds for Identity, Camera, Stream and WebSocket passed; Identity/Camera/Stream were rebuilt after final migrations and passed. No full Gradle suite was run.

**PASS:** Previously completed quota runtime checks retained; new least-privilege, migration, restricted-role quota lock, and live HLS recovery/deactivation checks passed. **FAIL:** none unresolved; corrected harness/setup failures are historical and not product failures. **BLOCKED:** none for C.2B acceptance. **NOT RUN:** full regression, broad browser acceptance, load/stress/soak, public ingress, query/index performance, and coordination with future out-of-band plan/override writers. **Decision:** Phase 3.3C.2B is closed for its acceptance scope. Phase 3.3C.3 remains for persisted logical viewer sessions with atomic multi-instance admission/renewal/expiry, abuse controls, and audited quota administration; see `saas/PHASE_3_ROADMAP.md`.

## Phase 3.3C.3 — Persistent viewer sessions and concurrent viewer quota (2026-11-26)

**Status: PASS; Phase 3.3C.3 is closed for the requested focused acceptance scope.** Runtime validation used isolated PostgreSQL 16.13, project `phase33c3-viewer`, synthetic tenant/Broadcast data, loopback-only endpoints and an isolated FFmpeg→MediaMTX source. The protected preview, `phase33b1-saas-acceptance`, demo and Surveillance deployments/volumes were not targeted. Existing Camera/Broadcast runtime suites were not repeated.

### Focused Java tests

Filtered Gradle invocations were run separately with `--no-daemon --no-parallel --max-workers=1`. The first exact run selected `ViewerSessionServiceTest`, `PlaybackTokenServiceTest`, `BroadcastTenantOwnershipTest` and `BroadcastPlaybackHttpIsolationTest`: 20 test cases passed, zero failed/errors/skipped. Separate invocations selected `BroadcastQuotaLifecycleTest` (5 passed), `BroadcastControllerTenantAuthorizationTest` (7 passed) and the exact method `BroadcastPlaybackControllerTest.viewerQuotaErrorIncludesStableCodeMetricUsageAndLimit` (1 passed); all had zero failures/errors/skips. Matching JUnit XML reports were inspected after each invocation and contained only the selected classes/method. Total passing cases in these focused runs: 33 (source methods/cases; assertions are not additional tests).

Coverage includes independent per-tab credentials and hash-only persistence, idempotent renewal, expired credential replacement, tenant/Broadcast credential binding, PRIVATE membership/user binding, quota-authority fail-closed behavior, session grant claim validation, private playback revocation, HLS proxy authorization/rewriting, revocation on Broadcast disable/delete/visibility change, membership-scoped no-store viewer usage, and the stable `VIEWER_QUOTA_EXCEEDED` error payload. `viewerCannotEnableOrCreateBroadcastAndCannotAcquireBroadcastLease` also passed within the controller class.

### Runtime and browser results

| Scenario | Result | Evidence |
|---|---|---|
| Schema and restricted roles | **PASS** | Isolated PostgreSQL 16.13 applied Identity V6 and Stream V5. `stream_migrator` owns `public.viewer_sessions`; `stream_runtime` has DML via service default privileges and EXECUTE only on the new fixed-search-path `identity.effective_viewer_quota(uuid,text)` helper. No app role received database/role/DDL privileges or cross-service table DML. |
| Multi-instance last-slot admission | **PASS** | With limit 2 and one existing active session, two simultaneous HTTP requests to Stream instances A and B returned `[200, 429]`; persisted active usage ended at exactly 2. This was one bounded two-request race, not a load test. |
| Renewal and tab identity | **PASS** | Same credential renewed through the second instance with HTTP 200, retained the same session UUID and changed the signed playback grant; independent credentials admitted distinct UUIDs. The database stored one active row for the renewed credential. |
| Expiry and cleanup | **PASS** | A synthetic session manually moved past `expires_at` immediately changed to `0 active / 1 expired`; the scheduled bounded cleanup later deleted that row. |
| Explicit release | **PASS** | Synthetic PUBLIC admission returned 200 without echoing the credential; DELETE release returned 204. |
| Browser HLS renewal | **PASS** | Playwright played real synthetic HLS for 111 seconds across four unique grants; one session UUID was retained, 109 HLS responses succeeded, and the permanent watch URL had no credential/token. Player heartbeat renewed at the configured short test TTL. |
| PUBLIC/PRIVATE, cross-scope and outage checks | **PASS (focused)** | Unit/HTTP-isolation cases verified anonymous PUBLIC admission, current membership for PRIVATE, user/tenant binding, rejection of reuse across tenant/Broadcast, and fail-closed quota authority errors. These were focused service/controller tests, not browser testing of PRIVATE login. |
| Dashboard viewer usage | **PASS (focused)** | Controller tests verify active membership scoping, selected-tenant service call, no-store response and denial before service access without membership. Frontend production build passed. No authenticated Dashboard browser quota-display scenario was run. |

The first browser attempt was **BLOCKED** because the temporary FFmpeg publisher had expired and the synthetic RTSP path was unavailable; after restarting only that isolated publisher, the bounded browser run passed as above. No running preview Broadcast or publisher was changed. An earlier selected `BroadcastPlaybackControllerTest` run also had one unrelated failure in its pre-existing 32-fetch semaphore timing assertion (`all 32 slots must be occupied upstream expected true but was false` after five seconds); it was not rerun because that case is unrelated and drives 32 concurrent fetches. It is recorded as **FAIL (unrelated test attempt)**, not as a passing result or a viewer-session defect.

### Overall result

**PASS:** Implementation, migration application under restricted runtime identities, 33 focused Java cases, bounded two-instance last-slot admission, renewal, expiry/cleanup, explicit release, and real browser HLS renewal. **FAIL:** One unrelated prior semaphore timing case described above. **BLOCKED:** None for the stated C.3 closure gates. **NOT RUN:** full regression, stress/load/soak, authenticated Dashboard browser display, distributed anti-abuse controls, production migration, public ingress and billing. Remaining known risks: per-process rate limiting is not distributed; PUBLIC anonymous session churn has no account/device policy; 90-second inactivity expiry delays slot reclamation after an unclean browser close. Phase 3.3C.3 is closed for the acceptance scope; see `saas/USAGE_QUOTAS.md` and `saas/PHASE_3_ROADMAP.md`.
## Phase 3.4C — versioned Camera/Stream Kafka metadata (2026-11-29)

Focused test execution for additive metadata and tenant-safe fanout. Every Gradle `Test` task below was run in a separate invocation with one worker and a single class filter; its JUnit XML was inspected.

| Module | Exact test class / methods | Result |
|---|---|---|
| common-kafka | `com.coltrack.kafka.KafkaEventMetadataTest` — 4 methods (`versionedHeadersRoundTripAndPreservePayloadJsonContract`, `absentVersionTreatsExistingPayloadAsLegacyIncludingCorrelationOnly`, `existingLegacyJacksonPayloadDeserializesWithoutEnvelopeFields`, `rejectsUnsupportedAndPartialMetadataWithoutEchoingValues`) | PASS, 4 tests, 0 failures/errors/skips |
| stream-service | `com.coltrack.streamservice.consumer.CameraEventsConsumerTenantTest` — 4 methods (`streamingIgnoresUnscopedCameraDeletionEvents`, `streamingRejectsForgedCameraTenantClaim`, `streamingAcceptsVersionedDeletionWhenClaimMatchesPersistedOwner`, `streamingRejectsVersionedDeletionWithoutTenantClaim`) | PASS, 4 tests, 0 failures/errors/skips |
| stream-service | `com.coltrack.streamservice.service.StreamManagerLeaseTest` — 5 methods (`lifecycleEventCarriesSessionTenantCorrelationAndCausationHeaders`, `releasingBroadcastLeaseDoesNotStopStreamWhileLegacyConsumerRemains`, `lastConsumerReleaseRequestsExactlyOneStop`, `concurrentAcquireCallsReuseTheSameActiveSession`, `legacyStopReleasesOnlyLegacyLease`) | PASS, 5 tests, 0 failures/errors/skips |
| websocket-service | `com.coltrack.websocketservice.consumer.WebSocketEventTenantRoutingTest` — 5 methods (`cameraStatusRoutesUsingPersistedOwnerAndRedactsReason`, `streamStatusRoutesFromPersistedOwnerAndDoesNotForwardInternalMediaDetails`, `unassignedAndUnknownKafkaResourcesAreNotBroadcast`, `legacySurveillanceKeepsExistingGlobalDestinations`, `versionedWebSocketEventsRequirePersistedOwnerToMatchTenantClaim`) | PASS, 5 tests, 0 failures/errors/skips |
| camera-service | `com.coltrack.cameraservice.service.CameraStatusTenantEventTest` — 2 methods (`streamingStatusMutationUsesPersistedCameraOwner`, `streamingDoesNotMutateOrPublishStatusForUnassignedCamera`) | PASS, 2 tests, 0 failures/errors/skips |

An initial common-kafka test attempt exposed a missing JUnit Platform launcher dependency and failed test discovery; the dependency was added and the filtered class passed. An initial Camera test compile attempt exposed a missing static assertion import; it was corrected before the class passed. The first `StreamManagerLeaseTest` class run found an existing verification expectation for the three-argument repository overload while current code calls the four-argument tenant-aware overload with null owner; the test was corrected to assert the actual call, and all five methods then passed. Exact affected test classes were rerun after their implementation/test changes; historical Phase 3.3 and 3.4B acceptance tests were not repeated. C1 removed the obsolete `KafkaProducerConfig` import; Search `compileJava` and its `bootJar` passed. Identity, Camera, Stream and WebSocket `bootJar` tasks also passed. No Phase 3.4C.1 Kafka event, retry/DLT, cross-tenant STOMP, or Surveillance runtime acceptance scenario passed; details and status are in `docs/saas/phase-3.4/ACCEPTANCE_CRITERIA.md`. The HTTP subset of agent runtime auth passed; the empty-token probe against the available container image unexpectedly logged startup, so Phase 3.4B runtime acceptance remains open pending image/config diagnosis. No full regression, broad integration, load, or Surveillance deployment tests were run.

### Phase 3.4C.1 runtime checkpoint (2026-11-29)

- PASS: `:services:search-service:compileJava`; the stale import was the direct root cause. `KafkaErrorHandlerConfig` remains configured for DLT publishing.
- PASS: bootJar for Identity, Camera, Stream, WebSocket and Search; isolated compose static configuration; isolated service startup/health for Identity, Camera, Stream and WebSocket (WebSocket health was confirmed on the corrected DB role instance).
- PASS (subset): actual isolated agent HTTP checks for unauthenticated health/readiness; missing/wrong/correct Bearer on protected list; missing/correct Bearer start; authorized stop.
- FAIL observation: empty-token `docker compose run` using the available local image logged agent startup in required mode. The source-built Rust binary/image was not rebuilt during C1, so investigate image provenance and configuration override before deciding whether this reproduces current source behavior.
- NOT RUN/BLOCKED: Kafka legacy/v1 consumer processing, old Search/Recording consumers, tenant mismatch/missing/partial/unsupported rejection at runtime, event lifecycle/correlation trace, bounded retries and DLT retention/log redaction, real STOMP tenant routing, legacy Surveillance runtime.
- Cleanup: stopped only `phase34c1-runtime` containers. Its three dedicated volumes remain preserved. No unrelated containers or volumes were removed. Existing 20 focused C test cases were not repeated.
# Phase 3.4C.3 — runtime acceptance harness (2026-11-29 local)

**Mandatory ENV-01—10: PASS** on the final `scripts/phase34-acceptance` harness/Compose files. Source revision `521edaf667fc726b4038e2b6427275f84f1b0a36`; five uniquely tagged application images carry content fingerprints and source revision labels. Runtime evidence is JSONL at `/tmp/phase34c3-acceptance/evidence.jsonl`, final lines 59—68. Detailed design, commands, cleanup and limitations: `docs/saas/phase-3.4/RUNTIME_ACCEPTANCE_HARNESS.md`.

| Scenario | Result | Evidence |
|---|---|---|
| ENV-01 isolated Kafka, Keycloak discovery and Streaming PostgreSQL readiness | PASSED | `evidence.jsonl:59` |
| ENV-02 Identity, Camera, Stream, WebSocket and Ingest Agent readiness | PASSED | `evidence.jsonl:60`; Camera was verified through its protected read-only list route (401), since it does not include Actuator |
| ENV-03 image IDs and source-content provenance match | PASSED | `evidence.jsonl:61`, `images.json`; five current-source unique tags |
| ENV-04 two tenants/users and OWNER memberships provisioned through Keycloak/Identity APIs | PASSED | `evidence.jsonl:62`, ID-only `fixtures.json`; tokens were not persisted |
| ENV-05 Camera A/B persisted against matching tenants and owner memberships | PASSED | `evidence.jsonl:63`; read-only isolated PostgreSQL assertions |
| ENV-06 valid tenant access tokens accepted by Identity | PASSED | `evidence.jsonl:64`; token values redacted/not recorded |
| ENV-07 acceptance Kafka record published and consumed with event/correlation filters | PASSED | `evidence.jsonl:65`; dedicated topic/group, not application lifecycle acceptance |
| ENV-08 authenticated STOMP CONNECT and Tenant A subscription established | PASSED | `evidence.jsonl:66`; `/ws`, existing Tenant A destination, 1.5 s stable window; no event delivery tested |
| ENV-09 fixture provisioning rerun safely | PASSED | `evidence.jsonl:67`; stable IDs and idempotency key |
| ENV-10 dedicated Compose project stopped without changing unrelated running states | PASSED | `evidence.jsonl:68`; 10 containers stopped; volumes preserved |

## Verification performed for the harness

- `python3 -m py_compile scripts/phase34-acceptance/*.py` — PASS.
- `node --check scripts/phase34-acceptance/stomp-smoke.mjs` — PASS.
- `docker compose --project-name phase34c3-20261128193746 --env-file /tmp/phase34c3-acceptance/compose.env -f docker-compose.streaming.yml -f scripts/phase34-acceptance/compose.override.yml -f scripts/phase34-acceptance/compose.optional.yml config -q` — PASS; no containers started by this static validation.
- `git diff --check` — PASS.
- The final smoke run exercised the actual isolated services and acceptance utility. No Java Gradle, Rust Cargo, full regression, Phase 3.4C lifecycle, DLT, fanout or AUTH-01—09 test suite was repeated.
- Optional Search/Recording/OpenSearch profile was statically validated but not built or started. The final dedicated containers/network were removed with harness `cleanup`; four dedicated volumes and five unique application images were retained. Pre-existing project `phase33b1-saas-acceptance-dashboard-it` remained untouched.

The JSONL log also retains superseded failed attempts. The initial loopback HTTP timeout was caused by inherited proxy use; Camera readiness was first incorrectly assumed to be Actuator; initial OIDC fixture setup requested unattached scopes; Kafka header publishing initially passed a literal backslash-t delimiter; STOMP's simple broker did not provide a SUBSCRIBE receipt. The harness was corrected and the final ENV-01—10 matrix passed. Do not treat the early harness failures as current application acceptance failures; preserve them as test-harness history.

### Phase 3.4E.5 runtime continuation (2026-11-30)

| Check | Scope / count | Result |
|---|---|---|
| `MediaHlsClientTest` | 5 JUnit executions, exact class; current-source HLS URI parsing | **PASS**, 0 failures/errors/skips (reused from this checkpoint) |
| `MediaCredentialRotationAcceptanceControllerTest` | 7 JUnit executions, exact class; ephemeral PUBLISH probe/action mismatch and credential-safe result | **PASS**, 0 failures/errors/skips (current checkpoint) |
| MEDIA-E-06 PUBLISH | Individual actual MediaMTX probes: active, overlap, expired, retired, revoked, READ-as-PUBLISH, PUBLISH-as-READ, cross-Camera, cross-tenant | Active/overlap **PASS**; all invalid scope/action/lifecycle cases **DENIED** by actual MediaMTX. Superseded aggregate/HTTP-409 rows retained but not counted as denial evidence. |
| MEDIA-E-07 | Actual RTSP and HLS new auth requests | Expired/retired/revoked PUBLISH and retired READ denied; active replacement succeeded. **PASS for tested requests.** |
| MEDIA-E-08 | Pinned MediaMTX 1.13.1 session behavior | Exact targeted private kick **PASS** (HTTP 200, selected session removed, unrelated A/B sessions retained, C recovery 0.46s). Established-session effect after retirement/revocation **NOT ESTABLISHED**; a stale session kick HTTP 404 is retained and not counted. |
| MEDIA-E-09 | READ rotation, PUBLIC/PRIVATE playback, grant renewal/revocation | Master/media playlists and nonempty segments; same viewer session IDs after renewal; revoked grant playlist 401; quotas/Broadcast IDs/leases preserved in observed snapshots. **PASS for observed scope.** |
| MEDIA-E-10 | Prepared/activated interruptions, rollback, reconnect recovery, dependencies | Prepared inactive and revocable; eligible rollback restored predecessor; revoked predecessor 409; resource snapshots unchanged; source recovery 19.15s. Callback outage attempt timed out and is **INCONCLUSIVE**. |
| MEDIA-E-11 | Secret scan | 12 isolated service logs (~10.4MB), evidence, Stream API, Agent status, PRIVATE HLS master/media/segment scanned in memory. No exact configured secrets/JWT/Bearer/unmasked RTSP userinfo; one existing `***` RTSP mask. Playlist carried expected short-lived playback `token` query; no body/token retained. **PASS for scanned surfaces.** |
| MEDIA-E-12 | Network/topology | MediaMTX, Stream Service and private Control API have no host bindings; Gateway loopback-bound; authorized tenant POST to callback route through Gateway returned 404. Surveillance static/legacy evidence reused; full runtime optional and **NOT RUN**. |
| MEDIA-E-13 | Two-camera continuity during PUBLISH rotation | Two short attempts; Camera B segments continuous, Camera A intermittently master HTTP 404; leases/Broadcast IDs unchanged. Agent A STARTING/restartCount 78. **INCOMPLETE / observed failure; cause not attributed.** |

The corrected aggregate PUBLISH harness now distinguishes explicit MediaMTX authorization response from Agent readiness and uses an isolated ephemeral identity; it did not modify normal production auth behavior. Baseline source/setup flapping and the failed E13 samples remain in append-only evidence. No full regression, B/C/D or E.2—E.4 matrix was repeated. No new full-suite test was run. Root disk after the run was 34 GiB free; all 12 isolated E5 containers were stopped while volumes, images and evidence were preserved. E.5 remains incomplete.


### Phase 3.4E.5 final remaining gates (2026-12-01)

- MEDIA-E-08, E-10 and E-13: PASS in isolated project `phase34e5-20261130094701`; detailed sanitized rows are appended to `acceptance-evidence/phase34e5-20261130/evidence.jsonl`.
- E-08 observed established-session persistence across retirement and explicit revocation, retired/revoked new-auth denial, and exact pinned-version targeted kick. Automatic revoke-to-kick is conditional, not mandatory under the current acceptance wording.
- E-10 stopped only E5 Stream Service; the callback was independently unavailable, a real HLS auth request returned no media by the 8s client bound (exit 28), service restoration in `finally` reached healthy, and an authorized READ probe succeeded afterward.
- E-13: 3 baseline points + 8 overlap/retirement points + 5 rollback points; actual A/B PUBLIC/PRIVATE playlists and nonempty segments passed; command IDs, restart counts and leases stayed unchanged. The earlier first retirement-state observation was incomplete before the lifecycle sweep; the extended run passed and both rows are retained.
- Historical Camera A 78-restart diagnosis: Agent/FFmpeg RTSP ANNOUNCE received 401 from MediaMTX; the source publisher was readable, and HLS 404 followed missing ready output. The earlier probe identity collision was the acceptance harness defect. Exact per-attempt credential values were not retained.
- Twelve isolated container logs and retained evidence: 0 configured-secret, JWT or unmasked RTSP-userinfo matches; 4 Agent URI matches were masked with `***`. No source code changed, so no tests were rerun; no full regression or unrelated Phase 3.4 acceptance was run. Root free space after cleanup: 34 GiB.
- E.5 and Phase 3.4E are PASS / closed for their mandatory scope. Phase 3.4 overall remains open; 3.4F was not started.

## Phase 3.5D — outstanding acceptance gates (2026-12-03)

The remaining gates used exact isolated project `phase34d-20261203044427` and state `/tmp/phase35d-20261203`. Before operations, all saved image IDs/labels and source fingerprints matched the manifest, including the Ingest Agent fingerprint; verified images were reused. No maintained deployment or public ingress was exposed.

| Gate | Result | Evidence |
|---|---|---|
| Session/grant revocation and browser recovery | **PASS (focused)** | Session DELETE returned 204; old grant reuse returned 401. Renewal with the revoked viewer credential returned 409 `PLAYBACK_SESSION_INVALID`. Browser retry previously reused its invalid cached grant; the player now rotates the viewer credential for one new admission and clears cached authorization on explicit retry. Focused browser retest resumed authorized playback. Buffered media continued briefly after revoke. Permission removal denied old grant, renewal and fresh admission (401); Broadcast disable denied old grant (401) and new admission (410). A removed permission leaves the session row/quota seat until expiry, but cannot authorize playback or a new admission. |
| Browser credential exposure | **PASS (focused)** | Browser URL/response/console scan found no internal media credential or session credential. Grant query values appeared only in expected HLS resource requests. |
| Hostile encrypted-key URI via Gateway | **PASS (focused)** | Controlled absolute external key URI returned 502 through Gateway-to-Stream; target canary received zero requests. Valid synthetic playlist/segment returned 200. Existing component tests reused. |
| Live upstream bounds | **PASS (focused)** | Of 33 concurrent direct Stream requests, 32 reached upstream and one returned 429. Slow upstream returned 504 at the six-second bound; a subsequent valid segment returned 200, confirming permit recovery. Existing component evidence for oversized declared/chunked responses and cancellation was reused. Restored MediaMTX playback returned 200. |
| Metrics access | **PASS (authorized access)** | Valid OIDC bearer read the private Stream Prometheus endpoint (200), with `hls_upstream_requests_total` present. Unauthenticated host access remained 401; endpoint security was not weakened. |
| Loopback TLS edge simulation | **PASS (simulation only)** | Synthetic-cert shim bound to loopback verified TLS, route allowlist/policy, direct HLS/internal denial, forwarded-header overwrite and query-free logging. It is not a supported deployment edge and cannot prove production source-IP boundaries. |
| Production TLS ingress and trusted source boundary | **NOT RUN — mandatory deployment gate** | No supported TLS proxy configuration/image is available locally. Production edge acceptance must run against the actual deployment before Phase 3.5 closure. |
| Deployment bitrate/segment sizing | **NOT RUN — deployment gate** | Must be confirmed against actual segment duration, peak bitrate and configured bounds. |

Final sanitized scan covered 15 exact-project container logs with zero configured-secret exact matches; all 336 edge access records had zero query strings, and the TLS query sentinel was absent. The exact project was stopped; dedicated volumes, images and evidence were retained. No unrelated environment or Docker data was changed. `frontend` production build passed after the focused player correction; no full regression ran. Detailed append-only runtime record: `acceptance-evidence/phase35d-20261203/evidence.jsonl`.

## Phase 3.7A — single-host production capacity profile (2026-12-03)

Verified 3.5D checkpoint `8417eb8` is committed; nothing was pushed. No services were started, no images were built, and no load or regression tests were run for this assessment. The pilot targets and resource budgets are planning inputs, not capacity results.

Added opt-in `docker-compose.streaming.production.yml`; it preserves base Streaming preview and Surveillance demo defaults. The overlay selects Keycloak production startup with strict hostname/proxy handling, requires external production realm plus HTTPS API/identity/player URLs and origins, raises the Agent pipeline admission ceiling to the 10-Camera pilot target, selects the illustrative PRO quota default, sets pilot per-IP admission/grant/release/HLS limiter defaults for shared-NAT request rates, applies provisional CPU/memory ceilings, caps Docker JSON log files at 20 MiB × 5 for the 13 services, and requires immutable SHA-256 image references with `pull_policy: always`. The base Compose now allows external configuration of Keycloak's host bind address; default remains loopback. Secrets, domains, realm export, bind addresses and trusted proxy CIDRs are not committed.

Static validation: `docker compose ... -f docker-compose.streaming.yml config -q` passed for the base; the base plus production overlay also passed `config -q`. Sanitized merged-config inspection with placeholder image digests showed 13 services, 38.5 GiB aggregate memory ceilings, 34.5 aggregate CPU ceilings, pilot Agent limit 10, PRO quota default, admission/grant/release burst 30, HLS 50/75 requests/s/burst, Keycloak `start --import-realm`, external production realm mount, 20 MiB × 5 log rotation, all image references digest-shaped with `pull_policy: always`, and only player/Gateway/Keycloak host-published ports (all loopback in the validation configuration). This validates Compose structure only; actual registry images/digests were not verified. `git diff --check` passed. Runtime production startup, Keycloak realm/HTTPS behavior, deployment firewall/source boundaries, container resource enforcement, capacity, load and soak acceptance remain NOT RUN. The existing load helper supports at most 16 viewers and 300 seconds and uses the legacy token route, which is unavailable in OIDC mode; it must be extended before the planned 25/100/200 viewer profiles or 24-hour soak.

The proposed pilot qualification host is 24 vCPU, 64 GiB RAM, 1 TB NVMe and 1 Gbps symmetric networking; this is not a guarantee. The overlay encodes provisional pilot caps, which must be checked for OOM/restart and throttling behavior before production. Component budgets and the 10/25, 30/100, 60/200 load plan, throughput/egress arithmetic, telemetry and provisional pass thresholds are in `docs/saas/PHASE_3_ROADMAP.md` under Phase 3.7A. Higher than pilot targets require measurement and review of the shared-IP rate limits, 32-request HLS semaphore and its memory envelope.

## Phase 3.7B — loopback TLS edge and production identity acceptance (2026-12-03)

Added a host-managed Nginx reference config; no proxy service or image was added. The production Compose overlay now forces Gateway/player/Keycloak host bindings to loopback and requires explicit HTTPS Keycloak hostname, Keycloak trusted-proxy CIDR and Gateway trusted-proxy CIDR configuration. It preserves preview/demo behavior. Keycloak proxy trust must be the exact Nginx-to-container peer observed in the deployment.

| Check | Result | Evidence |
|---|---|---|
| Production Compose structure | **PASS** | Base plus production overlay `docker compose config -q`; required image references and production settings provided through a private temporary env file. |
| Synthetic TLS host routing and exact edge route policy | **PASS (focused)** | Existing Nginx image, synthetic SAN certificate, loopback-only listener; session POST/DELETE/OPTIONS and Broadcast GET/OPTIONS allowed; direct media, internal, management, metrics, acceptance and wrong methods denied; unknown host returned 421. API response came from a test recorder, not Gateway. |
| Forwarded-header trust | **PASS (edge overwrite)** | Caller supplied spoofed host port, XFF, X-Real-IP, X-Forwarded-Host/Proto/Port and Forwarded; recorder observed proxy-derived values and no Forwarded header. Production Gateway peer CIDR remains deployment-specific. |
| Query and credential redaction | **PASS (focused)** | Simulated playback grant and browser OIDC authorization flow traversed edge; all captured Nginx access records omitted every query string and Referer. No grant sentinel was present. |
| Production-mode Keycloak and browser OIDC | **PASS (isolated)** | Exact project `phase37b-oidc-20261203t`; Keycloak 26.8.2 `start --import-realm`, HTTPS-only synthetic realm origins, root and `/watch/*` redirects, issuer matched browser-visible HTTPS URL, Chromium completed PKCE S256 login and redirect. Keycloak cookies were `Secure` and `SameSite=None`; no credential-bearing localStorage entries. |
| Authorized PUBLIC/PRIVATE playback through the new edge | **NOT RUN** | API upstream for edge acceptance was a recorder. Reuse Phase 3.5D playback evidence; a Gateway/Stream acceptance through the reference edge remains mandatory before deployment. |
| Real host ingress source firewall, external DNS/certificate, production gateway peer | **NOT RUN — deployment gate** | Local listener was loopback-only; no maintained deployment was exposed. Set and verify exact proxy CIDRs/firewall and repeat at the actual deployment. |

The exact project was stopped after acceptance; its Postgres used tmpfs and no named volumes were created. Synthetic realm/env/log evidence remains in the mode-0700 `/tmp/phase37b-oidc-20261203t` directory; no unrelated resources were changed. No images were built, no application code was changed, and no full regression ran. Historical failed starts and fixture attempts used distinct isolated state directories; their containers/networks were cleaned by the harness and their private synthetic diagnostics remain retained.

## Phase 3.7D — production secrets, Kafka and Redis (2026-12-03)

Commit `702eb36` records the completed 3.7C checkpoint; no push. Phase 3.7D changes are limited to the production Compose overlay, common Kafka DLT replay client's optional SASL/PLAIN configuration, test/operations scripts, and documentation. Preview and Surveillance behavior is unchanged. Production secrets are synthetic in acceptance only.

| Check | Result | Evidence |
|---|---|---|
| Kafka authenticated producer/consumer and least-privilege ACLs | **PASS (isolated)** | Project `phase37d-kafka-accept-20261203`, Kafka 3.9.1; Camera producer to Stream consumer/group succeeded. Camera write to Stream topic and unauthorized group access denied. Wrong password denied. |
| Kafka DLT operator and replay permissions | **PASS (isolated)** | Dedicated DLT operator read DLT and wrote allowlisted source; application DLT read and operator DLT write denied. The actual `StreamingDltReplay` utility read a valid DLT record and published to the source using authenticated operator SASL. Unauthorized OS operator was rejected. |
| DLT retention | **PASS (isolated)** | All four DLT topics reported `retention.ms=2592000000`; explicit provisioning was used with auto-create disabled. |
| Redis authentication and limiter | **PASS (isolated)** | Correct Redis password returned PONG; absent and incorrect passwords were denied. Filtered `DistributedPlaybackRateLimitRedisAcceptanceTest.twoIndependentGatewayLimitersShareAtomicBucketsAndRecoverOnRefill` passed, including shared atomic bucket, refill, key TTL, admission and HLS decisions. |
| Production secret validation | **PASS (focused)** | Valid synthetic env file passed; missing Kafka password, weak password, invalid Base64 key and group/world-readable file were rejected without displaying values. Merged Compose rejected missing Kafka secret. |
| Operational secret scan | **PASS (focused)** | Four isolated Kafka/Redis logs scanned against the exact required synthetic-secret inventory; no secret values found. |
| Actual production rollout / secret backup restore / password rotation | **NOT RUN — deployment gate** | No production secrets or maintained deployment were used. |

Only verified local Kafka `apache/kafka:3.9.1` and Redis `8.12.0-alpine3.23` images were reused; no images were rebuilt. The final passing acceptance used dedicated project `phase37d-kafka-accept-20261203`; only Kafka/Redis were started. The acceptance broker listener and Redis port were loopback-only test overrides. An earlier harness iteration, `phase37d-sec-20261203`, is stopped with synthetic volumes retained. Unrelated projects, containers and volumes were unchanged. No full regression ran. Redis's two-second decision deadline and outage fail-closed behavior were reused from existing Phase 3.5 evidence and unchanged source. Sanitized acceptance records: `acceptance-evidence/phase37d-20261203/evidence.jsonl`.

## Phase 3.7E — monitoring, backup and operational recovery (2026-12-03)

Phase 3.7D checkpoint `184c18d` is committed; no push. The opt-in production overlay now has status-only Spring liveness/readiness endpoints and checks for Kafka broker API, Spring readiness, Agent readiness, PostgreSQL and Redis. Kafka application startup depends on broker health; Compose health status alone does not restart a process. MediaMTX metrics are enabled privately. An opt-in Prometheus service binds only to loopback, has a project-scoped data volume, uses protected Agent/OIDC scrape credentials, and includes initial privacy-safe playback/Agent alerts. Backup tooling prepares encrypted PostgreSQL dumps, configuration/secrets/keys, TLS material, Kafka ACL/topic/retention/group metadata and optional DLT audit files for an off-host target. Procedure and limits: `docs/saas/phase-3.7/OBSERVABILITY_BACKUP_RECOVERY.md`.

| Check | Result | Evidence |
|---|---|---|
| Spring status-only liveness/readiness route security | **PASS, focused** | Gateway, Stream, Camera and WebSocket filtered security tests each passed one method/case. JUnit XML is in each module's `build/phase37e-test-results/` output. |
| Production Compose and secret-file validation | **PASS, static** | `docker compose ... --profile monitoring config -q` with synthetic project/secrets; production secret validator passed. No monitoring/application service started. |
| PostgreSQL encrypted backup/restore fixture | **PASS, isolated synthetic** | Local PostgreSQL 16.13 on loopback; GPG-encrypted dump+key archive integrity verified and restored into an empty database. Camera/Broadcast/lease/credential counts `1:1:1:1`; ownership, PRIVATE/enabled Broadcast, active lease and AES-GCM credential verified; a wrong key failed closed. `pg_restore` took about 1.8s for this tiny fixture; it is not a production RTO measurement. Secret-free evidence is `acceptance-evidence/phase37e-20261203/evidence.jsonl`. |
| Authorized metrics access | **PASS, reused evidence** | Phase 3.5D verified OIDC-authorized Stream Prometheus endpoint 200 and an HLS metric; unauthenticated host access stayed 401. Phase 3.4 Agent auth evidence covers protected `/metrics`. |
| Prometheus scrape, PromQL evaluation and notifications | **NOT RUN / OPEN** | Prometheus/promtool image/binary is not locally available. Config YAML parsed, but scrape authentication, metric names, alert expressions and delivery were not runtime-tested. |
| Kafka lag/DLT, Redis, PostgreSQL, Keycloak, host/container metrics | **GAP / OPEN** | Dedicated least-privilege exporter/health integrations and operational alerts are not yet present. Current checks cover only broker/DB/Redis process readiness and app/Agent/MediaMTX metrics where noted. |
| Production backup script, off-host target and full restore rehearsal | **NOT RUN / OPEN** | The focused fixture validates encrypted archive and database restore mechanics but does not execute the Compose backup script, restore Keycloak/Kafka records/offsets, or measure a production-sized restore. |

The first Gateway and WebSocket test attempts found missing test-slice fixture beans; those fixtures were added and the exact focused methods passed. Stream Service's existing binary test reports were owned by `nobody`, so that one filtered test ran with fresh task-specific report output; the old report files were left untouched. No full regression, exporter image pull, public exposure, maintained service operation or application image rebuild occurred.

### Runtime acceptance update (2026-12-04)

The earlier rows above are the implementation-stage snapshot. Focused isolated runtime acceptance then used project `phase37e-ops-20261203` and state `/tmp/phase37e-ops-acceptance-20261203`; no maintained or unrelated project was operated. Monitoring image release tags were pulled, and Phase 3.5D application image IDs were checked against saved provenance before startup. A temporary `/tmp` Compose resource override stayed within the host's 6-CPU limit.

| Check | Current result | Evidence |
|---|---|---|
| Authenticated Prometheus UI/API and protected scrapes | **PASS, isolated** | Loopback Prometheus API returned 200 with basic auth and 401 without it. All 10 configured scrape targets became healthy, including Gateway/Stream OAuth scrapes, Agent bearer scrape, Keycloak readiness probe, Kafka, Redis, both PostgreSQL exporters, MediaMTX and host. Queries returned Redis up/memory/rejected-operation metrics, PostgreSQL up/connection/database-size metrics, Kafka group lag and DLT offsets, Keycloak probe, and host CPU/memory/disk series. |
| Alert evaluation and delivery | **PASS, isolated** | Prometheus loaded 21 alert rules. A private synthetic HTTP receiver recorded 5 notification posts containing 52 alert instances across host disk, Redis rejection and scrape-unavailable alerts. Receiver records contain only alert names and severities. |
| Backup script, archive and PostgreSQL restore | **PASS, isolated synthetic** | Actual `backup-streaming-production.sh` completed to a mode-0700 disposable destination. The encrypted archive is mode 0600; GPG decryption, SHA-256 manifest, tar integrity and both `pg_restore` catalogs passed. Both databases restored into new isolated databases. Two-database logical restore measured 1.601 seconds for this small fixture; this is not a production RTO. |
| Streaming ownership/playback and media credential recovery | **PASS, isolated synthetic** | After migrations, one synthetic tenant owner, Camera, enabled PRIVATE Broadcast, lease and encrypted credential were present in the actual Streaming database and recovered from the actual backup. Restored counts were `1:1:1:1:1:1` (tenant, user, owner, Camera, PRIVATE enabled Broadcast, lease); both active credential rows decrypted and hash-verified using the key recovered from the archive. Wrong-key rejection remains covered by the earlier focused fixture. |
| Keycloak recovery | **PASS, isolated synthetic** | Restored database contained 2 realms, 3 users and 16 clients, including the synthetic `streaming-prometheus` client and restore fixture user. |
| Kafka metadata and replay journal | **PASS, metadata only** | The encrypted archive contains topic/ACL/group metadata and all four 30-day DLT retention configurations. The DLT audit file restored byte-for-byte (empty in this isolated project); prior Phase 3.7D evidence covers an actual replay/audit event. Kafka records and consumer offsets are not in the logical archive. |
| Secret-safe logs and file access | **PASS, isolated** | Exact configured synthetic values were scanned against logs from 20 project containers; zero matches. Secret-bearing archive mode was 0600, extracted environment mode 0600, private health-password mode 0400, and restore directory remained private. |
| App readiness probes against reused binaries | **FAIL / OPEN** | The previously verified Gateway, Stream, Camera and WebSocket images returned 401/401/401/403 from their configured readiness routes; Compose marked them unhealthy although their protected Prometheus scrapes succeeded. The current source has status-only probe permits and focused tests, but these older image IDs do not contain that code. No application images were rebuilt for this acceptance. |
| Container restart metrics | **GAP / OPEN** | The private node exporter reports host CPU, memory and disk. Per-container restart counts are absent; no Docker socket/API or administrative privilege was added. |
| Production off-host backup and recovery | **NOT RUN / OPEN** | Delivery used a disposable local destination. Production off-host storage, credentials, retention and host recovery remain deployment-specific gates. Kafka payload/offset recovery additionally requires a tested quiesced cold-volume snapshot. |

Exporter runtime findings corrected during acceptance: Redis exporter now receives its documented URI-keyed JSON password file and its Redis ACL permits only the required client-name command; Kafka exporter regex arguments are shell-quoted; PostgreSQL WAL-directory collection is disabled for monitor roles; Prometheus health checks authenticate using a protected password file. A malformed Gateway histogram environment key was corrected. The backup script now places its tarball outside the staging directory to avoid self-inclusion. Static Compose/secret validation passed after these changes. Evidence: `acceptance-evidence/phase37e-20261203/evidence.jsonl`.

**Disposition: Phase 3.7E local acceptance remains PARTIAL / OPEN.** Do not claim closure until restart monitoring is solved with least-privilege access and app readiness succeeds on production-compatible images containing the status-only security rule. Production off-host backup and recovery remain open separately.

### Final local acceptance (2026-12-04)

The prior runtime table is an earlier checkpoint and is superseded here for the requested remaining gates. Images were rebuilt from current source and tagged with its SHA-256: Gateway `9beafe2e8dc2`, Stream `56fc269f203c`, Camera `8b2c4d70a9be`, WebSocket `bedbf5fd8e96`. Final image IDs are in `acceptance-evidence/phase37e-20261203/evidence.jsonl`. Gateway, Stream and WebSocket live liveness/readiness returned 200; their metrics routes remained 401/401/403. Camera liveness/readiness remained **401 / FAIL** in the live container, while `/actuator/prometheus` and `/api/cameras` remained 401. Its exact filtered `CameraInternalWorkloadSecurityTest.permitsStatusOnlyLivenessAndReadinessProbes` method passed (1 test, 0 skipped, 0 failures); the source/runtime discrepancy is unresolved. Phase 3.7E remains locally open.

### Camera health-probe blocker resolved (2026-12-04)

This update supersedes the Camera failure above. The Camera module had no Actuator dependency, so its permitted probe URLs had no handlers and were forwarded to `/error`; the catch-all security rule denied that error dispatch with 401. Added Actuator, allowed only `DispatcherType.ERROR` dispatches, and configured readiness to include the available `db` contributor (Camera has no Kafka health contributor). The focused `CameraActuatorSecurityRegressionTest` passed 2 cases, 0 failures/skips. In isolated project `phase37e-ops-20261203`, the rebuilt Camera returned liveness/readiness 200/200; during a brief isolated PostgreSQL outage liveness/readiness were 200/503, then readiness recovered to 200. Unauthenticated metrics, protected API and direct `/error` remained 401. Image/JAR/class provenance and the full status record are in `acceptance-evidence/phase37e-20261203/evidence.jsonl`. **Local Phase 3.7E acceptance is closed.** Production host timer installation, off-host backup delivery, production-sized recovery and measured RTO remain deployment gates; prior monitoring, backup, restore and Kafka matrices were not repeated.

| Remaining gate | Current result | Evidence |
|---|---|---|
| Private host restart metrics | **PASS, focused** | The host script emitted a project/service-scoped textfile metric; Node Exporter scraped it as `nobody` with all capabilities dropped. Prometheus has no Docker socket/API mount. A controlled process failure incremented the metric; authenticated Prometheus evaluated `increase(...[15m]) > 0` and the `StreamingContainerRestart` alert fired after its one-minute hold. Unit/timer syntax passed in an isolated systemd root. The host timer is not installed/enabled locally; install it on the production host. |
| Kafka cold-volume recovery | **PASS, isolated** | A separate broker used `KAFKA_LOG_DIRS=/var/lib/kafka/data` on its project volume. Two records, committed group offset 2 and Camera topic ACL survived broker stop and cold-volume copy/restore. After restore, authorized processing of record three advanced the group offset to 3. The production overlay now points the Kafka data directory at the named persistent volume; the Kafka image default had previously placed logs outside it. |
| Nonempty DLT journal encrypted backup/restore | **PASS, focused** | The actual backup script produced an encrypted mode-0600 archive containing one synthetic `PUBLISHED` journal record. Decryption, SHA-256 manifest and byte-for-byte journal comparison passed. Existing database/Keycloak restore results were reused; no restore matrix was repeated. |
| Production off-host delivery, production-sized restore and measured RTO | **NOT RUN — deployment gates** | Local archive destination and tiny synthetic broker only. RPO/RTO remain qualification targets. |

Focused verification also included `bash -n`, production and recovery Compose `config -q`, authenticated private Prometheus queries, and an exact one-method Camera security test. No full regression, broad acceptance matrix, Docker pruning, or unrelated environment operation occurred. The active acceptance projects and volumes were stopped/preserved; no existing volume or image was deleted. Free disk at final rebuild preflight was 38 GiB.

## Phase 3.7C — scoped MediaMTX authentication production profile (2026-12-03)

Changed only the opt-in production Compose overlay and rollout documentation; no application code, images, containers, maintained deployment, Surveillance defaults or preview defaults changed. The overlay now explicitly requires the `scoped`/`http` auth pair, preserved media credential key, private subnet and static callback addresses. A production-only rollback overlay switches both services back to `internal` while retaining production network and resource settings. Runbook: `docs/saas/phase-3.7/SCOPED_MEDIA_AUTH_ROLLOUT.md`.

| Check | Result | Evidence |
|---|---|---|
| Production merged Compose structure | **PASS** | Synthetic placeholder config resolved matched scoped/HTTP selectors, callback URI and peer, only MediaMTX and Stream attached to the internal auth network, and no MediaMTX/Stream host ports. |
| Fail-closed Compose prerequisites | **PASS** | Removing each of the encryption key, auth subnet, Stream auth IP or MediaMTX auth IP caused `docker compose config -q` to fail with the corresponding missing required variable. |
| Stream startup validation | **PASS — reused Phase 3.4E evidence** | Missing/invalid 32-byte key, malformed callback peer and mismatched auth modes fail closed; not repeated. |
| Actual TLS edge → Gateway → Stream PUBLIC/PRIVATE and hostile encrypted-key runtime | **NOT RUN** | The 3.7B edge fixture used an API recorder and has no running app stack to reuse; actual deployment edge-to-service acceptance remains a gate. Existing 3.4E/3.5 evidence is reused for underlying authorization and URI rejection only. |
| Real host rollout/rollback, secret provisioning and source boundaries | **NOT RUN — deployment gate** | Maintained deployment and production secrets were not touched; host/network-specific acceptance is pending. |

`docker compose config -q` and `git diff --check` passed with synthetic values. No container operation, image build or regression test was run. Historical 3.4E switch/rollback timings (34.404s/22.108s) are isolated measurements only, not production estimates.

## Phase 3.7F — integrated production release acceptance (2026-12-04)

Phase 3.7E was committed as `827ed2a feat(operations): add production monitoring, backup and recovery procedures`; no push was made. Local release acceptance used exact project `phase37f-release-20261204` and state `/tmp/phase37f-release-20261204`, synthetic secrets/certificates, production-mode Keycloak, authenticated Kafka/Redis, scoped MediaMTX, and synthetic tenant data. All Compose host bindings were loopback-only; the host-managed Nginx listener was `127.0.0.1:28443`; MediaMTX had no host mapping. The 6-CPU host required a temporary, state-only Agent override (2 CPUs/2 GiB). This run does not qualify the checked-in production sizing.

| Check | Current result | Evidence |
|---|---|---|
| Source/image provenance | **PASS** | App container references matched their verified image IDs/digests, including Agent `sha256:a7831310…`; player source-context fingerprint `50278a25308c…` matched its unique build tag and image `sha256:f8d6d82d…`. Monitoring images are now digest-pinned. Player OIDC build arguments were added to the production overlay; production secret validation now rejects mutable app image tags. |
| Production Compose and startup | **PASS, isolated** | Merged Compose and secret validation passed. Kafka topics/ACLs were provisioned before applications; services reached healthy state. Twelve Compose health checks reported healthy. Runtime resource override was confined to `/tmp`; checked-in production profile was not changed for host fit. |
| Redis limiter | **PASS after correction** | Admission initially failed closed because generated Redis ACL allowed `EVAL` but omitted `EVALSHA`. The ACL generator now grants scoped `+evalsha`; the validator rejects missing Lua/token-bucket commands. Authenticated synthetic limiter requests and actual playback succeeded after reload. Focused negative validation rejected an ACL without `EVALSHA`. |
| TLS edge, OIDC and route privacy | **PASS, loopback** | Browser PKCE login, issuer/redirect, Secure cookies and SameSite passed. Player/API/Keycloak allowlist passed; management, direct HLS, callbacks, metrics, acceptance, Keycloak admin/health and unknown hosts were denied. Spoofed forwarding headers were supplied; the Nginx config overwrote them. Query sentinel was absent from operational edge logs. |
| PUBLIC/PRIVATE media | **PASS, isolated** | Real scoped MediaMTX source produced PRIVATE and anonymous PUBLIC master/media playlists and nonempty HLS segments through Nginx → Gateway → Stream. Browser fetched a PRIVATE segment (86,480 bytes in final run) and released its session. |
| Hostile encrypted-key URI | **PASS, isolated** | A controlled proxy injected an external URI only into the synthetic Camera playlist. The request through the actual TLS edge returned 502; the project-local canary recorded no request. Valid PRIVATE playback passed after the normal upstream configuration was restored. |
| Protected monitoring | **PASS, isolated** | After digest-pinning and recreating monitoring containers, anonymous Prometheus API returned 401; authenticated API/query returned 200; 10/10 targets were `up`; 24 rules loaded. Twelve Compose services with probes were healthy. Phase 3.7E synthetic alert notification evidence was reused. |
| Load helper | **PASS, bounded smoke** | Against the real isolated PRIVATE playback path: 2 viewers for 8 seconds, 34 HTTP requests, 8 admission/renewal, 16 playlists, 8 segments, 2 releases, zero failures; request p50 31.71 ms and p95 44.4 ms. This is a functional smoke, not a capacity result or glass-to-glass latency. |
| Browser/log secret scan | **PASS, scoped** | Browser-visible admission response, HLS URLs/playlists were checked against 18 configured internal credential markers and for RTSP/internal MediaMTX names; none found. Operational scan covered all 28 exact-project container logs (2,491,849 bytes) and the edge log: zero configured-secret, JWT/Bearer, unmasked RTSP-userinfo or query-sentinel matches. |

Focused checks: production Compose `config -q`; production secret/image/Redis ACL validator; negative checks for mutable image and missing `EVALSHA`; changed Python AST parse; Node `--check`; bounded real helper smoke. No full regression or 24-hour soak ran. Previous database/backup/Kafka recovery matrices and Phase 3.4/3.5 authorization matrices were reused. The 26 running project containers were stopped after acceptance; six project volumes, images, state and evidence were retained. Local 3.7F acceptance passed; production acceptance remains open for real DNS/TLS ingress, firewall and trusted source boundaries, real secrets, off-host backups/timer, production-sized recovery and measured RTO, pilot capacity qualification, and deployment-specific bitrate/segment sizing. See [`RELEASE_ACCEPTANCE.md`](saas/phase-3.7/RELEASE_ACCEPTANCE.md) and sanitized `acceptance-evidence/phase37f-20261204/evidence.jsonl`.

## Phase 3.8F.2 — physical-host deployment, upgrade and rollback (2026-12-06)

On `imac-staging` / `iMac18-2`, two complete `.3` reconciliations passed (566 s and 573 s) with no service container recreation. The protected encrypted baseline archive passed decryption and tar validation. The maintained Ansible playbook then upgraded `.3` → `.7` (850 s), reconciled `.7` idempotently (564 s; exact container start/image/restart snapshot unchanged), and rolled back to `.3` (766 s). All runs completed with zero failed tasks, passed readiness and authorized PRIVATE playback smoke, and cleared the deployment journal. All seven release image IDs were verified. Persistent volume names, successful V6 migration histories, and synthetic counts (1 tenant, 2 Cameras, 1 Broadcast, 2 media credentials, 1 consumer lease) remained consistent; no database restore or image build/pull was used. Post-upgrade unauthenticated session and metrics requests returned 401; the loopback player returned 200.

Kafka remained running without restart, but the repeated ACL provisioning command saturated its configured CPU share and temporarily timed out health checks; post-provision readiness recovered after two retries. A one-viewer authorized probe ran across all transitions for 42m10s, then was stopped after rollback to avoid leaving a background workload. Its helper emits aggregate output only at natural completion, so request failure totals and exact playback interruption are **NOT MEASURED**; no zero-downtime claim is made. The operator subsequently confirmed browser access through SSH port forwarding, interactive authentication and working video playback (**PASS**, operator-confirmed; checks not repeated). Functional upgrade and rollback acceptance is accepted. Continuous interruption measurement, Kafka ACL optimization, backup restoration and capacity qualification are explicitly deferred. Full report and mode-0600 sanitized evidence are in [`PHASE_3_8F2_REPORT.md`](PHASE_3_8F2_REPORT.md) and `acceptance-evidence/phase38f2-20261205/`.

## Phase 4.2B.5e — Integrated External Gateway acceptance (2026-12-13)

Detailed gate matrix: [`external-gateway/ACCEPTANCE_PLAN.md`](external-gateway/ACCEPTANCE_PLAN.md). Reused the isolated `phase425a1` stack, existing camera/RTSP fixture, images, PKI and browser trust. No database/volume recreation, image build, full playback repetition, broad regression, load or soak ran.

- **PASS — cross-tenant runtime:** two authenticated users and two nonempty independent tenants. User A's collection contained only camera A; User B's contained only camera B. Direct Camera Gateway checks returned 404 for cross-tenant camera get, stream start/stop, Broadcast get/create, and 401 for unauthorized private grant admission/session renewal. Forged tenant and installation headers did not override ownership. These were application responses, distinct from Edge route denial.
- **PASS — grant lifecycle:** wrong private admission returned 401; after a valid session release, master, media playlist and segment changed from 200 to 401. Reused successful renewal and expired-grant evidence from 5d.2–3 and Phase 3.2D. Session release is an intentional bearer-credential operation; possession of the session credential releases it irrespective of OIDC user identity. Immediate OIDC logout revocation is not asserted.
- **PASS — issuer test and request-context diagnostic:** one exact Java method, `OidcJwtValidatorsTest.rejectsWrongIssuerOnCorrectlySignedToken`, independently verified a test-key RS256 signature and then asserted wrong-issuer rejection. Result: 1 test executed, 1 passed, 0 failed, 0 skipped. A fresh canonical-issuer `streaming-api` browser token with Bearer and tenant headers returned 200 for the Vue camera request, same-context replay and direct Camera Gateway replay; the historical standalone 401 was not reproduced and its original context remains unknown.
- **PASS / NOT RUN — recovery:** Gateway interruption produced external 502 while local RTSP and platform pipeline containers stayed up. Existing supervised Agent republished after Gateway restart; a fresh authenticated watch workflow restored protected HLS. Automatic retry of the already interrupted player was not demonstrated. One transient FFmpeg sample counted two processes and was not resolved; final stable inventory showed one, so the no-duplicate gate is **NOT RUN**.
- **PASS — independent local operation:** with External Edge/Gateway unavailable, isolated local HTTPS supported fresh Keycloak login, exact canonical issuer/redirect/TLS verification, authenticated nonempty camera list and protected HLS playback; reused internal JWKS 200 evidence. Original local ingress was restored and the existing external edge, Gateway and Agent tunnel are running.
- **PASS / FAIL — route and logging boundary:** External Edge returned 404 for direct media, recording, management and internal routes; anonymous routed Camera API returned 401. Nginx `nginx -t` passed after changing isolated Edge `error_log` to emergency-only and reloading. Log scan found no JWT/Bearer/RTSP-userinfo/private-key matches in selected app logs, but 24 historical Edge error lines included grant query parameters while reporting upstream connection failures. Entries exceeded the configured 30-minute maximum grant lifetime; the old Docker log history was not cleared. A post-fix invalid-grant probe returned 401 without increasing query-bearing records. This is a **FAIL for prior edge log handling / release retention policy**, with forward logging corrected in the isolated acceptance environment.
- **PASS — `git diff --check`.** No full regression or broad integration suite ran. External camera registration's prior HTTP 403 remains unresolved; invitation acceptance could not run because the isolated dev-link workflow is disabled. WebSocket remains deferred.

## Phase 4.2B.5e.1 — Query-safe logging and pipeline uniqueness (2026-12-13)

- **PASS — maintained and active Nginx policy:** `deploy/nginx/streaming-edge.conf.j2`, `deploy/nginx/streaming-edge.conf.example`, and `deploy/nginx/external-gateway-edge.conf.example` now suppress raw Nginx error records, which can contain full request targets. Safe HTTP access logs retain `$uri`, response/upstream status and timings; the External Gateway stream log retains peer/protocol/status/bytes/session duration. Active isolated External Edge and local ingress use the same policy. Nginx cannot natively redact query values from its error messages; raw error logging is the bounded safe alternative, with diagnosis limited to access/upstream metrics and service logs.
- **PASS — runtime probes:** fresh authenticated protected playlist/segment 200; invalid synthetic grants 401 through External Edge and local ingress; Gateway interruption/connection failure 502 in three cycles; exact playback-route slow-upstream timeout 504; local-ingress closed-upstream probe 502. Synthetic query markers and the exact fresh grant had zero matches in selected External Edge/local-ingress/Camera Gateway/Camera Service/Stream Service/Ingest Agent/Gateway logs, including the local-ingress connection-failure probe. A fresh protected browser request after restoring the timeout probe returned playlist/segment 200 (1280×720, `readyState=4`). The prior 24 grant-bearing Nginx error records remain in Docker history; no logs/evidence were deleted. Treat that history/backups as sensitive and expire only after approved retention/evidence preservation; production Compose rotation is 20 MiB × 5 files.
- **PASS — three measured Gateway recovery cycles:** each external root/protected probe failed with 502 while the Gateway was held down for 1.290 s, 3.530 s and 1.278 s. Each cycle retained local master/media/segment HTTP 200, then observed Agent `tunnel_published`, external root 200 and anonymous Camera API 401. Exact reconnect latency was not measured. Earlier harness retries caused additional short Gateway-only restarts; the reported matrix is the final three instrumented cycles.
- **PASS — camera pipeline uniqueness:** Agent API reported one RUNNING pipeline for the test camera with unchanged command ID, namespace PID 50, `restartCount=0` and increasing output time. Host Ingest Agent PID 184746 owned the same FFmpeg PID 186000 across samples. The separate RTSP fixture publisher was PID 89549 in its own fixture container and published `/testsrc`; the camera FFmpeg output path was tenant/camera-scoped. These were the only FFmpeg processes in the isolated project inventory. No orphan or extra ingest FFmpeg was observed. One baseline `ffprobe` child disappeared in later samples and matched the Agent's bounded output-health probe path.
- **PASS with enumeration limit — MediaMTX publishers:** no competing process for the camera output path was found. The maintained MediaMTX API is disabled; an independent live-session list query was not run or enabled. Evidence is based on the single Agent camera entry, FFmpeg ownership/output path, separate fixture path and complete isolated-project FFmpeg inventory.
- **NOT RUN / DEFERRED:** historical log cleanup; direct MediaMTX session enumeration; automatic retry of an interrupted player; invitation acceptance; WebSocket integration; external camera registration HTTP 403 investigation. Manual player recovery was already demonstrated in 5e and was not repeated. No app source changed, so application tests/full regression/load/soak were not run.
- **PASS — validation:** active Edge and local ingress `nginx -t`; rendered maintained streaming example, Ansible template and External Gateway edge example each `nginx -t`; `git diff --check`. The isolated platform and pipeline remain running. Detailed safe evidence is under `/tmp/phase425b5e1-*`.

## Phase 4.2B.5f — Final integration regression (2026-12-13)

- **PASS — frontend:** production `npm run build`; repeated production build with synthetic OIDC/API/redirect `VITE_*` values passed, exercising build-time configuration fallback. There is no focused unit-test script for runtime configuration; browser E2E was not repeated.
- **PASS — Java security:** filtered `OidcJwtValidatorsTest` class passed, including the independently signed wrong-issuer test.
- **PASS — Rust:** Gateway and Agent `cargo check --locked` passed with one build job. Full `gateway-transport-core` `cargo test --locked` passed 157/157 outside sandbox. Initial sandbox run: 26 passed, 8 socket-bind permission failures; rerun passed all. Existing unused `h2` warning.
- **PASS — Compose/runtime:** active isolated Compose config validated with the actual env and three active overrides. External Edge and local ingress `nginx -t` passed. TLS smoke returned frontend/discovery 200, anonymous Camera API 401 and prohibited media/recording/internal endpoints 404. Agent API reported one RUNNING camera pipeline, restartCount 0 and progressing output.
- **PASS — image/config inventory:** recorded in Phase 4.2B.5f acceptance section. Temporary Compose overrides and env remain outside Git.
- **PASS — scope and secret audit:** candidate integration files reviewed; no credentials, JWTs, playback grants, private keys, certificates, temporary configs or sensitive runtime evidence selected for staging. `git diff --check` passed before checkpoint staging.
- **NOT RUN / DEFERRED:** full browser playback was not repeated; automatic player retry, invitations, WebSocket, direct MediaMTX session enumeration, historical log cleanup/retention enforcement, external registration HTTP 403, WAN/capacity qualification and full load/soak remain open. No production-readiness claim is made.

## Phase 4.2B.6c.3 — installer recovery and two-host browser acceptance (2026-12-14)

- **PASS — Kafka reconciliation:** the new authenticated broker inventory helper found all required topics/partitions, DLT retention and ACLs already present and applied zero changes (`created_topics=0 updated_dlt_retention=0 added_acls=0`). Kafka readiness passed before and after reconciliation. The diagnosed overhead was repeated Kafka Java CLI startup per existing topic/config/ACL rather than missing broker state.
- **PASS — supported pending-release recovery:** `deploy/ansible/deploy-streaming.yml` resumed only release `v4.2.6-demo.1` / source `3d307707b4165a5862102e20f9b8ae35e503f990`; final recap `ok=63 changed=5 unreachable=0 failed=0 skipped=26`, elapsed 73.81s. Its private HLS playback gate passed, `streaming-release-status.json` records `playbackSmoke=PASS`, and the playbook removed the pending journal. Previous deployments and their data were not addressed.
- **PASS — installer repeatability:** the complete repeated installer invocation took 70.28s (`ok=59 changed=1 failed=0 skipped=28`) and did not replace customer containers or rotate staging credentials/certificates. The then-unconditional Kafka task caused the lone changed report; subsequent reconciliation is accurate. Final container start tasks also reported no service replacements. The 15-minute engineering target is met for already-imported images; not an SLA.
- **PASS — external Chromium:** isolated NSS trust and explicit hostname mapping; strict TLS; fresh Keycloak login; Authorization Code with PKCE S256 and exact redirect; expected canonical issuer/audience; authenticated Cameras 200; PRIVATE broadcast enable 200; protected playlist/segments 200; decoded 1280×720 video for 60s; two viewer renewals; session DELETE 204; invalid grant 401; anonymous Cameras 401; direct `/hls` route 404.
- **PASS — local Chromium with external Gateway/Edge stopped:** isolated SSH SOCKS4 forward to iMac loopback, canonical HTTPS origin and strict TLS; fresh login; authenticated Camera collection 200; 7 playlist and 10 segment responses returned 200; 1280×720 video decoded for 15s; session DELETE 204; one existing ingest Agent continued running. Direct LAN client access to iMac remains unproven because the ingress intentionally binds to loopback.
- **PASS — restore and Agent tunnel:** the two dedicated VMware containers were restarted; external frontend returned 200 with TLS verify result 0, and the Gateway logged `tunnel_published`. The dedicated iMac Video Ingest Agent remained healthy and exactly one fixture publisher was present.
- **PASS — bounded Gateway measurement:** idle sampled RAM was 6.75 MiB Edge / 6.83 MiB Gateway. During one decoded stream, sampled maxima were 7.89 / 7.36 MiB and CPU 24.01% / 8.63%. Cgroup lifetime peaks were 9,543,680 / 7,237,632 bytes; memory limits were unlimited. Short-window Docker RX/TX counter changes imply about 6.4–7.2 Mbit/s per direction for this single stream. No limits were imposed; this is not capacity qualification.
- **PASS — deployment tooling:** the existing 5-second private HLS helper ran through External Edge with TLS hostname verification and an explicit private connect IP: 9 requests, 2 admissions/renewals, 4 playlists, 2 segments, 1 release and 0 failures. Python syntax compilation, both targeted Node syntax checks, Ansible syntax check, Compose validation, live iMac Nginx `nginx -t`, and final `git diff --check` passed.
- **Corrections during acceptance:** authenticated tenant provisioning now maps membership to the observed OIDC `sub` rather than assuming Keycloak's internal UUID is the subject. Local ingress now compares mounted and host configuration checksums and recreates only the ingress when a stale bind-mounted inode differs. These fixes preserved TLS, exact route allowlists, and existing PKI.
- **NOT RUN:** broad repository regression, load/stress/soak, full capacity qualification against 512 MiB / 1 GiB VPS profiles. One-time setup and per-stage installer durations were not independently instrumented; only completed wall-clock installer invocations are reported.

## Phase 4.2B.6d.1 — release transition preflight (2026-12-14)

- **PASS — targeted transition policy tests:** `python3 scripts/phase38f2/test_release_transition.py`, 9 cases / 0 failures. Covers equal migration fingerprints, absent and release-pair-mismatched reviews, unverified/incompatible/destructive classification rejection, separate rollback state compatibility, local image-ID mismatch rejection, and exact Gateway/Agent compatibility pair allowlisting.
- **PASS — Python syntax:** `python3 -m py_compile scripts/phase38f2/release-transition.py scripts/phase38f2/test_release_transition.py`.
- **PASS — Ansible syntax:** Phase 3.8 customer deploy, External Gateway installer and customer Agent installer passed with Ansible 2.18.6 using `ANSIBLE_LOCAL_TEMP=/tmp/phase426b6d1-ansible-local`.
- **PASS — physical iMac read-only preflight:** customer-platform and Agent scopes matched the installed `.1` release, source revision, release artifact checksums, local Docker image IDs and first-party OCI revision labels. Customer platform classified as `same-release-no-op` / `no-schema-change`; no runtime resource changed.
- **PASS — Compose static validation:** `docker compose config --quiet` passed for customer Agent and External Gateway using nonsecret temporary interpolation files.
- **NOT RUN — current staging transition:** no same-release installer replay, remote Docker image inspection, `.2` cross-version upgrade/rollback or failure injection was executed. The earlier 6c.3 70.28-second idempotency result predates this gate. The accepted installation was left untouched.
- **NOT RUN — broader tests:** full repository regression, customer browser playback, Compose start/stop and capacity tests were not run; no runtime compose content changed and no services were started.

## Phase 4.2B.6d.1 — customer OIDC smoke authentication restoration (2026-12-15)

- **PASS — account availability:** the existing staging `phase426b-owner` authenticated through a fresh Chromium context; the protected owner state/password was reused unchanged.
- **PASS — hostname/TLS/discovery:** workstation DNS has no `browser.phase426b.test` record, matching the 6c design. Chromium-scoped host mapping plus SSH SOCKS4 to iMac loopback restored the canonical origin without system DNS/hosts changes. Strict TLS succeeded with the existing staging CA. iMac fetched public discovery through VMware Edge; issuer, authorization endpoint, token endpoint and JWKS URI all used `https://browser.phase426b.test`.
- **PASS — current client/PKCE configuration:** observed current Authorization Code request used client `streaming-vue`, exact redirect `https://browser.phase426b.test/`, `response_type=code` and `code_challenge_method=S256`. Fresh token issuer and audience were canonical issuer and `streaming-api`.
- **Initial browser attempt — BLOCKED, diagnosed and repaired:** authentication and Identity API calls returned 200 but membership was empty; the expected tenant had no active membership for the existing account's current OIDC `sub`, so the old acceptance script stopped before Cameras. The existing bootstrap helper restored only that staging OWNER membership, without credential regeneration.
- **PASS — browser smoke workflow:** `frontend/tests/phase426b-oidc-smoke.mjs` completed fresh PKCE login, strict-TLS API access and atomic mode-0600 access/refresh token storage. `GET /api/v1/cameras` returned 200.
- **PASS — immediate token refresh:** `scripts/phase38f2/refresh-oidc-smoke-token.py` exchanged the PKCE-derived refresh token through canonical HTTPS with CA/hostname verification; output was limited to status/lifetime. The refreshed token had 300 seconds and a subsequent authenticated Camera API request returned 200.
- **PASS — syntax/static (original OIDC restoration run):** `python3 -m py_compile scripts/phase38f2/refresh-oidc-smoke-token.py`; `node --check frontend/tests/phase426b-oidc-smoke.mjs`. The original note that Ansible CLI syntax validation could not run is superseded by the pinned Ansible 2.18.6 checks recorded below.
- **NOT RUN:** customer installer, Gateway/Agent installers, playback gate/HLS, builds, release, broad test suites. Token, refresh-token and owner credential temporary files were deleted after the checks; temporary SSH tunnels were stopped.

## Phase 4.2B.6d.1 — final customer runtime acceptance preflight (2026-12-15)

- **PASS:** pinned Ansible 2.18.6 syntax checks for `deploy/ansible/deploy-streaming.yml` and `deploy/ansible/install-phase426b-customer-agent.yml`.
- **PASS:** focused current checks — lifecycle 10/10; release transition 9/9; Agent tunnel gate 6/6; OIDC refresh helper 7/7; Python compilation; Node syntax; `git diff --check`.
- **PASS:** read-only iMac baseline captured at `acceptance-evidence/phase426b-6d1-20261215/customer-baseline.json` (mode 0600). It records container/image identities, four volumes, V6 migration state, tenant/camera/broadcast/membership state, Keycloak/OIDC state, installation UUID, certificate fingerprints, protected file hashes/modes, release status and journals.
- **BLOCKED before installer execution:** iMac has no pre-mounted protected off-host backup destination and no existing GPG recipient key in operator/root keyrings. Customer playbook requires both plus backup environment inputs before changing an existing deployment. No backup, journal write, service change, or customer installer invocation occurred. The captured baseline noted realm import mode 0664; the later authorized correction to 0600, with hash and owner unchanged, is recorded below.
- **Membership incident:** the prior ACTIVE OWNER membership restoration for existing `phase426b-owner` and tenant `776a1197-d333-4a5a-bcbd-2fb7463b1406` is explicitly recorded as a prior state change. Its underlying cause is undetermined; the report does not claim historical preservation.
- **NOT RUN:** fresh PKCE token capture for this installer attempt, customer installer, actual protected HLS gate, post-install comparison, installer duration/recap, broad regression. No new token material was created for a run that could not pass its mandatory backup preflight.
- **Disposition:** Phase 6d.1 and 6d.1a remain open. Do not count previous authenticated Camera API success as protected playback acceptance.

## Phase 4.2B.6d.1 — backup admission classification (2026-12-15)

- **PASS — policy regression:** `python3 scripts/phase38f2/test_deployment_operation.py`, 16 tests. Covers fresh install and fully evidenced same-release no-op without a new backup; same-release drift, upgrade, rollback, migration, interrupted recovery and incomplete/uncertain state with backup required; configuration input content/mode drift, unresolved file references and missing live migration history.
- **PASS — playbook admission wiring:** customer playbook classifies existing status, target manifest and checksums, pending journal, installed manifest/environment, protected input fingerprint, local image identities, running image IDs, Compose config hashes, live Flyway history and health before its first persistent deployment write. A verified no-op exits the play before protected mutations. Missing evidence remains backup-gated. Recovery continues to require an exact pending target and now also a fresh backup.
- **PASS — realm import metadata:** explicit user-authorized `chmod 0600` on iMac; SHA-256 and owner unchanged. Evidence is in `acceptance-evidence/phase426b-6d1-20261215/realm-permission-correction.json`.
- **Current `.1` classification:** `uncertain`, `backupRequired: true`; the old release status lacks a recorded migration fingerprint/verified migration marker and configuration/manifest fingerprints. No same-release runtime invocation or customer state change was made.
- **NOT RUN:** customer runtime, protected playback, Gateway/Agent installation, builds, full regression. No GPG key was created/imported and no backup was executed.
- **Phase 6d.2 infrastructure prerequisite:** on the customer platform host, an already mounted encrypted off-host destination (actual mount verified, mode 0700), existing GPG recipient public key available in the Ansible remote user's keyring with exact fingerprint, and protected backup environment inputs (`streaming_backup_extra_environment` / `*_FILE`). For Kafka record/offset recovery add a separately quiesced encrypted off-host cold volume snapshot; the maintained script archive excludes persistent DB/HLS volumes and Kafka records/offsets.

## Phase 4.3 — first public External Gateway deployment (2026-12-15)

- **PASS:** DNS records for `video.tatarinovlabs.com` and `gateway.tatarinovlabs.com` returned `159.223.220.151` from all four delegated Beget nameservers, Google DNS and Cloudflare DNS. The existing `letcode.ru` baseline returned HTTPS 200 with valid TLS and HTTP 301.
- **PASS:** the three-image `v4.2.6-demo.1` Gateway/Admin/Nginx bundle was transferred to the VPS, checksummed and loaded; no containers started. The existing Docker volume remains present.
- **BLOCKED:** imported image `.Id` values on VPS Docker 27.5.1 differ from manifest image IDs produced by local Docker 29.1.3, though rootfs layers match. The existing Ansible installer requires exact ID equality. The manifest and gate were preserved.
- **BLOCKED:** current installer is fixed to VMware private bind/project names, the Compose bundle reserves port 443 already owned by host Nginx, the installer generates a self-signed browser certificate, and the customer Agent playbook is pinned to `agent.phase426b.test`.
- **Accepted temporary risk:** Ubuntu 25.04 support is deferred for restricted technical validation only; this is not production security readiness.
- **NOT RUN:** privileged Nginx/Certbot/UFW verification, public TLS/mTLS deployment, Agent reconnection, playback and capacity qualification. Full report: [`PHASE_4_3_PUBLIC_GATEWAY_DEPLOYMENT.md`](PHASE_4_3_PUBLIC_GATEWAY_DEPLOYMENT.md).

## Phase 4.3B — public Gateway compatibility follow-up (2026-12-15)

- **PASS — image identity root cause:** Docker 29.1.3 reports the OCI index descriptor digest, while VPS Docker 27.5.1 with `overlay2` reports the platform image config digest. OCI descriptor/blob chains, archive checksums, config digest, amd64 manifest, layer digests, RootFS DiffIDs, runtime config and release labels all agree for the three imported images. This resolves the earlier image-ID BLOCKED status above; no release metadata or artifact was changed.
- **PASS — focused tests:** `python3 scripts/tests/test_portable_image_identity.py`, 10/10. Positive cases cover Docker 29 OCI-index IDs, Docker 27 config IDs and legacy Docker archives. Negative cases cover changed image config, wrong architecture, changed layers, unexpected image identity, RootFS mismatch, archive reference substitution and checksum mismatch.
- **PASS — static validation:** Ansible syntax checks passed for public Gateway, existing VMware Gateway, customer Agent and root-only VPS preflight playbooks. `docker compose --project-name phase43-public-gateway --env-file /tmp/phase43-compose-check.env --file deploy/external-gateway/compose.yml config -q` passed. `git diff --check` passed.
- **PASS — local engine version:** `docker version --format '{{.Server.Version}}'` returned `29.1.3`.
- **NOT RUN:** privileged VPS preflight, host Nginx/Certbot/UFW changes, public TLS, Gateway/Agent startup, browser/OIDC/HLS playback, or capacity checks. The operator command is recorded in `PHASE_4_3_PUBLIC_GATEWAY_DEPLOYMENT.md`. The existing local platform backup gate remains required before its ingress/OIDC transition.

## Phase 4.3C — deployment execution preparation (2026-12-15)

- **PASS — public deployment stages prepared:** Gateway installer retains its archive/configuration gates and can start in an explicit incomplete stage that skips only end-to-end acceptance and lifecycle commit/adoption. A second run without the defer flag still requires strict-TLS HTTP 200 through the Agent tunnel before acceptance.
- **PASS — public Agent identity path prepared:** existing CSR/sign/authorize provisioning playbook accepts public Gateway/iMac targets. Its provision-only mode preserves the private key on iMac, has the VPS Agent CA sign the CSR and updates Gateway registry, copies only public certs, and does not start the synthetic smoke Agent.
- **PASS — local public-host ingress templates:** public/internal browser names render into a host allowlist; public runtime config uses the same-origin API and public Keycloak origin. Jinja rendering smoke check passed. No live platform config was changed.
- **PASS — Ansible syntax:** current public profile syntax checks passed for Gateway preflight/install, local ingress, customer Agent and Agent certificate provisioning; VMware Gateway and smoke provisioning syntax checks also passed.
- **PASS — backup prerequisites rechecked read-only on iMac:** only root filesystem `/dev/sdb2` was found among local/network persistent filesystems; no separate encrypted off-host mount is available. `gpg --list-keys --with-colons` showed no public recipient key. No backup command was run and no key was generated/imported.
- **PASS — operator preflight execution summary:** the operator reports `ok=20 changed=0 unreachable=0 failed=0 skipped=0` and all assertions passed. The full sanitized observations are not available in the current conversation/workspace, so they have not been reviewed.
- **NOT RUN:** host Nginx/Certbot configuration and public certificate provisioning remain unexecuted. Gateway and Agent containers remain unstarted; no OIDC change, login or playback acceptance occurred.

## Phase 4.3C.6 — public mTLS probe diagnostics (2026-12-15)

- **PASS — current deployment state:** SNI cutover is active. `letcode.ru` returns HTTPS 200 with its original certificate; `video.tatarinovlabs.com` serves its trusted Let's Encrypt certificate and returns HTTP 404; `gateway.tatarinovlabs.com` serves the private Gateway TLS leaf. Gateway and Edge are running with zero restarts. Host listeners include public 80/443 and loopback-only 8443/9445.
- **PASS — no-client certificate rejection:** the previous `s_client -brief </dev/null` probe returned exit 0 after a TLS 1.3 server-authenticated handshake because it sent no application data, so the delayed TLS 1.3 client-certificate alert was not observed. Sending a harmless HTTP request after the handshake produced `tlsv13 alert certificate required`, alert 116, with successful server chain/hostname verification and exit 1. Gateway Rustls configuration uses mandatory `WebPkiClientVerifier::build()`.
- **PASS — untrusted client rejection:** a one-time self-signed client certificate in an ephemeral tmpfs container was rejected with TLS alert `unknown ca` (48). No persistent certificate or configuration was written.
- **PASS — trusted certificate mTLS handshake:** a one-time client certificate signed by the Gateway Agent CA, with clientAuth EKU, passed `openssl verify -purpose sslclient` and completed a TLS 1.3 handshake with verified Gateway server identity. The temporary certificate and private key existed only in tmpfs. Its fingerprint was not registered, and Gateway subsequently rejected application authorization as `AgentNotAuthorized`, as expected. This is TLS mTLS acceptance evidence, not authorized Agent registration/tunnel evidence.
- **BLOCKED — existing authorized smoke Agent over the public route:** its certificate/key files exist on `imac-staging` and the private key was not read or copied. The smoke container is stopped; a read-only TCP test from that host to Gateway port 443 timed out, so a live valid registered Agent tunnel could not be confirmed. No local platform configuration was changed.
- **PASS — regression tests for the probe validator:** `python3 scripts/tests/test_phase43_mtls_probe.py`, 11 tests passed. Tests accept explicit certificate-required alert variants only after server verification, and reject rc=0, timeout, refusal, EOF/reset, server certificate errors, unrelated alerts, bare alert text, or missing server-verification evidence.
- **PASS — static validation:** public deployment Ansible syntax check and `git diff --check` passed. The full deployment was not rerun. Browser authentication, local Agent registration, API authorization, camera playback and end-to-end release acceptance remain **NOT RUN**.

## Phase 4.3C.7 — startup checkpoint verification (2026-12-15)

- **PASS — live startup:** VPS read-only Docker inspection showed Gateway and Edge running, zero restarts, no OOM kill; Compose has no healthcheck. Public SNI selected the expected LetCode, browser and private Gateway certificates. LetCode HTTPS returned 200; the browser endpoint returned 404 while no authorized Agent upstream is attached.
- **PASS — native mTLS negative controls:** a verified TLS 1.3 Gateway handshake without a client certificate produced explicit `certificate_required` alert 116. A temporary self-signed `clientAuth` certificate produced explicit `certificate_unknown` alert 46. Both probes traversed the public Gateway SNI route; no persistent test identity was installed.
- **PASS — public reachability and port scope:** from `imac-staging`, direct DNS/route resolution and TCP/443 succeeded; direct LetCode/video HTTPS succeeded. TCP/8443, 9443 and 9444 timed out; TCP/25 timed out. No proxy was configured on iMac. The earlier Gateway TCP timeout is not currently reproducible and its original cause is undetermined.
- **PASS — resources:** Gateway 2.949 MiB/192 MiB, Edge 5.297 MiB/64 MiB, 0% CPU; host 206 MiB available RAM, 135 MiB swap used, 2.5 GiB free disk.
- **PENDING — Agent tunnel:** the existing local Agent is running but its read-only startup log still targets `192.168.50.39:443` (the private VMware Gateway). It has not been switched to or accepted by the public Gateway.
- **PASS — regression/static checks:** 11 mTLS probe tests and 3 LetCode listener-guard tests passed; public playbook Ansible syntax check and `git diff --check` passed.
- **FAIL — latest full playbook invocation:** `artifacts/phase43/public-gateway-deployment-20261215-173541.log` ended `ok=32 changed=0 failed=1` because the retry guard accepted only `listen 443 ssl;` after the successful SNI cutover had moved LetCode to `127.0.0.1:9445`. This was a fail-closed, zero-change stop before the corrected mTLS playbook task. The guard is corrected locally; the full playbook was not rerun.
- **PENDING / NOT RUN:** authorized Agent tunnel, browser login, API authorization, real camera playback and final release acceptance. The most recent deployment recap is not claimed as a successful full playbook run; startup PASS is based on live state and direct acceptance probes.

## Phase 4.3D — public Agent smoke workflow preparation (2026-12-15)

- **PASS — isolated smoke configuration prepared:** the existing provisioning workflow now accepts a dedicated public smoke root, certificate filename, transfer directory, container names, Gateway target and verification host. Public smoke names differ from the existing stopped VMware smoke containers and from customer credentials. The controlled upstream remains loopback-only at `127.0.0.1:19090`.
- **PASS — acceptance stages configured:** the workflow registers the issued certificate in the public Gateway, verifies tunnel publication, sends an installation-selected HTTP request through Gateway to the isolated upstream, restarts only the smoke Agent, requires a new tunnel publication, then repeats the request.
- **PASS — read-only prerequisites:** public smoke credential root and unique Gateway certificate path were absent; old smoke containers were stopped and their mounts remained under the separate VMware smoke root. Existing customer Agent was left running against `192.168.50.39:443`.
- **PASS — pre-Agent runtime snapshot:** Gateway 2.27 MiB/192 MiB and Edge 5.316 MiB/64 MiB at 0% CPU; VPS 197 MiB available RAM, 143 MiB swap used and 2.5 GiB free disk. Public LetCode returned HTTP 200; video returned HTTP 404 with valid TLS. Both new smoke container names were absent and port 19090 was free.
- **PASS — static validation:** syntax checks passed for the smoke provisioning and public deployment playbooks; `git diff --check` passed. No broad tests, build, container start, Agent certificate issuance or platform change was performed.
- **NOT RUN — interactive privileged stages:** corrected public deployment recap, public Agent certificate issuance/authorization, Agent startup, authenticated tunnel, upstream HTTP, reconnection and resource measurements require `--ask-become-pass`. Exact operator commands are in `PHASE_4_3_PUBLIC_GATEWAY_DEPLOYMENT.md`; no sudo password was requested or recorded.
- **PENDING:** full platform authentication, API access and real camera playback.

## Phase 4.3E.1 — deployment and smoke log review (2026-12-15)

- **PASS — public startup execution:** latest deployment log `public-gateway-deployment-20261215-181015.log` completed `ok=162 changed=8 failed=0 skipped=47`; native mTLS negative probe passed with the verified TLS 1.3 certificate-required alert. End-to-end lifecycle acceptance remains deliberately deferred.
- **FAIL — smoke workflow fetch:** latest smoke log `public-agent-smoke-20261215-185809.log` stopped after local smoke key/CSR creation because delegated controller staging inherited become and created a mode-0700 `nobody:nogroup` temp directory. Fetching the public CSR then failed with `PermissionError`. No certificate was issued, no Gateway registration or restart occurred, and no smoke container started.
- **PASS — narrow correction/static validation:** controller staging and CSR fetch now run without become in a fresh user-writable temp directory. The already-created isolated Agent key/CSR is preserved for retry. Smoke playbook syntax check and `git diff --check` pass.
- **PASS — CSR transfer recovery:** after creating the corrected mode-0700 controller directory as `tatarino`, Ansible fetched the public CSR successfully from iMac. Only CSR material was transferred; the private Agent key stayed on iMac. Read-only VPS check confirms `agent-smoke-public.crt` remains absent, both Gateway containers remain running, and no public smoke container started.
- **NOT RUN:** public Agent identity issuance/registration, authenticated tunnel, HTTP forwarding, reconnection, resource measurements, and all existing-platform integration.
- **BLOCKED — later customer integration:** existing deployment classification is `uncertain` / `backupRequired=true`, with no documented explicit configuration-only authorization. Directly invoking the focused ingress/Agent writers would bypass the documented backup admission, so they were not run. No backup or rollback development occurred.

## Phase 4.3E.2 — smoke resource measurement follow-up (2026-12-15)

- **PASS — smoke functional stages before the reported measurement failure:** the operator reports the Ansible run reached `Measure isolated smoke Agent and upstream container resource use`. In play order, authenticated tunnel publication, initial HTTP forwarding, Agent reconnection, post-reconnect HTTP forwarding, the exact-response assertion, and Gateway/Edge stats all precede that task.
- **PASS — read-only follow-up resource sample:** public Gateway 4.23 MiB/192 MiB and Edge 1.629 MiB/64 MiB; smoke Agent 1.32 MiB and upstream 1.93 MiB (each host container limit 15.51 GiB); all reported 0% CPU. The four containers were running because `docker stats` returned their live rows. This is a follow-up sample, not the failed play's original measurement.
- **PASS — focused correction/static validation:** the final verification play now defines both smoke container names from the existing `required_gateway_smoke_*_container_name` inputs. Ansible syntax-check and `git diff --check` passed. Provisioning, certificate issuance and Gateway restart were not repeated.
- **LIMITATION:** the newest timestamped smoke execution log containing the reported failure is not present under `artifacts/phase43`; the newest stored log is `public-agent-smoke-20261215-191119.log` and predates the successful CSR transfer and later provisioning stages.

## Phase 4.3E.3 — customer configuration-only integration preparation (2026-12-15)

- **PASS — smoke forwarding checkpoint closed:** a live read-only request through the existing authenticated smoke tunnel returned HTTP 200 and the expected controlled upstream body. Provisioning, certificate issuance and Gateway restart were not repeated.
- **PASS — existing release/data boundary:** current iMac status reports release `v4.2.6-demo.1`, source revision `3d307707b4165a5862102e20f9b8ae35e503f990`. The existing read-only baseline recorded successful Camera V0–V6, Identity V1–V6 and Stream V0–V6 Flyway histories. The configuration path is pinned to this exact release/revision and does not call the release deployer, migrate, rebuild, pull or transform persistent data. The regular backup admission classifier remains unchanged.
- **IMPLEMENTED / NOT RUN — narrow deployment path:** first-copy mode-0600 preservation of ingress, Agent and OIDC config; separate public Agent credential root; additive Keycloak redirect/origin update; same-version OIDC environment update and no-build/no-pull reconciliation of only dependent existing services; Edge route to the already registered public installation; then customer Agent startup and tunnel acceptance. VMware profile behavior is retained when the public hostname is absent.
- **Confirmed live precondition issue:** customer ingress was already restarting with `host not found in upstream "keycloak:8080"`; existing Keycloak container was stopped (`Exited (127)`). No configuration or runtime changes were made. The customer public credential directory is absent; the smoke private key remains in its distinct smoke directory. Existing customer Agent is still running against VMware.
- **PASS — focused validation:** Ansible syntax checks for the five affected/orchestration playbooks passed; `git diff --check` passed. An initial read-only SSH check inside the restricted sandbox was blocked by SSH control-socket/DNS permissions; the approved read-only retry reached iMac successfully. The public host query required become auth and made no changes.
- **PASS — public browser test mode prepared:** the existing single-viewer PKCE/API/HLS browser acceptance now accepts the exact public origin and a read-only fixture mode that fails instead of creating a Camera/Broadcast or enabling one. `node --check frontend/tests/phase426b-two-host-browser-acceptance.mjs` is the focused syntax check; the browser test itself remains NOT RUN pending deployment.
- **Current public VPS sample:** Gateway 4.25 MiB / 192 MiB at 0.02% CPU; Edge 5.527 MiB / 64 MiB at 0%; host 224 MiB available RAM, 165 MiB swap used, 2.5 GiB free disk. LetCode returned HTTP 200; video returned HTTP 404 before the customer Agent route became active. Listeners remained 80/443 public and Gateway Edge 8443 plus native TLS 9445 on loopback.
- **NOT RUN:** customer certificate issuance, OIDC/ingress changes, customer Agent tunnel, public login/API/HLS, and final release acceptance. Exact operator command is in `PHASE_4_3_PUBLIC_GATEWAY_DEPLOYMENT.md`.

## Phase 4.4A — Observability baseline audit (2026-12-17)

- Documentation-only audit. Added `docs/observability/BASELINE_AUDIT.md`, `METRICS_INVENTORY.md`, `TRAFFIC_ACCOUNTING.md`, `OBSERVABILITY_ARCHITECTURE.md`, `INCIDENT_CATALOG.md` and `IMPLEMENTATION_ROADMAP.md`.
- No application source, test code, deployment configuration, running container, database or volume was changed. No tests, Compose activation or runtime probes were run; this phase is static repository inspection.
- Current status is documented as repository configuration evidence, not live deployment verification. The optional production monitoring profile and alert rules are present, but several targets are unavailable until configured (notably MediaMTX metrics are disabled, and not every Spring service has a Prometheus registry/scrape job).
- Follow-up verification belongs to a future implementation phase and must be selective: static Compose validation when deployment configuration changes; focused security tests for metrics endpoint access; exporter/alert validation against an isolated target. Do not run full regression or activate monitoring as part of this audit.
## Phase 4.4B — Monitoring infrastructure foundation (2026-12-17)

- Added Grafana/cAdvisor to the existing opt-in Streaming monitoring profile, Grafana provisioning and an infrastructure dashboard. Prometheus retention is configurable while retaining production defaults. Added deployment and acceptance documents under `docs/observability/`.
- MON-01 PASS by checked-in Ansible default. MON-02 BLOCKED: available `phase426b-staging.example.yml` maps `vmware-staging` to local Gateway deployment, not an isolated Streaming test environment; no monitoring containers were started. MON-03 through MON-07 and MON-10 through MON-13 NOT RUN or BLOCKED as recorded in `PHASE_4_4B_ACCEPTANCE.md`; MON-08/09/14 are partial static configuration only.
- `python3 -m json.tool deploy/monitoring/grafana/dashboards/infrastructure.json` passed. `git diff --check` passed after removing Phase 4.4A EOF whitespace. Compose config validation was attempted but is blocked by missing required environment values, first reported as `PLAYBACK_RATE_LIMIT_REDIS_PASSWORD`; no secret values were supplied or logged. Ansible syntax validation and runtime/resource acceptance remain NOT RUN.

### FIX-02C — fail-closed optional monitoring validation

- Extended `scripts/validate-streaming-production-secrets.py` with opt-in `--monitoring` validation for explicit digest-pinned Grafana/cAdvisor references, Grafana admin password and the Prometheus health credential consumed by Grafana. At FIX-02C, private-directory mode 0444 remained a compatibility fallback. FIX-05 supersedes that fallback for monitoring credentials with mode 0440/GID 65534 for Prometheus and its Grafana reader, and mode 0440/GID 472 or owner-only UID 472 for the Grafana admin password. Credential diagnostics never include values.
- The supported Ansible deployment passes `--monitoring` only when monitoring is enabled. The manual monitoring deployment guide now requires validation before startup and selects the existing monitoring overlay in the same Compose project.
- Focused synthetic validation: VAL-01 through VAL-10 **PASS** (10 tests, 0 failures). No production credentials or deployment environment were read or modified. Containers and runtime acceptance were **NOT RUN**.

### FIX-03 — Ansible monitoring lifecycle integration

- Maintained Ansible selects the monitoring overlay only when enabled, validates before startup, prepares local monitoring images, preflights loopback port conflicts, requires healthy Grafana/cAdvisor status and records their Compose status in the deployment record. Disabling monitoring stops only running monitor containers with the exact Compose project/service labels; it does not remove project volumes or application services. Monitoring start/stop change reporting is idempotent.
- `ANSIBLE_LOCAL_TEMP=/tmp/ansible-fix03-localtmp ansible-playbook --syntax-check deploy/ansible/deploy-streaming.yml` **PASS** (implicit-host inventory warnings only).
- Quiet Compose validation with isolated synthetic inputs: monitoring disabled **PASS**; monitoring enabled with `docker-compose.streaming.monitoring.yml` and profile **PASS**. No effective Compose configuration or credential values were printed.
- Focused Python validation **PASS**: 6 lifecycle regression tests and the existing VAL-01–VAL-10 tests (16 total, 0 failures). `git diff --check` **PASS**. Runtime deployment/upgrade/rollback/stop, image pulls, and health acceptance were **NOT RUN**.

### FIX-05 — VMware monitoring runtime evidence and accuracy

- Operator-reported: Prometheus, Grafana and cAdvisor healthy; Node Exporter running; Basic Auth accepted; `cadvisor` and `node-exporter` scrape targets UP; Grafana showed historical dashboard metrics. These runtime observations were not independently re-queried from the restricted execution environment.
- Parsed `resource-stats.tsv`: 31 complete four-service samples, 512 seconds (8m32s), 30 intervals. Aggregate CPU averaged 2.133% (maximum 6.73%), RAM averaged 165.87 MiB (maximum 190.30 MiB), and PIDs averaged/maxed at 45. Per-service and network/block-I/O counter totals plus interval averages/maxima are recorded in `PHASE_4_4B_ACCEPTANCE.md`. The 10-minute measurement gate remains incomplete.
- Static changes separate host and container dashboard panels, use readable byte units and bits/sec RX/TX, include container name and ID, and expose current/mean/max values. Node Exporter reads host `/proc/1/net` through a read-only bind mount while remaining bridged; the metric label correction is **NOT YET RUNTIME VERIFIED**.
- Grafana plugin preinstall, UI plugin administration, reporting, and version/plugin update checks are disabled. Monitoring secret validation now enforces Prometheus GID 65534 / Grafana GID 472 read-only group access and Ansible runs it before startup with `no_log`.
- **BLOCKED — cAdvisor container discovery:** its HTTP health and target UP do not prove per-container metrics. The pinned v0.49.1 is at known risk with Docker Engine 29.1.3's minimum API 1.44; cAdvisor v0.49.1 uses API 1.41. No daemon override, Docker socket, privileged mode, image replacement or running-container change was made. Exact operator log/Prometheus queries and compatibility evidence are in the acceptance report.
- **PASS — focused tests:** `python3 -m unittest scripts.tests.test_streaming_monitoring_secret_validation scripts.tests.test_streaming_monitoring_lifecycle scripts.tests.test_streaming_monitoring_dashboard` ran 24 tests (VAL-01–VAL-10 plus two secure-group regressions, six lifecycle tests and six dashboard tests), zero failures/errors.
- **PASS — static checks:** Ansible syntax check for `deploy-streaming.yml` with writable `ANSIBLE_LOCAL_TEMP` (implicit localhost/empty inventory warnings only); four-file monitoring Compose `config --quiet`; Grafana dashboard JSON parse; `git diff --check`.
- **NOT RUN/BLOCKED — runtime:** the local Prometheus API socket probe failed with `PermissionError: [Errno 1] Operation not permitted`; no Docker daemon calls, container changes, or volume changes were made. Container series/labels, cAdvisor Docker 29.1.3 compatibility, updated dashboard behavior, and host `ens33`/`ens37` metrics remain operator gates. Resource capture has 31 complete samples over 8m32s, short of the 10-minute criterion. Full Streaming integration acceptance remains **NOT PASSED**.

### FIX-06 — provisioned Grafana and acceptance helper

- Added stable Grafana provisioning for the `prometheus` default datasource and Platform Overview, Infrastructure, and Containers dashboards. Static regression tests check dashboard UIDs, default range/refresh, host/container metric separation, network RX/TX units, container identity, host network namespace mount and disabled plugin/update/reporting settings.
- Added isolated acceptance helper unit coverage for byte/counter parsing, resource summaries and the fixed project/service scope. The VMware run is `--reconcile --duration-seconds 600`; it checks authenticated runtime APIs and records resource/TSDB observations without outputting secrets.
- Current FIX-06 verification is static until the helper is run on the VMware host. Runtime APIs returned `Operation not permitted` in this environment; no container/volume operation was attempted. The previous FIX-05 31-sample / 512-second observation does not meet the 600-second FIX-06 requirement.
- PASS — `python3 -m unittest scripts.tests.test_streaming_monitoring_dashboard scripts.tests.test_phase44b_monitoring_acceptance scripts.tests.test_streaming_monitoring_secret_validation scripts.tests.test_streaming_monitoring_lifecycle`: **30 tests, 0 failures/errors** (9 dashboard, 3 acceptance-helper, 12 secret-validation, 6 lifecycle tests). An initial run exposed four stale assertions after separating dashboards; those assertions/fixtures were corrected, then the focused suite passed.
- PASS — all three dashboard JSON files and both Grafana provisioning YAML files parsed; four-file monitoring Compose configuration passed with `--quiet`; `ANSIBLE_LOCAL_TEMP=/tmp/ansible-fix06-localtmp ansible-playbook --syntax-check deploy/ansible/deploy-streaming.yml` passed (implicit localhost/empty inventory warnings only); `git diff --check` passed.
- NOT RUN — FIX-06 acceptance helper runtime execution, because this environment cannot access the existing host loopback monitoring APIs (`Operation not permitted`) and Docker daemon. It must be run on the VMware host to produce 600-second runtime evidence. Full Streaming integration remains NOT PASSED.

#### FIX-06 runtime defect follow-up

- Inspected the existing sanitized helper evidence (602.2 seconds, 36 resource samples), project container state, health checks, Grafana/cAdvisor logs, mounted paths, permissions, and authenticated Prometheus series. The old measurement remains historical for the previous configuration; no repeat measurement was started before functional checks pass.
- Root causes: Grafana folder UID collided with the Containers dashboard UID; the `/host/proc/net` mount exposed Node Exporter's `eth0`/`lo` namespace instead of host `ens33`/`ens37`; cAdvisor had no Docker API factory because socket access is intentionally absent and its Docker-only/private-cgroup settings exposed only root `id="/"` series. Empty per-container metrics were real, not only a `name` label-filter issue. Prometheus TSDB helper checks lacked an authenticated self-scrape.
- Corrected Grafana folder UID, Node Exporter host network namespace/listener (private app bridge gateway only), Prometheus host alias and self-scrape, and cAdvisor host-cgroup discovery without a Docker socket or privilege. cAdvisor now uses official v0.61.1 pinned to its linux/amd64 digest. Dashboards identify cgroups by Docker ID; container names remain unavailable in this socket-free design.
- Acceptance helper now has separate readiness and diagnostics modes, waits for project health, classifies connection/auth/HTTP/empty-series outcomes, records raw and filtered metric counts separately, checks current container IDs and rechecks service health. Resource measurement is opt-in and remains gated until diagnostics pass.
- **BLOCKED runtime repair:** the exact temporary synthetic secret metadata update failed with `Operation not permitted`; no credentials were changed. Grafana's secret and the Prometheus test config/password files require group-only access by GID 472 (Grafana admin) or GID 65534 (Prometheus credential/config). The acceptance report provides exact `sudo chgrp`/`chmod 0440` commands for these `/tmp`-only files and one project-scoped reconcile/diagnostics command.
- **PASS — static regression:** lifecycle tests now cover the private host-network exporter bind and conflict handling. Other FIX-06 runtime checks remain **NOT RUN/BLOCKED** until the operator applies temp-only metadata and reconciles. A new 600-second measurement is **NOT RUN**; the existing 602.2-second/36-sample capture does not qualify the final configuration. Full Streaming integration remains **NOT PASSED**.
- Follow-up verification actually performed: 35 focused tests passed (`test_streaming_monitoring_secret_validation`, `test_streaming_monitoring_lifecycle`, `test_streaming_monitoring_dashboard`, `test_phase44b_monitoring_acceptance`); Python compilation, quiet four-file Compose validation, Ansible syntax check and dashboard JSON parsing passed. `git diff --check` is run as the final check.
- Runtime evidence is partial and configuration-specific: Grafana API/health was healthy and returned the three dashboards/default home; the old Grafana secret file was unreadable as UID 472+GID 65534. Node Exporter source interfaces and Prometheus series established that prior `eth0`/`lo` counters were from the exporter namespace. cAdvisor raw series existed only at root cgroup; no per-container metrics were present. The synthetic env override still selected cAdvisor v0.49.1, so it was changed to official cAdvisor v0.61.1 linux/amd64 digest `sha256:9def5b7a01cbf75bad93197bacc08f8e9139223c02083c940dbbd4811a48fb1b`, verified from the [official GHCR package metadata](https://github.com/google/cadvisor/pkgs/container/cadvisor) and [official release page](https://github.com/google/cadvisor/releases). The selected digest and host-cgroup configuration have not yet been run.

### FIX-06B — independent iMac monitoring deployment

- Added a monitoring-only Compose project and Ansible lifecycle playbook; deployment targets `streaming-monitoring` and never calls the full Streaming application playbook. Monitoring-only `preflight`, `deploy`, `upgrade`, `status`, `acceptance`, `measure`, `summarize`, `stop` and `rollback` actions preserve monitoring volumes and application container IDs.
- Focused Python tests: `scripts.tests.test_imac_docker_container_exporter`, `scripts.tests.test_streaming_monitoring_dashboard` and `scripts.tests.test_streaming_monitoring_resource_summary` — 15 passed, including resource aggregation and Prometheus sample-rate checks.
- iMac runtime diagnostics include Prometheus Basic Auth/self-scrape (15,666 active series, 420.59 appended samples/s, 25,645,599 bytes TSDB), Grafana health/datasource/provisioned dashboards, host `wlp2s2` counters, MediaMTX target, restricted Docker stats collection, 13-container preservation and a 602.1-second/37-sample resource capture. Runtime outcomes and measured values are recorded in `PHASE_4_4B_ACCEPTANCE.md`.
- cAdvisor's Docker factory is unavailable with the host's Docker 29.10.1/containerd snapshotter unless the containerd socket is mounted. The deployment deliberately does not mount it; per-container metrics come from a separate collector behind an isolated read-only Docker API proxy. This does not constitute full application exporter acceptance.

#### FIX-06B focused Docker API security review

- The upstream `CONTAINERS=1` path switch is broader than the stats collector needs. `POST=0` does not restrict sensitive GET routes. New internal request filter allows only the running-container list and non-streaming stats for IDs from a recent allowlisted project list; it sanitizes list responses and only returns metrics for the application and monitoring Compose projects.
- Negative regression tests reject container creation, exec, modification, deletion, inspect, logs, archives, process listings, broad list queries, stale/unknown IDs and request bodies. Collector tests verify unrelated projects, arbitrary labels, environment and mount metadata are not exported.
- Focused Python tests: 50 passed across `scripts.tests.test_imac_docker_api_filter`, `scripts.tests.test_imac_docker_container_exporter`, `scripts.tests.test_streaming_monitoring_dashboard`, `scripts.tests.test_streaming_monitoring_resource_summary`, `scripts.tests.test_phase44b_monitoring_acceptance`, `scripts.tests.test_streaming_monitoring_lifecycle` and `scripts.tests.test_streaming_monitoring_secret_validation`. The direct filter/collector/dashboard/resource subset ran 25 tests.
- Compose separates the raw proxy/filter network from the filter/collector network; neither API service publishes a host port. The filter and collector run non-root with dropped capabilities, read-only filesystems, no-new-privileges and CPU/memory limits. The monitoring consumers do not join either Docker API network.
- **PASS — iMac operational rollout (2026-12-17):** the focused `security-rollout` action deployed the API filter and collector network using the existing project. Runtime list/stats requests passed; 15 unsafe/sensitive route or method requests returned HTTP 403. No secret-bearing or arbitrary metadata fields were returned. Prometheus confirmed CPU, memory, RX and TX metric families for all 13 Streaming containers; all five configured scrape targets were UP; all three provisioned Grafana dashboards and the authenticated datasource passed. Application container IDs/restart counts/health, Prometheus/Grafana volumes, and active MediaMTX ready path/session were preserved. See the acceptance report for evidence details and the shared network-mode exception.

### Phase 4.4C.2B — Stream Service playback session observability

- **PASS — focused Stream Service Java:** the initial 52 tests across 10 selected metrics, session, tenant ownership/quota, controller and HTTP isolation classes passed. Following the Prometheus label-schema correction, `PlaybackTelemetryEntityTest` (4 tests) and `BroadcastPlaybackDeliveryTelemetryTest` (2 tests) were rerun and passed; the first contains the real Prometheus registry regression check. Includes HLS playlist/segment HTTP integration against a local synthetic upstream, retries, telemetry failure isolation, entity caps/cleanup and two tracker instances reading one shared-session snapshot.
- **PASS — isolated Redis integration:** 1 exact JUnit case using a temporary local Redis 8.12 container and a synthetic generated ACL; two tracker instances deduplicated one session and observed TTL cleanup. The no-volume test container was stopped and removed afterward.
- **PASS — Stream Service compile:** `:services:stream-service:compileJava`.
- **PASS — focused Python regressions:** 26 tests across `test_generate_streaming_redis_acl`, `test_streaming_monitoring_secret_validation` and `test_streaming_monitoring_dashboard`; all passed. No production credential was modified.
- **PASS — VMware application runtime integration (2026-12-17):** a modified Stream Service image, two replicas, synthetic PostgreSQL/Redis and HLS fixture ran under unique project `phase44c2b-playback-runtime-926932`. Runtime checks passed for Redis ACL startup, existing viewer quota admission/429 denial, authorized HLS, playlist-only behavior, tenant/camera session counts, shared-gauge deduplication, exact known-body byte totals, invalid/cross-tenant grant rejection, inactivity TTL, explicit revocation, telemetry Redis ACL failure without playback interruption, expired-session/entity cleanup, cardinality budget, two Prometheus OAuth scrape targets, Grafana datasource/home/dashboard API queries, and Grafana-executed dashboard PromQL. Sanitized evidence is `acceptance-evidence/phase44c2b-runtime-20261218/runtime-evidence.json`; project/network cleanup passed with no volume deletion or existing project changes.
- **PASS — Prometheus registry regression:** 4 tests in `PlaybackTelemetryEntityTest`, including a Prometheus registry test confirming stable label-key schemas for global and attributed counters. The test caught an actual runtime issue: Micrometer rejected entity samples when the same metric family first registered global samples without entity keys. Global samples now use the fixed `unattributed` tenant/camera values.
- **PASS — Redis ACL upgrade compatibility:** `prepare-phase426b-customer-env.py` renders the additive playback telemetry key/command rules alongside existing rate-limit and monitor-user rules using existing password values. Safe upgrade/rollback ordering is documented. No production Redis or application credentials were changed.
- **NOT RUN — production rollout:** no deployed operational Redis, Streaming application, External Gateway, Nginx or iMac resources were changed. Full production/customer-facing monitoring and durable billing acceptance remain separate.
- **NOT RUN — public edge accounting:** not part of this phase. `application_served_bytes_total` is not a public edge metric and is not billing evidence.

### Phase 4.4C.2C — public HTTP edge delivery traffic telemetry

The focused and runtime records below predate the integrated release candidate and are retained as historical evidence. They do not establish the state of this candidate. Final candidate verification is recorded after those historical entries.

- **Focused Python:** `scripts.tests.test_streaming_edge_delivery_collector` covers trusted UUID attribution, media categories, retries, range/partial body accounting, HEAD zero-body handling, unattributed errors, malformed input secrecy, entity cap, browser-header hiding and one final boundary per direct topology.
- **Focused Grafana regression:** `scripts.tests.test_streaming_monitoring_dashboard` verifies edge response-byte panels remain separate from Stream Service application-byte panels and use the edge metric family.
- **Focused Java:** `BroadcastPlaybackDeliveryTelemetryTest` verifies trusted response attribution is derived from persisted Broadcast tenant/camera even when request attribution headers are spoofed.
- **PASS — isolated VMware edge runtime:** Nginx, collector, Prometheus and Grafana validated known-size responses for two synthetic tenant/camera pairs, retries, exact partial range bytes, unattributed invalid requests, spoofed request metadata, hidden response headers, no duplicate internal-hop accounting, Grafana query execution and playback while the collector was stopped. Sanitized evidence is `acceptance-evidence/phase44c2c-runtime-20261218/runtime-evidence.json`.
- **PASS — isolated Stream Service runtime:** the modified service ran as two replicas with synthetic PostgreSQL/Redis and real playback grants; trusted tenant/camera response headers were checked while caller-supplied attribution headers were spoofed. The existing C.2B quota, telemetry-failure, application-byte and dashboard checks also passed.
- **PASS — static validation:** the 22 focused Python tests, 2 selected Stream Service Java tests, four relevant Ansible syntax checks, isolated Compose quiet validation and `git diff --check` passed. Syntax checks used localhost inventory, so Ansible reported unmatched remote host patterns while returning success.
- **HISTORICAL BLOCKED ATTEMPT — combined Stream Service → Camera Gateway → final Nginx runtime (2026-12-18):** initial Docker access check was blocked; this was resolved for the retained acceptance project in the targeted closeout below. Exact blocker `permission denied while trying to connect to the Docker API at unix:///var/run/docker.sock`; elevated execution request was interrupted. The prepared isolated harness was syntax-checked but not run. No full-chain, disconnect, collector-failure, Prometheus/Grafana runtime or sanitized runtime evidence was obtained. Focused Python tests were rerun: 22 PASS. Customer-ingress collector installation and External Gateway collection remain NOT RUN.

#### 2026-12-18 targeted closeout

- **PASS — original full-chain run plus targeted follow-up:** 30 checks passed before the disconnect assertion. The original assertion failed because its `body_bytes_sent > 65536` matcher excluded an already-written HTTP 200 event of 65,177 bytes. A later targeted RST disconnect returned 200, read 1,024 client bytes and recorded 91,801 of 4,194,304 response bytes. The successful attributed Nginx body-byte sum (353,950) exactly matched the Prometheus edge counter. Separately, playback remained HTTP 200 / 65,536 bytes while the project collector was stopped. After restart, collector `/healthz` returned 200, Docker health became healthy with a 10-second acceptance timeout, and Prometheus scrape target was UP. The 30 checks were not repeated. Evidence: `acceptance-evidence/phase44c2c-runtime-20261218/phase44c2c-full-chain.json`; details: `docs/observability/PHASE_4_4C_2C_ACCEPTANCE.md`.
- **PENDING — customer-ingress runtime integration:** collector installation, TLS ingress delivery accounting and scrape validation remain outstanding.
- **PENDING — public External Gateway runtime integration:** collector installation, public browser delivery accounting and scrape validation remain outstanding.

#### Integrated release candidate — 2026-12-18

- **PASS — Stream Service full regression:** 171 executions, 7 skipped, 0 failures/errors. `MediaMtxRuntimeCredentialFixtureTest` executed once in the full run against isolated PostgreSQL 16.13 and the real Camera Service ownership API using synthetic tenant/camera identities.
- **PASS — playback identity fixture correction:** `MediaMtxAuthHttpSecurityTest`, rerun after replacing legacy all-zero IDs with valid UUID v4 tenant/camera fixtures: 3 executions, 0 skipped, 0 failures/errors. `BroadcastPlaybackDeliveryTelemetryTest` covers missing persisted tenant attribution, trusted persisted attribution despite spoofed request headers, and successful playback without attribution headers.
- **PASS — Python deployment/release suite:** 107 tests, 0 failures/errors, including the edge collector and monitoring dashboard regressions.
- **PASS — Ansible and Compose:** `deploy-streaming.yml` syntax check and `docker compose -f docker-compose.demo.yml config -q`; the full-chain harness also validated its generated Compose configuration.
- **PASS — full-chain edge harness:** ran once from the integrated release worktree based on `895b538`; 40 checks passed against two Stream Service replicas and isolated synthetic dependencies. The final candidate image ID is `sha256:ae05fab88c36e0a727282a379e7d78f0d3135ca48d360265c2d81135fb9231b7`. Project-scoped container/network cleanup passed; no volume was deleted.
- **PENDING — customer ingress and External Gateway:** activation, collector installation and runtime acceptance remain out of this release. No operational iMac or public VPS was changed.

### Phase 4.4C.1 — MediaMTX Camera Telemetry (2026-12-18)

- **PASS — live metric inventory:** authenticated Prometheus queries on iMac confirmed `paths`, `paths_bytes_received` and `paths_bytes_sent` for one ready canonical path. A read-only database ownership check matched the path UUID components to one camera row and persisted tenant owner. Raw IDs and paths were not recorded.
- **PASS — provisioned dashboard:** Camera Telemetry loaded in Grafana through the existing Infrastructure file provider (`provisioned=true`); datasource health returned HTTP 200/OK. Camera-filtered availability, 5-minute `rate`, selected 15-minute `increase` and 1-day `increase` queries passed for RX and TX with one series per query.
- **PASS — lifecycle safety:** Ansible `camera-telemetry` copied only the monitoring helper and dashboard JSON. Application container IDs, restart counts, states and health matched before/after; MediaMTX remained with one ready path and two RTSP sessions. No application container was restarted or recreated.
- **UNSUPPORTED — per-camera readers:** `paths_readers` has no series and the live `rtsp_sessions` family has no path label. The dashboard does not fabricate reader counts.
- **NOT SUPPORTED — billable usage:** MediaMTX path byte counters are not physical-interface totals or customer billing evidence. Phase 4.4C.2 should add an authorized delivery-boundary accounting design, not infer invoices from MediaMTX egress.
- **PASS — focused checks:** 16 Python tests; Python compilation; dashboard JSON validation; Ansible syntax check; quiet Compose validation; `git diff --check`. Initial acceptance found and corrected a helper string-formatting defect; final live acceptance passed. No resource window was repeated.

### iMac18-2 operational monitoring deployment audit (2026-12-17)

- **PASS — read-only host audit:** SSH alias `imac-staging` resolved to iMac18-2 at `192.168.50.143`; observed Ubuntu 26.04.1 / kernel 7.0.0-44, x86_64, Intel i5-7400 / 4 CPUs, 15 GiB RAM, 10 GiB available, 4 GiB unused swap, 3.4 TiB available disk, Docker 29.10.1 / Compose 5.8.1 and cgroup v2. Physical `wlp2s0` is up; `enp3s0f0` is down. Do not reuse VMware interfaces/subnets.
- **PASS — Streaming preservation baseline:** all 13 `phase426b-imac18-2` containers were running and their configured health checks were healthy; Video Ingest Agent restart count was 4. Existing project networks are `172.29.64.0/20` (gateway `.1`) and media-auth `172.30.250.0/29`. Ports 9090, 9093, 3000 and 9100 were free; loopback Netdata owns 19999. App container IDs are recorded in `PHASE_4_4B_ACCEPTANCE.md`.
- **PASS — active video evidence:** private MediaMTX metrics returned 77 series, one active path, one RTSP session, 785,976,438 received bytes and 945,628,182 sent bytes. The production project config passed `docker compose ... config --quiet` with its existing protected env. No endpoint or config dump was printed.
- **BLOCKED — production monitoring validator:** the actual iMac merged env fails with exact missing variables `STREAMING_GRAFANA_ADMIN_PASSWORD_FILE`, `STREAMING_PRODUCTION_APP_GATEWAY_IP`, `STREAMING_PRODUCTION_CADVISOR_IMAGE`, and `STREAMING_PRODUCTION_GRAFANA_IMAGE`. Configured files under `/tmp/phase426b-customer-config-try3` are missing: Agent metrics token, Alertmanager config, Kafka/PostgreSQL/Keycloak-PostgreSQL/Redis monitor password files, Prometheus health password, Prometheus web config and monitoring OIDC client secret. No credentials were read, printed, regenerated or changed.
- **BLOCKED — immutable deployment source:** the running project uses manifest/source revision `3d307707b4165a5862102e20f9b8ae35e503f990`; its source tree has no `docker-compose.streaming.monitoring.yml`. No monitoring images were cached. The maintained full-release Ansible workflow also runs application service groups before the monitoring task, so it was not invoked to avoid app restart/recreation.
- **PASS — registry image preflight:** read-only `docker buildx imagetools inspect` verified all nine configured monitoring digests against their registries and linux/amd64 platform metadata. The official cAdvisor v0.61.1 GHCR index maps linux/amd64 to the pinned `sha256:9def5b7a...`; no layers were pulled. Full references and digests are recorded in the acceptance report.
- **PASS — unchanged operational state:** because deployment stopped at these admission gates, no image was pulled, no monitoring service or volume was created, and no application/Gateway/Agent container, credential, network or volume was changed. Full image pulls, dashboard APIs, metric scrape, app continuity after deploy and 600-second monitoring consumption are **NOT RUN**. Full Streaming integration acceptance remains **NOT PASSED**.


### Phase 4.4C.3D — Agent metrics in Camera Telemetry dashboard

- Updated the existing provisioned Camera Telemetry dashboard with FFmpeg resources, ingest lifecycle and recovery panels using metric names/types inspected in `agents/video-ingest-agent/src/metrics.rs`. The existing UUID camera selector now reads the `camera_id` label so Agent series remain selectable without a MediaMTX path sample. Existing MediaMTX, playback and edge panels are retained.
- Agent scrape remains internal at `video-ingest-agent:8098/metrics` with Bearer auth from `/run/secrets/streaming-agent-metrics-token`; no public endpoint or credential was added.
- **PASS — focused dashboard validation:** `python3 -m unittest scripts.tests.test_mediamtx_camera_telemetry_dashboard`, 7 tests passed. Checks metric mappings, counter functions, histogram quantile, no-data behavior, selector and authenticated scrape configuration.
- **NOT RUN — runtime acceptance:** no live Prometheus/Grafana query execution, scrape target validation or iMac dashboard deployment was performed.

### Phase 4.4C.3A-D — isolated VMware runtime acceptance attempt (2026-12-18)

- **PASS — image build:** built only `surveillance/video-ingest-agent:phase44c3-20261218`, image ID `sha256:a3e7e7c721eda2752a5842268d23f333540ae9e027f6993164ef9f0be8b2fab9`.
- **PASS — isolation/cleanup:** started unique projects `phase44c3-runtime-4bc558d91a`, `phase44c3-runtime-0b0e82aed4` and `phase44c3-runtime-06ba0235a9` with synthetic RTSP sources and project-local MediaMTX, Agent, Prometheus and Grafana. Each was removed using its exact project-scoped `docker compose down --remove-orphans`; no existing Docker project or volume was operated on.
- **PASS — Agent metrics authentication:** unauthenticated `/metrics` returned HTTP 401; authenticated request returned HTTP 200 in runtime runs.
- **FAIL — runtime harness metric-family assertion:** after posting two camera pipelines, the retained harness did not observe its complete expected metric-name set and stopped before later acceptance gates. The evidence contains sanitized diagnostics at `acceptance-evidence/phase44c3-runtime-06ba0235a9-20261218/`; the machine-readable summary is `acceptance-evidence/phase44c3-runtime-20261218/acceptance-summary.json`. A prior attempt failed on harness startup retry handling and was corrected; a subsequent attempt found an incorrect expected RSS metric name and was corrected, but the final observed set still failed.
- **PASS — focused checks:** Rust `cargo check --locked`, `cargo test --locked` (37 tests) and `cargo clippy --locked`; dashboard Python suite (8 tests), dashboard JSON parse and `git diff --check`.
- **NOT RUN:** resource value comparison with independent `/proc`; recovery/restart and explicit-stop runtime scenarios; stale metric cleanup runtime assertion; Prometheus target UP; Grafana datasource/dashboard APIs; query-by-query PromQL execution; runtime No data rendering; overhead baseline. No operational iMac action was taken.
- **Disposition:** runtime integration acceptance is **FAIL / INCOMPLETE**, not a Phase 4.4C.3 runtime PASS. No commit was prepared because the requested runtime acceptance did not pass.

#### Phase 4.4C.3E diagnostic follow-up

- **Confirmed root cause — harness fixture:** HTTP 202 was treated as successful pipeline creation, but `pipeline-state.json` showed both pipelines `FAILED`, `pid=null`, `outputUrl=null` and `lastError="RTSP output probe URL is not bound to the published resource"`. The fixture's `outputProbeUrl` omitted the synthetic reader username/password required by the existing Agent validator. FFmpeg was never spawned, so camera-scoped process/resource series correctly did not exist. No Agent defect or rebuild was indicated.
- **PASS — corrected minimum runtime gate:** with synthetic per-pipeline reader userinfo and polling through `RUNNING`, the existing image produced separate camera UUID series for process running, published output readiness, FFmpeg progress timestamp, CPU seconds/utilization, RSS and uptime. Both process states were RUNNING with PID and progress; published output gauges were 1. MediaMTX logs confirmed it read both UUID output paths. Unauthenticated/authenticated `/metrics` returned 401/200. Evidence and raw exposition: `acceptance-evidence/phase44c3-runtime-5705964937-20261218/`.
- **Assertion corrections:** process gauges are expected after spawn; progress after first FFmpeg progress; resource rows after sampling (CPU utilization after two samples); restart/exit rows only after failed starts/exits; recovery rows only after an outage, with histogram exposition suffixes `_bucket`, `_sum`, `_count`. A prior gate incorrectly inspected while pipelines were still STARTING and also required a MediaMTX metrics endpoint disabled by the minimal fixture; published paths are instead verified from MediaMTX's path-reader logs.
- **NOT RUN at this diagnostic gate:** recovery scenario, Prometheus/Grafana integration and overhead tests. Earlier phase-wide runtime status remains incomplete pending those separate scenarios; no operational iMac change occurred.

#### Phase 4.4C.3E remaining runtime acceptance — PASS (2026-12-18)

- **PASS — isolated runtime and cleanup:** full corrected harness project `phase44c3-runtime-59875aa25d` used two synthetic RTSP publishers, the existing Agent image, MediaMTX, Prometheus and Grafana. All containers and the project network were removed by project-scoped Compose cleanup. No operational iMac or unrelated project was modified.
- **PASS — independent process samples:** both camera CPU-seconds matched `/proc/<pid>/stat` CPU ticks within one tick; RSS bytes exactly matched resident pages × page size. Example samples: camera A CPU 0.06 s/RSS 52,015,104 bytes; camera B CPU 0.08 s/RSS 52,506,624 bytes. Agent container absolute usage with two active streams: 1.23% CPU, 39.54 MiB memory. Incremental telemetry overhead is **NOT MEASURED** because no equivalent baseline image/configuration exists.
- **PASS — outage and recovery:** stopping source A left camera B running, ready and progressing. Camera A restart counter advanced from 2 to 6 during the continuous outage and to 8 by recovery, while camera B's counter remained unchanged. Recovery stayed active through failed attempts, then returned to 0 only after output readiness; one recovery event was recorded with duration 76.444 seconds and ordered failure/recovery timestamps.
- **PASS — output-loss selection and cleanup:** Prometheus returned camera A's UUID during output loss while Agent series remained present and published readiness was 0. Restart/recovery metrics remained camera-attributed. Explicit DELETE removed camera A metric series; camera B continued running with its series intact.
- **PASS — protected monitoring:** unauthenticated Agent `/metrics` returned 401 and token-authenticated scrape returned 200. Prometheus Agent target was UP with the protected synthetic Bearer file. Grafana datasource and provisioned Camera Telemetry dashboard loaded; all 17 new panel queries executed. An unsupported query produced no numeric samples and the dashboard panels declare `No data` for absent values.
- **REUSED — cardinality:** focused Rust test `metrics::tests::camera_series_are_isolated_and_cardinality_overflow_is_fail_open` covers 256 tracked IDs and telemetry fail-open overflow; acceptance did not launch mass FFmpeg processes.
- **Evidence:** sanitized results and measurements are in `acceptance-evidence/phase44c3-runtime-59875aa25d-20261218/runtime-evidence.json`; the full summary is `acceptance-evidence/phase44c3-runtime-20261218/acceptance-summary.json`. No Agent rebuild was required. Earlier harness failures and their causes remain documented above as historical FAIL attempts, superseded by this passing gate.

### Phase 4.4C.2C — independent application metrics scraping follow-up (2026-12-18)

- The preceding Stream Service full-suite result was **171 executions: 164 passed, 7 skipped, 0 failed/errors**. The seven skips were opt-in integration cases whose dedicated database/Redis endpoints were not configured for that suite invocation: `StreamManagerOwnershipLockPostgresAcceptanceTest.onlyOneStreamManagerOwnsThePostgresSessionLockUntilRelease` (`STREAM_MANAGER_OWNERSHIP_PG_URL`); four `MediaCredentialPostgresAcceptanceTest` methods (`MEDIA_CREDENTIAL_PG_URL`); `MediaCredentialFlywayPostgresAcceptanceTest.flywayAppliesExistingStreamMigrationsThroughV6OnPostgres` (`MEDIA_CREDENTIAL_FLYWAY_PG_URL`); and `PlaybackDeliveryTrackerRedisAcceptanceTest.twoInstancesAtomicallyDeduplicateOneSessionAndExpireItByInactivity` (`STREAMING_TEST_REDIS_PORT`). These were skipped, not passed. The separate PHASE34E2 fixture did run against its isolated PostgreSQL and real Camera Service dependency.
- The prior candidate Python deployment/release suite contained 107 tests. A dirty main working tree reported 108 because it also included one unfinished customer-ingress accounting test; that test remains out of scope and is not copied into this release candidate. The count describes different source snapshots, not a regression. This task adds four focused application-scrape tests to the candidate; record the executed total and result below after running the selected suite.
- Application metrics scraping remains opt-in. Stream Service uses the existing OAuth2 client secret, Agent uses its existing Bearer token, and only Prometheus plus Stream Service, Agent, MediaMTX and Keycloak join the dedicated internal scrape network. No public External Gateway or customer-ingress accounting was added.
- **PASS — focused Python regression:** four application-scrape tests plus the Camera Telemetry dashboard, monitoring lifecycle and secret-validation suites; 32 tests, 0 failures/errors. This selected run covers retained infrastructure targets, OIDC/Bearer secret-file auth, internal network isolation, opt-in/fail-closed deployment wiring, rollback and dashboard queries.
- **PASS — static deployment validation:** monitoring Ansible syntax check, independent monitoring Compose `config -q`, Python bytecode compilation and `git diff --check`.
- **PASS — VMware full-chain playback on committed source `661840ad91f30c893a9407628f8e10f825c2168a`:** project `phase44c2c-full-chain-1739903`; Stream Service image `sha256:f07ffd59c864597f8760d5879b7f8982815cf7932f1c88f2a7fbe79e56248e6b`; two replicas, OAuth scrape UP, 40 checks passed. Actual public playback produced authorized sessions and matched 65,536-byte segment bodies to application byte counters. Grafana Camera Telemetry queries, tenant isolation, collector failure playback continuity and Redis telemetry fail-open passed. Customer-ingress and External Gateway were NOT RUN. The harness removed only its project resources; sanitized evidence is `/tmp/phase44c2c-full-chain-1739903/runtime-evidence.json`.
- **PASS — VMware Agent runtime on the same committed source:** project `phase44c3-runtime-bf6be7275e`; Agent `/metrics` returned 401 without credentials and 200 with its protected synthetic Bearer token; the Agent scrape was UP. Two real FFmpeg processes produced CPU/RSS samples matching `/proc`, readiness/progress metrics and a successful multi-attempt recovery. All 17 Agent Camera Telemetry Grafana query invocations passed. Evidence: `/tmp/phase44c2c-agent-runtime-661840a/runtime-evidence.json`.
- **PASS — candidate Prometheus config parser:** pinned Prometheus `promtool check config` accepted `prometheus-applications.yml` with synthetic credential files.
- **NOT RUN — combined independent target runtime:** Stream Service and Agent were accepted in separate isolated runtime projects. The new Ansible discovery/network-attachment lifecycle was not exercised against a single monitoring project with both targets UP simultaneously; no monitoring-only deployment or iMac change was performed. This combined gate remains outstanding. Monitoring unavailability was exercised as edge-collector/telemetry-Redis failure, not by stopping the independent Prometheus process.

### Phase 4.4C.4A.2 — combined VMware monitoring runtime acceptance (2026-12-18)

The preceding “NOT RUN — combined independent target runtime” records the state before this follow-up. The combined gate is now **PASS**; separate Stream Service, Agent, and the 111-test Python regression results were not repeated.

- **PASS — one independent Prometheus:** Stream Service OAuth and Rust Agent Bearer targets reported UP together; unauthenticated Agent metrics returned 401 and authenticated metrics returned 200.
- **PASS — playback and telemetry:** a real synthetic FFmpeg pipeline produced scraped resource metrics; authorized HLS returned the expected 65,536-byte segment and produced a Stream Service playback metric sample.
- **PASS — Grafana Camera Telemetry:** the dashboard and datasource were healthy; `Application-served HLS traffic` and `FFmpeg resident memory` queries each returned a data frame.
- **PASS — actual monitoring lifecycle:** the Ansible runtime deploy invoked the existing monitoring helper to attach the expected application containers. Ansible rollback restored the baseline Prometheus configuration and detached all application containers.
- **PASS — outage behavior:** HLS playback succeeded while Prometheus was stopped, and both targets returned UP after its restart.
- **PASS — safety and cleanup:** isolated project/network names and synthetic credentials were used; existing images were reused without builds or pulls; success cleanup removed only the two acceptance projects and networks, without deleting volumes. No iMac or public VPS was touched.
- **Evidence and runner:** [`PHASE_4_4C_4A_2_ACCEPTANCE.md`](observability/PHASE_4_4C_4A_2_ACCEPTANCE.md) and [`runtime-evidence.json`](../acceptance-evidence/phase44c4a2-runtime-c2c280bde4-20261218/runtime-evidence.json). The reproducible command is `python3 scripts/phase44c4a2-vmware-combined-acceptance.py`.
- **PASS — selected verification:** six focused application-scrape helper tests, Python bytecode compilation, Ansible syntax validation, and `git diff --check`. Broad regressions and the already-passed independent runtime acceptances were not repeated.

### Phase 4.4C.4D — isolated release acceptance (2026-12-19)

- **PASS — baseline recovery:** isolated project `phase44c4d-upg2-20261219`; Ansible recap `ok=88 changed=4 failed=0 skipped=44`; required readiness and live migration-history gates passed. Status records `v4.2.6-demo.1`, `knownGood=true`, `playbackSmoke=PASS`, verified migration state, and no pending journal.
- **PASS — PRIVATE HLS:** synthetic RTSP source read returned H.264. One-viewer loopback smoke completed 13 requests: 3 admission/renewals, 6 playlists, 3 segments, one release, zero failures. The smoke supplied a synthetic forwarded client address for the isolated trusted-proxy configuration.
- **PASS — candidate artifacts:** all bundle checksums passed; read-only Docker identity checks matched 10 application images and 6 third-party images to manifest IDs, source labels and registry digests. No image rebuild occurred.
- **BLOCKED — transition pair:** candidate `v3.8.0-local.8` is lower than baseline `v4.2.6-demo.1`; candidate `player-build-config.env` is absent and its manifest fingerprint differs from the baseline config. Upgrade, rollback, backup preparation and reapply were not run.
- **PASS — focused tests:** `test_interrupted_first_install_recovery_accepts_partial_target_status`, `test_interrupted_first_install_retry_without_known_good_prior_release_does_not_require_backup`, and `test_unified_manifest_verifies_ten_image_ids_and_artifact_checksums`; one execution each. Ansible syntax and smoke CLI checks also passed.
- **Evidence/report:** `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/baseline-recovery.json` and `docs/PHASE_4_4C_4D_RELEASE_ACCEPTANCE.md`.

### Phase 4.4C.4D.1 — release/rollback blockers (2026-12-19)

- **PASS — focused Python suites:** `test_deployment_operation.py` (19 tests, 0.005 s), `test_streaming_release_env.py` (6 tests, 0.382 s), and `test_streaming_release_image_bundle.py` (4 tests, 0.008 s). Total: 29 tests, all passed. The release tests cover private checksummed player-build config, offline bundle config matching, repository-digest aliases, and legacy artifacts.
- **PASS — SemVer order gate:** `test_release_transition.py` (13 tests, 0.005 s), including rejection of `v3.8.0-local.8` as an upgrade from `v4.2.6-demo.1`, numeric prerelease ordering, and explicit rollback handling. Total focused Python coverage: 42 tests, all passed.
- **PASS — static/release checks:** `bash -n` on the publisher and Kafka provisioning script; playback smoke `--help`; Ansible `--syntax-check` using `/tmp` for Ansible temporary files; `git diff --check`; and offline bundle checksum/source-bundle verification for `v3.8.0-local.8`.
- **BLOCKED — image-aware bundle verification:** `verify --images` could not find the candidate's exact image tag in the current Docker engine. The bundle was not loaded to avoid mutating local Docker tags. Earlier Phase 4.4C.4D evidence contains the candidate's full 10 application and 6 infrastructure image identity result.
- **PASS after test-fixture correction:** the first bundle unit run showed that appending a comment did not alter parsed configuration values; the test now changes a URL value, and the final four-test run passed. The initial Ansible syntax invocation could not write its default home temp directory; rerunning with `ANSIBLE_LOCAL_TEMP=/tmp/phase44c2c-ansible-tmp` passed.
- **NOT RUN:** building the ten `v4.4.0-demo.1` images, validating a new release manifest/bundle, upgrade/rollback rehearsal, database backup, deployment or public-host operations. No existing Docker resource or volume was changed.
- **Elapsed:** final verification batches completed in approximately 1.8 seconds wall time with independent checks parallelized; individual Python runtimes are listed above. Candidate release build and runtime cutover elapsed time is not applicable because they were not run.

### Phase 4.4C.4D.2 — VMware upgrade acceptance (2026-12-19)

- **PASS — application upgrade and data acceptance:** the supported Ansible transition from `v4.2.6-demo.1` to `v4.4.0-demo.1` completed through recovery of the same pending target journal. Final recovery recap: `ok=87 changed=5 failed=0 skipped=45`; release status is known-good, migration state verified, playback smoke PASS, and no journal pending. UUID/tenant relationships, Keycloak subject, role membership, encrypted credential usability, Flyway inventory and named persistent volumes were preserved. Authentication, own-tenant access, cross-tenant rejection, synthetic ingest/RTSP, private HLS, Kafka readiness/provisioning and Redis health passed.
- **PASS — backup:** encrypted logical archive validated in memory; 33 checksum entries passed. Kafka volume was retained; the logical archive does not include Kafka records or offsets.
- **PASS — final focused transition regression:** `python3 -m unittest discover -s scripts/phase38f2 -p 'test_release_transition.py'` (14 tests, 0.008 s). Coverage includes required checksumming of `player-build-config.env` and tamper rejection.
- **PASS — static verification:** Ansible syntax check and `git diff --check` passed after the deployment guard and local backup privilege fixes.
- **PARTIAL / NOT RUN — telemetry runtime:** target monitoring profile was not started because its protected secret-file ownership validator could not be satisfied under managed host filesystem permissions. Prometheus/Grafana, host/container metrics, MediaMTX camera traffic, Agent FFmpeg resource/lifecycle metrics, Stream Service playback metrics, edge metrics, dashboards and Prometheus-stop/playback/recovery acceptance remain NOT RUN. No ownership validation was bypassed and no monitoring container started.
- **NOT RUN:** rollback, second upgrade, broad regression, load/stress testing, iMac/public VPS operations. Rollback is explicitly NOT RUN. Image rebuild, volume deletion and Docker prune did not occur.
- **Elapsed:** target Ansible invocation 286 s; exact-journal recovery 241 s; 527 s aggregate Ansible operation time. Service downtime is NOT MEASURED because no continuous outage probe or usable lifecycle event interval was captured.
- **Evidence:** `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/pre-upgrade-state.json` and `post-upgrade-acceptance.json`; the acceptance report contains interpretation and limitations.
- **Disposition:** application upgrade/data/playback acceptance PASS; overall Phase 4.4C.4D.2 PARTIAL until independent monitoring gates are accepted.

#### Phase 4.4C.4D.3 — monitoring OAuth preflight (2026-12-19)

- **PASS — isolated Keycloak Admin API inspection:** `streaming-prometheus` query in realm `streaming` returned no client registration. No secret/token was printed; no production Keycloak was accessed.
- **FAIL / BLOCKED — application OAuth scrapes:** Prometheus lastError was `invalid_client` for Stream Service and Camera Gateway. Without the client, authentication configuration, service-account roles/scopes, token audience and secret matching cannot be validated.
- **Repository provisioning audit:** no existing repository mechanism provisions the monitoring client. The customer env generator emits a secret file but does not add a Keycloak client; the dev realm fixture and deployment playbook contain no such registration.
- **NOT RUN:** synchronization/rotation, application scrape recovery, playback metric acceptance, Grafana dashboard acceptance and Prometheus outage test. Client creation is outside scope because it modifies Keycloak clients.
- **Evidence:** `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/monitoring-oidc-client-check.json`.

#### Phase 4.4C.4D.3 — final VMware monitoring runtime (2026-12-19)

- **PASS — provisioner regression:** `python3 -m unittest scripts.tests.test_provision_streaming_prometheus_client` (2 focused tests, 0.000 s reported by unittest). Covers confidential client-credentials settings, disabled unused flows, required audience scope and audience value.
- **PASS — isolated Keycloak:** idempotent provisioner created the missing `streaming-prometheus` client using the existing dedicated monitoring secret, then a repeated invocation validated it without modification. Client-credentials token acquisition and `streaming-api` audience passed. Service account had no admin/client roles. Unauthenticated metrics requests were rejected; a protected business API returned 404 without tenant membership.
- **PASS — scrape/runtime:** Stream Service and Camera Gateway recovered to UP; Agent, PostgreSQL, Keycloak PostgreSQL, Kafka, Redis, MediaMTX, host and cAdvisor targets UP. FFmpeg CPU/RSS, positive per-path MediaMTX traffic, container and host metrics, playback served bytes and session gauges had samples.
- **PASS — Grafana and playback:** datasource health OK; four provisioned dashboards found. Authorized PRIVATE HLS playlist and segment passed with Prometheus running and during Prometheus-only outage; Prometheus returned healthy and Stream Service/Agent targets recovered.
- **PASS — preservation:** 15 application container IDs were unchanged; no application container restarted. No upgrade, image build, volume removal or production access occurred.
- **DEFERRED:** Alertmanager intentionally stopped. Edge-delivery host collector is not installed in the isolated local VMware topology; no collector work was included.
- **Evidence:** `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/monitoring-runtime-acceptance.json`.
# Phase 4.4C.4E.2 — production tooling preparation (2026-12-19)

- **PASS — focused Keycloak provisioner tests:** `python3 -m unittest scripts.tests.test_provision_streaming_prometheus_client`; 5 test methods/cases, 0 failures/errors/skips. Covers required client shape, audience scope, exact Docker Compose project acceptance, rejection of a mismatched project, and requiring explicit target parameters.
- **PASS — repository hygiene:** `git diff --check` passed for the provisioner, tests and deployment documentation changes.
- **NOT RUN — production Keycloak provisioning:** the `vmware-staging` SSH alias did not resolve from this controller; no production or VMware Keycloak was contacted by the provisioner.
- **NOT RUN — backup, service startup, image transfer, and deployment:** blocked on approved GPG recipient, backup/config prerequisites and operator response. No production containers, volumes, credentials or release artifacts were modified.
- **PASS — backup helper shell syntax:** `bash -n scripts/backup-streaming-production.sh`; local mode now records a missing Keycloak realm import JSON explicitly while retaining the authoritative Keycloak PostgreSQL dump and cold config archive. Non-local mode still fails closed when the realm import JSON is missing.
- **PASS — backup helper shell syntax:** `bash -n scripts/backup-streaming-production.sh`; the iMac now validates encrypted packet structure without a private key. Full GPG decrypt and archive integrity verification must run on the protected controller after transfer.

## Phase 4.4 production backup helper correction — 2026-12-19

- **PASS — Customer Ingress and disabled-DLT backup contract:** `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts.tests.test_backup_customer_ingress_contract`; 10 test methods/executions, 0 failures/errors/skips. The regression assertion confirms that disabling DLT replay does not require the absent audit journal and operator allowlist, while Customer Ingress certificate and route checks remain required.
- **PASS — offline image backup gates:** `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts.tests.test_backup_offline_images`; 4 test methods/executions, 0 failures/errors/skips. Covers manifest/mapping/image identity validation and production TLS/secret gates in offline mode.
- **Scope:** focused tests only; no full repository regression, Docker services, image builds or production data were used by these tests.

## Phase 4.4 production rollout and iMac monitoring acceptance — 2026-12-20

- **PASS — production upgrade finalization:** the supported lock-wrapped Ansible recovery tail verified the installed release manifest against the controller artifact, recorded `v4.4.0-demo.1` / `c5c0df8e72826c99ada6d8b1852a031e2f78f4e1` as known-good, confirmed all 13 application services running with no missing services, verified live Flyway histories, and removed the pending deployment journal. No backup or application upgrade was repeated during finalization.
- **PASS — application acceptance:** five users were preserved; Keycloak authentication and authorized PRIVATE HLS passed. The I-287 camera recovered after its RTSP publisher was started. The authorized HLS smoke completed 13 requests with zero failures, including playlists, segments and session release.
- **PASS — independent production monitoring:** Prometheus and Grafana healthy; authenticated Prometheus access and Grafana datasource passed. All eight targets (host, cAdvisor, Docker stats, MediaMTX, Prometheus, Stream Service, Camera Gateway and Rust Agent) were UP. Host CPU/memory/disk/network/swap and physical interface `wlp2s0` were sampled. Named Docker CPU/memory/network metrics identified all 13 application containers. All four dashboards were provisioned and queried.
- **PASS — camera and playback telemetry:** MediaMTX reported the active owned path with ingress and egress counters/rates. FFmpeg CPU/RSS, running state, uptime, progress, output, restarts and exit metrics were queried. Authorized-playback session series existed (zero active sessions at that telemetry instant); application-served bytes had positive series. Separate authorized HLS smoke passed.
- **KNOWN LIMITATION — cAdvisor rootfs:** cAdvisor service and scrape target were healthy, but Docker Engine 29.10.1's containerd snapshotter prevents its Docker rootfs factory from registering without the containerd socket. The socket remains unmounted; the separate restricted read-only Docker API stats exporter supplies the accepted per-container CPU, memory and network metrics.
- **PASS — preservation:** application container IDs remained unchanged during monitoring reconciliation. Existing Prometheus and Grafana volumes remain present with their original creation timestamps. No images were rebuilt, no rollback occurred, and public VPS configuration and Kafka/application volumes were untouched. Alertmanager and public edge accounting remain deferred.
- **PASS — focused verification:** `scripts.tests.test_streaming_monitoring_application_scrapes` and `scripts.tests.test_streaming_deploy_finalization`; 14 test executions, 0 failures/errors/skips. The Ansible deployment playbook syntax check and `git diff --check` passed. No full repository regression was run.
- **Evidence:** [`production-final-acceptance.json`](../acceptance-evidence/production-imac18-2-20261220/production-final-acceptance.json), [monitoring acceptance](../acceptance-evidence/production-imac18-2-20261220/monitoring-acceptance.json), [camera telemetry acceptance](../acceptance-evidence/production-imac18-2-20261220/camera-telemetry-acceptance.json), [final release status](../acceptance-evidence/production-imac18-2-20261220/final-release-status.json), and [monitoring volume metadata](../acceptance-evidence/production-imac18-2-20261220/monitoring-volumes.json).

## Phase 4.5B — safe repository consolidation (2026-12-20)

- **PASS — history and preservation:** `phase45-repository-consolidation` merges `phase44-production-rollout` (`f0cb906`) into the `main` history containing `a26379f` with a normal two-parent merge. The Phase 4.4 blocked readiness report remains historical and now links to the later production acceptance. C2C was not merged separately because it is already an ancestor of production.
- **PASS — focused Python checks:** 99 tests across the changed backup, monitoring, deployment, release, dashboard, collector, and lifecycle areas; 0 failures/errors/skips.
- **PASS — focused Stream Service checks:** three selected classes, 10 test cases, 0 failures/errors/skips; JUnit XML contained only the selected classes. The first attempt stopped before test execution on an inaccessible shared Gradle build-cache entry; the filtered run passed with `--no-build-cache`.
- **PASS — `git diff --check`;** source comparison found no integration-only production code changes. Four incomplete Customer Ingress/External Gateway local template edits were excluded. The single-host collector implementation was already present in the production branch.
- **NOT RUN:** full repository regression, production/customer edge runtime telemetry, Docker, deployment, image build, rollback, iMac/VPS operations.
- **Evidence and detailed file classification:** [`PHASE_4_5B_REPOSITORY_CONSOLIDATION.md`](PHASE_4_5B_REPOSITORY_CONSOLIDATION.md).

## Phase 4.6A — Camera Telemetry variables and production diagnosis (2026-12-20)

- **PASS — focused dashboard regression:** `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts.tests.test_mediamtx_camera_telemetry_dashboard`; 10 methods/executions, 0 failures/errors/skips. Checks Camera ID and Tenant ID ordering, Prometheus datasource UID, refresh, URL synchronization, safe default All/UUID regex behavior, variable independence, MediaMTX and Agent camera filtering without tenant labels, tenant-scoped edge panels and no-data semantics.
- **PASS — production read-only metadata:** all 8 Prometheus targets UP, datasource OK, one camera value from the Agent variable source, one ready MediaMTX path with owner mapping and RX/TX series. Tenant label source currently has no sample; no authorized playback or application-served bytes were present at that observation. Public edge traffic remains deferred.
- **Baseline mismatch explained:** all 13 application container IDs still match the stored baseline. Only `video-ingest-agent` restart count differs (baseline 0, current 4); it is running and healthy. Restart causes were not established and no container was restarted to restore the baseline.
- **Evidence:** [Phase 4.6A diagnosis](../acceptance-evidence/phase46a-production-camera-telemetry-diagnostics-20261220/diagnostics.json) and [observability report](observability/PHASE_4_6A_CAMERA_TELEMETRY.md). Record Grafana provisioning and authorized playback runtime results as a separate addendum after the targeted dashboard deployment and HLS smoke.
- **NOT RUN at this record:** full repository regression, application tests/builds, production authorized HLS playback, image builds, and any application/database/broker/cache/identity service operation.

### Phase 4.6A runtime follow-up — Grafana All mode (2026-12-20)

- **PASS — Grafana variable execution:** through Grafana's authenticated Prometheus datasource proxy, `camera_id` returned one UUID and `tenant_id` returned zero values. Installed provisioned variable metadata has datasource UID `prometheus`, dashboard-load refresh, URL synchronization, and selected All defaults. Both options are independent; no tenant value is inferred for Agent metrics.
- **PASS — Grafana All mode, active Camera/no HLS viewer:** MediaMTX availability, RX/TX bitrate and selected-range counters each returned one series. Agent CPU/RSS/uptime each returned one positive series. Authorized playback session gauge returned one zero-valued series; application-byte rate returned zero positive series; tenant edge bytes returned no series. Missing event telemetry remains No data.
- **PASS — concrete Camera selection:** the single camera option was selected internally without logging its UUID. Grafana-proxied MediaMTX readiness/RX/TX and Agent CPU/RSS/uptime queries each returned one positive series.
- **PASS — provisioning and acceptance:** the existing iMac-only Ansible `camera-telemetry` action installed only the dashboard and helper, without service restart/recreation, image rebuild, credential change or volume change. Final runtime acceptance passed. The first attempt failed on a helper assertion that required positive application-served bytes with no viewer; the focused acceptance gate was corrected to allow absent/zero playback and event telemetry while requiring live Agent process metrics and successful scrape queries.
- **NOT RUN — authorized HLS playback:** the existing protected OIDC smoke token was expired by about 9.5 hours. Refresh would rotate/write credential state and was not performed. A fresh authorized token is required to verify positive playback session and application-served byte telemetry.
- **PASS — focused source checks:** `scripts.tests.test_mediamtx_camera_telemetry_dashboard`, 12 methods/executions, 0 failures/errors/skips; `scripts.tests.test_streaming_monitoring_dashboard`, 12 methods/executions, 0 failures/errors/skips. Dashboard JSON parsing and `git diff --check` passed.
- **Evidence:** [`diagnostics.json`](../acceptance-evidence/phase46a-production-camera-telemetry-diagnostics-20261220/diagnostics.json) and [Phase 4.6A observability report](observability/PHASE_4_6A_CAMERA_TELEMETRY.md).

### Phase 4.6A.3 — Camera Telemetry correctness and refinement (2026-12-20)

- **PASS — focused dashboard regression:** `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts.tests.test_mediamtx_camera_telemetry_dashboard`; 16 test methods/executions, 0 failures/errors/skips. Covers path and process status mappings, distinct delivery versus authorized sessions, tracker-health gating, units, absence of informational thresholds, and compact non-overlapping panel layout.
- **PASS — JSON and static layout:** dashboard JSON parsed successfully; all 40 panels fit the 24-column grid, have no overlaps, and define no Grafana threshold blocks.
- **PASS — production proxy snapshot:** All-camera and concrete selected-camera availability each returned one Ready series after fixing the unclosed fallback expression. MediaMTX RX/TX bitrate and selected-range byte queries returned series; Agent CPU/RSS/uptime/progress/output readiness were present. Authorized sessions returned 1 and application-served HLS rate was positive. The guarded delivery-session expression returned no series while the telemetry failure counter increased by 20 over five minutes.
- **PASS — trusted tenant selection:** replaced the empty edge-delivery variable source with the DB-backed `streaming_playback_authorized_sessions` tenant label. Grafana reports the dashboard as provisioned; Prometheus proxy returned one tenant value and one session series when selected. This selector source does not supply edge panel data.
- **ROOT CAUSE — delivery session telemetry:** production Redis ACL metadata excludes the `streaming:playback:telemetry:v1:*` key namespace and lacks `HGETALL`, `HDEL`, and `DEL`; a read-only `HGETALL` returned `NOPERM`. The dashboard marks delivery sessions Unknown during tracker failures and never substitutes authorized playback counts. Redis ACL repair is a separate controlled operational change; no ACL or credentials were changed.
- **DEPLOYMENT SCOPE NOTE:** the final Ansible run was limited to dashboard copy and read-only acceptance. Two earlier broad action runs also rewrote the production monitoring acceptance baseline at `/opt/streaming-monitoring/state/camera-telemetry-baseline.json`; no service was restarted, and no baseline restoration was attempted. See the [sanitized provisioning summary](../acceptance-evidence/phase46a3-production-camera-telemetry-20261220/provisioning-summary.md).
- **NOT RUN:** controlled active-camera idle acceptance and tracker activity refresh/expiry cycle. The production proxy snapshot did show one authorized session and positive HLS-served bytes, but no fresh playback credential was available to run a controlled cycle and credential refresh is outside scope. No application or monitoring service restart, image build, volume change, or broad regression was run.
- **Evidence:** [`diagnostics.json`](../acceptance-evidence/phase46a3-production-camera-telemetry-20261220/diagnostics.json) and [Phase 4.6A observability report](observability/PHASE_4_6A_CAMERA_TELEMETRY.md).

### Phase 4.6A.4 — Playback delivery Redis ACL (2026-12-20)

- **PASS — focused ACL regression:** `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest scripts.tests.test_generate_streaming_redis_acl`; 8 test methods/executions, 0 failures/errors/skips. Covers generation, exact existing-ACL update, app hash and monitor principal preservation, namespace rejection, protected backup, container-bound ACL override, in-place inode preservation, idempotency, CLI argument order, and playbook ordering.
- **PASS — focused Java fail-open regression:** `:services:stream-service:test --tests 'com.coltrack.streamservice.controller.BroadcastPlaybackDeliveryTelemetryTest.playlistPollingDoesNotActivateDeliveryAndSuccessfulSegmentRetriesCountApplicationBytes'`; 1 exact test case, 0 failures/errors/skips. A synthetic tracker exception did not fail HLS segment delivery, and playlist polling alone did not activate delivery. JUnit XML is preserved under phase evidence. The first invocation could not clean pre-existing reports owned by `nobody`; rerunning the same method with a phase-local report output directory passed.
- **PASS — Ansible syntax:** `ANSIBLE_LOCAL_TEMP=acceptance-evidence/phase46a4-redis-acl-upgrade-20261220/ansible-local ansible-playbook --syntax-check -i deploy/ansible/inventory/phase426b-staging.example.yml deploy/ansible/deploy-streaming.yml`.
- **PASS — production ACL scope and persistence:** exact telemetry pattern and five tracker commands were added only to `default`; application hash, rate-limit commands and `streaming_metrics` are unchanged. The actual container-mounted host file was updated in place (inode preserved), mode remains `0444`, and its mode-0600 root-owned backup was verified. After the separately approved Redis-only restart, Redis was healthy and app-principal telemetry HGETALL returned allowed.
- **ROOT CAUSE — ACL source mismatch:** the release env referenced a 461-byte ACL already containing telemetry grants, but the Redis container mounted a separate 391-byte older file. The deploy playbook now inspects the mounted ACL path before reconciliation.
- **PASS — production playback and expiry:** manual browser acceptance reported 2 authorized sessions, 1 recent media delivery session and healthy playback telemetry. Grafana datasource proxy observed active gauge 1, authorized sessions 2 and positive segment byte rate; Redis tracker hash length was 1. At 81 seconds the gauge and hash length were 0; at 133 seconds they remained 0, segment byte rate was 0, authorized sessions were 1 and telemetry failures had not increased. No restart occurred during expiry verification.
- **PASS — Grafana datasource proxy:** datasource UID `prometheus` returned the active-delivery and authorized-session queries; telemetry failure increase was 0 over five minutes and no Redis ACL error matched Stream Service logs since restart.
- **BACKUP —** protected iMac copies are `/opt/smart-surveillance/streaming-v4.2.6-demo.1/config/redis-users.acl.pre-phase46a4-20261220` and `redis-users.acl.pre-apply-20261220`, both `root:root` mode 0600. Hash metadata only is recorded in [`diagnostics.json`](../acceptance-evidence/phase46a4-redis-acl-upgrade-20261220/diagnostics.json); neither backup is in Git.
- **PASS — expiry check performed without restart:** delivery state expired after inactivity; evidence timestamps, proxy values and Redis hash length are recorded in [`diagnostics.json`](../acceptance-evidence/phase46a4-redis-acl-upgrade-20261220/diagnostics.json). No application/monitoring service or volume was changed.
- **Evidence and plan:** [Phase 4.6A.4 Redis ACL report](observability/PHASE_4_6A_4_REDIS_ACL.md) and [`diagnostics.json`](../acceptance-evidence/phase46a4-redis-acl-upgrade-20261220/diagnostics.json).

### Customer Connectivity Phase A.2 — historical and intermediate records

The A.2 entries below are preserved in chronological order as historical evidence. Earlier statements that A.2 was blocked or incomplete, and earlier `NOT RUN` profile dispositions, describe the state at those points and are superseded by the final status in the last A.2 entry below. Their recorded results remain unchanged.

**Authoritative final status:** Phase A.2 is closed as a completed performance investigation, not as a successful performance qualification. The overall qualification result is **FAIL**; limitations are accepted for MVP development, and production release blockers remain. See the [final performance qualification report](customer-connectivity/PERFORMANCE_QUALIFICATION.md) and closeout commits `9812509` (disposition) and `9213118` (harness/regression tests).

### Customer Connectivity Phase A.2 — Performance and Stability Qualification (2026-12-21)

- **PASS — Customer VM read-only baseline:** SSH inspection of `192.168.13.135` returned 2 logical CPUs, 3,430,996 KiB total memory, 2,776,320 KiB available, and no Docker engine. No mutation was performed.
- **BLOCKED — isolated central runtime setup:** `192.168.13.128` rejected the available VMware SSH identity (`Permission denied (publickey,password)`). The local Docker socket was also inaccessible. No Compose project, container, publisher or viewer was started.
- **BLOCKED — SRT performance comparison:** the A.1.1 secure libavformat publisher has no qualified SRT passphrase channel; the previously tested CLI path exposed credentials. No insecure SRT measurement was attempted.
- **NOT RUN:** 1/1, 5/5 and 10/20 publisher/viewer profiles; 30-minute sustained and 60-minute stability runs; disconnect/recovery; actual HLS media delivery; CPU/RSS, bitrate/overhead, frame continuity, startup/recovery latency, socket/FD, memory-growth, traffic-cessation and capacity measurements.
- **NOT RUN — Phase A.3 network scope:** NAT/CGNAT, UDP-block, packet loss and traversal remain deferred; same-L2 A.1 evidence is not a traversal result.
- **Acceptance thresholds:** declared before any workload launch in `docs/customer-connectivity/PERFORMANCE_QUALIFICATION.md`. No runtime PASS or FAIL is inferred from historical single-stream samples.
- **Evidence:** [`environment-check.json`](../acceptance-evidence/customer-connectivity-phase-a2/environment-check.json). Phase A.2 remains blocked and is not accepted.

### Customer Connectivity Phase A.2 — Direct-host and operator harness follow-up (2026-12-21)

- **PASS — execution location:** VMware virtualization and shared PID/network/mount namespaces confirm the process is on the VMware-Ryzen VM; same-host SSH is unnecessary. Local bind probing is blocked by the current sandbox.
- **PASS — Customer VM read-only checks:** SSH from VMware-Ryzen to `.135` succeeded. FFmpeg is `8.0.1-3ubuntu2`; installed package versions are libavformat62/libavcodec62/libavutil60 `7:8.0.1-3ubuntu2`. The old A.1.1 `/tmp` binary is absent. No VM changes were made.
- **BLOCKED — current Docker identity:** socket is mode `0660`, owner/group `nobody:nogroup`, and unprivileged Docker API access returns permission denied. Socket permissions and sudoers were not changed.
- **PREPARED — operator runtime harness:** `acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py` builds and version-matches the A.1.1 secure publisher, runs isolated pinned MediaMTX 1.13.1 RTSPS/HLS profiles, samples resource and MediaMTX traffic counters, and cleans only its random Compose project, builder image and marker-owned Customer VM temp directory. The H.264 fixture is timestamped MPEG-TS; ffprobe records expected and actual codec, dimensions, timestamps/FPS, bitrate, keyframes and GOP before workload startup. `A2_DOCKER_PREFIX` accepts exactly `docker` or `sudo -n docker`; empty/malformed values are blocked before resource creation. Local fixture/prefix regression command: `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s acceptance-evidence/customer-connectivity-phase-a2 -p 'test_phase_a2_fixture.py' -v`. Exact operator command: `sudo -v && A2_DOCKER_PREFIX='sudo -n docker' python3 acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py`.
- **NOT RUN:** all A.2 load, HLS, recovery and 30/60-minute runtime measurements. The script has not been run because the current process cannot access Docker as the unprivileged user. No harness/runtime check is claimed PASS.
- **Evidence:** [`resume-environment-check.json`](../acceptance-evidence/customer-connectivity-phase-a2/resume-environment-check.json). Phase A.2 remains incomplete pending operator execution.

### Customer Connectivity Phase A.2 — fixture and command preflight correction (2026-12-21)

- **PASS — local fixture regression:** generated and probed the timestamped H.264 MPEG-TS fixture. Measured 640x360, 15/1 average and nominal frame rate, 180 frames, keyframes at 0/30/60/90/120/150, GOP intervals 30, maximum frame interval 0.066667 seconds, and 427.211 kbit/s H.264 payload. MPEG-TS aggregate bitrate was 475.264 kbit/s and is reported separately from the unchanged 360–440 kbit/s H.264 payload acceptance range.
- **PASS — local Docker prefix regression:** `docker` and `sudo -n docker` parse as documented; empty and malformed values are rejected before Docker access or resource creation. Direct CLI checks with empty and incomplete `sudo -n` values produced sanitized BLOCKED configuration evidence.
- **Root cause:** the prior raw Annex-B elementary stream had no timestamps. ffprobe decoded the expected dimensions and GOP but guessed `r_frame_rate=30/1` and `avg_frame_rate=25/1`, so the fixture's correct 15 fps was rejected. The harness now uses timestamped MPEG-TS and stores expected/measured fixture diagnostics before deciding acceptance. Runtime source-rate and overhead calculations use H.264 packet payload bytes, excluding TS framing overhead.
- **Evidence:** [`fixture-regression.json`](../acceptance-evidence/customer-connectivity-phase-a2/fixture-regression.json). Original failed operator result [`runtime-f7b3fd6bfc.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-f7b3fd6bfc.json) remains preserved. A.2 runtime profiles, HLS delivery, recovery and stability remain **NOT RUN**.

### Customer Connectivity Phase A.2 — harness runtime correction and bounded smoke mode (2026-12-21)

- **FIXED — missing `shlex` import:** `resource_sampler` quotes its inline remote Python program with `shlex.quote`; the import is now present.
- **PREPARED — bounded smoke mode:** `--smoke` starts one secure publisher, verifies its MediaMTX session, downloads authenticated HLS media and decodes frames for at most 35 seconds, then stops the publisher and runs isolated cleanup. Results use `SMOKE_*` and explicitly record performance qualification as **NOT RUN**.
- **Static review:** checked subprocess invocation and timeouts, SSH/SCP command construction and host key behavior, remote PID validation/termination, and cleanup failure recording. The previous cleanup removed the Customer VM temp directory without first terminating a publisher that had started but failed before session registration; cleanup now validates the per-run owner marker, terminates only PIDs whose executable matches the per-run binary path, and verifies removal. Ruff and Pyflakes are unavailable in this environment. A Python `symtable` global-reference scan across the helper, harness and test modules found and fixed an additional undefined `overhead_pass` reference; the repeated scan reports no undefined global references.
- **NOT RUN:** runtime smoke and full qualification require operator Docker access and were not executed here. `runtime-aa679ae202.json` is preserved.
- **Commands:** smoke: `sudo -v && A2_DOCKER_PREFIX='sudo -n docker' python3 acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py --smoke`; full acceptance: `sudo -v && A2_DOCKER_PREFIX='sudo -n docker' python3 acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py`.

### Customer Connectivity Phase A.2 — publisher shutdown diagnosis (2026-12-21)

- **Observed —** [`runtime-1e8a99f871.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-1e8a99f871.json) confirms that the smoke reached publisher setup and then reported `publisher session did not stop within 5 seconds`. It contains no PID signal result, process exit timing, RTSPS connection identity/state, HLS muxer state or media counter samples. It cannot establish whether the publisher stayed alive or whether a non-publisher RTSPS session made the old path-only check fail.
- **PASS — post-cleanup state only:** read-only SSH later found no process from this run and confirmed `/tmp/cc-a2-1e8a99f871` absent. This does not establish whether the publisher exited after the first SIGTERM or during the cleanup retry; [`runtime-1e8a99f871-postcleanup.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-1e8a99f871-postcleanup.json) records that limit.
- **Harness defect corrected —** the old predicate counted every RTSPS session for a path. MediaMTX exposes distinct `publish`, `read` and `idle` states; the harness now qualifies publisher removal only from `state=publish`, and associates the publisher's RTSPS TCP connection separately. The HTTP HLS viewer is not an RTSPS reader session; its HLS muxer is recorded through the separate HLS muxer API and is not counted as a publisher session.
- **Measurement corrected —** the five-second clock now starts before the SIGTERM request and covers publisher process exit, publisher-session removal, associated RTSPS connection closure and media-counter stabilization after the HLS viewer stops. Smoke evidence is atomically written after each stage, including segment count/bytes and decoded-frame results. The original 5-second threshold is unchanged.
- **Code review —** the secure publisher has no SIGTERM handler; a delivered SIGTERM therefore uses the process default termination action even if libavformat is blocked in read/write. Kernel process exit closes its TCP socket; MediaMTX state removal and traffic cessation are still independently observed and timed. Cleanup only targets the run-marker-owned binary and is not treated as a smoke PASS.
- **PASS — local regressions:** 8 Phase A.2 tests cover fixture/prefix parsing, publish/read/idle filtering, mocked smoke evidence preservation after a later shutdown failure, shell syntax for remote cleanup, and syntax for the remote signal/process probes. Python AST/symtable scans and `git diff --check` also pass.
- **NOT RUN —** corrected operator smoke. Do not start full performance qualification until the smoke result is `SMOKE_PASS`. Existing failure evidence is preserved.

### Customer Connectivity Phase A.2 — HLS smoke diagnosis (2026-12-21)

- **Root cause —** the HLS viewer treated `/index.m3u8` as a media playlist and required `#EXT-X-MEDIA-SEQUENCE` immediately. MediaMTX's HLS index is a multivariant/master playlist that references a media playlist (commonly `stream.m3u8`); the old parser therefore re-counted each valid master response as `media sequence missing`, never requested a media segment and reported 13 fetch errors with zero downloaded segments. The prior runtime did not record HTTP status codes, so it cannot establish whether those requests were HTTP 200 or an HTTP error; the new smoke records sanitized status counts and categories.
- **Metric contradiction fixed —** `first_decoded_frame_seconds` used current monotonic time when `first_frame_at` was absent. Thus 6.122 seconds was the elapsed probe time at report creation, not a decoded frame. It now records `null`/`NOT OBSERVED` until FFmpeg reports a frame.
- **HLS handling corrected —** master playlist variants are resolved against the final response URL, then media segment and initialization URIs against the final media-playlist URL. Every request independently supplies the same synthetic viewer Basic Authorization; a cookie jar preserves same-origin HLS cookies. `EXT-X-MAP` is supported and fed before fragments, LL-HLS partials are observed while the harness waits for complete segments, and FFmpeg detects the media container instead of assuming MPEG-TS at the pipe. The pinned smoke still configures MPEG-TS. New evidence separates HTTP status counts, successful request outcomes and sanitized failure categories for playlist, segment and init-segment requests; it never stores URLs or credentials.
- **Shutdown behavior —** once secure publisher startup succeeds, the smoke records HLS failure and continues viewer teardown and publisher shutdown checks. The overall smoke remains FAIL if any required HLS or shutdown check fails.
- **PASS — local regressions —** 9 fixture/smoke tests and 4 mock HTTP HLS tests passed. The mock server test downloaded and decoded a synthetic TS segment through authenticated master and media playlists, checked relative URI resolution and HTTP 200 status reporting, tested HTTP 401 categorization, init-map/LL-HLS parsing and first-frame latency semantics. The smoke orchestration test verifies shutdown is attempted after HLS failure. Python compilation and `git diff --check` passed; Ruff is not installed.
- **NOT RUN —** corrected operator smoke and full performance qualification. Preserve [`runtime-7ab92b8e84.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-7ab92b8e84.json); do not start full qualification until a corrected smoke passes.

### Customer Connectivity Phase A.2 — direct-host runtime resume (2026-12-21)

- **PASS — smoke:** [`runtime-c4b4f4a17d.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-c4b4f4a17d.json) is `SMOKE_PASS`. One secure publisher delivered 4 HLS segments (419,616 bytes) and decoded frames; first decoded frame was 4.076 seconds. Publisher/session/TCP shutdown, traffic cessation, PID-namespace sampler preflight and run-owned cleanup passed. Performance qualification remains NOT RUN for this smoke.
- **PASS — local regressions:** 17 fixture/harness tests passed, including central live source setup, MediaMTX metric label parsing, HLS media-sequence reset handling and supervisor-controlled termination. Four authenticated HLS unit tests passed. Python compilation and `git diff --check` passed.
- **PASS — A2-S1 data completeness:** [`runtime-72a3f25622.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-72a3f25622.json) recorded 610 Edge samples and 575 MediaMTX samples, measured H.264 input at 404.577 kbit/s, RTSPS overhead at 7.65%, no HLS sequence gaps, startup p95 4.096 seconds and recovery p95 21.198 seconds. The 5 planned MediaMTX HLS sequence resets were detected and playback resumed. The continuity ratio was 1.023 after excluding 36.745 seconds of measured planned reconnect time.
- **FAIL — A2-S1 acceptance:** one HLS media segment returned HTTP 404; recovery p95 exceeded the 10-second threshold; Customer VM CPU p95 was 100%, above the 85% aggregate threshold. The profile is FAIL. Customer publisher FD stability is NOT RUN because the accepted publisher deliberately disables dumpability, preventing `/proc/<pid>/fd` access. The complete resource gate is therefore NOT RUN. Profile-owned Compose, builder image, Customer VM and local temp cleanup passed.
- **NOT RUN —** A2-S5, A2-S10 (30-minute) and A2-STABILITY (60-minute) remain to be measured in a fresh full run. Capacity estimate is NOT RUN. SRT remains BLOCKED for lack of a previously qualified secure SRT publisher; Phase A.3 network cases remain deferred.
- **Historical/interrupted runs:** previous `runtime-d6237503e6.json`, `runtime-f8403631c4.json`, and `runtime-2ab4f88dc2.json` are preserved. Each records why that attempt ended; run-owned cleanup passed. Their measurements are not combined with the profile-validation result.

### Customer Connectivity Phase A.2 — complete direct-host qualification (2026-12-22)

- **PASS — execution environment:** execution ran directly on VMware-Ryzen. Docker was invoked without sudo. No SSH connection was made to the local `.128` host; read-only checks used SSH only to Customer VM `.135`. No production deployment, sudoers, Docker socket permissions, or Surveillance data/resources were modified.
- **PASS — latest smoke:** [`runtime-4cf92ea190.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-4cf92ea190.json) is `SMOKE_PASS`. Authenticated HLS delivery decoded 23 frames with 0 fetch/decode/input errors; first frame 4.083 s. Shutdown/session/TCP removal, traffic cessation, sampler preflight and run-owned cleanup passed.
- **PASS — harness regression:** `test_phase_a2_fixture.py` executed 18 test methods/cases after the latest harness change; all 18 passed. The suite includes supervisor graceful/forced termination and HLS sequence-reset handling. Python compilation passed. Assertion count is not reported by unittest. The four `test_phase_a2_hls.py` tests had a prior PASS and were not repeated because HLS parsing/decoding code was unchanged by the final supervisor/evidence changes.
- **FAIL — A2-S1:** [`runtime-ce51c007cf.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-ce51c007cf.json) measured 600 s, 1.01007 minimum frame ratio, 0 segment/decode errors, startup p95 4.090 s, recovery p95 5.926 s and input 404.924 kbit/s. Measured Customer VM CPU p95 was 100% against the 85% threshold. Full resource gate status is NOT RUN because publisher FD counts are inaccessible in the secure non-dumpable process.
- **FAIL — A2-S5:** same runtime measured 600 s and 3 failed HLS media-segment requests (HTTP 404); frame ratio 1.00436 and recovery p95 4.132 s. VM CPU p95 was 100%; complete resource gate is NOT RUN for unavailable publisher FD counts.
- **FAIL — A2-S10:** [`runtime-8c7f75263e.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-8c7f75263e.json) completed 1800 s and all 50 planned reconnects. It measured 20 failed HLS media-segment requests, maximum timestamp gap 2.133 s, frame ratio 1.00160, startup p95 4.137 s and recovery p95 4.589 s. Input bitrate, RTSPS overhead, session and traffic checks passed. VM CPU p95 was 100%; complete resource gate is NOT RUN for unavailable publisher FD counts.
- **FAIL — A2-STABILITY:** [`runtime-d18ece69cd.json`](../acceptance-evidence/customer-connectivity-phase-a2/runtime-d18ece69cd.json) completed 3600 s with 20 viewers, 0 segment/decode errors and 0 sequence gaps. Maximum timestamp gap was 2.400 s; frame ratio was 0.99902 and startup p95 4.169 s. VM CPU p95 was 100%; complete resource gate is NOT RUN for unavailable publisher FD counts. Bitrate, overhead, session, startup and traffic cessation checks passed.
- **PASS — cleanup:** all four completed runtime evidence files record PASS for the run-owned Compose project, builder image, Customer VM temporary directory and local temporary directory.
- **FAIL — overall A.2:** all workload windows completed, but HLS continuity failed in A2-S5/A2-S10/A2-STABILITY and measured VM CPU p95 exceeded its threshold in the 1-, 5- and 10-camera profiles. Capacity estimate is NOT RUN because no 10-camera profile met every delivery/resource threshold. Secure SRT comparison is BLOCKED; A.3 NAT/CGNAT/UDP-block/loss cases remain deferred.

### Customer Connectivity Phase A.3 — initial access attempt (2026-12-23; superseded)

- **BLOCKED — VMware-Ryzen access:** in-sandbox SSH to `192.168.13.128` was blocked by the socket policy. An elevated SSH attempt reached port 22 but the server rejected authentication with `Permission denied (publickey,password)`. Configured identities were unreadable in the current runtime. Read-only local `ip` inspection was denied by netlink sandbox policy.
- **NOT RUN — topology/NAT:** no current route/interface inspection, test namespace/NAT setup, MediaMTX endpoint capture or source-address translation evidence. Historical `.135/24` to `.128` same-L2 evidence bypasses the gateway; historical HTTPS egress NAT is not media NAT evidence.
- **NOT RUN — functional:** no secure publisher, isolated MediaMTX, HLS viewer, decode, interruption/recovery, or termination/cleanup workload ran. No customer-side port forwarding was configured.
- **REUSED — security prerequisites only:** A.1/A.1.1 trusted CA/server identity and invalid-identity results, invalid publisher/path denial, and A.1.2 revoke/reconnect/fencing results remain historical evidence for unchanged components. No A.3 runtime security checks are claimed.
- **NOT RUN — secret scan:** no A.3 process/environment/log scan ran; no credential-bearing command was issued. A.1.1's secure libavformat evidence remains historical and was not repeated.
- **OUT OF SCOPE / NOT RUN:** SRT, UDP packet loss, long stability, performance optimization, capacity estimate and real ISP CGNAT.
- **Cleanup:** no test resources were created, so no teardown was needed. No SSH was made to `.135`; no deployed service, firewall, SSH configuration, Docker permission or VMware network was changed.
- **Evidence:** [`runtime-access-blocked.json`](../acceptance-evidence/customer-connectivity-phase-a3/runtime-access-blocked.json). This is the preserved initial checkpoint; the later resumed run below supersedes its phase disposition.

### Customer Connectivity Phase A.3 — resumed controlled NAT qualification (2026-12-23)

- **PASS — topology and access:** local process ran on VMware-Ryzen (`192.168.13.128/24`, `192.168.50.39/24`). SSH verified Customer VM `.135/24` and iMac host `iMac18-2`, which owns `.161/24`. Customer route to `.161` used VMware NAT gateway `.2`.
- **PASS — receiver-side NAT evidence:** a header-only SYN capture on iMac interface `enp3s0f0` for the dedicated RTSPS test port observed source `192.168.50.238`; original Customer VM `.135` was absent. No payload capture was stored.
- **PASS — isolated media path:** MediaMTX 1.13.1 ran as Compose project `cc-a3-bb68f0e031` on dedicated ports `.161:18554` RTSPS/TCP and `.161:18888` HLS. API was bound only to iMac loopback. A.1.1 publisher binary SHA-256 `ad0cbf0dca641adcb2275a46db374493c1633f54093ee0090843de964e89e567` matched Customer VM FFmpeg/libav 8.0.1 package versions.
- **PASS — functional:** secure outbound RTSPS/TCP publish succeeded without Customer-side listener/forwarding. Authenticated HLS returned five HTTP 200 responses and decoded 60 H.264 frames at 640×360, 15 fps. Publisher stream-copy preserved H.264. Restarting only the isolated MediaMTX/source caused the old transport to end; a fresh publisher and HLS decode recovered.
- **PASS — security:** correct CA/IP identity accepted; wrong CA and mismatched identity rejected; invalid publisher secret denied; cross-tenant publish and HLS reads denied; revoked publisher credential could not reconnect. Publisher credentials were supplied only by stdin under `env -i`; exact secret scans found zero matches in active process arguments, logs, captured output and evidence. The non-dumpable publisher's process-environment scan is reused from A.1.1.
- **PASS — cleanup:** publisher exited after SIGTERM and its MediaMTX publish session disappeared. Compose project, test listeners and run-owned directories were removed. All 24 pre-existing iMac container IDs matched before/after; no other deployment was touched.
- **PASS — harness/static checks:** the final runner reported 21 acceptance checks: 21 PASS, 0 FAIL, 0 BLOCKED, 0 NOT RUN. Python syntax, sanitized JSON parsing and `git diff --check` passed. Three preliminary runner executions reported a false FAIL because their session check omitted the ready `rtspsSession` path-source fallback; diagnostics confirmed the target path and two Customer-to-iMac TCP connections. The A.1.1-compatible fallback corrected the harness; these preliminary detection failures are superseded by the final PASS and do not indicate a media or product failure.
- **NOT RUN / OUT OF SCOPE:** real ISP CGNAT, SRT, packet loss, long stability, A.2 benchmarks, optimization and capacity estimation. No A.2 benchmark was repeated.
- **Disposition:** Phase A.3 PASS/CLOSED for controlled laboratory NAT. Recommend proceeding to MVP implementation with RTSPS/TCP primary; retain the separately recorded A.2 performance limitations and production security gates.
- **Evidence:** [`runtime-qualified.json`](../acceptance-evidence/customer-connectivity-phase-a3/runtime-qualified.json); harness and authenticated HLS probe are in the same directory.

### Agent Manager service foundation — focused checks (2026-12-23)

- **PASS — service foundation tests:** `:services:agent-manager-service:test --tests 'com.coltrack.agentmanager.service.AgentManagerServiceTest'` executed 6 test methods, 0 skipped, 0 failures. Coverage includes Flyway migration execution in H2 PostgreSQL mode, digest-only enrollment persistence, expired/reused/invalid enrollment, invalid Ed25519 proof, concurrent single-winner redemption, tenant-scoped reads, persisted camera ownership checks, desired-state generation, disable/revoke and stale session epoch rejection.
- **PASS — management API authorization:** `:services:agent-manager-service:test --tests 'com.coltrack.agentmanager.api.AgentManagerControllerTest'` executed 2 methods, 0 skipped, 0 failures. Denied permission never reaches the service; reads use the tenant context returned by membership authorization.
- **PASS — shared tenant role matrix:** `:common:common-security:test --tests 'com.coltrack.identity.security.TenantPermissionsTest'` executed 2 methods, 0 skipped, 0 failures. Owner/Admin can manage agents, Owner/Admin/Operator can read agent state, Viewer cannot access agent APIs.
- **PASS — workload JWT contract:** `:common:common-security:test --tests 'com.coltrack.identity.security.TenantWorkloadJwtTest'` executed 4 methods, 0 skipped, 0 failures. Both the existing Stream Service and new Agent Manager scoped ownership issuers validate; tenant workload tokens do not pass ownership scope validation.
- **PASS — service artifact:** `:services:agent-manager-service:bootJar` completed successfully. Gradle ran with no parallel tasks and one worker.
- **FAIL — Camera Service WebMvc security regression scope:** `:services:camera-service:test --tests 'com.coltrack.cameraservice.security.CameraInternalWorkloadSecurityTest'` executed 3 methods, 0 skipped, 2 failures. The signed tenant connection and ownership requests, including an isolated request signed by the new Agent Manager issuer, resolved as 404 `NoResourceFoundException` in this WebMvc slice. The common workload decoder contract passed separately, but this slice did not prove the Camera HTTP route. The Camera WebMvc harness/route result remains unresolved and must be fixed before claiming the Camera HTTP integration gate. Historical November PASS entries above are retained as historical evidence.
- **BLOCKED — PostgreSQL Testcontainers:** Docker API access returned permission denied for `/var/run/docker.sock`; no socket permission or Docker configuration was changed. The migration and JDBC tests ran against H2 in PostgreSQL compatibility mode. A real PostgreSQL migration/integration run remains NOT RUN.
- **NOT RUN:** full repository regression, broader Camera Service suite, live service deployment, mTLS enrollment/heartbeat/WebSocket integration, PostgreSQL Testcontainers, Stream Service media-grant integration and load/performance tests. No production or staging resource was started or modified.

### Agent Manager secure control plane — focused validation (2026-12-23)

- **PASS — PostgreSQL migration and service/security integration:** `:services:agent-manager-service:test --tests 'com.coltrack.agentmanager.service.AgentManagerServiceTest'` executed 16 test methods, 0 skipped, 0 failures against PostgreSQL 16 Testcontainers. Each setup applied Flyway migrations V1–V3 to PostgreSQL. Assertions cover digest-only enrollment, certificate issuance/chain/identity, invalid and expired enrollment, concurrent one-time redemption, tenant isolation, Camera ownership, assignment and generation, disabled/revoked identity, renewal/rotation/revocation, certificate-key mismatch, handshake admission/rejection, heartbeat timeout epoch fencing, concurrent sessions, durable outbox reconnect/replay, state recovery after service-object restart, database constraints/rollback and runtime-role grants.
- **PASS — WebSocket protocol unit scope:** `:services:agent-manager-service:test --tests 'com.coltrack.agentmanager.control.AgentControlWebSocketHandlerTest'` executed 2 methods, 0 skipped, 0 failures. Verified session/desired-state/command delivery, heartbeat acknowledgement, and stale epoch rejection. An initial harness-only run failed because its standalone Jackson mapper lacked Java time modules; the fixture was corrected to use the application modules and the final scoped run passed.
- **PASS — management API authorization:** `:services:agent-manager-service:test --tests 'com.coltrack.agentmanager.api.AgentManagerControllerTest'` executed 2 methods, 0 skipped, 0 failures. Permission denial blocks service access and tenant reads use the authorized membership context.
- **PASS — Camera ownership route/security:** `:services:camera-service:test --tests 'com.coltrack.cameraservice.security.CameraInternalWorkloadSecurityTest'` has a successful 3-method report, 0 skipped, 0 failures. Explicit controller import fixed the WebMvc slice 404; the test resolves the existing ownership endpoint and verifies scoped Agent Manager workload authorization. The final invocation was `UP-TO-DATE` against the earlier successful test report.
- **PASS — service artifact:** `:services:agent-manager-service:bootJar` completed successfully with one worker and no parallel task execution.
- **NOT RUN:** full repository regression, other Camera Service suites, deployed TLS/mTLS interoperability, proxy source-IP behavior, production PKI secret lifecycle, Stream Service media capability integration, Rust agent interoperability, live deployment and performance/load tests. No production or staging resources were modified.
- **Current disposition:** the foundation 2026-12-23 entries above are historical snapshots and are superseded for current control-plane status by this section. Production onboarding remains gated on the listed deployment/integration work; this does not change Phase A acceptance.

### Stream Service customer-edge media grants and reconciliation — focused validation (2026-12-23)

- **PASS — PostgreSQL persistence/migration and grant fencing:** `:services:stream-service:test` filtered to `AgentMediaCredentialPostgresTest`, `MediaCredentialServiceTest`, `AgentMediaReconcilerTest`, `MediaMtxAuthControllerTest`, `AgentMediaCapabilityControllerTest`, `MediaMtxAuthHttpSecurityTest`, `StreamingResourceSecurityConfigurationTest` and `BroadcastPlaybackHttpIsolationTest`. XML reports contain exactly those 8 classes: 47 executions, 0 skipped, 0 failures/errors. `AgentMediaCredentialPostgresTest` used PostgreSQL 16 Testcontainers and actual Flyway V1–V7; its 3 executions cover edge binding/90-second lease, publish-only grant and renewal/revocation/stale epoch, duplicate publisher fencing and concurrent issuance.
- **PASS — Manager control contracts and assignment lifecycle:** `:services:agent-manager-service:test` filtered to `AgentManagerServiceTest`, `AgentControlWebSocketHandlerTest`, `AgentControlMediaCapabilityTest` and `AgentManagerControllerTest`. XML reports contain exactly those 4 classes: 24 executions, 0 skipped, 0 failures/errors. The service test used PostgreSQL 16 Testcontainers and verifies live assignment/session epoch checks; protocol tests cover capability payload/fencing and unassignment revocation.
- **PASS — shared service JWT:** `:common:common-security:test --tests 'com.coltrack.identity.security.TenantWorkloadJwtTest'` report contains 5 executions, 0 skipped, 0 failures/errors. Gradle reported the latest exact invocation UP-TO-DATE against that report.
- **PASS — artifacts/static config:** Stream Service and Agent Manager `bootJar` tasks each succeeded in separate one-worker Gradle invocations. `docker compose -f docker-compose.streaming.yml config --no-interpolate -q` and `git diff --check` succeeded.
- **PASS — bounded MediaMTX runtime:** isolated pinned MediaMTX 1.13.1 accepted a synthetic RTSP publisher; the private Control API resolved its connection UUID to the exact session UUID, kicked that exact session (HTTP 200), and subsequent lookup returned 404. The initial isolated network could not bind host-loopback ports, so the dedicated test container/network were recreated with loopback-only published ports; no maintained service was touched. Test publisher exited. The temporary container/network still requires cleanup approval (see current task report; auto-review rejected its removal because Docker-resource deletion is restricted by repository instructions).
- **Migration:** new Flyway V7 `agent_media_grant_fencing` adds nullable binding/observation columns to the existing `media_credentials` table with all-or-none PUBLISH edge constraints, plus `media_credential_sessions` and one-live-publisher uniqueness. No H2 substitute was used for D.3 PostgreSQL acceptance.
- **NOT RUN:** full repository regression, production/staging deployment, real Agent/Rust interoperability, end-to-end live three-service outage timing, and unrelated historical NOT RUN scopes. Hosted playback authorization regression was selected and passed; no NAT/performance benchmark was repeated.

### Customer Edge Agent Rust MVP — focused validation (2026-12-24)

- **PASS — formatting/lint:** in `agents/customer-edge-agent`, `cargo fmt --check` and `cargo clippy --all-targets --offline --locked` completed with no warnings.
- **PASS — Rust tests:** `cargo test --offline --locked` executed 17 tests, 0 failed/ignored. Tests cover URL/config rejection, credential redaction, local key generation and enrollment proof, certificate SPKI binding/mismatch, exact Java protocol JSON fixtures, stale assignment fencing/tombstones, persisted duplicate-command journal, lease timestamp parsing, publisher failure redaction and child shutdown/reaping, and renewed-certificate persistence mode.
- **PASS — Agent Manager Java contract scope:** `:services:agent-manager-service:test --tests 'com.coltrack.agentmanager.control.AgentControlWebSocketHandlerTest'` executed 3 tests, 0 skipped/failures/errors. Rust wire fixtures and Java handler tests passed independently. No live Rust-to-Java TLS/WebSocket session was established.
- **PASS — Rust release artifact:** `cargo build --release --offline --locked` produced `agents/customer-edge-agent/target/release/customer-edge-agent`.
- **NOT RUN — live interoperability and publication:** no live mTLS/WebSocket session against Agent Manager, systemd encrypted credential round trip, or MediaMTX publication was run. Building the native libavformat publisher was attempted and blocked because this host lacks libavformat/libavcodec/libavutil development pkg-config files and headers. The application deliberately has no FFmpeg CLI fallback.
- **Known integration limitation:** Agent Manager currently drains durable command outbox on session establishment/reconnect and has no live command push or snapshot-poll contract. A new START command may therefore wait for reconnect. Stream Service still fences old grants and enforces leases server side; this affects prompt start availability and should be resolved before production rollout.
- **BLOCKED — native media helper build:** `./build-secure-publisher.sh /tmp/libav-helper-check` could not compile the included libavformat component because this host lacks `libavformat.pc`, `libavcodec.pc`, `libavutil.pc` and `libavcodec/avcodec.h`. No FFmpeg CLI fallback was used. The H.264 guard and RTSPS callback are therefore source-reviewed but not locally compiled/runtime-tested in this checkpoint.
- **NOT RUN — live enrollment/systemd credential encryption:** this host runs as UID 1000 and has no readable systemd host credential key. Existing A.1.2 credential-storage qualification remains historical evidence; it does not validate this new enrollment command on this host.
- **NOT RUN — production protocol/runtime:** no running Agent Manager with deployment CA/TLS configuration was available for a live mTLS interoperability test. The current Manager WebSocket does not push new durable outbox work while a session is already open; desired state is refreshed at reconnect, and the server-side generation fence remains the security boundary. A start notification mechanism is a release blocker.
- **NOT RUN:** full workspace Cargo regression, install/upgrade packaging, actual camera source, live MediaMTX publication, performance/NAT tests, SRT, discovery/ONVIF, and frontend. No Phase A test was repeated.
