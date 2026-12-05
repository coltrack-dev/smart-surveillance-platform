# Phase 3.4E — Media Credential Rotation

> **Current status:** E.5 and Phase 3.4 are PASS/CLOSED for documented mandatory scope. The separate VMware maintained deployment remains on internal auth; the physical iMac staging release and production profile use scoped HTTP authentication. Historical checkpoints below that say rotation or rollout is incomplete are superseded by the final acceptance addendum. Revoking a credential does not guarantee termination of an already-established RTSP session.

## Status

E.1 design, E.2 foundation, E.3 distribution, E.4 isolated rollout/rollback and E.5 are PASS / CLOSED for their stated mandatory scope. Bounded rotation, lifecycle expiry, rollback, pinned-version session behavior, callback outage/recovery and unrelated-Camera continuity have passing isolated evidence. See the final acceptance addendum below. The separate VMware maintained deployment remains on internal auth; the physical staging profile uses scoped HTTP auth.

The callback transport boundary uses an internal Compose network shared only by MediaMTX and Stream Service, fixed/overridable network addresses, and an exact remote-peer check in the handler. The isolated E.2 runtime verified that MediaMTX's configured peer reaches the callback, other application/dedicated-network peers are rejected despite forged XFF, and blank/wrong peer configuration fails closed. It does not trust a caller-supplied header. This is network/IP trust, not cryptographic workload identity; Docker administrators and the MediaMTX workload remain trusted. MediaMTX 1.13.1 has no callback header or client certificate option in its tagged configuration. The production profile requires scoped HTTP auth; production host-specific rollout gates are tracked separately.

## Principals and scope

Each credential record represents exactly one action and Camera: `(tenantId, cameraId, action, version)`, with `action` limited to `publish` or `read`. Tenant ID is resolved from persisted Camera ownership. Tenant-wide credentials are not issued by default. Publishing and reading credentials are separate. The Agent may receive a distinct read-only credential for its output probe; possession of the publish credential alone must fail `read`. Broadcast receives/uses a read-only credential only after persisted Broadcast and playback grant validation. No credentials are delivered to browsers.

Credentials are random high-entropy opaque values. E.2 stores verifier material and an AES-256-GCM encrypted copy bound by AAD to credential, Camera, tenant, action and generation; only Stream Service receives the environment-supplied encryption key. E.3 must still define secure Agent/Broadcast distribution and recovery. Never put values in ordinary API response models, Kafka, logs, traces, URLs, agent status, or acceptance evidence. Security events record credential ID/version and result only.

## Lifecycle

### 1. Issue and prepare

1. An authorized internal Stream Service action requests a credential for a Camera/action; no caller-supplied tenant is accepted as ownership proof.
2. Resolve the Camera through the signed Camera Service internal lookup and validate persisted tenant assignment. For a publisher, the stream start path must already have acquired or be acquiring the single shared StreamManager session for that Camera.
3. Generate a new opaque secret/version. Persist its verifier or encrypted form, tenant/Camera/action, creation time, `notBefore`, state, and version. The state is `prepared`; authentication rejects it until activation.
4. Ensure MediaMTX authentication can validate both active and prepared (next) credentials for that exact resource/action. HTTP auth implements this in its authoritative store; there is no MediaMTX config edit for each credential.

### 2. Activate and overlap

1. Mark the next version `active`; keep the previous as `overlap` with a fixed, documented retirement deadline. Both are valid only for the same exact tenant, Camera and action. This is a bounded two-version overlap; do not permit a chain of indefinite old credentials.
2. Deliver the new publish credential to the Agent only through the authenticated private Stream→Agent command channel. Change the Agent's output URL for the existing pipeline only through a supported pipeline update/restart procedure; current Agent start requests are immutable, so if live credential replacement is unsupported, stop/restart that Camera pipeline in a bounded way.
3. Broadcast/read paths use the new read credential on new upstream requests. HLS authentication is per request: during overlap, each playlist/segment request using either valid version is allowed, but the app Playback Grant/session authorization still runs on the public Broadcast route.
4. Observe publish readiness, proxy playlist/segment success, error rates and unrelated stream health. Do not infer continuity from an active RTSP session alone.

### 3. Switch and retire

1. Confirm all controlled publishers/readers use the new version. Account for Agent retries, Stream Service recovery, cached proxy clients and the documented maximum HLS request/grant lifetime.
2. At the fixed deadline, change previous version to `retired`. The auth handler denies it for every subsequent authentication attempt. Retired values are not accepted by compatibility aliases or another action.
3. Destroy encrypted secret material after the rollback retention window; retain nonsecret audit metadata according to existing retention policy.

### 4. Revocation

Set the selected credential version to `revoked` in the authoritative store. Every subsequent authorization request denies it. If compromise is suspected, revoke immediately and accept a controlled stream interruption; do not extend overlap. Revocation of a credential must not revoke unrelated Camera versions or another action's credentials.

### 5. Rollback

Before retirement, rollback changes the new version to denied, restores the previous version as active, and reconfigures/restarts only the affected Agent pipeline if it already switched. Existing StreamManager leases remain unchanged; only the underlying pipeline is replaced if required. After retirement, rollback may reactivate the prior secret only if it was retained encrypted, the resource ownership still matches, and compromise was not the reason for rotation. A compromised value is never rolled back.

### 6. Interrupted recovery

Rotation state transitions must be transactional/idempotent and record `prepared`, `active`, `overlap`, `retired` or `revoked` plus deadline and actor. On restart, Stream Service resumes the recorded state; it must not silently reactivate a retired credential. If the Agent's applied version is unknown, retain both only until the bounded overlap deadline, query sanitized Agent pipeline state, then restart the affected pipeline with the current active version. If authorization storage or its dependency is unavailable, new auth attempts fail closed; existing sessions behavior is described below.

## Established sessions and continuity limits

MediaMTX authentication validates connection/request admission. Do not assume removing a credential disconnects an already-established RTSP publisher or reader: the tagged 1.13.1 configuration does not promise session reauthentication or forced disconnect on principal change. An established publisher may therefore continue delivering media after its credential is retired until the session disconnects or is explicitly stopped. Acceptance must measure this; security revocation may require stopping the affected publisher session/pipeline. Do not call this immediate session revocation.

HLS is request-based. A new master playlist, media playlist or segment request is authenticated again; after retirement, requests presenting the retired read credential must fail. Bytes already delivered or buffered by a player cannot be revoked. In this architecture the end user has only a short-lived app grant and the Broadcast proxy uses the internal MediaMTX read credential. Playback Grant revocation remains independently enforced by Broadcast/session authorization and viewer-session revocation; credential rotation must not bypass it. Existing browser sessions may experience a segment boundary error and retry after app grant/reader credential renewal.

Zero-downtime publishing is not guaranteed by the current immutable Agent pipeline command or by MediaMTX 1.13.1 evidence. The supported conservative procedure is a per-Camera controlled republish during overlap, leaving unrelated Cameras and leases untouched. Determine whether an Agent update can switch RTSP output credentials without child restart in implementation; until proven, plan for a short affected-Camera interruption and never claim zero downtime. HLS read continuity should be achievable across new upstream requests during overlap, subject to the playback grant/session TTL and proxy behavior, and must be measured.

## Rotation timing and bounds

Set one deployment-defined overlap duration that exceeds the maximum observed Agent retry/reconnect interval and the time to switch its output credentials, plus a documented operational margin. Keep it shorter than the credential incident response objective. Require an operator-visible deadline and alert before retirement. Do not make the overlap indefinite or infer it from arbitrary request activity. Exact numeric values are an implementation/operations decision to be backed by observed configured Agent intervals and focused runtime evidence; this design does not invent a value unsupported by current deployment measurements.

## Rollout and compatibility

1. Deploy auth handler and resource credential persistence while existing shared internal auth remains available only for a controlled migration window. The E.2 isolated callback gate already validated startup and synthetic credentials; it did not change the maintained profile.
2. Before a maintained-profile change, complete E.3 secret distribution and re-verify fail-closed behavior in the isolated rollout image/config.
3. Switch only the isolated/maintained Streaming profile to HTTP auth in the separately authorized E.4 rollout and explicitly map legacy UUID aliases through persisted Camera ownership. Do not alter demo/Surveillance auth behavior.
4. Issue scoped publisher and reader credentials for synthetic tenants; run the 3.4E matrix.
5. Migrate existing Streaming publishers through normal per-Camera restart/rotation, not an automatic mass restart. Keep existing Broadcast proxy and grants.
6. Remove shared Streaming credentials only after no active configuration/client depends on them and the matrix passes. Rollback restores the known internal-user config and prior app image/config together; do not partially revert auth mode while new credentials are in use.

No persisted Camera or Broadcast path migration is required. UUID alias remains read-only compatibility; the same resource ownership and action checks apply. Surveillance remains on its existing configuration and paths.

## Required operational evidence

For each rotation, retain only credential IDs/versions, resource IDs, action, timestamps, status, HTTP/RTSP result classes and sanitized session/lease state. Exclude secrets, authorization headers, full URLs, HLS grant tokens, raw requests and response bodies. Retain failed attempts as historical evidence after redacting them; do not overwrite existing Phase 3.4D evidence.

## E.5 implementation checkpoint (2026-11-30)

- Rotation preparation reuses `media_credentials` and the PostgreSQL per-Camera/action advisory lock. It requires one unexpired ACTIVE row and no PREPARED/OVERLAP row before issuing one PREPARED generation. Activation retains the existing row-lock transaction and moves the predecessor to OVERLAP atomically.
- The configured operation bound is two minutes by default, based on the current scoped Agent worker's five-second maximum reconnect delay, 30-second output-readiness bound, and 60-second margin. An absolute five-minute cap is enforced. The bound must be revisited if those Agent timings change; it remains shorter than the incident-response objective and is never extended by traffic.
- Callback authorization already filters OVERLAP by `retirement_at > now`, so expiry denies an old credential even before the sweep runs. A 30-second lifecycle sweep records RETIRED/EXPIRED after deadlines; it does not control authorization correctness.
- If interrupted after PREPARED but before activation, the old ACTIVE value remains usable and the prepared value remains denied. Rotation cannot start a second preparation while that row exists; the internal recovery action is to revoke that exact PREPARED credential, then prepare again. No automatic promotion is performed after restart.
- Rollback is transactional and scope-locked. It revokes the new ACTIVE generation and restores the predecessor only when the predecessor is still OVERLAP, unexpired, owned by the currently persisted Camera tenant, and not revoked/retired. It never reactivates a revoked or expired value.
- `StreamManager.rotateMediaCredential` keeps the existing Camera-keyed session/consumer leases and stops only that Camera after PUBLISH activation. Lease reconciliation restarts it with the current active generation. READ rotation needs no Agent restart: each new HLS upstream request resolves the current active READ credential after Broadcast authorization.
- Scoped Agent `commandId` is a stable, non-secret marker derived from Camera UUID and PUBLISH generation. When the Rust Agent reports a different command ID for the same Camera after Stream Service restart, the existing client stops that one pipeline and starts the desired generation. Internal-auth mode retains its existing random command ID/reuse behavior. This gives a restart recovery signal without placing secrets or parallel pipeline identities in status.
- No management endpoint was added. These operations are internal service hooks and are not available through public API routes.
- MediaMTX 1.13.1's pinned configuration defaults `api: no`; current deployments keep the Control API disabled. The pinned configuration confirms the API is a separately enabled listener. The project has not yet verified the tagged v1.13.1 RTSP-session list/kick endpoint or safely bound an operator-only private Control API, so targeted session termination remains unaccepted. Until that gate passes, retiring a credential blocks new authentication but does not prove termination of an established RTSP publisher; emergency publisher response is the scoped Agent/StreamManager stop path. Public API exposure remains prohibited.

### Acceptance-only invocation and runtime checkpoint (2026-11-30)

An E.5-only acceptance controller now invokes those exact hooks inside Stream Service. It requires both the `phase34-acceptance-rotation` profile and an explicit enable property, plus a synthetic 256-bit token; responses never contain decrypted credential material. Its route is absent from ordinary profiles and has no Gateway mapping. The E.5 Compose override removes Stream Service host bindings and exposes the MediaMTX Control API only on the internal isolated network. This is a test seam, not a production credential-management API.

The first isolated run proved service readiness, authenticated two-tenant/Camera fixture creation, pipeline acquisition and Broadcast creation. The HLS baseline stopped the run before rotation: HTTP 200 returned an `#EXTM3U` response without the media-playlist reference expected by the harness. No overlap, expiry, targeted session termination, recovery or rollback runtime result is inferred from this setup. The failure and cleanup are recorded in `acceptance-evidence/phase34e5-20261130/evidence.jsonl`. E.5 remains INCOMPLETE. Next, diagnose the actual authorized HLS response format and correct only the harness/parser or the confirmed playback defect; then rerun baseline HLS and proceed to rotations. The Control API endpoint behavior in the pinned MediaMTX 1.13.1 binary also remains unverified.

Focused unit results and the remaining E.5 acceptance matrix are recorded in `docs/TEST_INVENTORY.md` and `ACCEPTANCE_CRITERIA.md`. E.4 baseline isolation confirmed the three worker failures came from stale test stubs for the one-argument HLS readiness overload; the exact test-only correction made all three pass on E.5 source. A prepared isolated project and rebuilt Stream Service image were not started because there is no supported harness path to invoke the internal rotation/rollback hooks. Do not simulate lifecycle transitions by directly editing credential rows. No runtime rotation was completed, so E.5 must remain open. The next bounded prerequisite is an isolated acceptance-only caller for the existing StreamManager hooks, without a public credential-management endpoint; then run MEDIA-E-06—13 in the isolated MediaMTX/PostgreSQL environment.

### HLS and selective runtime follow-up (2026-11-30)

The prior runtime checkpoint above is historical. The HLS root was a valid master playlist with a query-bearing rendition URI; its child media playlist contained query-bearing segment references. The harness's suffix test included the query and missed `.m3u8`. A corrected same-origin resolver now strips queries for suffix classification, retains queries for authorized Gateway requests, retries only within a bounded readiness window, and requires actual nonempty segments. A focused `MediaHlsClient` URI parser fix preserves query-bearing relative references while rejecting external and traversal paths; its 5-test class passed.

Observed runtime subsets:

- READ rotation: old and new generations were accepted within overlap through actual MediaMTX HLS authentication, and Tenant A's credential was denied against Tenant B's path. After overlap expiry/retirement, the old READ generation was rejected for a new HLS readiness request and the active generation succeeded.
- PUBLIC A and PRIVATE B playlists/segments were retrieved during READ overlap. This did not exercise grant renewal/revocation or prove the full quota/lease matrix.
- MediaMTX 1.13.1 supports the tested private `POST /v3/rtspsessions/kick/{sessionId}` route. A targeted Camera A publisher session returned HTTP 200; Agent republished A and Camera B's old RTSP session was preserved. This manual kick did not follow credential retirement/revocation, so session persistence and emergency revoke integration remain unverified.
- PUBLISH overlap acceptance stopped at an aggregate assertion. The current acceptance probe reuses the live Camera Agent identity for same-Camera tests, so the resulting running status cannot be attributed to the candidate credential. The run did not preserve per-probe outcomes. Do not treat this as a product auth failure or as PUBLISH overlap PASS; fix the isolated probe to avoid owning/overwriting the StreamManager Camera pipeline and add per-outcome sanitized evidence.
- Dependency failure, prepared/activated interruption, expiry recovery, rollback, full secret scan and sustained unrelated-Camera continuity through PUBLISH rotation remain NOT RUN. No outage duration or zero downtime is claimed.

### Final E.5 runtime continuation (2026-11-30)

The paragraph above is a preserved checkpoint and is superseded only for the specific scenarios now evidenced. A fresh-identity RTSP probe removed the live-Camera identity collision: active and overlap PUBLISH credentials authorized; expired, retired, revoked, READ-as-PUBLISH, cross-Camera and cross-tenant credentials were rejected by MediaMTX. A PUBLISH credential used for HLS READ was also denied. READ rotation/retirement, PUBLIC/PRIVATE playlist and segment retrieval, grant renewal/revocation, quota observations, Broadcast IDs and leases passed the recorded scoped checks. A deliberate source outage on synthetic C recovered after 19.15s. The pinned-version exact session kick returned 200 and removed only its selected RTSP session; a separate stale session ID returned 404 and is not counted as a kick pass.

The established-session effect of retirement/revocation is not determined: one session disappeared before an attempted kick, and a separate lifecycle activation observation saw its session identifier change. No claim is made that credential state changes automatically terminate MediaMTX sessions. The callback-outage attempt exceeded its bounded harness wait while Stream Service was stopped and was recovered; it is inconclusive, not a pass. E13 remained incomplete after two short observations: Camera B segments succeeded at all sample points, while A intermittently returned master HTTP 404 despite a successful baseline and viewer renewal. Agent A was observed `STARTING` with 78 restarts; causal attribution to rotation remains open. Leases and Broadcast IDs were unchanged. The scan covered 12 container logs, JSONL evidence, Stream API and Agent status, and a PRIVATE playlist/segment; no exact configured secrets, JWT/Bearer patterns or unmasked RTSP userinfo were found. The expected short-lived `token` query remained in authorized Gateway playlist references; no browser payload or credential value was retained. An Agent log RTSP URI showed only the existing `***` mask.

The acceptance driver and private Control API remained isolated: no Stream Service/MediaMTX host binding, no Control API host binding, and a normal authenticated tenant POST through Gateway to the callback path returned 404. The Gateway host listener was loopback-only. Surveillance compatibility is reused from E.4 static/legacy evidence; full runtime remains optional and NOT RUN. E.5 and Phase 3.4E remain open pending established-session disposition, E.10 callback-outage acceptance and passing sustained unrelated-Camera continuity.


### Final E.5 remaining-gates acceptance (2026-12-01)

**MEDIA-E-08: PASS.** On MediaMTX 1.13.1 an established synthetic D publisher session remained present through credential retirement; a new attempt using the retired PUBLISH credential was `AUTH_REJECTED`. Explicit revocation likewise left the established session present immediately, while a new authentication attempt was rejected. The private `POST /v3/rtspsessions/kick/{sessionId}` returned HTTP 200 and removed only the selected session. Existing criteria make automatic revoke-to-kick conditional on an immediate-termination objective; no automatic production hook was added.

**MEDIA-E-10: PASS.** The isolated Stream Service container was independently confirmed exited. A real MediaMTX HLS authentication request with a synthetic invalid principal hit the explicit eight-second client bound (curl exit 28) and returned no media. A `finally` path restored Stream Service to healthy, and a subsequent active READ callback probe returned authorized. This is fail-closed timeout evidence, not an HTTP 401 response. The probe was read-only and made no lifecycle/database changes.

**MEDIA-E-13: PASS.** After a three-sample healthy A/B baseline, synthetic Camera D was rotated through bounded overlap and retirement, then rotated and rolled back. Eight samples covered overlap/retirement and five covered rollback. At each sample both unrelated Cameras returned authorized PUBLIC/PRIVATE master playlists, media playlists and three nonempty segments. Their Agent command IDs and restartCount=4 remained unchanged; the exact A/B lease rows were unchanged. This is sampled continuity evidence and does not claim uninterrupted playback between samples. The historical 78-restart observation coincided with FFmpeg RTSP ANNOUNCE 401 rejection; the synthetic RTSP source was readable, making source instability an unsupported explanation. The old probe's live Agent identity reuse could collide with the owned pipeline; the historical per-attempt secret/generation was not retained, so no more specific credential value is inferred. After service recovery the A/B baselines and full sampled continuity were healthy. No production code correction was necessary.

A value-free scan of all 12 isolated E5 container logs and retained evidence found zero configured-secret values, JWTs, or unmasked RTSP userinfo. Four Agent log RTSP userinfo matches were the existing `***` mask. Previous valid MEDIA-E-01—07 and E-09—12 evidence was reused; historical failed/inconclusive rows remain. All isolated E5 containers were stopped; dedicated volumes, verified images and evidence were preserved; unrelated containers were unchanged. Root filesystem free space: 34 GiB. No application tests or image rebuilds were run for these harness-only scenarios.

Residual limitations: established RTSP sessions survive retirement/revocation until the client reconnects or an operator targets the exact session; automatic revoke-to-kick is not implemented because it is not mandatory in the current criteria. Docker/OS administrators and the MediaMTX workload remain trusted; callback peer identity is IP/topology based. Agent process arguments can expose media URLs to privileged host/container inspectors. The maintained deployment remains on internal auth and needs a coordinated maintenance/reconnect rollout. Full Surveillance runtime remains optional and NOT RUN.

**Historical E.5 disposition (2026-12-01):** E.5 and E closed after the remaining mandatory gates passed. F.1–F.4 later closed; current Phase 3.4 status and F.4 evidence are recorded in `ACCEPTANCE_CRITERIA.md` and `acceptance-evidence/phase34f4-20261203/evidence.jsonl`.
