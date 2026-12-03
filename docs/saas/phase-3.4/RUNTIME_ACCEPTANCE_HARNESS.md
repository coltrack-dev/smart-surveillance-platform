# Phase 3.4 Runtime Acceptance Harness

## Purpose and status

The reusable harness lives in `scripts/phase34-acceptance/`. It composes the maintained `docker-compose.streaming.yml` baseline with test-only overrides; it does not alter the demo deployment. ENV-01—10, C.4 KAFKA-01—10, C.5 WS-01—03, D MEDIA-D-01, E.2 callback/network, E.3 scoped distribution/runtime, E.4 rollout/rollback and E.5 mandatory rotation gates passed in isolated projects. Phase 3.4B/C/D/E and F.1—F.3 are PASS / CLOSED for their stated scopes. F.2 runtime acceptance includes actual Kafka redelivery after physical consumer restart. F.3's initial READ-blocked attempt is retained as history; the corrected baseline and recovery acceptance are recorded below.

The ENV smoke proves isolated infrastructure/app readiness, image provenance, API-provisioned fixtures, Kafka utility publish/read, authenticated STOMP connection/subscription, fixture repeatability and project-scoped stop. C.4 proves application lifecycle/DLT processing; C.5 proves actual tenant-specific WebSocket delivery, persisted-owner routing, forged-claim rejection and redaction. These control-plane acceptance runs do not prove media isolation or live Surveillance deployment behavior.

## Phase 3.4D MEDIA-D-01 — passed 2026-11-29

The first authorized HLS request returned HTTP 401. Spring Security TRACE established that the external playback `REQUEST` matched the permitted `/broadcast-play/**` policy, while the resulting `/error` `ERROR` dispatch was rejected by `anyRequest().authenticated()` with an empty Bearer challenge. The correction permits only `DispatcherType.ERROR`; it does not permit an external anonymous playback request. After that mask was removed, the underlying 503/reconnect behavior was traced to Agent readiness and health probes using the publish-only RTSP URL. MediaMTX correctly denied publisher reads. The Agent now forms a separate reader-authenticated probe URL only when the output authority matches its configured MediaMTX host and port. FFmpeg's publisher URL and MediaMTX ACLs remain unchanged.

Acceptance reruns also found setup issues in the harness: persisted Broadcasts could leave an in-memory StreamManager worker holding the previous synthetic Camera source, and rewritten HLS variant references include a grant query after `.m3u8`. The harness now disables Broadcast consumers, waits for the stream sessions to stop, changes the fixture sources, then reacquires the leases. It retries transient media transport timeouts within the existing readiness bound and checks the parsed URL path extension independently from its grant query.

Final MEDIA-D-01 evidence records both tenants' canonical RTSP publish paths; authorized master, media playlist and nonempty segment responses (HTTP 200; 347,048 bytes per segment); PUBLIC A and authorized PRIVATE B playback; unauthorized PRIVATE admission, cross-tenant grant substitution and revoked grant (each HTTP 401); viewer session usage (A=1, B=0 after B revocation); absent UUID-only aliases for new OIDC streams (404); publisher read denial and reader publish denial (401 each); and no MediaMTX host port binding. It preserves permanent URLs and iframe behavior through the existing Broadcast route; tenant paths are not authorization credentials. Evidence contains no tokens or RTSP userinfo and is mode 0600.

Historical focused path, grant, membership, revocation and quota tests were reused. Two exact `StreamManagerLeaseTest` methods passed for concurrent acquisition reuse and release while another consumer remains. One exact Spring security regression method passed for permitted playback REQUEST and ERROR dispatch. Three focused Rust `output_probe_*` tests passed. The runtime run used verified application images and rebuilt only the Ingest Agent after its source change. Dedicated acceptance containers were stopped after verification; volumes were preserved. Browser E2E is not required by the current 3.4D criteria and was not run.

## Architecture and isolation

- Base: `docker-compose.streaming.yml`; the obsolete root `docker-compose.yml` and fixed-name `docker-compose.demo.yml` are not used.
- Harness overlays: `scripts/phase34-acceptance/compose.override.yml` and `compose.optional.yml`.
- Project name defaults to `phase34c3-*`; use `phase34c4`, `phase34c5` or `phase34d` for fresh later-phase resources. Compose creates project-prefixed networks and volumes. Host-published ports are selected dynamically and bound to `127.0.0.1`.
- Required services: dedicated Kafka, Streaming PostgreSQL, Keycloak and Keycloak PostgreSQL; then MediaMTX, Ingest Agent, Identity, Camera, Stream and WebSocket services. Gateway/player, publishers, inference and Surveillance services are not started.
- Synthetic passwords, signing keys and tokens are generated locally. Private harness state defaults to `/tmp/phase34c3-acceptance` with directory mode 0700 and files mode 0600. OIDC access tokens are passed in memory to API/STOMP clients and are not persisted. `fixtures.json` contains only fixture identifiers and test identity metadata.
- Fixture tenant/user creation uses the isolated Keycloak admin API; tenants are created through Identity's organization API; Cameras are created through Camera's authenticated API using each user's token and tenant selector. SQL is used read-only to verify persisted Camera owner and active OWNER membership rows. The synthetic RTSP source targets loopback port 1 and `autoStart=false`; it is never opened.
- Kafka is a dedicated broker in the Compose project. ENV-07 uses `phase34c3.acceptance.*`, a unique topic and a unique consumer group. Application event topics are not touched.
- The STOMP client uses the existing `/ws` endpoint and `/topic/tenants/{tenantId}/cameras/status` destination. Spring SimpleBroker did not return a SUBSCRIBE receipt in this runtime; ENV-08 therefore verifies CONNECTED, a submitted authorized SUBSCRIBE and a stable 1.5-second connection without STOMP ERROR/close. No application event is published or delivered.

## Prerequisites and resource notes

- Docker Engine and Compose V2 with permission to access the Docker daemon.
- Python 3.10+ standard library; Node.js with the repository's installed `@stomp/stompjs` package under `frontend/node_modules`.
- The baseline Kafka, PostgreSQL, Keycloak, MediaMTX, Rust and Java base images. First build is sequential and can take several minutes per Java module; use available disk/memory checks before running it.
- This run began with 16 GiB free disk and about 17 GiB available memory. The end-of-run host report showed about 12 GiB free and 16 GiB available. A sampled infrastructure snapshot showed Keycloak ~720 MiB, Kafka ~347 MiB and both PostgreSQL containers ~98 MiB combined; this is not a peak measurement. Four isolated named volumes remain for repeatability.
- The harness does not delete Docker images. The five uniquely tagged app images are retained so exact source fingerprints can be reused. No existing project/image tag is overwritten.

## Reproduce the required smoke

Run from the repository root:

```bash
python3 scripts/phase34-acceptance/runtime.py prepare
python3 scripts/phase34-acceptance/runtime.py build
python3 scripts/phase34-acceptance/runtime.py smoke
```

`prepare` generates isolated state, synthetic credentials and dynamic loopback ports. `build` builds/reuses only Identity, Camera, Stream, WebSocket and Ingest Agent images for the required acceptance group. `smoke` waits on actual Kafka/Keycloak/PostgreSQL and application HTTP readiness, provisions fixtures, executes ENV-01—10, then stops the exact Compose project. Camera readiness uses its protected read-only list route and expects 401 because Camera does not include Spring Actuator. Loopback Python HTTP requests bypass ambient host proxies explicitly.

To provision fixtures separately or start groups manually:

```bash
python3 scripts/phase34-acceptance/runtime.py up infra
python3 scripts/phase34-acceptance/runtime.py up apps
python3 scripts/phase34-acceptance/runtime.py provision
python3 scripts/phase34-acceptance/runtime.py stop
```

Optional Search/Recording/OpenSearch support is configured separately and was **not built or started** for C.3:

```bash
python3 scripts/phase34-acceptance/runtime.py build --optional
python3 scripts/phase34-acceptance/runtime.py up optional
```

This profile adds a dedicated Recording PostgreSQL database/volume and a single-node, security-plugin-disabled OpenSearch instance. All published ports remain loopback-only; the profile uses synthetic Wasabi placeholders with Recording S3/export/cleanup disabled. Search currently hardcodes OpenSearch at `localhost:9200`, so the test-only profile shares Search's network namespace with OpenSearch and forwards Search's API port through that namespace. Its Compose merge is statically validated; runtime acceptance and Search/Recording image build are NOT RUN.

## Reusable Kafka utilities

`kafka_utility.py` offers `publish` and `read` CLI commands. Publishing reads one JSON request from stdin and prints only topic/event/correlation identifiers and metadata-presence state; payload values are never echoed. Default topic access is restricted to the dedicated acceptance namespace; application topic access requires the explicit `--allow-application-topic` flag.

Supported header modes: `legacy`, `v1`, `wrong-tenant`, `missing-tenant`, `partial`, and `unsupported`. The helper supports event ID and correlation ID filters with bounded reads. This is a test utility only; it does not alter production event contracts. Example request shape (use synthetic values):

```json
{"topic":"phase34c3.acceptance.example","mode":"v1","metadata":{"eventType":"AcceptanceSmokeEvent","schemaVersion":1,"resourceId":"<uuid>","tenantId":"<uuid>","correlationId":"<synthetic-id>"},"payload":{"scenario":"example"}}
```

## Provenance, evidence and cleanup

Images are tagged by relevant source-content SHA-256, and each image carries source revision, content fingerprint, build timestamp and working-tree labels. The manifest records image tag/ID, source revision, relevant changed files, Dockerfile, build context and fingerprint. Git revision alone is not considered sufficient. The build inputs for the C.3 application images had no dirty source files; unrelated untracked repository data was excluded and left untouched.

Structured evidence is JSON Lines at `/tmp/phase34c3-acceptance/evidence.jsonl` for historical C.3 runs. C.4 evidence is persisted under `acceptance-evidence/phase34c4-20261129/`; the original log and separate `evidence.recovered.jsonl` are retained, with image manifest in `images.json`. Set `PHASE34_ACCEPTANCE_EVIDENCE_DIR` to select a persistent host directory. Set `PHASE34_ACCEPTANCE_IMAGE_MANIFEST` to reuse a verified manifest and `PHASE34_ACCEPTANCE_STATE_DIR` before `prepare` to select state. Evidence contains fixture identifiers and event IDs but no credentials or raw payload. Retain these records for phase review; clean them only after the phase's required results have been copied to the durable project record and retention is approved. Containers are not the evidence store.

To run the isolated C.4 Kafka acceptance independently (only after verifying space and image manifest):

```bash
export PHASE34_ACCEPTANCE_PROJECT_PREFIX=phase34c4
export PHASE34_ACCEPTANCE_STATE_DIR=/tmp/phase34c4-acceptance
export PHASE34_ACCEPTANCE_IMAGE_MANIFEST="$PWD/acceptance-evidence/phase34c4-20261129/images.json"
export PHASE34_ACCEPTANCE_EVIDENCE_DIR="$PWD/acceptance-evidence/phase34c4-20261129"
python3 scripts/phase34-acceptance/runtime.py prepare
python3 scripts/phase34-acceptance/runtime.py build
python3 scripts/phase34-acceptance/runtime.py kafka-01
python3 scripts/phase34-acceptance/runtime.py kafka-acceptance --remaining
```

After a specific failed scenario, the harness also accepts repeated `--scenario KAFKA-NN` flags; selective retries require a prior failed result and a passing KAFKA-01 for the same project. The Spring JSON `__TypeId__` serializer header is separate from application-level v1 lifecycle metadata. The runtime utility emits the production payload type header as well as whichever lifecycle metadata mode is under test.

## Phase 3.4B final authentication acceptance

The C2 current-source image evidence for AUTH-01—09 remains valid for unchanged auth/startup code. The final review found that `PipelineStatus.outputUrl` could expose RTSP publish credentials. After changing only `agents/video-ingest-agent/src/ffmpeg.rs`, the Ingest Agent alone was rebuilt as `surveillance/video-ingest-agent:phase34b-final-20261129` (`sha256:726b1856a06d61218aaa89c56b2254d00a8e66044945676b10b48e95c235aadb`). Its output URL now uses the existing URL redaction helper.

The focused loopback runtime matrix is implemented by `scripts/phase34-acceptance/agent_auth_runtime.py`; it creates no volumes and only binds dynamically selected ports to `127.0.0.1`. It checks missing, malformed and incorrect Bearer on start/list/get/stop; confirms unauthorized requests with invalid body and path are rejected before extraction; verifies rejected start/stop leave pipeline state unchanged; checks protected metrics/HLS and public status-only health/readiness; exercises legacy mode with and without a configured token; and verifies that a replaced agent rejects its old token on every protected pipeline route. Synthetic source, publisher and bearer markers are scanned in responses, error/status bodies, metrics and captured container logs. Output JSONL contains status codes, image/source digests and boolean outcomes only.

Generated containers were stopped and removed; no images, volumes or existing projects were removed. Final evidence: `acceptance-evidence/phase34b-auth-20261129/evidence.jsonl`. One early helper attempt sampled status before `outputUrl` populated; that superseded harness failure remains in JSONL and corrected final runs passed. Agent bearer replacement is restart/reconfiguration-based; live token revocation is not implemented.

### C.4 initial runtime result (2026-11-29; superseded below)

The reused C.3 Kafka volume contained a malformed application record at offset 0 and was not used for C.4. Fresh project `phase34c4-20261129051146` used new Kafka and database volumes; C.3 resources remained preserved. Camera source changed after C.3, so only Camera Service was rebuilt; its focused transaction-path test passed. Other application images reused exact content fingerprints. KAFKA-01 observed a Camera status transition and unchanged persisted owner; its first-only process returned nonzero due a result-count bug, corrected in the harness. KAFKA-02—06 and -09—10 passed. KAFKA-07 initially appeared unresolved due the harness bug described next; C.4 completion was established only after the later selective KAFKA-07 rerun. Historical failed records remain in the evidence log. The dedicated containers were stopped; project volumes and images are preserved. Root free space was 12 GiB at last check, below the 30 GiB preferred target but at the absolute resume minimum.

### C.4 KAFKA-07 resolution and final status (2026-11-29)

**Root cause: acceptance harness false negative, not an application validation, retry or DLT publication defect.** `kafka_utility._headers(mode="partial")` correctly emits only `eventId` and `schemaVersion`; the intended malformed-v1 record therefore has no `correlationId` header. `KafkaEventMetadata.from(record)` sees a versioned record, requires missing `eventType` and throws `InvalidEventMetadataException`; it does not downgrade to legacy. Camera's `camera-service` consumer deserializes the JSON using Spring's `__TypeId__` header, then rejects metadata before any status mutation. The configured `DefaultErrorHandler` treats this listener exception as retryable, using `FixedBackOff(1000 ms, 3 retries)`, and invokes `DeadLetterPublishingRecoverer` to `stream.events.DLT` on the source partition. Sanitized consumer logs for the final source offset show three retry seeks. The DLT headers identify `ListenerExecutionFailedException` with cause `KafkaEventMetadata$InvalidEventMetadataException`, original consumer group `camera-service`, original topic `stream.events`, partition 0 and original offset 16.

The old acceptance matcher incorrectly required both eventId and correlationId in DLT. That requirement is invalid for KAFKA-07 because correlationId is deliberately absent from the partial metadata fixture. The first correction also assumed the Kafka console formatter would print a `Headers:` marker and original-offset header on the position line. In fact, the unique eventId header is printed beside the DLT position, while original-record headers are emitted on subsequent lines with the DLT exception metadata. The final parser associates those lines with the matching positioned record through the next DLT position, decodes `kafka_dlt-original-offset`, and checks it against the source offset. It stores no raw payload. The source record was `stream.events` partition 0 offset 16, eventId `5284dede-3f68-485f-97ab-941c90777ed7`; matching DLT record was `stream.events.DLT` partition 0 offset 6 with original offset 16. Persisted Camera status remained ONLINE before/after and persisted Tenant A ownership remained unchanged. A valid follow-up v1 event was then processed at `stream.events` partition 0 offset 17 (eventId `5febe112-c9a6-4459-bf64-3ba69e91c1eb`), changing its isolated Camera status ONLINE to ERROR with ownership unchanged.

**Final C.4 matrix: KAFKA-01—10 PASSED.** No production application code changed for this resolution, so no application image rebuild or Java test rerun was needed. The only changed components were the acceptance runtime/Kafka utility. `python3` AST syntax validation and `git diff --check` passed. All five application image IDs/fingerprints were reverified; the Camera image is `sha256:146ff116c88528b0a175f3a14176ef3822a087dd94c3276f192070ec25ad27cb` / `0545e1bf5a4fbfd5184a399175623eb78fee56610c0a8c0180134d08427332bd`; other images remain as listed in the evidence manifest. Evidence is persisted in `acceptance-evidence/phase34c4-20261129/`, including the original attempts and recovered JSONL records. The selective reproduction command was:

```bash
PHASE34_ACCEPTANCE_STATE_DIR=/tmp/phase34c4-acceptance-rerun \
PHASE34_ACCEPTANCE_PROJECT_PREFIX=phase34c4 \
PHASE34_ACCEPTANCE_IMAGE_MANIFEST="$PWD/acceptance-evidence/phase34c4-20261129/images.json" \
PHASE34_ACCEPTANCE_EVIDENCE_DIR="$PWD/acceptance-evidence/phase34c4-20261129" \
python3 scripts/phase34-acceptance/runtime.py kafka-acceptance --scenario KAFKA-07
```

The command also ran `KAFKA-07-RECOVERY`. Root free space remained 12 GiB; Docker reported 2.866 GiB build cache, retained without pruning during this acceptance. All C4 containers were stopped; dedicated Kafka/database/Keycloak volumes and verified images were retained. Search, Recording, Analytics and OpenSearch were not started. C.4's Kafka objective is complete; this does not close Phase 3.4B, Phase 3.4C overall or Phase 3.4.

## C.5 tenant-safe WebSocket fanout result (2026-11-29)

Final fresh project: `phase34c5-20261129064055`. It passed image provenance, isolated infra/application readiness, fixture ownership, WS-01—03 and project-scoped stop. WS-01 delivered a valid v1 status to the persisted owner's authenticated destination exactly once, gave the other tenant zero deliveries and redacted `reason`. WS-02 rejected a forged tenant claim with zero deliveries. WS-03 delivered a headerless legacy status to the persisted owner only and redacted `reason`. Ten final-project containers were stopped; unrelated container state stayed unchanged. C.5 Kafka/PostgreSQL/Keycloak volumes remain preserved. Exact scenario results and image IDs are in `acceptance-evidence/phase34c5-20261129/evidence.jsonl`.

The runtime exposed that `websocket_runtime` had no access to `public.cameras`, by design, while `CameraTenantLookup` queried that table directly. Camera V6 now supplies `public.resolve_camera_tenant(UUID)`, a stable security-definer function pinned to `pg_catalog, public`; the admin role bootstrap grants the WebSocket role `public` schema USAGE, and V6 grants function EXECUTE. The role still has no direct Camera table privileges. The focused `CameraTenantLookupTest` passed. Only Camera and WebSocket application images were built for these source changes. Final C.5 IDs: Camera `sha256:3a9bdb8936af9a8fbaa4abf984b0220030f506b7a7ea6734041fff5b39aaabf8`; WebSocket `sha256:a3cfabb1161d2402bedd3adc2732526897d9a754d20985171136b20d8079e031`. The other three services reused their exact C.4 IDs.

The first C.5 project had failed attempts caused by a wrong topic and the missing schema grant. It remains stopped with its volumes preserved. A fresh final project was used after both corrections; all attempts remain in the C.5 evidence JSONL. One interim fixture evidence line was scrubbed of token values, and a token-pattern scan of the evidence returned no matches. C.4 KAFKA-01—10 was not rerun.

To reproduce C.5 with a fresh isolated project and the retained C.4 manifest:

```bash
export PHASE34_ACCEPTANCE_PROJECT_PREFIX=phase34c5
export PHASE34_ACCEPTANCE_STATE_DIR=/tmp/phase34c5-acceptance
export PHASE34_ACCEPTANCE_IMAGE_MANIFEST="$PWD/acceptance-evidence/phase34c4-20261129/images.json"
export PHASE34_ACCEPTANCE_EVIDENCE_DIR="$PWD/acceptance-evidence/phase34c5-20261129"
python3 scripts/phase34-acceptance/runtime.py prepare
python3 scripts/phase34-acceptance/runtime.py build --service camera-service --service websocket-service
python3 scripts/phase34-acceptance/runtime.py websocket-fanout
```

The build selector verifies/reuses exact fingerprints and builds only if Camera or WebSocket source inputs differ. `websocket-fanout` runs the focused matrix, stops only its project containers and keeps its named volumes. Do not run C.4 Kafka scenarios as part of C.5.

Safe default cleanup removes only generated project containers and its network, retaining its named volumes and images:

```bash
python3 scripts/phase34-acceptance/runtime.py cleanup
```

Explicit volume deletion is separately available and is not part of the smoke command:

```bash
python3 scripts/phase34-acceptance/runtime.py cleanup --remove-volumes
```

The second command permanently deletes volumes whose Compose project label is the generated `phase34c3-*` project; check the state file and evidence location first. Never substitute broad Docker cleanup commands.

## Phase 3.4E.2 foundation validation (2026-11-29)

Evidence is in `acceptance-evidence/phase34e2-20261129/evidence.jsonl`. PostgreSQL 16.13 was installed locally and an isolated temporary cluster was created under `/tmp/phase34e2-pg16-validation`; no Compose or existing databases were used. The actual Flyway library applied Stream migrations V1–V6 to a separate fresh database. A second isolated database was used for runtime-role grants, constraint probes, rollback and two PostgreSQL-backed concurrency tests. Both temporary database instances are stopped after verification; their `/tmp` files are retained. No Docker container, image or volume was started, rebuilt or removed.

At the earlier E.2 checkpoint the callback was dormant and live network/runtime checks were NOT RUN; that historical checkpoint remains recorded in the evidence log. The final acceptance used `scripts/phase34-acceptance/phase34e2-callback.compose.yml` with project `phase34e2-final-20261129`, a separate internal application network and `media-auth` network, isolated PostgreSQL volume, existing verified Camera/MediaMTX images, and a uniquely tagged Stream Service image. It did not compose the maintained Streaming deployment or enable its MediaMTX HTTP auth.

Final live result: MediaMTX 1.13.1 at `10.244.35.2` called Stream Service at `.3`; successful canonical publish/read from both tenants proved the configured peer reached the servlet peer guard. RTSP readers decoded a frame; HLS playlist and media segment requests for both tenants returned 200. Wrong-secret, cross-tenant publish/read, action substitution, revoked credential, blank/wrong peer configuration, callback unavailable and Camera ownership unavailable were denied. Application-network and non-MediaMTX media-auth peers with valid synthetic credentials plus forged XFF received 403. UUID-only read alias reached the path lookup and returned 404 because no synthetic publisher existed on that alias. MediaMTX/Stream had no host port bindings; only those two containers joined `media-auth`. The Gateway 404 evidence was reused from its focused test. Docker administrator and trusted MediaMTX assumptions remain; this is IP topology control, not cryptographic workload identity.

The prior focused runs executed 9 Stream Service HTTP/controller/crypto cases, 2 PostgreSQL lifecycle-concurrency cases, 1 Flyway migration case and 1 Gateway route case. E.2 finalization added one constructor context test (1 source method / 1 execution) and one fixture helper method executed twice (issue then revoke; both executions passed). The 18 prior H2/service cases and all B/C/D acceptance were reused without rerun. Initial setup failures and their corrections are recorded in `docs/TEST_INVENTORY.md`; all final selected checks passed. E.3 credential distribution, PUBLIC/PRIVATE Broadcast use of scoped credentials and E.4/E.5 rotation/runtime scenarios remain pending.

## Phase 3.4E.3 isolated runtime attempt (2026-11-29)

Static Compose validation passed. A fresh project `phase34e3-final-20261129` started only its isolated PostgreSQL 16.13, Keycloak 26.8.2, Camera Service, Stream Service, MediaMTX 1.13.1, Agent and synthetic RTSP source containers. Camera V1–V5 and Stream V1–V6 applied successfully; both applications reached started state with scoped mode. The first identity seed attempt hit the existing deferred active-OWNER invariant because each init SQL statement autocommitted; the fixture was corrected to insert user, tenants and memberships in one transaction, and the isolated database fixture then committed successfully.

The mandatory workload did not begin: Keycloak's imported synthetic user/client returned `unauthorized_client` / `invalid_client` while requesting an application token. Admin CLI connectivity was separately confirmed and used only to inspect/reset synthetic client/user state; no application authentication was bypassed. No Camera Service create, StreamManager acquisition, Agent publish/probe, Broadcast creation, playback grant, HLS playlist/segment or scoped cross-tenant request occurred. This is a harness blocker, not an application acceptance pass. The exact sanitized attempt is retained in `acceptance-evidence/phase34e3-20261129/evidence.jsonl`; no token, password, client secret or credential URL is present. All project containers were stopped; its two dedicated database volumes and images were preserved. No unrelated container state changed.

## Phase 3.4E.3 resumed runtime acceptance (2026-11-30)

**E.3 runtime: PASS / CLOSED for distribution and client integration.** The exact Keycloak fixture cause was that `docker/keycloak/realm-streaming-dev.json` configures `streaming-vue` with Direct Access Grants disabled, while the established acceptance harness uses a dedicated `phase34c3-acceptance-cli` public client with direct grants. The earlier host binding 18180 also belonged to an unrelated running Keycloak. A fresh project `phase34e3-authfix-20261129`, fresh dedicated PostgreSQL state and loopback port 18181 fixed both harness issues; Keycloak readiness, issuer/audience/verified-email claims and normal Camera API access for Tenant A/B passed. No app authentication was bypassed.

The PostgreSQL-specific `MediaCredentialPostgresAcceptanceTest.concurrentFirstResolutionReturnsOneActiveCredentialPerCameraAction` passed with independent transactions. Two authenticated tenant-owned Cameras were registered through the normal Camera API and resolved through StreamManager. PostgreSQL contains exactly four ACTIVE generation-1 credentials (separate PUBLISH/READ per Camera) and two canonical owner-derived paths. MediaMTX 1.13.1 recorded two publish events and 144 read events; both Agent pipelines reached RUNNING with advancing output time only after output-read readiness passed. Attempts with the isolated legacy shared publish and read principals each received RTSP 401.

The normal Broadcast API created and enabled PUBLIC A and PRIVATE B. Both viewer sessions retrieved the Broadcast route's master playlist, child media playlist and a nonempty segment (HTTP 200; segment bodies 32,317 bytes). A's grant on B returned 401; anonymous PRIVATE admission returned 401; session release returned 204 and invalidated each old HLS grant (401). Authenticated wrong-tenant Stream reads return 404 after the narrow ownership-error mapping fix. The exact focused Java regression passed; no other test class ran. Repeated Stream starts retained command IDs and exactly two Agent pipelines. Agent status user/password fields were redacted, and Stream/Camera/Agent/MediaMTX logs and HLS bodies contained no raw RTSP userinfo. The complete sanitized matrix, image fingerprints and historical failures are in `acceptance-evidence/phase34e3-20261129/evidence.jsonl`.

Only Stream Service was rebuilt after that runtime exposed the 403→500 cross-tenant edge case; Camera, Agent, PostgreSQL, Keycloak, FFmpeg source and MediaMTX images were reused. The maintained Streaming deployment remained on internal auth. MEDIA-E-01—13 is not fully complete: E.4 rollout, E.5 rotation/established-session behavior and unrelated-stream continuity remain pending. The isolated acceptance project is stopped after verification; its dedicated volumes and images are preserved.

## C.3 runtime result

The final run is evidence lines 59—68 in the host `evidence.jsonl`, recorded 2026-11-28 20:55:48—20:56:43 UTC. All ENV-01—10 are PASSED, and the command returned exit code 0. The run stopped 10 exact-project containers with no unrelated container state change. Afterwards, `cleanup` removed those stopped containers and the project network but kept the four project volumes; the five content-addressed app images remain. See `ACCEPTANCE_CRITERIA.md` for the scenario matrix and `../../TEST_INVENTORY.md` for verification details.

Earlier attempts are retained in the same evidence log. The first timed out because urllib followed the host proxy for loopback; the harness now bypasses proxies for loopback-only calls. The next readiness probe assumed Camera had Actuator, but it does not; the harness now expects the protected read-only route's 401. Fixture setup initially requested scopes the synthetic client did not have; it now requests only `openid`. The initial Kafka header delimiter used the literal `\\t`; it now passes a tab character. The simple broker did not return a SUBSCRIBE receipt, so the smoke uses a bounded stable-connection check and does not claim delivery. These were harness/fixture corrections; the final matrix passed.

## Phase 3.4E.4 scoped-auth rollout and rollback (2026-11-30)

**PASS / CLOSED for isolated acceptance.** Project `phase34e4-20261130065123` used the maintained Streaming Compose profile, isolated PostgreSQL/Keycloak/Kafka, synthetic tenant-owned Cameras, a synthetic RTSP source and cached verified images. No Gateway, Search, Recording, Analytics or OpenSearch service started. The real maintained deployment, existing Camera records, active streams, Surveillance containers and data were not modified.

| Scenario | Result | Evidence |
|---|---|---|
| Internal-auth baseline | PASS | Two Cameras published and reached Agent RUNNING/output-ready. Existing PUBLIC/PRIVATE Broadcast IDs and watch URLs were captured. Each Broadcast fetched master playlist, media playlist and nonempty segment (HTTP 200); four LEGACY/BROADCAST leases were recorded. |
| Scoped/http rollout | PASS | Stream Service and MediaMTX restarted in matching `scoped`/`http` mode. Four ACTIVE generation-1 Camera-bound PUBLISH/READ credentials were reused, not duplicated. Ownership, Broadcast IDs/watch URLs and lease rows remained unchanged; two pipelines recovered. PUBLIC and authorized PRIVATE HLS playlist/segment retrieval returned HTTP 200. |
| Legacy principal rejection | PASS | Old shared publish and read principals each received RTSP 401 for both tenant canonical paths. |
| Callback topology and privacy | PASS | Callback URI was `http://10.248.1.3:8094/internal/media-auth/authorize`; Stream Service peer guard expected MediaMTX `10.248.1.2` on the dedicated internal network. MediaMTX had zero host bindings and Control API remained disabled. Successful actual publishing after peer validation demonstrated callback authorization. |
| Rollback to internal/internal | PASS | Restored internal mode with the same application image; both pipelines and HLS playback recovered in 22.108s. Four scoped credential rows, ownership, Broadcast IDs/watch URLs and lease rows persisted. |
| Surveillance/demo compatibility | PASS (static) | `docker-compose.demo.yml` and `docker/mediamtx.yml` remained unchanged; `docker compose -f docker-compose.demo.yml config -q` passed. Full Surveillance runtime remains optional and NOT RUN. |

The internal-to-scoped stop/switch/reacquire/playback scenario took 34.404s. This is an isolated end-to-end scenario duration, not a production estimate or zero-downtime claim. The harness disables Broadcasts to release their shared consumer leases before stopping pipelines; that action revokes the synthetic active viewer sessions. New admissions and playback succeeded after both rollout and rollback. Existing D/E.3 viewer quota and grant lifecycle evidence is reused; this E.4 check does not rerun that matrix. The isolated project stopped all 11 containers after verification, preserved dedicated volumes, and confirmed unrelated container states were unchanged. Root free space after cleanup was 41 GiB.

### Diagnosed harness and configuration failures (preserved)

All failed attempts remain in the append-only `acceptance-evidence/phase34e4-20261130/evidence.jsonl`; they are historical and do not replace the final passing rows. Initial startup hit Docker's exhausted automatic address pools; the isolated project was assigned verified non-overlapping `10.248.0.0/24` and `10.248.1.0/29` networks. The first prepared harness used `phase34c3-unbuilt-*` image placeholders; it was corrected to reuse verified local image tags. An initial Agent-status assertion treated the intentional `user:***@` redaction as a leak; the check now permits only the literal mask and still rejects an unredacted password. Scoped startup first failed closed because the harness omitted its required 32-byte encryption key; a private synthetic key is now generated and never emitted. The first scoped publishing attempt then returned 401 because the maintained Compose callback default used the dual-homed `stream-service` DNS name, which could route over the ordinary application network and fail the exact peer-IP guard. The guard was not weakened: the default now targets the configured Stream Service IP on the dedicated `media-auth` network. Runtime verified actual peer topology and both tenants passed. Finally, preexisting credential rows from failed isolated attempts and viewer rows revoked by the controlled Broadcast disable were treated as persisted fixture state rather than incorrectly rejected; acceptance now permits only the exact four expected credential scopes and records the viewer-session transition.

MediaMTX 1.13.1 `authMethod` is process-wide, not per path or Camera. One shared instance cannot perform an independent internal→HTTP switch for each Camera. A real deployment must schedule a coordinated maintenance/reconnect window and restart all active publishers/readers using scoped credentials. No second MediaMTX instance or dual-auth bridge was introduced. The maintained deployment remains on its current internal mode and no real existing stream migration was tested.

## Phase 3.4E.5 rotation/recovery implementation checkpoint (2026-11-30)

No Compose/runtime containers were started for the E.5 rotation checkpoint. A fresh local PostgreSQL 16.13 temporary cluster was created under `/tmp`, used only for the filtered Flyway and E.5 rotation-preparation concurrency checks, and stopped afterward. A separate isolated E.5 Compose state was prepared with synthetic credentials; only the changed Stream Service image was built. It was not started because the maintained acceptance helper has no E.5 rotation invocation and the existing hooks are intentionally not public. The maintained Streaming deployment, existing MediaMTX process, production/persisted data, B/C/D/E.2/E.3/E.4 volumes and unrelated running containers were not changed. E.4 commit `116d0195e7207f074ef151e9c699acff478cb750` was created before E.5 changes; E.5 source and documentation remain uncommitted.

#### E.5 acceptance-driver and runtime attempt (2026-11-30; supersedes the preceding no-container statement)

The in-process acceptance controller is profile/property gated, token protected, and absent from Gateway routes. The E.5 Compose override has no Stream Service host binding; MediaMTX Control API has no host binding and is enabled only on the isolated internal network. Python syntax and Compose validation passed. The isolated project `phase34e5-20261130094701` reached application readiness; two synthetic owners/Cameras were created through normal authenticated APIs, Camera pipelines were acquired, and PUBLIC/PRIVATE Broadcast creation succeeded.

**Failed playback attempt preserved:** protected HLS admission produced HTTP 200 and a body starting `#EXTM3U`, but there was no media-playlist URI the harness could follow. The driver therefore stopped before any rotation operation. This does not establish that the returned body is a valid master playlist or that a segment was retrieved. No MEDIA-E-06—11 or E-13 scenario passed. Evidence in `acceptance-evidence/phase34e5-20261130/evidence.jsonl` contains only sanitized IDs/counts/statuses and no token or URL. The likely next diagnostic is to inspect the returned playlist’s tag/reference shape without persisting query grants, then decide whether the harness followed the correct Gateway playlist URL or a product response defect exists.

Cleanup stopped 12 containers from this project only; the harness confirmed unrelated container states unchanged and preserved its dedicated volumes. Temporary compose env and driver-token files were removed. The preserved DB volume contains synthetic encrypted credential records only; services are stopped. Root free space was 40 GiB. The prepared image and volumes remain for a controlled resume. The private Control API’s actual MediaMTX 1.13.1 session listing/kick behavior remains unverified.

- Implemented in existing Stream Service: prepare one replacement under the PostgreSQL Camera/action advisory lock; activate with a two-minute default overlap and five-minute hard cap; callback-time rejection at deadline; a 30-second state-recording sweep; scope-checked transactional rollback; per-Camera publisher stop/reconcile while leases remain; READ resolution continues selecting the current ACTIVE version for each authorized HLS upstream request.
- Scoped Agent command identity is deterministic by Camera and PUBLISH generation (non-secret). On restart, a stale Agent response with a different command ID is stopped and replaced for that Camera. No parallel FFmpeg or second StreamManager/lease identity is introduced. Internal mode preserves the prior behavior.
- Focused current checks: `MediaCredentialServiceTest` class, 13 executions, PASS; exact `prepareRotationRequiresOneActiveGenerationAndCreatesOnlyOnePreparedReplacement`, 2 executions, PASS; exact `StreamManagerLeaseTest.publisherRotationKeepsCameraSessionAndLeasesWhileRequestingOnlyThatPipelineStop`, 1 execution, PASS; exact `IngestAgentStreamWorkerTest.scopedStartCommandCarriesSeparateCameraBoundPublishAndProbeCredentials`, PASS; `IngestAgentClientRotationTest`, 2 executions, PASS (stale generation targeted restart and matching generation reuse). The first client-test run failed both cases because its fixture used the default localhost base URL; setting the synthetic `http://agent.test` URL fixed the harness and rerun. No production change came from that failure.
- Baseline isolation used a detached worktree at E.4 commit `116d0195e7207f074ef151e9c699acff478cb750`. Each of the three failed methods reproduced with one JUnit execution on JDK 21.0.13 / Gradle 8.14.2. `retriesAfterTemporaryAgentCommunicationFailure` and `recreatesMissingPipelineWithTheSameCommandId` expected a `started` listener call but received only `reconnecting` and `stopped`; `doesNotPublishRunningBeforeHlsIsReady` expected the one-argument `isReady(cameraId)` but production called `isReady(null,cameraId)`. The shared helper stubbed the same obsolete overload, so the two reconnect cases never saw HLS-ready. Only test fixtures were corrected. Three separate exact E.5-tree runs then passed (one execution each; no skips/errors/failures). The scoped command test remains separately passing. The temporary worktree was removed after evidence capture.
- Historical E.2 callback expiry/revocation and E.3/E.4 publishing, HLS, grant/quota, lease and auth-mode evidence remains valid for unchanged behavior. No B/C/D matrix or full regression was repeated.
- PASS: fresh isolated PostgreSQL 16.13 Flyway V1–V6; exact concurrent `prepareRotation` acceptance (1 execution) used two independent transactions and produced exactly one ACTIVE predecessor plus one PREPARED generation. Existing E.2 PostgreSQL activation serialization evidence remains reusable because its locking implementation and constraints were not changed. NOT RUN: concurrent rollback; real MediaMTX old/new publisher and reader overlap; retired credential denial for new RTSP and HLS segment requests; established RTSP session survival and exact targeted kick behavior; PUBLIC/PRIVATE HLS continuity and grants/quotas/leases under READ rotation; callback/DB/owner failure during rotation; unrelated Camera health; final runtime secret scan.

The pinned MediaMTX v1.13.1 configuration has `api: no` and a separately configurable API listener; it remains disabled. The current [Control API reference](https://mediamtx.org/docs/references/control-api) documents targeted RTSP session kick, but is a living newer-version page and is not proof of that endpoint in the pinned binary. The exact v1.13.1 endpoint was not tested in this run. Keep any future Control API listener private and disabled in the maintained deployment. Retirement rejects new authentication; effects on already established RTSP sessions and a safe version-specific targeted kick remain acceptance gates. E.5 stays INCOMPLETE. Before runtime acceptance, add an isolated acceptance-only caller for the existing StreamManager rotation hooks rather than a public credential-management route or direct DB state mutation.

### E.5 HLS baseline resolution and resumed runtime (2026-11-30)

The playlist body was a valid master playlist with `#EXT-X-STREAM-INF` and a relative rendition URI ending in `.m3u8` before a playback-grant query; its child media playlist had `#EXTINF` and relative segment URIs with queries. The initial harness suffix check examined the entire URI and missed the rendition. It now checks the parsed URI path, resolves only on the authorized Gateway origin, retains queries for authorized requests, retries within a bounded window and requires repeated nonempty segment reads. A related production readiness client now parses/validates the decoded reference path while preserving query parameters. `MediaHlsClientTest` passed 5/5; the superseded shadowed helper was removed and Python compilation passed.

With current-source Stream Service image and the E.5 acceptance profile, Tenant A PUBLIC and Tenant B authorized PRIVATE playback passed for master, media playlist and three nonempty segments. MEDIA-E-06 READ overlap/path-binding/cross-tenant rejection passed through actual MediaMTX HLS authentication. MEDIA-E-07 expired READ denial passed after the previous generation retired; the active READ generation succeeded.

The PUBLISH overlap assertion failed. The acceptance probe uses the live Camera Agent identity for a same-Camera check and did not persist per-candidate outcomes. A successful status can therefore reflect the existing pipeline, so the run is not PUBLISH overlap evidence and no product rejection is inferred. The probe must be fixed to preserve StreamManager pipeline ownership and retain sanitized results for each candidate.

MediaMTX 1.13.1 accepted the private targeted session endpoint `POST /v3/rtspsessions/kick/{sessionId}` with HTTP 200 for the selected Camera A publisher session. Agent republished Camera A and Camera B's original RTSP session remained. This manual kick did not follow credential retirement or revocation; established-session persistence and automatic revoke handling remain NOT RUN. A connection-ID kick path returned 404 and had no effect; do not use it.

PUBLIC A and PRIVATE B HLS playback continued during READ overlap. Camera B produced HLS samples during READ overlap and retained its original RTSP session across the targeted Camera A kick, but sustained continuity through PUBLISH rotation, expiry, interruption and rollback is NOT RUN. Grant renewal/revocation, complete quota/lease checks across all recovery boundaries, dependency failures, rollback and full MEDIA-E-11 remain pending. The in-memory scan of evidence and project logs found no JWT, bearer, grant-query or exact Compose-secret values; two Agent RTSP userinfo matches were both literal `***` masks. Full API-response and failure/revocation playlist scan is incomplete.

Cleanup stopped the 12 containers in project `phase34e5-20261130094701`; its dedicated volumes, images and append-only evidence were preserved, and unrelated container states remained unchanged. Only the mode-0600 temporary `harness-state.json` and `compose.env` synthetic-credential files were removed. Root free space after cleanup was 36 GiB. The maintained deployment and unrelated containers were not changed. E.5 and Phase 3.4E remain INCOMPLETE; no zero-downtime claim is made.

### E.5 corrected PUBLISH probes and final continuation (2026-11-30)

The former aggregate failure was not credential-denial evidence: the old probe reused the live Camera Agent identity, so pipeline collision/idempotency/readiness could be conflated with authorization, and its 45-second overlap was too short for an Agent retry window. The acceptance-only driver now creates a fresh random Agent pipeline identity for each probe, targets a separate persisted synthetic Camera (C for Tenant A, D for Tenant B), stops the probe identity in `finally`, permits deliberate action-mismatch probes, and reports `AUTH_REJECTED` only for explicit RTSP 401. No publisher replacement was enabled. Individual sanitized rows now prove active/overlap PUBLISH success; expiry, retirement, revocation, READ-as-PUBLISH, cross-Camera and cross-tenant PUBLISH denial; and PUBLISH-as-READ denial through actual MediaMTX. Earlier 409/pre-readiness failures remain historical and are not classified as authorization denials.

MEDIA-E-09 PUBLIC/PRIVATE HLS and grant revocation evidence remains PASS for its observed scope. The targeted MediaMTX 1.13.1 kick returned 200 for an exact live session, removed that session, preserved unrelated A/B sessions and recovered C within 0.46s. A separate retirement/revocation session attempt is unresolved: the session was absent before the kick (404), and another session ID changed after lifecycle activation. Manual Control API success does not imply automatic revoke integration. E10 prepared-inactive/revoke, activation rollback, revoked-predecessor rejection, resource preservation and synthetic source-failure recovery (19.15s) passed; Stream Service callback shutdown attempt exceeded the request wait and was recovered, so rotation-specific dependency outage remains INCONCLUSIVE.

Two E13 continuity attempts used real HLS segment retrieval while PUBLISH rotated on synthetic Camera C. Both had successful A/B PUBLIC/PRIVATE baseline segments and unchanged lease/Broadcast snapshots. B returned nonempty segments at every sampled point; A intermittently produced no traversal, with a separately diagnosed master HTTP 404. Agent A was later seen STARTING with 78 restarts, while B/C were RUNNING. A targeted normal stop/start restored A's MediaMTX READ probe, but continuity did not pass after the second retry. Do not attribute the flapping to rotation without a stable-source control run; E13 remains incomplete. No zero-downtime result is claimed.

Final secret/topology scan covered 12 E5 container logs (~10.4 MB), retained evidence, a tenant-authorized Stream API response, Agent status, and a PRIVATE HLS master/media/segment. It found zero exact configured secret, JWT/Bearer, or unmasked RTSP-userinfo matches. One Agent log match was the existing `***` password redaction; HLS playlist URIs included the expected short-lived public playback `token` query, not internal MediaMTX credentials. Values and response bodies were not retained. Authenticated tenant POST to the callback path through Gateway returned 404; MediaMTX, Stream Service and Control API had no host binding. E5 containers were stopped afterward; dedicated volumes, verified images and evidence were retained. The maintained deployment and unrelated Phase 3.3 containers were left running/unchanged.


### E.5 final E-08/E-10/E-13 runtime pass (2026-12-01)

Reused state `/tmp/phase34e5-final-runtime`, exact Compose project `phase34e5-20261130094701`, existing verified images and dedicated volumes. No image rebuild or application source change occurred. The private MediaMTX Control API remained bound only to the isolated internal network.

The E-08 run sampled the established synthetic Camera D publisher across the 12s PUBLISH overlap and retirement, checked a new retired-credential publish attempt (denied), explicitly revoked the current generation, then used the exact pinned MediaMTX 1.13.1 kick route against only D's session. The session survived retirement and was present immediately after revoke; kick HTTP 200 removed it. No automatic revoke hook is claimed or required by the current conditional criterion.

For E-10, only E5 Stream Service was stopped. Container state `exited` independently confirmed callback unavailability. A real MediaMTX HLS request using a synthetic invalid principal ended at curl's 8s bound with exit 28 and no media. The script's `finally` restarted the service and awaited healthy status; an active scoped READ probe then returned authorized. No existing publisher session was used as proof of a new auth attempt.

For E-13, A/B first passed three healthy baseline samples. During D's PUBLISH rotation/retirement, eight samples passed; during a second D rotation and rollback, five more passed. Each sampled authorized PUBLIC A and PRIVATE B master/media playlist and three nonempty segment responses. A/B Agent command IDs and restart counts (4) and A/B persisted leases stayed unchanged. This is periodic sampling, not proof of frame-by-frame uninterrupted playback.

The 78-restart history was associated in the recorded logs with RTSP ANNOUNCE 401 responses and repeated StreamManager reconnects; the synthetic source was readable. The stale acceptance attempt had reused the live Agent identity, risking collision with the owned pipeline. That harness defect was isolated; the previously retained logs lack the raw credential/generation (intentionally), so no credential value is attributed. Camera A and B then held stable baseline and rotation/rollback observations. A value-free scan of 12 project container logs and retained evidence found zero configured-secret, JWT and unmasked RTSP-userinfo matches; four Agent URI matches were masked `***`.

The append-only evidence file includes all new pass rows and a superseded incomplete retirement-state observation. The exact E5 project was stopped after verification; its volumes and images remain. The separate Phase 3.3 project was not touched. Root filesystem free space: 34 GiB.
# Phase 3.4F.1 event ordering acceptance (2026-12-02)

No Kafka broker or application stack was started for F.1. Focused Camera/Stream Service tests exercised the consumer-to-service timestamp flow, no status republish on a duplicate/stale update, no auto-start recreation after the persisted Camera tombstone, and stable lease/pipeline identity under duplicate reconciliation.

The opt-in `CameraStatusOrderingPostgresAcceptanceTest.staleAndDuplicateUpdatesCannotOverwriteNewerStateAcrossTransactions` ran against a fresh PostgreSQL 16.13 cluster at loopback port 55432, database `event_reliability_acceptance_20261202`. Two independent JDBC transactions raced older and newer status timestamps; the final row retained the newer state. Replaying the committed timestamp changed zero rows. A rolled-back update remained eligible for replay and then committed. The test also asserts the production tenant-scoped JPQL query retains the monotonic predicate. The synthetic table was dropped by the test. The isolated cluster was stopped after verification; no maintained or Surveillance container/database was used.

This is PostgreSQL predicate/transaction evidence plus focused consumer tests, not actual Kafka broker redelivery or a physical consumer restart. Kafka/WebSocket delivery remains at-least-once; no exactly-once claim is made. No B/C/D/E acceptance matrix, full regression suite, image build or application runtime was repeated.

## Phase 3.4F.2 Kafka retry, DLT replay and physical restart (2026-12-02)

The final acceptance used the maintained Streaming Compose profile with test overrides, exact state `/tmp/phase34f2-20261202`, project `phase34f2-20261202123238`, isolated PostgreSQL 16.13, Kafka 3.9.1 and synthetic API-owned Cameras for two tenants. Existing verified service images and dedicated project volumes were reused. Only Camera/Identity/Kafka/PostgreSQL were required; no Search, Recording, Analytics or OpenSearch services started. Evidence is append-only at `acceptance-evidence/phase34f2-20261202/evidence.jsonl`; it retains earlier failed harness attempts as well as final pass rows.

The actual Camera listener exhausted three one-second retries during a paused-PostgreSQL fault and routed to `stream.events.DLT` with source identity, tenant and offset metadata. The allowlisted OS operator replay was rejected before publication; after PostgreSQL recovery, exact-coordinate replay was acknowledged and consumed by the normal tenant-validating Camera listener. A duplicate replay was refused without advancing the source topic. A stale DLT replay left newer Camera status unchanged, and a later valid event was processed. No direct database mutation simulated the lifecycle.

For the F.1 restart gate, the harness first established a committed Camera group offset, paused only the isolated database, published a new Camera status record, observed a fresh listener receipt while its offset remained uncommitted, and SIGKILLed only `camera-service`. PostgreSQL was restored in a `finally` path. After restart, the Camera group waited through Kafka's 45-second dead-member timeout/rebalance; logs showed it resumed at the pending partition offset, received the event again, and advanced the committed offset from 27 to 28. Assertions require a new pre-kill receipt, offset advancement to or beyond that record, and a post-restart listener receipt. Stale replay and follow-up then passed.

Earlier failed attempts remain in the append-only evidence. They exposed retry observation shorter than the DB failure budget, an incorrect external Kafka advertised-listener value, ephemeral broker log storage, an offset-table parser column error, and polling sooner than Kafka's dead-member timeout. Corrections were acceptance-harness-only. A final value-free scan of six isolated container logs (~4.25 MB) found zero JWT/Bearer, RTSP userinfo, or exact configured credential-secret matches; the retained evidence likewise contained no such values. One broad initial key-name scan matched a nonsecret Keycloak admin username and was corrected; no secret was disclosed. The exact F.2 containers were stopped, dedicated volumes/images retained, and unrelated containers unchanged. Root free space after acceptance was approximately 31 GiB.

**Result: F.1 and F.2 PASS / CLOSED for documented scope.** Production DLT ACL, per-topic retention and alert configuration remain operator/deployment requirements. Kafka/DB notifications remain at-least-once; no exactly-once claim is made.

## Phase 3.4F.3 initial READ-blocked baseline attempt (2026-12-02; superseded)

Isolated state: `/tmp/phase34f3-20261202`; exact Compose project: `phase34f2-20261202144703`. Only the maintained Streaming-profile dependencies required for synthetic identity, Kafka, Camera/Stream services, Agent, MediaMTX and test sources were started. Current exact-fingerprint images were reused where available; Stream Service was rebuilt for the current source fingerprint and Camera Service image reused. No Search, Recording, Analytics or OpenSearch service was started.

Two normal authenticated Camera operations created scoped publication paths and PUBLIC/PRIVATE Broadcasts. PostgreSQL held two authoritative tenant owners, four consumer leases and active generation-1 PUBLISH/READ credentials. MediaMTX Control API reported both canonical publisher paths ready with H264 tracks and received bytes. Agent pipelines were not output-ready: `RECONNECTING`, 44/47 restarts, no output timestamp, with RTSP `DESCRIBE` 401. Existing READ probes returned false. Viewer admission succeeded for both visibility modes, but the playlist request returned 404; no media segment was accepted. No recovery operation was executed after this failed baseline.

This is a historical blocked attempt and is superseded by the 2026-12-03 acceptance below. Its sanitized failure evidence remains in `acceptance-evidence/phase34f3-20261202/evidence.jsonl`.

## Phase 3.4F.3 corrected baseline and recovery acceptance (2026-12-03)

The initial RTSP READ 401 was caused by the isolated state reusing the pre-E.3 `phase34c3` Agent image. That image ignored the E.3 per-pipeline `outputProbeUrl` and `requireOutputProbeCredentials` fields, causing ffprobe to reuse the PUBLISH credential for READ. The E.5-verified Agent image was selected without rebuilding it. Synthetic MediaMTX publish/read/control values were regenerated; the encryption key was preserved, and existing encrypted credential records decrypted and verified against their stored hashes and canonical persisted ownership paths. No Agent production code changed.

A confirmed Stream Service defect was corrected: startup cleanup previously deleted every `LEGACY` lease, including tenant-owned OIDC stream API leases. Cleanup now deletes only unowned `LEGACY` rows. A second confirmed gap was that lease reconciliation stopped local workers but never inventoried Agent pipelines surviving a Stream Service outage. Reconciliation now lists Agent-managed pipelines and stops only those absent from the current desired lease set; an unavailable Agent inventory fails closed for cleanup and is retried on the next scheduled pass.

In exact state `/tmp/phase34f3-20261202`, Compose project `phase34f2-20261202144703`, two API-owned Cameras belonging to different tenants reached RUNNING/output-ready with generation-1 scoped credentials. PUBLIC and authorized PRIVATE Broadcast master playlists, media playlists and three nonempty segments each returned HTTP 200. Stream Service restart converged in 14.58 s with stable pipeline identities, leases unchanged and no Agent pipeline restart. Agent restart recovered both pipelines in 20.54 s with identities and leases unchanged. A deleted Agent pipeline recovered under its same command identity in 9.02 s. Three periodic reconciliation samples retained exactly two pipelines and four leases. Removing Camera B demand while Stream Service was stopped caused its surviving Agent pipeline to be removed within the 12 s observation bound while Camera A's pipeline and lease remained. Normal final demand removal then left zero Agent pipelines while Camera ownership remained.

Focused tests: `StreamConsumerLeaseRepositoryTest.restartCleanupRemovesOnlyUnownedLegacyLeases` (1 execution) and `StreamManagerLeaseTest` (12 executions, including orphan stop, desired-pipeline preservation and Agent inventory failure handling) passed with 0 failures/errors/skips. A value-free scan of all 12 project container logs (~4.24 MB) and retained evidence found zero configured secrets, bearer/JWT values, grant queries or unmasked RTSP userinfo. The initial broad scan's sole configured-value match was the nonsecret `KEYCLOAK_ADMIN_USERNAME`; a corrected secret-only scan had zero matches. The exact 12 project containers were stopped; volumes and evidence were preserved; unrelated environments were unchanged. Free space after cleanup: 28 GiB.

**Historical F.3 checkpoint:** Phase 3.4F.3 passed; F.4 was subsequently completed below. Distributed fencing remains deferred while single-owner deployment is enforced.


### Phase 3.4F.4 ownership acceptance record (2026-12-03)

The F.3 isolated PostgreSQL service was used only for the real PostgreSQL advisory-lock two-holder acceptance; no application service or production profile was started. Exact state directory: `/tmp/phase34f3-20261202`; exact Compose project: `phase34f2-20261202144703`. The independent lock-holder test proved a second owner is denied while the first owns the session lock and succeeds after release. The test did not mutate schema or business rows. The PostgreSQL container was stopped via the matching project configuration; the dedicated volume was retained and project container listing was empty afterward.

Current Stream Service image provenance: tag `surveillance/phase34f2-stream-service:db39e958e00fb44b`, image ID `sha256:1334ebefbf48e08a31e0d45e7d07df491a672a588c7092e87b6c46ccac619f50`, context SHA-256 `db39e958e00fb44b89c63a0444df2e01517ec64f2f104ad7e8448d99d6fcfaf1`. Agent source was unchanged and its verified fingerprinted image was reused. Image build and fingerprint verification did not start containers. Focused JUnit results and sanitized evidence are in `docs/TEST_INVENTORY.md` and `acceptance-evidence/phase34f4-20261203/evidence.jsonl`.
