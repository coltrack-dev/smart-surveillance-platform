# Phase 3.4 Acceptance Criteria

Phase 3.4A–D, E.1–E.5 and F.1–F.4: PASS / CLOSED for documented mandatory scope. MEDIA-E-01—13 has passing mandatory evidence. Phase 3.4 is CLOSED for documented mandatory criteria. The separate VMware maintained deployment remains on its earlier internal-auth configuration; the physical iMac staging release and production profile use scoped HTTP authentication. Earlier dated checkpoint tables are preserved as history; the final F.4 result is recorded below.

Phase 3.4A audit was documentation-only. **Phase 3.4B: PASS / closed. Phase 3.4C: PASS / closed for C.3, C.4 and C.5. Phase 3.4D: PASS / closed for its documented criteria. Phase 3.4E.2: PASS / closed. Phase 3.4E.3: PASS / closed for credential distribution and client integration. Phase 3.4E.4: PASS / CLOSED for isolated maintained-profile rollout and rollback.** C2 AUTH-01—09, C3 ENV-01—10, C4 KAFKA-01—10, C5 WS-01—03, D MEDIA-D-01 and E.2/E.3 evidence remains valid and was reused. Phase 3.4E.5 and Phase 3.4E PASS / closed; Phase 3.4F.1–F.4 and overall Phase 3.4 PASS / CLOSED for documented mandatory scope. The actual maintained deployment and its existing streams were not switched. Deferred production readiness work is tracked in Phase 3.7. Dated incomplete/PENDING statements below are historical checkpoints unless explicitly identified as current.

## Phase 3.4 closure status and remaining scope (2026-11-29)

| Classification | Scope | Status |
|---|---|---|
| Completed mandatory B | AUTH-01—09 plus final missing/malformed/incorrect/retired bearer matrix across start/list/get/stop; pre-extraction rejection; side-effect checks; metrics/HLS protection; health/readiness; legacy behavior; secret redaction | **PASS**; evidence in `acceptance-evidence/phase34b-auth-20261129/evidence.jsonl` |
| Completed mandatory C | C3 ENV-01—10, C4 KAFKA-01—10, C5 WS-01—03, focused metadata/payload compatibility tests and existing Surveillance global-route compatibility test | **PASS**; prior evidence retained, no C4/C5 matrix repeated |
| Completed mandatory D | Canonical ownership paths; bounded UUID compatibility; PUBLIC/PRIVATE protected HLS; grant binding/revocation; cross-tenant denial; viewer quota and shared leases; MediaMTX ACL/private ingress | **PASS — MEDIA-D-01**, evidence in `acceptance-evidence/phase34d-20261129/evidence.jsonl` |
| Completed later phases | Event idempotency/order, retry/DLT replay, Agent/lease restart reconciliation, single-owner enforcement (3.4F.1—F.4) | **PASS / CLOSED** for documented mandatory scope |
| Optional / not run | Search/Recording/OpenSearch runtime group; full Surveillance deployment runtime; broad regression, browser and load/stress runs | **NOT RUN**; no scoped B/C gate depends on these runs |
| Blocked / gated | Public Streaming ingress and production data migration | **NOT APPROVED / NOT RUN**; separate release and migration gates remain |

The broad async and media checklist below is phased: media namespace/credential items belong to 3.4D/3.4E, and duplicate/out-of-order/replay/operational recovery items belong to 3.4F. This keeps the closed B/C decisions tied to their documented implementation-plan gates.

## Phase 3.4C.5 — tenant-safe WebSocket fanout runtime acceptance

Run only in a fresh isolated acceptance project with synthetic tenant-owned Cameras and the preserved verified C.4 image manifest. Required focused scenarios:

| ID | Preconditions | Expected result |
|---|---|---|
| WS-01 | Authenticated Tenant A and Tenant B STOMP sessions subscribe to their respective camera-status destinations; publish a valid v1 `CameraStatusEventWs` on `camera.websocket.events` for Tenant A's persisted Camera with Tenant A metadata | Tenant A receives the event; Tenant B receives no event; delivery uses the tenant destination and the status reason/source detail is absent |
| WS-02 | Same subscriptions; publish a v1 status event on `camera.websocket.events` for Tenant A's Camera with Tenant B tenant claim | No tenant receives the forged event; persisted ownership remains authoritative |
| WS-03 | Same subscriptions; publish a headerless legacy status event on `camera.websocket.events` for Tenant A's assigned Camera | Tenant A receives the sanitized event and Tenant B receives nothing, demonstrating rolling-upgrade compatibility on the Streaming OIDC path |

Existing `WebSocketEventTenantRoutingTest.legacySurveillanceKeepsExistingGlobalDestinations` is the Surveillance global-route compatibility evidence. Do not rerun KAFKA-01—10, start Search/Recording/OpenSearch, or modify existing acceptance volumes/images. Record only synthetic IDs, event IDs, status, destination, and delivery/redaction outcomes; never store credentials or raw payloads.

## C.5 final runtime result (2026-11-29)

Final project `phase34c5-20261129064055` passed WS-01—03. It used fresh Kafka/PostgreSQL volumes, the preserved C.4 images for unchanged services, and C.5 Camera/WebSocket images for changed components. Evidence is in `acceptance-evidence/phase34c5-20261129/`.

| ID | Result | Evidence |
|---|---|---|
| WS-ENV-00—03 | PASS | Five image IDs matched the selected manifest; Kafka, Keycloak, PostgreSQL and all five applications were ready; synthetic tenant memberships and Camera ownership were verified. Credentials were not recorded. |
| WS-01 | PASS | Valid v1 event on `camera.websocket.events` reached Tenant A's destination once; Tenant B received none; sensitive `reason` was redacted. |
| WS-02 | PASS | Forged Tenant B claim for Tenant A's persisted Camera produced no message for either tenant. |
| WS-03 | PASS | Headerless legacy event routed by persisted ownership to Tenant A only; `reason` was redacted. |
| WS-ENV-04 | PASS | Ten containers stopped, unrelated states unchanged, dedicated volumes preserved. |

Initial C.5 attempts remain in the evidence JSONL as harness/debug history; the final run used a fresh project. C.5 added `public.resolve_camera_tenant(UUID)`, a pinned-search-path security-definer lookup, and schema USAGE for the WebSocket role while leaving its table grants unchanged. The filtered `CameraTenantLookupTest.resolvesOwnershipThroughRestrictedDatabaseFunction` passed. No C.4 evidence, images or volumes were removed, replaced or rerun.

## Agent authentication

- Streaming agent fails startup with missing or empty required token.
- Missing, malformed, incorrect, and revoked bearer are rejected for start/list/get/stop; correct bearer succeeds.
- Legacy Surveillance mode retains explicitly selected compatibility behavior.
- No token/source/publish secret appears in response, error, status, metrics or captured logs.
- `/metrics` and `/hls/**` reject missing/incorrect credentials in required mode; `/health` and `/ready` expose status only without credentials.
- An unauthorized start or stop request is rejected before endpoint extraction/manager operations and leaves pipeline state unchanged.

### Phase 3.4B final runtime result (2026-11-29)

The reused C2 image passed AUTH-01—09. The final focused matrix used only rebuilt Ingest Agent image `surveillance/video-ingest-agent:phase34b-final-20261129`, ID `sha256:726b1856a06d61218aaa89c56b2254d00a8e66044945676b10b48e95c235aadb`. It found that the status `outputUrl` returned the raw RTSP publish URL; `ffmpeg::output_url` now returns the existing URL with credentials redacted. The focused test `ffmpeg::tests::publish_credentials_are_redacted_from_pipeline_status_url` passed.

| Check | Result |
|---|---|
| Missing, malformed and incorrect Bearer for start/list/get/stop | PASS; all 12 route/action combinations returned 401 |
| Rejection before body/path extraction and side effects | PASS; invalid POST shape and invalid DELETE UUID returned 401; unauthorized start left list empty; unauthorized stop left an accepted pipeline present |
| Correct and retired credentials | PASS; replacement credential completed start/list/get/stop (202/200/200/200); prior credential returned 401 on all four after reconfiguration |
| `/metrics` and `/hls/**` | PASS; missing and incorrect credentials returned 401; authorized metrics returned 200 |
| Legacy mode | PASS; explicit no-token mode listed pipelines and logged the warning; explicit mode with token enforced Bearer |
| Status and secret redaction | PASS; health/readiness returned status-only bodies; synthetic source, publish and bearer markers were absent from checked responses, errors, pipeline status, metrics and captured logs |
| Startup missing/empty/whitespace token | PASS (reused AUTH-01—03 from C2; auth configuration code was unchanged) |

Evidence stores only statuses, booleans, image ID and source digest. Failed harness probes are retained: one early runtime assertion sampled the initial status before the supervisor populated `outputUrl`; the polling condition was corrected, then the redaction scenario passed. No test credentials or raw URLs are persisted. The required-mode matrix containers were stopped and removed; no volumes were used. No C4/C5 scenario was repeated.

## Media namespace and credentials

- **PASS / closed for documented 3.4D criteria.** Camera Service's signed internal connection supplies persisted owner; new OIDC streams publish only to `tenantUUID/cameraUUID`; Broadcast proxy uses persisted Broadcast ownership after validating grant. Wrong owner is rejected before lease insertion.
- Bounded compatibility: canonical master first; UUID-only read alias is considered only if canonical master returns 404. Once a master path is selected, segment misses fail closed without alias mixing. No new OIDC UUID-only publishing.
- **MEDIA-D-01 PASS:** two isolated tenants published via FFmpeg/MediaMTX and retrieved master playlists, media playlists and nonempty segments through Broadcast playback (HTTP 200). Tenant A used PUBLIC access; tenant B used an authorized member for PRIVATE access. Anonymous PRIVATE admission, cross-tenant grant substitution, and revoked grants each returned 401. Grant resource/session binding, viewer-session usage, legacy UUID-only absence (404), publisher read denial, reader publish denial and zero MediaMTX host bindings passed.
- Shared StreamManager semantics were retained; exact concurrent-acquire reuse and last-consumer-release tests passed. Existing Phase 3.2D PUBLIC/PRIVATE and Surveillance compatibility evidence was reused where unchanged.
- Compose ACL syntax and runtime enforcement pass. Earlier failed attempts remain in the evidence JSONL as history; only the final MEDIA-D-01 record is the acceptance result.
- No MediaMTX host/public port is added.

## Phase 3.4E — Media credential isolation and rotation (mandatory, IN PROGRESS)

Design source: [`MEDIA_CREDENTIAL_ARCHITECTURE.md`](MEDIA_CREDENTIAL_ARCHITECTURE.md), [`MEDIA_CREDENTIAL_ROTATION.md`](MEDIA_CREDENTIAL_ROTATION.md), and [`MEDIA_CREDENTIAL_IMPLEMENTATION_PLAN.md`](MEDIA_CREDENTIAL_IMPLEMENTATION_PLAN.md). Existing MediaMTX 1.13.1 configuration supports internal, external HTTP and JWT/JWKS authentication. Target design is the existing Stream Service as private HTTP auth callback with persisted-owner and exact resource/action checks. E.2's isolated callback/network subset has now passed; it does not prove the full MEDIA-E-01—13 distribution, protected Broadcast integration or rotation matrix. D evidence remains reusable only for unchanged behavior.

E.2 foundation checkpoint: credential schema/lifecycle and the private callback are implemented and accepted. The callback uses an exact configured remote-peer check and a dedicated internal Compose network for MediaMTX and Stream Service. V1–V6 passed Flyway on isolated PostgreSQL 16.13; concurrent issuance/activation, constraints, runtime privileges and rollback passed. Focused Spring MVC/Security, Gateway route, controller, encryption configuration/tamper, live MediaMTX 1.13.1 callback and container-network checks passed. The isolated runtime covered per-tenant publish/read, explicit cross-tenant/action/secret/revocation rejection, UUID read alias resolution, peer spoofing rejection, blank/wrong peer configuration, unavailable callback/owner dependency, HLS playlist/segment retrieval and no host bindings. Production MediaMTX remains on internal auth; this does not complete MEDIA-E-01—13 or E.3—E.5.

| E.2 foundation gate | Result | Evidence / limit |
|---|---|---|
| V1–V6 PostgreSQL/Flyway chain | **PASS** | Fresh isolated PostgreSQL 16.13 database; all six Flyway entries succeeded. |
| Schema constraints, runtime grants, rollback | **PASS** | Direct PostgreSQL checks verified action/state/timestamp checks, generation and slot uniqueness, expected runtime table grants, no runtime Flyway-history read, and transaction rollback. No Camera FK is intended across the service ownership boundary. |
| Concurrent issue/activation | **PASS** | Two focused PostgreSQL-backed tests; one duplicate first issue failed safely; activation serialized to one ACTIVE, one OVERLAP and one PREPARED. |
| Callback HTTP/Security and denial secrecy | **PASS (focused stack)** | MockMvc traversed Spring Security/DispatcherServlet; trusted peer, wrong peer, invalid request classes and dependency exception returned expected empty denials. Credential service was mocked in HTTP tests; ownership/lifecycle behavior is separately covered by service/repository tests. |
| Public Gateway route | **PASS** | Authenticated request to the callback path returned 404. |
| Callback container-network isolation | **PASS** | Isolated project verified MediaMTX `.2` reaches Stream `.3`; app-network and other media-auth peers received 403 with spoofed XFF; only the two expected containers joined media-auth. Blank/wrong peer configuration denied actual MediaMTX auth. |
| MediaMTX 1.13.1 invoking the callback | **PASS** | Actual RTSP publish/read and HLS playlist/segment requests invoked Stream callback; two tenants passed valid scoped access, and invalid secret, cross-tenant/action, revoked credential and dependency failures were denied. Production Streaming stays on internal auth. |
| Focused Spring construction regression | **PASS** | Live startup exposed ambiguous `MediaCredentialCrypto` constructors; `@Autowired` selects the production constructor. Exact `MediaCredentialCryptoContextTest.springSelectsTheProductionConstructor` passed. |
| Agent/HLS secret distribution and rotation | **PENDING (E.3+)** | Not in this E.2 scope. |

| ID | Mandatory scenario | Expected result |
|---|---|---|
| MEDIA-E-01 | Tenant A and Tenant B each publish using their own Camera-scoped credentials to canonical paths | Both valid publishers succeed; each credential is bound to its own persisted tenant/Camera and `publish` action. |
| MEDIA-E-02 | Authorized reader for each tenant fetches a protected media resource through the existing authorized Broadcast route | PUBLIC and authorized PRIVATE behavior remains; actual playlist and segment fetch work. No direct public MediaMTX ingress. |
| MEDIA-E-03 | Tenant A publish credential attempts Tenant B path; Tenant A read credential attempts Tenant B path | Both denied by MediaMTX callback after persisted-owner/resource binding; no new/duplicate pipeline or lease side effect. |
| MEDIA-E-04 | Publish credential attempts read; read credential attempts publish | Both denied. Agent output-probe access, if retained, is a separately scoped read credential, not implied by publisher permission. |
| MEDIA-E-05 | Canonical malformed, traversal-like, extra-component and tenant-substitution paths; UUID-only legacy path with correct and wrong ownership | Malformed/substituted/unauthorized requests deny. Existing UUID alias resolves only through persisted Camera ownership and exact credential action/resource. Surveillance legacy behavior remains intact. |
| MEDIA-E-06 | During rotation, old and next credential used for the same Camera/action; attempt cross-resource/action reuse | Both versions work only inside the fixed overlap and only for their identical scope; all substitutions deny. |
| MEDIA-E-07 | Retire old version, then attempt new RTSP publish/read and HLS master, media playlist and segment requests with old credential | Every new auth attempt using retired credential is denied; new credential succeeds. Already-delivered bytes cannot be revoked. |
| MEDIA-E-08 | Keep an RTSP publisher session established across old credential retirement; observe it and perform emergency revoke behavior | Record whether existing session persists. If security objective requires immediate termination, revoke also stops only that Camera's session/pipeline; do not claim credential retirement alone disconnects it. |
| MEDIA-E-09 | Rotate read credentials while active playback, issue PUBLIC/PRIVATE grants, renew and revoke grants; check viewer quota and leases | Existing grant/resource binding, renewal, revocation, quotas, shared StreamManager lease semantics and playback continuity remain correct. No direct MediaMTX authorization by public watch URL. |
| MEDIA-E-10 | Auth handler, ownership lookup, DB, timeout or network dependency fails | New auth fails closed, with no publish/read admission or side effects; errors/logs disclose no credential. Measure impact on established sessions separately. |
| MEDIA-E-11 | Capture logs, API responses, Kafka events, Agent status/errors, HTTP traces and evidence during success/failure/rotation | No media credential, auth header, raw credential URL or playback grant appears. Evidence retains only IDs, states, status and sanitized observations. |
| MEDIA-E-12 | Verify runtime topology and auth modes | MediaMTX remains private; Control API remains disabled; no new host binding/public Streaming route; demo/Surveillance config unchanged. |
| MEDIA-E-13 | Check an unrelated active Camera stream through the entire overlap, retirement and rollback sequence | It remains healthy with unchanged pipeline/lease count. Any impact is a failure; per-Camera republish interruption is measured and documented. |

Acceptance execution uses a fresh isolated Compose project and synthetic two-tenant data. Reuse D evidence for unchanged canonical path construction, grant binding/revocation, quota, playback proxy, ACL privacy and shared lease behavior. Repeat focused D checks only where the new auth mode or credential-bearing client path changes their guarantee. Do not repeat AUTH-01—09, ENV-01—10, KAFKA-01—10 or WS-01—03. No full regression, load/stress, production data migration, existing production stream restart, public ingress, or 3.4F scenario is in this gate. Preserve failed attempts and scan evidence for credentials.

### E.5 rotation/recovery checkpoint (2026-11-30)

Rotation primitives are implemented in the existing credential service and StreamManager; **Phase 3.4E.5 is INCOMPLETE** until the runtime acceptance rows below have passing evidence.

| Criteria | Source/focused status | Runtime status |
|---|---|---|
| MEDIA-E-06 bounded overlap and scope/action binding | Existing callback and repository rules reused; focused tests pass for bounded activation, prepare/rollback transitions; fresh PostgreSQL 16.13 race test serialized two concurrent rotation preparations to one PREPARED generation | NOT RUN: actual old/new publish/read attempts and cross-scope denial during overlap |
| MEDIA-E-07 retirement/expiry and new requests | Repository authorization already rejects OVERLAP at/after deadline; lifecycle sweep added | NOT RUN: MediaMTX old/new RTSP and HLS master/playlist/segment requests around retirement |
| MEDIA-E-08 established RTSP session | Targeted per-Camera Agent stop is available for scoped publisher replacement/emergency action | NOT RUN: actual established RTSP session persistence, MediaMTX 1.13.1 targeted session kick, and post-revocation verification. The Control API is currently disabled; do not enable it publicly. |
| MEDIA-E-09 read rotation/playback and leases | HLS resolves active READ credential after grant/session/quota checks; D/E.3 grant/quota evidence reused | NOT RUN under rotation: active PUBLIC/PRIVATE playback continuity, new/old internal reader requests, grant refresh/revocation, quotas and leases |
| MEDIA-E-10 dependency failures | E.2 fail-closed callback/owner dependency evidence remains valid for unchanged code | NOT RUN for rotation-specific recovery/interruption boundaries |
| MEDIA-E-11 secret handling | Prior E.2/E.3 redaction evidence reused; stable command marker is non-secret; exact unit test covers the changed Agent command | NOT RUN: new runtime logs/status/evidence scan during rotation |
| MEDIA-E-12 topology/private ingress/Surveillance | E.2/E.4 topology plus unchanged demo/Surveillance configuration reused | NOT RUN as a new E.5 runtime scenario |
| MEDIA-E-13 unrelated Camera continuity | No new test | NOT RUN: unrelated active stream across overlap/retirement/rollback |

The default overlap is two minutes (current scoped Agent retry maximum 5 seconds + HLS readiness bound 30 seconds + 60-second margin), capped at five minutes. These timings are implementation bounds, not runtime continuity evidence. MEDIA-E-01—05 and unaffected grant/path/quota evidence remain reusable from E.2—E.4. Full Surveillance runtime is optional and remains NOT RUN; it is not a blocker for this matrix. Current E.5 source tests do not close the mandatory runtime criteria.

The three reported Agent worker test failures were isolated against E.4 commit `116d0195e7207f074ef151e9c699acff478cb750`; all reproduced there. The common cause was stale test fixture stubbing of the one-argument HLS readiness method, while the worker used the tenant-aware overload. Only those test stubs/verifications were corrected; each exact test then passed on E.5 source. This does not replace actual MediaMTX acceptance. An isolated E.5 state and changed Stream Service image were prepared, but no containers were started: the existing harness cannot invoke the intentionally internal-only rotation hooks, and direct database lifecycle edits would invalidate the intended runtime evidence. E.5 remains INCOMPLETE pending a safe internal acceptance invocation mechanism plus MEDIA-E-06—13 runtime evidence.

### E.5 acceptance-driver/runtime checkpoint (2026-11-30)

The isolated driver is implemented at `services/stream-service/.../controller/acceptance/MediaCredentialRotationAcceptanceController.java`. It is gated by both `phase34-acceptance-rotation` and `STREAMING_ACCEPTANCE_ROTATION_DRIVER_ENABLED=true`, uses a separate 256-bit synthetic token, returns no raw secret, and invokes the existing lifecycle and StreamManager methods in-process. The isolated override removes Stream Service host ports, adds no Gateway route, and enables the private MediaMTX Control API without host bindings. Focused controller tests verified that the driver is absent without either gate and rejects a wrong token; a focused StreamManager test verified targeted stop without lease release. Normal deployment configuration does not activate this profile.

The isolated project `phase34e5-20261130094701` started with MediaMTX 1.13.1, PostgreSQL, Keycloak, Agent, Stream/Camera/Identity and Gateway; synthetic tenants and Cameras were created through authenticated APIs and Camera pipeline acquisition and Broadcast creation succeeded. Runtime playback did not pass: the authorized HLS request returned HTTP 200 and an `#EXTM3U` body, but the returned playlist contained no media-playlist reference accepted by the harness. The scenario stopped before any rotation operation; this is a harness/playback-shape blocker, not evidence that MEDIA-E-06 passed. Preserve this failure as historical evidence. No claim is made for MEDIA-E-06—13 runtime acceptance from this attempt.

### E.5 final runtime continuation checkpoint (2026-11-30)

The earlier HLS and aggregate PUBLISH failures are preserved as historical evidence and superseded only by the individually recorded checks below. The first PUBLISH aggregate used the live Camera Agent identity and waited through retries, mixing command/pipeline readiness with authorization. The corrected acceptance-only probe uses a fresh Agent pipeline identity and an inactive, persisted synthetic Camera path, returns an authorization classification only for explicit RTSP 401, and always stops that temporary identity. No publisher-replacement option was enabled and no production authorization code was weakened.

| ID | Current result | Evidence and limits |
|---|---|---|
| MEDIA-E-01—05 | **PASS / reused** | E.2—E.4 callback, ownership, client, rollout and focused source evidence remains applicable; no unrelated matrix was repeated. |
| MEDIA-E-06 | **PASS for tested runtime subsets** | Active and eligible-overlap PUBLISH authorized on the correct Camera; expired, retired, revoked, READ-as-Publish, cross-Camera and cross-tenant PUBLISH attempts were individually denied by actual MediaMTX. READ-as-PUBLISH was separately denied over HLS; old/new READ overlap, exact binding and cross-tenant READ denial passed. Earlier corrected fixture rows that returned HTTP 409 before reaching MediaMTX remain historical failures and are superseded by later explicit callback-denial rows. |
| MEDIA-E-07 | **PASS for new authentication requests** | Expired/retired PUBLISH received explicit RTSP authorization rejection; revoked PUBLISH and retired READ/HLS were denied; current active generations succeeded. |
| MEDIA-E-08 | **PASS** | Existing synthetic D RTSP publisher session persisted at all retirement samples. New old-generation auth was rejected. Explicitly revoked generation was also rejected for new auth while the established session remained immediately after revocation. Exact MediaMTX 1.13.1 private session kick returned 200 and removed only the selected session. Automatic revoke-to-kick is conditional and was not added. |
| MEDIA-E-09 | **PASS for observed READ rotation flow** | Existing PUBLIC A and authorized PRIVATE B viewer sessions renewed using the same session IDs; old/new READ HLS requests returned master, media playlist and three nonempty segments; grant release returned 204 and subsequent playlist access returned 401. Viewer count, Broadcast identifiers and lease rows were preserved for the observed checks. |
| MEDIA-E-10 | **PASS** | Existing PREPARED/activation interruption, rollback, revoked-predecessor rejection and source recovery evidence reused. For callback outage, E5 Stream Service was confirmed exited; an actual MediaMTX HLS auth attempt hit the 8s client timeout with no media; a finally block restored healthy service; active READ callback authorization then succeeded. No lifecycle/database side effect was performed by the read-only outage probe. |
| MEDIA-E-11 | **PASS for retained runtime surfaces scanned** | In-memory scan covered 12 isolated container logs (about 10.4 MB), evidence JSONL, authenticated Stream API and Agent status, and an authorized PRIVATE HLS master/media playlist/nonempty segment. Zero exact configured-secret, JWT, Bearer or unmasked RTSP-userinfo matches; one Agent log RTSP URL used the existing `***` password mask. HLS browser URLs carried the expected short-lived playback `token` query; no internal MediaMTX credentials were found. API/playlist bodies and token values were not retained in evidence. |
| MEDIA-E-12 | **PASS for isolated topology** | MediaMTX and Stream Service had no host bindings; private Control API had no host binding; Gateway callback POST with a valid synthetic tenant token returned 404. Gateway itself was loopback-bound. Surveillance static/legacy compatibility evidence is reused; full Surveillance runtime is optional and NOT RUN. |
| MEDIA-E-13 | **PASS (sampled continuity)** | Three healthy baseline points, eight points across synthetic D PUBLISH overlap/retirement, and five across D rollback. At every point Camera A PUBLIC and Camera B authorized PRIVATE HLS master/media playlists and three nonempty segments succeeded. A/B Agent command IDs and restartCount=4 and lease rows were unchanged. This is periodic sample evidence, not a zero-gap playback claim. Earlier 78-restart/404 attempts remain historical. |

The previous aggregate PUBLISH failure is therefore classified as an invalid probe design, not proof of credential rejection: it reused live pipeline identity, had insufficient overlap timing and did not retain per-probe results. The corrected individual MediaMTX probes above supersede that aggregate only for the tested cases. Historical E.5 checkpoint text; superseded by the final E.5 closure and F.1–F.4 results. The maintained deployment and non-E5 data remained unchanged.

| Criteria | Current result |
|---|---|
| MEDIA-E-06 bounded old/new overlap, action/resource binding, cross-tenant denial | NOT RUN; driver/runtime not reached |
| MEDIA-E-07 retired/expired new RTSP and HLS requests | NOT RUN |
| MEDIA-E-08 established RTSP sessions and pinned-version targeted termination | NOT RUN; Control API enabled only in the stopped isolated project; no endpoint/session result |
| MEDIA-E-09 READ rotation during PUBLIC/PRIVATE playback with grants/quotas/leases | NOT RUN |
| MEDIA-E-10 dependency failure, interrupted rotation and rollback | NOT RUN |
| MEDIA-E-11 runtime secret scan | NOT RUN; no runtime rotation evidence retained |
| MEDIA-E-12 private E.5 topology | PASS for static Compose validation and zero Stream/MediaMTX host bindings in the isolated profile; Surveillance runtime compatibility reused from E.4 static evidence |
| MEDIA-E-13 unrelated Camera continuity throughout rotation/rollback | NOT RUN |

The isolated project stopped 12 of its containers; the harness confirmed unrelated container states were unchanged and volumes were preserved. Its temporary compose environment and driver token files were removed. Synthetic database rows remain only in the preserved, stopped acceptance volume; they are not active runtime credentials. Root free space after cleanup was 40 GiB. E.5 and Phase 3.4E remain open.

### E.5 HLS baseline resolution and selective runtime update (2026-11-30)

The protected HLS response is a valid master playlist, not a media playlist: it contains `#EXT-X-STREAM-INF` followed by a relative rendition URI whose query carries the playback grant. The rendition playlist contains `#EXTINF` and segment URIs that also carry queries. The initial harness compared the entire URI to `.m3u8`, so it missed the rendition. The revised bounded traversal checks the parsed URI path, stays on the authorized Gateway origin, and requires three nonempty segment reads. The actual production `MediaHlsClient` also needed to preserve query-bearing relative references while validating the decoded path; its exact focused test class passed 5/5. PUBLIC Tenant A and authorized PRIVATE Tenant B baseline playback then passed.

| Criteria | Current result |
|---|---|
| MEDIA-E-06 READ overlap, exact binding and cross-tenant path substitution | **PASS for READ subset:** old/new READ credentials authorized real HLS requests during overlap; Tenant A credential was denied on Tenant B path; both PUBLIC/PRIVATE playback paths continued. **PUBLISH subset INCOMPLETE:** aggregate driver assertion failed and did not persist individual outcomes. The probe reuses the live Camera Agent identity and cannot isolate candidate credential authorization. This is not evidence of product rejection. |
| MEDIA-E-07 retired/expired credentials | **PASS for expired READ/HLS subset:** retired generation denied by the actual MediaMTX HLS callback path; active generation accepted. RTSP and PUBLISH retirement checks NOT RUN. |
| MEDIA-E-08 established RTSP sessions | **PARTIAL:** pinned MediaMTX 1.13.1 private Control API `POST /v3/rtspsessions/kick/{sessionId}` returned 200 for the selected synthetic Camera A publisher session; Agent republished A and Camera B's original session remained. Retirement/revocation effects on an already-established session were NOT RUN; manual kick does not prove automatic revoke behavior. |
| MEDIA-E-09 READ rotation during playback | **PARTIAL:** PUBLIC A and PRIVATE B master, media playlists and nonempty segments were retrieved during READ overlap. Existing viewer sessions remained usable. Grant renewal/revocation, quota transition and lease equality across all remaining rotation/recovery boundaries are NOT RUN. |
| MEDIA-E-10 dependency failure, interruption and rollback | NOT RUN. |
| MEDIA-E-11 secret handling | **PARTIAL:** evidence/log pattern scan found no JWT, bearer, grant query or exact Compose-secret values. Two Agent RTSP userinfo matches were only the literal redaction mask. Full responses/playlists and all failure/revocation logs are NOT RUN. |
| MEDIA-E-12 private topology | PASS only for static isolated topology/no MediaMTX or Stream Service host binding and unchanged maintained profile. The private Control API was enabled only in E.5 acceptance. Full Surveillance runtime remains optional and NOT RUN. |
| MEDIA-E-13 unrelated Camera continuity | **PARTIAL:** Camera B produced HLS samples during READ overlap and retained its original RTSP session during a targeted Camera A kick. Sustained observation through PUBLISH rotation, expiry, interruption and rollback is NOT RUN. |

Root free space at the latest check was 37 GiB. E.5 and Phase 3.4E remain INCOMPLETE; no zero-downtime or full MEDIA-E-01—13 claim is made. The first HLS failure remains in append-only evidence as historical evidence.

**Legacy Phase 3.4D evidence that remains reusable:** MEDIA-D-01 proves both tenants' canonical paths, PUBLIC/PRIVATE protected proxy playback through nonempty HLS segments, cross-tenant playback grant rejection, revocation/quota behavior, private ingress, publish/read action separation and shared leases on the internal-user auth configuration. It does not prove MEDIA-E-01—13 under scoped credentials; all newly introduced credential/callback/rotation guarantees need focused source/runtime evidence.

### E.3 implementation and runtime checkpoint (2026-11-30)

**Status: PASS / CLOSED for E.3 scope.** The Keycloak blocker was fixture-only: the imported SPA disables Direct Access Grants; the isolated harness must provision its dedicated test CLI client. The old host port 18180 also collided with an unrelated Keycloak. A fresh project on 18181 and a dedicated Keycloak database passed the normal application token preflight. PostgreSQL first-use serialization and two-tenant Camera→StreamManager→Agent→MediaMTX→Broadcast runtime acceptance passed. The previous failed attempts remain in the append-only evidence file.

| E.3 check | Status | Evidence / remaining gate |
|---|---|---|
| Scoped config versus internal compatibility | PASS | Internal remains default; scoped mode rejects missing/invalid key and peer configuration. Isolated scoped startup passed; maintained Streaming was not switched. |
| Authoritative-owner credential reuse and first-use serialization | PASS | Focused source tests plus PostgreSQL 16.13 concurrent first resolution; two runtime Cameras each retained only generation-1 ACTIVE PUBLISH and READ credentials. |
| Distinct Agent publish and output-probe credentials | PASS | Focused Java/Rust tests and real Agent runtime: both canonical publishers reached RUNNING only after scoped output-read readiness; legacy shared publish/read principals got RTSP 401. |
| Protected HLS READ credential distribution | PASS | PUBLIC A and authorized PRIVATE B fetched actual master playlist, child playlist and nonempty segment via Broadcast. A grant on B and anonymous PRIVATE admission returned 401; release invalidated each grant. No internal RTSP credentials appeared in playlists. |
| Two-tenant ownership, cross-tenant denial, lease reuse and secret-safe runtime observations | PASS | Persisted Camera ownership and tenant-scoped idempotency rows verified; wrong-tenant Stream reads returned 404; only two Agent pipelines existed with stable command IDs across repeated start; no duplicate credential generation or raw URL userinfo was observed. |

The runtime initially exposed two fixture defects and one ownership-error mapping defect. The source MediaMTX fixture used a literal `path: all` instead of the pinned version's empty any-path field; after correction, real publish/read passed. Camera ownership denial returned 403, while Stream translated only 404 and emitted 500; a focused fix now maps both to hidden-resource 404. The exact filtered regression passed and its JUnit XML lists only that method. Evidence contains no secrets and retains all earlier failures. This checkpoint closes E.3 only; it does not complete MEDIA-E-01—13, E.4, E.5 or Phase 3.4E.

### E.4 scoped authentication rollout and rollback acceptance (2026-11-30)

| E.4 check | Status | Evidence / boundary |
|---|---|---|
| Internal-auth baseline | PASS | Isolated maintained profile; two persisted synthetic Camera owners, two running Agent pipelines, exact four LEGACY/BROADCAST lease rows and PUBLIC/PRIVATE Broadcasts. Master playlist, media playlist and nonempty segment retrieval returned HTTP 200. |
| Auth mode and required configuration | PASS | Focused `MediaCredentialPropertiesTest.scopedAndInternalModesRequireMatchingMediaMtxAuthentication` PASS (one method/one execution). `internal`/`internal` and `scoped`/`http` accepted; mismatches rejected. Scoped mode required a valid 32-byte key and callback peer. |
| Scoped callback topology and authorization | PASS | MediaMTX 1.13.1 callback targets the Stream Service IP on the dedicated internal network; configured callback peer matches MediaMTX's address. Both tenant pipelines reached RUNNING with separate ACTIVE generation-1 PUBLISH/READ credentials. Shared legacy publisher and reader each received explicit RTSP 401 on both canonical paths. |
| Camera/Broadcast continuity and playback | PASS | Ownership, Broadcast IDs, visibility and permanent watch URLs unchanged. Exact persisted lease rows unchanged and only two pipelines existed. PUBLIC A and authorized PRIVATE B returned actual master/media playlists and nonempty segments (HTTP 200). No MediaMTX host bindings. |
| Measured interruption | PASS / OBSERVED | Isolated stop/switch/reacquire/playback scenario: 34.404s. This is not a production outage estimate and does not establish zero downtime. |
| Rollback | PASS / TESTED | Same application image restored `internal`/`internal`; HLS recovered in 22.108s. Scoped credentials, Camera ownership, Broadcast IDs/watch URLs and lease rows remained intact; two Agent pipelines recovered. |
| Surveillance/demo compatibility | PASS (static and reused compatibility evidence) | `docker-compose.demo.yml` and `docker/mediamtx.yml` unchanged; `docker compose -f docker-compose.demo.yml config -q` passed. Surveillance uses a separate MediaMTX service/config; existing Surveillance compatibility tests were reused. Full Surveillance runtime is optional and remains NOT RUN. |
| Existing maintained deployment / existing streams | NOT RUN by scope | No actual maintained deployment, production database, existing Camera or stream was switched or modified. A separate controlled production maintenance/reconnect release is still required. |

**E.4: PASS / CLOSED for its documented isolated acceptance scope. Phase 3.4E remains open for E.5.** MediaMTX 1.13.1 `authMethod` is process-wide; per-Camera authentication-mode selection is unsupported. A single-instance deployment switch therefore needs a coordinated maintenance/reconnect window. The production profile continues to default to internal auth until that separately approved release. E.5 rotation and existing-session behavior remain pending.

## Lease, idempotency and recovery

- Parallel consumer acquisitions for same Camera create one StreamManager session and one agent pipeline; consumer release does not stop stream while another valid consumer remains.
- Repeated command ID is idempotent; different command while occupied conflicts; stop/restart race never leaves two FFmpeg children.
- Agent restart and Stream Service restart in isolated environment reconcile leases and agent state, recover active desired streams, and stop undesired streams.
- Tenant A release/deletion cannot release tenant B or other consumer leases; Surveillance legacy lease behavior remains compatible.

## Kafka and async processing

- Headerless legacy and v1 events deserialize during rollout; lifecycle JSON payload shapes are unchanged and Jackson round-trip is tested. Unsupported future versions are rejected without echoing values and use bounded retry/DLT; broker DLT delivery remains unverified.
- Deploy dual-read consumers before v1 producers; old consumers receive unchanged JSON and ignore additive headers. Keep headerless Surveillance compatibility.
- V1 metadata has eventId, matching eventType/resourceId, schemaVersion=1, eventCreatedAt and correlationId; tenantId is present for Streaming tenant-owned events, and causationId links derived events where available.
- Forged tenant claim, missing tenant, unknown Camera, unassigned legacy Camera, duplicate event and out-of-order event are covered; ownership always comes from persisted Camera state.
- Retry bounds, DLT topic, retained original metadata, alert visibility and authorized replay are proven for each changed listener.
- Duplicates do not duplicate externally visible work; DLQ replay is safe and redacts source URL/tokens.
- Correlation/causation identifiers remain linked across producer and consumer logs without secrets.

## Proposed focused tests

- Rust: exact auth handler/config startup cases, manager duplicate command and occupied-camera cases, stop/reap race, log redaction.
- Stream Service: `StreamManagerLeaseTest` exact lease sharing/release methods; agent worker lost-response and missing-pipeline recovery tests; HLS client path mapping tests.
- Camera/Identity: signed persisted ownership lookup and tenant-context validation; no event claim overrides ownership.
- WebSocket: tenant owner routing and redaction; Surveillance global destination historical behavior.
- Kafka consumers: forged/missing tenant, duplicate/out-of-order, retry-to-DLT behavior in isolated Kafka, and replay idempotency.
- Playback: existing PUBLIC/PRIVATE HTTP isolation methods focused to changed path-resolution code, plus quota enforcement.
- MediaMTX integration: isolated Compose project only, exact ACL/rotation and unrelated-stream continuity. This integration may be resource intensive and needs separate approval if broad; no existing deployment resources.

## Phase 3.4C focused execution record

- PASS: `KafkaEventMetadataTest` (4 methods): v1 metadata and unchanged Jackson payload round-trip; legacy correlation-only parsing; hard-coded legacy JSON deserialization; unsupported/partial metadata safe rejection.
- PASS: `CameraEventsConsumerTenantTest` (4 methods): legacy unscoped deletion, forged claim rejection, matching v1 claim accepted, missing v1 tenant rejected.
- PASS: `WebSocketEventTenantRoutingTest` (5 methods): persisted owner routing, tenant mismatch rejection, redaction, unknown/unassigned drops, Surveillance global fanout.
- PASS: `CameraStatusTenantEventTest` (2 methods): persisted owner mutation and tenant header publishing; unassigned Camera remains unchanged.
- PASS: `StreamManagerLeaseTest` (5 methods, including `lifecycleEventCarriesSessionTenantCorrelationAndCausationHeaders`): emitted lifecycle record contains the session tenant, inherited correlation, source causation and schema version; existing shared lease behavior remains passing.
- Production compilation passed for common-kafka, Camera, Stream and WebSocket source. Search Service compilation was attempted but is blocked by the repository's unresolved `com.coltrack.kafka.KafkaProducerConfig`; this is unrelated to this change. Search DLT logger code is not independently compiled.
- NOT RUN: live Kafka rollout, broker retry/DLT verification, end-to-end trace, duplicate/out-of-order delivery and runtime Surveillance check. Phase 3.4B runtime acceptance remains pending.

## Phase 3.4C.1 runtime acceptance record (2026-11-29)

Runtime resources were created under the isolated Compose project `phase34c1-runtime`, using test-only credentials, a dedicated Kafka broker and fresh dedicated PostgreSQL volumes. The project containers were stopped after the checks; volumes were preserved. The existing Surveillance and other Compose projects were not modified. The streaming application migrations below were applied only to this newly created database.

| Scenario | Preconditions | Expected | Observed / evidence | Status |
|---|---|---|---|---|
| C1-BUILD | Current source and isolated infra | Changed services compile | Identity, Camera, Stream, WebSocket and Search `bootJar` tasks completed successfully; Search stale import fix is included | PASSED |
| C1-AUTH-HTTP | Isolated streaming agent image and dummy bearer | health/readiness public; protected endpoint denies missing/wrong bearer and accepts correct bearer; authorized start/stop works | `/health` and `/ready` returned 200; pipeline list returned 401 without and with wrong bearer, 200 with configured bearer; a loopback-invalid RTSP pipeline returned 401 without bearer, 202 with bearer, then authorized DELETE returned 200 | PASSED (HTTP subset) |
| C1-AUTH-EMPTY-START | Fresh isolated agent with required mode and empty token | Process exits before listener bind with configuration error | One-off container logged `video ingest agent started` despite empty-token override; local image/runtime did not demonstrate fail-closed startup. This is a failed acceptance observation, not proof about source-built image | FAILED / investigate image provenance and env override |
| C1-AUTH-SECRET | Agent errors/logs and responses | No secret values disclosed | No secret was printed in captured command output; full log-redaction matrix not exercised | NOT RUN |
| C1-A-LEGACY | Live camera lifecycle consumer and persisted owner | Headerless event deserializes and legacy flow works | Broker and apps became available, but no lifecycle event was published; no persisted camera fixture was provisioned | NOT RUN |
| C1-B-V1 | Persisted tenant-owned camera and live consumers | V1 headers validated, correlation propagated and JSON unchanged | No v1 lifecycle event was published | NOT RUN |
| C1-C-OLD-CONSUMERS | Unchanged Search and Recording consumers against real broker | Existing JSON remains consumable with additive headers | Search requires OpenSearch, which is not present in the maintained Streaming Compose set; Recording was not started. No compatibility record was delivered | BLOCKED |
| C1-TENANT | Two persisted tenants/cameras, Kafka producers, authenticated WS clients | Correct claim routes to owner; mismatch/missing/partial/unsupported claims rejected without cross-tenant side effect | WebSocket application started with health 200 on a local port, but no tenant fixtures, signed clients, events or STOMP subscriptions were provisioned; an initial attempt with an incorrect DB role failed and was superseded by a successful health-only startup | NOT RUN |
| C1-LIFECYCLE | Camera → Stream → agent → Stream event → WS | Event metadata and causal continuity observed end-to-end | Services compiled and connected to isolated Kafka; no source camera event / media pipeline / lifecycle record trace was run | NOT RUN |
| C1-RETRY-DLT | Live listener and deterministic poison record | One initial attempt, 3 bounded retries ~1s apart, then corresponding DLT; next valid record processes; DLT retains original payload; app logs redact values | No poison or subsequent valid record was published; no DLT evidence captured | NOT RUN |
| C1-WS | Two authorized browser/STOMP clients and persisted tenants | Tenant-specific delivery, no cross-tenant delivery; Surveillance destination preserved | Runtime listener started, but no authorized clients or messages were used | NOT RUN |
| C1-SURVEILLANCE | Isolated Surveillance runtime and legacy fixture | Existing legacy route and behavior remain functional | Surveillance environment was intentionally not started or modified | NOT RUN |

The Search Service compile blocker was corrected by removing the stale `KafkaProducerConfig` import/`@Import`: Git history shows the class was deleted earlier, and Search has no ordinary producer use. `KafkaErrorHandlerConfig` remains imported and supplies its own producer factory/template for DLT handling. The dedicated `:services:search-service:compileJava` task and subsequent Search `bootJar` both passed. Runtime DLT publication and its secret-safe application logging were not verified here.

The Kafka acceptance is incomplete. Do not close Phase 3.4C or Phase 3.4 as part of C1. At that checkpoint Phase 3.4B's empty-token runtime behavior was unresolved; the follow-up C2 record below resolves that specific discrepancy using a current-source image, but does not itself close all Phase 3.4B criteria.

## Phase 3.4C.4 — Kafka runtime compatibility and tenant isolation (2026-11-29)

Evidence is persisted in `acceptance-evidence/phase34c4-20261129/`; see `RUNTIME_ACCEPTANCE_HARNESS.md` for commands, image provenance and resource notes. The reused C.3 broker volume was excluded because it contained a malformed record at `stream.events` offset 0. C.4 ran against a fresh isolated Kafka and database project. C.3 evidence, images and volumes were preserved. No Search, Recording or OpenSearch service was started.

| Scenario | Result | Runtime evidence |
|---|---|---|
| KAFKA-01 | PASSED | Headerless Camera lifecycle record processed; persisted status changed; owner remained Tenant A. |
| KAFKA-02 | PASSED | Correlation-only legacy record processed. |
| KAFKA-03—04 | PASSED | Valid v1 records processed for both tenant fixtures. |
| KAFKA-05 | PASSED | Wrong tenant claim rejected; control passed; persisted status and ownership unchanged. |
| KAFKA-06 | PASSED | Missing Streaming tenant claim rejected; control passed; no status/owner change. |
| KAFKA-07 | **PASSED** | The partial fixture has no correlation header by design. Unique eventId header matched in DLT partition 0 offset 6; DLT original-offset header matched `stream.events` partition 0 offset 16. Cause was `InvalidEventMetadataException`; three retry seeks were observed. Persisted status/owner did not change. |
| KAFKA-08 | PASSED | Unsupported schema record observed in DLT; valid consumer path recovered. |
| KAFKA-09 | PASSED | Resource identity mismatch rejected with no status/owner change. |
| KAFKA-10 | PASSED | Valid record processed after negative scenarios. |

The Camera status listener transaction boundary was added during the earlier runtime pass; its exact focused test passed. KAFKA-07's remaining failure was only a harness false negative: it required correlationId although the partial metadata fixture intentionally omits it. The final matcher checks unique eventId headers and source-offset preservation in DLT. The Kafka utility also tolerates non-UTF8 console bytes without persisting raw payload. KAFKA-07 recovery processed a valid v1 follow-up at source offset 17. Runtime images: Camera `sha256:146ff116c88528b0a175f3a14176ef3822a087dd94c3276f192070ec25ad27cb` (content fingerprint `0545e1bf5a4fbfd5184a399175623eb78fee56610c0a8c0180134d08427332bd`); Identity `sha256:0edd09b7f522075635896c63cab86d59b44411685aaa45d3c82fa0f9567b620f`; Stream `sha256:f5cd32c8faab99e7743056e712286654287137772ac3b4a6cb0c607af7db2e90`; WebSocket `sha256:caf0598ca6cf63ea16f1b0a0e5efd11898b3d433c0809dddfd21f6f33c78c650`; Ingest Agent `sha256:a3a2e3b25a5e2a7d2af55c18ee6d4e039c0de81e5e7f5fcf4de22bb09bdd6734`. Only Camera was rebuilt during C.4 for its earlier transaction fix; all images were verified by fingerprints before final KAFKA-07. No production image rebuild was needed for the harness-only correction. C.4 completion does not close Phase 3.4B/C overall or authorize C.5.

## Phase 3.4C.2 — Ingest Agent authentication/startup security (2026-11-29)

**Current-source runtime matrix AUTH-01—09: PASS. No source correction was necessary.** C1 used the pre-auth Streaming image (`surveillance/video-ingest-agent:streaming`, image ID `sha256:fc72e52693da265f148b520b69007df13ca721500614bdebb560caf687945e36`, created 2026-11-24). Fail-closed auth was added later in commit `723435a` on 2026-11-29. The C1 `--rm` container no longer exists, so its effective environment and post-start state cannot be independently inspected. The command explicitly set an empty token; the old image's startup log is explained by its stale binary, not a defect in current source.

Current-source image: tag `surveillance/video-ingest-agent:phase34c2-acceptance-20261129`, ID `sha256:a1528a81d61010eda2e3238e5d1268c1a1c4e23ddc427c43fd724698da966156`, built at `2026-11-29T02:14:58+07:00` from Dockerfile `agents/video-ingest-agent/Dockerfile`, source revision `4bab602b034958aac28948e76d8163415e262437`. No uncommitted changes existed under the agent source directory. Build completed `cargo build --release --locked`.

| ID | Observed result | Status |
|---|---|---|
| AUTH-01—03 | Missing, empty and whitespace-only token each exited 1 with a non-secret configuration error; inspected container state was `exited`, no port bindings, and containers were removed | PASS |
| AUTH-04 | Required mode with synthetic token reached `running` state | PASS |
| AUTH-05—07 | Protected `/v1/pipelines`: missing Bearer 401, incorrect Bearer 401, correct Bearer 200 | PASS |
| AUTH-08 | `/health` and `/ready` without Bearer each returned 200 | PASS |
| AUTH-09 | Explicit `legacy` without token returned 200 for protected pipeline listing and emitted the documented warning; `legacy` with a token returned 401 without Bearer and 200 with it | PASS |

Streaming mode is explicitly `required` in `docker-compose.streaming.yml`, and source defaults to `required`; demo Surveillance explicitly chooses `legacy` and retains its existing local token default. Explicit legacy with no token remains a warned compatibility option; the two deployment modes intentionally have different policy requirements. Startup reads token only from `AGENT_API_TOKEN`; Dockerfile does not bake in a token or token file. An equivalent Compose `run -e AGENT_API_TOKEN=` probe against the old image printed only `AGENT_API_TOKEN=present-empty` and `AGENT_AUTH_MODE=required`, confirming that the CLI override does pass an empty value. The original C1 `--rm` container is gone, so its exact runtime environment cannot be independently inspected; the stale binary predates validation regardless.

The matrix is a focused startup/auth acceptance, not full Phase 3.4B closure. Existing focused Rust tests remain historical PASS and were not rerun because source did not change. No Kafka acceptance was performed. Streaming remains private and Phase 3.4C/Phase 3.4 remain open.

## Phase 3.4C.3 — reproducible runtime acceptance harness (2026-11-29 local)

**ENV-01—10: PASS on the final harness/Compose configuration.** Evidence is on the host at `/tmp/phase34c3-acceptance/evidence.jsonl`, final run lines 59—68. Timestamps are UTC 2026-11-28 20:55:48—20:56:43. Source revision was `521edaf667fc726b4038e2b6427275f84f1b0a36`; relevant app build inputs were clean. Image IDs, content fingerprints, unique tags and build metadata are in `images.json` and repeated in each scenario record.

| ID | Preconditions | Expected | Observed | Evidence | Status |
|---|---|---|---|---|---|
| ENV-01 | Generated project, synthetic env file, isolated volumes | Kafka, Keycloak realm discovery and Streaming PostgreSQL ready | All three probes ready; 21.786 s | `evidence.jsonl:59` | PASSED |
| ENV-02 | ENV-01 ready; five current-source images | Identity, Camera, Stream, WebSocket and Ingest Agent report operational readiness | All five ready; Camera readiness was a protected read-only route returning its expected 401 because Camera has no Actuator; 16.145 s | `evidence.jsonl:60` | PASSED |
| ENV-03 | Five unique content-addressed images built/reused | Running containers use image IDs with matching source fingerprint/revision labels | All five IDs/fingerprint labels matched; 0.977 s | `evidence.jsonl:61`, `images.json` | PASSED |
| ENV-04 | Isolated Keycloak/Identity available | Tenant A/B, user A/B and active OWNER memberships provisioned through supported APIs | Two separate identities, tenants and OWNER memberships returned; token values not saved; 1.373 s | `evidence.jsonl:62`, `fixtures.json` (identifiers only) | PASSED |
| ENV-05 | ENV-04 fixture IDs | Cameras persist under their matching tenants and owners | Read-only SQL verified Camera A/Tenant A and Camera B/Tenant B plus OWNER rows; 0.624 s | `evidence.jsonl:63` | PASSED |
| ENV-06 | Test users and direct-grant client exist | Both users obtain valid tenant access tokens accepted by Identity | Both Identity membership endpoints returned 200; token values not persisted; 0.015 s | `evidence.jsonl:64` | PASSED |
| ENV-07 | Isolated Kafka ready | Acceptance utility publishes and consumes one filtered record | One record with v1 headers was read; eventId and correlationId matched. This is not application lifecycle acceptance; 28.869 s | `evidence.jsonl:65` | PASSED |
| ENV-08 | User A token and Tenant A fixture | Authenticated STOMP CONNECT and authorized tenant subscription are established | `/ws` CONNECTED; Tenant A camera-status SUBSCRIBE submitted and socket remained stable for 1.5 s. No application message was published/delivery tested; simple broker did not provide a receipt; 2.737 s | `evidence.jsonl:66` | PASSED |
| ENV-09 | ENV-04/05 fixtures exist | Re-running fixture provisioning is safe/idempotent | Stable user/tenant/Camera IDs returned; Camera Idempotency-Key reused; no duplicate ownership rows; 0.283 s | `evidence.jsonl:67` | PASSED |
| ENV-10 | Dedicated project containers have been used | Stop only this project, preserve volumes and other running states | 10 project containers stopped; unrelated state unchanged; 3.489 s | `evidence.jsonl:68` | PASSED |

Final optional Search/Recording/OpenSearch Compose configuration passed `docker compose ... config -q` but was not built or started. The final smoke containers were removed by `runtime.py cleanup`; the four generated Streaming/Kafka/Keycloak volumes and five uniquely tagged app images remain for reuse. The pre-existing `phase33b1-saas-acceptance-dashboard-it` project remained running and unchanged. Earlier harness failures and corrected causes remain in the evidence log and `RUNTIME_ACCEPTANCE_HARNESS.md`; they do not replace the final passing attempt.

ENV-07 proves Kafka utility operation only; ENV-08 proves authenticated connection/subscription stability only. Kafka application event compatibility, tenant mismatch/missing/partial/unsupported event handling, consumer retry/DLT, cross-tenant message delivery, lifecycle correlation, media pipeline behavior and legacy Surveillance runtime were **NOT RUN**. Phase 3.4C and Phase 3.4 remain open. Phase 3.4B closure status is unchanged by C.3.

## Audit execution record

No tests or runtime checks were executed for Phase 3.4A by request. Historical PASS evidence remains in `docs/TEST_INVENTORY.md` and the roadmap; this document does not repeat or upgrade those results.


### Final E.5 remaining-gates acceptance (2026-12-01)

**MEDIA-E-08: PASS.** On MediaMTX 1.13.1 an established synthetic D publisher session remained present through credential retirement; a new attempt using the retired PUBLISH credential was `AUTH_REJECTED`. Explicit revocation likewise left the established session present immediately, while a new authentication attempt was rejected. The private `POST /v3/rtspsessions/kick/{sessionId}` returned HTTP 200 and removed only the selected session. Existing criteria make automatic revoke-to-kick conditional on an immediate-termination objective; no automatic production hook was added.

**MEDIA-E-10: PASS.** The isolated Stream Service container was independently confirmed exited. A real MediaMTX HLS authentication request with a synthetic invalid principal hit the explicit eight-second client bound (curl exit 28) and returned no media. A `finally` path restored Stream Service to healthy, and a subsequent active READ callback probe returned authorized. This is fail-closed timeout evidence, not an HTTP 401 response. The probe was read-only and made no lifecycle/database changes.

**MEDIA-E-13: PASS.** After a three-sample healthy A/B baseline, synthetic Camera D was rotated through bounded overlap and retirement, then rotated and rolled back. Eight samples covered overlap/retirement and five covered rollback. At each sample both unrelated Cameras returned authorized PUBLIC/PRIVATE master playlists, media playlists and three nonempty segments. Their Agent command IDs and restartCount=4 remained unchanged; the exact A/B lease rows were unchanged. This is sampled continuity evidence and does not claim uninterrupted playback between samples. The historical 78-restart observation coincided with FFmpeg RTSP ANNOUNCE 401 rejection; the synthetic RTSP source was readable, making source instability an unsupported explanation. The old probe's live Agent identity reuse could collide with the owned pipeline; the historical per-attempt secret/generation was not retained, so no more specific credential value is inferred. After service recovery the A/B baselines and full sampled continuity were healthy. No production code correction was necessary.

A value-free scan of all 12 isolated E5 container logs and retained evidence found zero configured-secret values, JWTs, or unmasked RTSP userinfo. Four Agent log RTSP userinfo matches were the existing `***` mask. Previous valid MEDIA-E-01—07 and E-09—12 evidence was reused; historical failed/inconclusive rows remain. All isolated E5 containers were stopped; dedicated volumes, verified images and evidence were preserved; unrelated containers were unchanged. Root filesystem free space: 34 GiB. No application tests or image rebuilds were run for these harness-only scenarios.

Residual limitations: established RTSP sessions survive retirement/revocation until the client reconnects or an operator targets the exact session; automatic revoke-to-kick is not implemented because it is not mandatory in the current criteria. Docker/OS administrators and the MediaMTX workload remain trusted; callback peer identity is IP/topology based. Agent process arguments can expose media URLs to privileged host/container inspectors. The maintained deployment remains on internal auth and needs a coordinated maintenance/reconnect rollout. Full Surveillance runtime remains optional and NOT RUN.

**Historical E.5 disposition (2026-12-01):** E.5 and E closed after the remaining mandatory gates passed. F.1–F.4 subsequently closed; the current Phase 3.4 disposition is recorded at the top and in the F.4 section.

### Current final acceptance disposition (2026-12-01)

The MEDIA-E-08, E-10 and E-13 table rows above supersede the dated PARTIAL/INCOMPLETE observations below them. Failed attempts remain intact in append-only evidence. E.5 and Phase 3.4E are closed only for the listed mandatory scope; optional full Surveillance runtime remains NOT RUN.

## Phase 3.4F.1 — Streaming lifecycle duplicate and ordering acceptance (2026-12-02)

| Requirement | Expected behavior | Evidence / result |
|---|---|---|
| Duplicate status delivery | An equal or older per-Camera event timestamp does not mutate status or publish another status snapshot. | `CameraStatusTenantEventTest.duplicateOrOutOfOrderStreamStatusDoesNotMutateOrRepublish`; PostgreSQL committed-redelivery rowcount 0. **PASS** |
| Out-of-order status | A later source event timestamp wins even when the older event executes after it; the domain event timestamp, not a newer/forged Kafka header timestamp, orders status. | `CameraStatusOrderingPostgresAcceptanceTest.staleAndDuplicateUpdatesCannotOverwriteNewerStateAcrossTransactions`; `StreamEventConsumerOrderingTest`. **PASS** |
| Transaction interruption | A rolled-back status/watermark update remains eligible for retry; a committed update suppresses redelivery. | PostgreSQL 16.13 independent-transaction acceptance. **PASS** |
| Deleted Camera lifecycle | Stale REGISTERED/UPDATED events cannot reacquire auto-start after the persisted owner endpoint reports DELETED. | `CameraEventsConsumerTenantTest.staleRegisterAndUpdateAfterDeletionCannotRecreateAutoStartLease`. **PASS** |
| Repeated external pipeline reconciliation | Repeated auto-start reconciliation uses the same consumer lease and existing Camera-keyed session/pipeline. | `StreamManagerLeaseTest.duplicateAutoStartReconciliationReusesPipelineAndStableLeaseIdentity`; prior shared-lease evidence reused. **PASS** |
| Tenant isolation | Status writes remain scoped to the persisted Camera tenant; stale lifecycle handling requires the current persisted owner/tombstone. | Existing tenant-ownership checks reused; F.1 status unit tests use the tenant-qualified update. **PASS for focused scope** |

The existing `lastStatusChangedAt` field is the durable per-Camera watermark and is updated atomically with status using a strict conditional update. A separate durable event inbox was not necessary for these state-reconciliation operations. Older and equal-time events are ignored; for distinct events with the same timestamp, the first database update wins. Kafka/DB/WebSocket notification delivery is still at-least-once: snapshots can be repeated, and the current DB/Kafka boundary can lose or duplicate a notification across interruption. This is not an exactly-once guarantee. The F.1 physical consumer-restart redelivery gate passed under F.2 and is recorded below. Broader Agent/lease restart reconciliation and distributed fencing remain outside F.1.

## Phase 3.4F.2 — Retry, DLT and replay acceptance (2026-12-02)

| Requirement | Acceptance evidence | Result |
|---|---|---|
| In-scope topic retry budgets and scope | `StreamingKafkaRetryPolicyTest`; policy is 1s × 3 retries for `camera.events`, `stream.events`, `camera.websocket.events`, `stream.websocket.events`; unrelated topics rejected | PASS (focused test) |
| Production handler wiring | Camera/Stream/WebSocket `compileJava`; handler maps exhausted records to `<topic>.DLT` on source partition | PASS (compile); broker runtime below |
| Retry exhaustion / DLT origin metadata | Isolated Kafka 3.9.1 + Camera Service; three retries, DLT topic/partition, event ID/tenant/original offset preserved | **PASS** |
| Authorized replay after dependency recovery | Local operator task republishes selected source record; normal Camera listener applies it after PostgreSQL recovery | **PASS** |
| Unauthorized replay | OS identity outside the protected allowlist cannot publish; source offset unchanged | **PASS** |
| Duplicate replay protection | Same DLT coordinate refused; no additional source record | **PASS** |
| Stale DLT replay and valid follow-up | Older event leaves newer Camera state unchanged; later valid lifecycle event is processed | **PASS** |
| Actual Kafka redelivery after physical consumer restart (closes remaining F.1 gate) | Uncommitted event observed before SIGKILL; after restart and Kafka's 45-second member timeout the same pending offset is processed and committed | **PASS** |

The DLT operator procedure, ownership and retention/monitoring requirements are documented in [`KAFKA_DLT_OPERATIONS.md`](KAFKA_DLT_OPERATIONS.md). No exactly-once claim is made. **Phase 3.4F.1 and F.2 are PASS / CLOSED** for the documented criteria and evidence at `acceptance-evidence/phase34f2-20261202/`. Production DLT ACLs/retention/alerts remain deployment requirements; the isolated broker did not configure them.

## Phase 3.4F.3 initial READ-blocked attempt (2026-12-02; superseded)

| Mandatory scenario | F.3 result | Evidence / disposition |
|---|---|---|
| Healthy two-Camera baseline: one output-ready pipeline per active Camera, persisted ownership, scoped credentials, PUBLIC/PRIVATE HLS | **BLOCKED** | MediaMTX had two ready canonical RTSP paths receiving bytes, but Agent output probes received RTSP 401, had no output-ready timestamps, scoped READ readiness was false, and playlist fetches returned 404. |
| Stream Service restart with active Agent pipelines | NOT RUN | Deferred because baseline was not healthy. |
| Agent restart with persisted active leases | NOT RUN | Deferred because baseline was not healthy. |
| Missing pipeline recovery | NOT RUN | Deferred because baseline was not healthy. |
| Orphan pipeline cleanup | NOT RUN | No fault injection performed. |
| Repeated reconciliation has no duplicate pipelines or leases | NOT RUN | No stable baseline to compare. |
| Final desired lease removal cleans up its pipeline | NOT RUN | No final-demand scenario performed. |
| Recovery uses current scoped credential generation | NOT RUN | Generation-1 credentials were present; output-probe/HLS authorization did not pass. |
| Other Camera continuity and tenant isolation | PARTIAL / NOT ACCEPTED | Persisted ownership and canonical paths were distinct; sustained continuity through recovery was not measured. |

The failed first baseline and its NOT RUN scenario rows are retained as historical evidence in `acceptance-evidence/phase34f3-20261202/evidence.jsonl`; they are superseded by the final acceptance below.

## Phase 3.4F.3 final Stream recovery and reconciliation (2026-12-03)

| Mandatory scenario | Result | Evidence |
|---|---|---|
| Two-tenant scoped output-ready baseline and protected HLS | **PASS** | Two RUNNING pipelines; each PUBLIC/PRIVATE path returned master and media playlists plus three nonempty HTTP 200 segments. |
| Stream Service restart with active Agent pipelines | **PASS** | Converged in 14.58 s; command identities and four lease rows unchanged; no Agent pipeline restart. |
| Agent restart with active leases | **PASS** | Converged in 20.54 s; same two identities and leases. |
| Missing pipeline recovery | **PASS** | Recovered in 9.02 s under the same command identity. |
| Orphan cleanup | **PASS** | Camera B demand removed while Stream Service was stopped; its Agent pipeline was absent within the 12 s observation bound; Camera A pipeline/lease remained. |
| Repeated reconciliation | **PASS** | Three samples retained exactly two pipelines and four leases. |
| Final desired lease removal | **PASS** | Zero Agent pipelines remained; persisted Camera ownership remained. |
| Current scoped credential generation | **PASS** | Both publishers and output probes used generation-1 PUBLISH/READ credentials bound to their canonical tenant/Camera paths. |

READ 401 cause: the F.3 state initially reused a pre-E.3 Agent image that ignored per-pipeline output-probe credentials and attempted ffprobe with PUBLISH material. The already verified E.5 image corrected the fixture; production Agent code was unchanged. Synthetic MediaMTX credentials were safely regenerated without changing the persisted credential encryption key. Two Stream Service defects were fixed: startup cleanup now deletes only unowned LEGACY leases, and scheduled reconciliation stops Agent pipelines absent from desired leases while preserving existing pipelines if Agent listing is unavailable. Focused tests: repository cleanup 1/1; StreamManager lease class 12/12; all passed. Secret scan: 12 isolated container logs, 4.24 MB, zero configured secret, JWT/Bearer, grant-query or unmasked RTSP userinfo matches; the initial broad scan's only match was the nonsecret Keycloak admin username. All project containers were stopped; volumes and evidence preserved; unrelated environments unchanged; root free space 28 GiB. **F.3 PASS / CLOSED at the F.3 checkpoint; superseded by the F.4 result below.**

## Phase 3.4F.4 — Deployment ownership acceptance (2026-12-03)

| Requirement | Acceptance evidence | Result |
|---|---|---|
| Enforce one active StreamManager owner for Agent-backed media pipelines | PostgreSQL 16.13 session advisory-lock test with independent lock holders: second holder rejected until owner release, then accepted; 1/1. Startup acquires before lease cleanup. | **PASS** |
| Fail closed when ownership is unavailable or lost | Lock unit tests (3/3), StreamManager lease tests (14/14), and worker guard tests (7/7); no lease mutation or Agent command proceeds after loss, and the stale worker emits no failure lifecycle event. | **PASS** |
| Distinguish pipeline ownership from multi-instance HTTP playback | Reused Phase 3.3C.3 last-slot concurrent HTTP admission evidence; viewer sessions/quota remain tenant-scoped and PostgreSQL-coordinated. No quota code changed. | **PASS / REUSED** |
| Verify current acceptance image provenance | Stream Service image rebuilt after F.4 Java changes and its image context fingerprint matched current build context. Agent source was unchanged and existing Agent image fingerprint matched. No containers were started. | **PASS** |
| Preserve production/deployment boundary | Maintained deployment left unchanged; MediaMTX stays private and current deployed auth remains internal. | **PASS** |

The maintained Compose profile can be scaled by an operator, so Compose declaration alone is not the guard. Every Agent-enabled Stream Service process must acquire the same PostgreSQL session lock before cleanup or pipeline control; startup fails for a competing instance. A 5-second monitor closes the process after lock-connection loss, while manager/worker guards reject operations at use sites. This is a singleton mechanism, not distributed fencing; deployment must keep all contenders on the same authoritative PostgreSQL database. A database/network partition can delay shutdown until its connection is detected, and no fencing token protects an external Agent from a command already in flight. Multiple active media-control owners or independent DBs require a separate fencing design before deployment.

**F.4 and Phase 3.4: PASS / CLOSED for documented mandatory criteria.** Historical C1 optional/not-run observations, full Surveillance deployment runtime, Search/Recording/OpenSearch, full regression/load tests and public ingress remain out of scope; their status is not silently changed. Production operational items are assigned to Phase 3.7.
