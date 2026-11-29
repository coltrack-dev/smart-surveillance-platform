# Phase 3.4E — Media Credential Rotation

## Status

E.1 design complete; E.2 credential persistence/lifecycle and isolated callback/network acceptance passed (2026-11-29). Rotation and maintained-profile MediaMTX external-auth rollout remain unexecuted. The current Streaming profile still uses static shared MediaMTX internal users from Compose environment values. The target remains resource/action-scoped opaque credentials checked by an internal HTTP auth handler in Stream Service, as specified in [`MEDIA_CREDENTIAL_ARCHITECTURE.md`](MEDIA_CREDENTIAL_ARCHITECTURE.md).

The callback transport boundary uses an internal Compose network shared only by MediaMTX and Stream Service, fixed/overridable network addresses, and an exact remote-peer check in the handler. The isolated E.2 runtime verified that MediaMTX's configured peer reaches the callback, other application/dedicated-network peers are rejected despite forged XFF, and blank/wrong peer configuration fails closed. It does not trust a caller-supplied header. This is network/IP trust, not cryptographic workload identity; Docker administrators and the MediaMTX workload remain trusted. MediaMTX 1.13.1 has no callback header or client certificate option in its tagged configuration. The maintained Streaming profile remains on internal auth until the separate E.4 rollout gate.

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
