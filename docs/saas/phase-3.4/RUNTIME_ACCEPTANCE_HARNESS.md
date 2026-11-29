# Phase 3.4 Runtime Acceptance Harness

## Purpose and status

The reusable harness lives in `scripts/phase34-acceptance/`. It composes the maintained `docker-compose.streaming.yml` baseline with test-only overrides; it does not alter demo or Streaming Compose files. The required ENV-01—10 harness smoke passed on 2026-11-29 local time (evidence timestamps: 2026-11-28 UTC). Phase 3.4C.4 Kafka runtime acceptance passed KAFKA-01—10 in an isolated `phase34c4-*` project. KAFKA-07's prior evidence gap was a harness false negative: its partial-metadata fixture intentionally has no correlation header, but DLT matching incorrectly required one. The corrected harness correlates the unique eventId header and verifies source topic/partition/offset against the DLT original-offset header. Phase 3.4B, Phase 3.4C overall and Phase 3.4 remain open for their separate criteria.

The smoke proves isolated infrastructure/app readiness, image provenance, API-provisioned fixtures, Kafka utility publish/read, authenticated STOMP connection/subscription, fixture repeatability and project-scoped stop. It does **not** prove application lifecycle event processing, tenant fanout, retry/DLT behavior, WebSocket message delivery, media isolation or Surveillance runtime compatibility.

## Architecture and isolation

- Base: `docker-compose.streaming.yml`; the obsolete root `docker-compose.yml` and fixed-name `docker-compose.demo.yml` are not used.
- Harness overlays: `scripts/phase34-acceptance/compose.override.yml` and `compose.optional.yml`.
- Project name defaults to `phase34c3-*`; set `PHASE34_ACCEPTANCE_PROJECT_PREFIX=phase34c4` for fresh C.4 resources. Compose creates project-prefixed networks and volumes. Host-published ports are selected dynamically and bound to `127.0.0.1`.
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

The command also ran `KAFKA-07-RECOVERY`. Root free space remained 12 GiB; Docker reported 2.866 GiB build cache, retained without pruning during this acceptance. All C4 containers were stopped; dedicated Kafka/database/Keycloak volumes and verified images were retained. Search, Recording, Analytics and OpenSearch were not started. C.4's Kafka objective is complete; this does not close Phase 3.4B, Phase 3.4C overall or Phase 3.4 and does not authorize starting C.5.

Safe default cleanup removes only generated project containers and its network, retaining its named volumes and images:

```bash
python3 scripts/phase34-acceptance/runtime.py cleanup
```

Explicit volume deletion is separately available and is not part of the smoke command:

```bash
python3 scripts/phase34-acceptance/runtime.py cleanup --remove-volumes
```

The second command permanently deletes volumes whose Compose project label is the generated `phase34c3-*` project; check the state file and evidence location first. Never substitute broad Docker cleanup commands.

## C.3 runtime result

The final run is evidence lines 59—68 in the host `evidence.jsonl`, recorded 2026-11-28 20:55:48—20:56:43 UTC. All ENV-01—10 are PASSED, and the command returned exit code 0. The run stopped 10 exact-project containers with no unrelated container state change. Afterwards, `cleanup` removed those stopped containers and the project network but kept the four project volumes; the five content-addressed app images remain. See `ACCEPTANCE_CRITERIA.md` for the scenario matrix and `../../TEST_INVENTORY.md` for verification details.

Earlier attempts are retained in the same evidence log. The first timed out because urllib followed the host proxy for loopback; the harness now bypasses proxies for loopback-only calls. The next readiness probe assumed Camera had Actuator, but it does not; the harness now expects the protected read-only route's 401. Fixture setup initially requested scopes the synthetic client did not have; it now requests only `openid`. The initial Kafka header delimiter used the literal `\\t`; it now passes a tab character. The simple broker did not return a SUBSCRIBE receipt, so the smoke uses a bounded stable-connection check and does not claim delivery. These were harness/fixture corrections; the final matrix passed.
