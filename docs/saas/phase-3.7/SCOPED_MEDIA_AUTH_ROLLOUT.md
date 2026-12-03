# Phase 3.7C — Scoped Media Authentication Production Rollout

## Status

The production profile now explicitly selects Stream Service `scoped` credentials and MediaMTX HTTP authentication as a pair. This profile has not been applied to the maintained deployment. Production rollout remains pending until the deployment host, real secret provisioning, per-Camera readiness and a maintenance/reconnect window are available.

The base Streaming Compose file and Surveillance/demo defaults remain on internal authentication. The production overlay pins MediaMTX and Stream Service to a dedicated internal auth subnet, gives each a required static address, and makes the callback URL use Stream Service's address on that subnet. Only these two services join `media-auth`; the callback requires the exact MediaMTX peer address. MediaMTX remains without published ports, its Control API and metrics remain disabled, and no callback port is published to the host.

## Provisioning prerequisites

Before scheduling a rollout:

1. Select a non-overlapping private subnet and fixed Stream Service and MediaMTX addresses. Set `STREAMING_PRODUCTION_MEDIA_AUTH_SUBNET`, `STREAMING_PRODUCTION_STREAM_AUTH_IP` and `STREAMING_PRODUCTION_MEDIAMTX_AUTH_IP`; verify the resulting addresses are in that subnet, do not collide, and only Stream Service and MediaMTX are attached.
2. Inventory every active Camera using non-secret identifiers only: tenant/Camera owner, current pipeline state and lease, and active per-Camera PUBLISH and READ credential IDs/generations/states. Confirm each active Camera has usable scoped credentials and that Camera ownership and persisted credential rows are intact. Do not export credential plaintext.
3. Back up the Streaming database and separately preserve the exact existing 32-byte AES credential-encryption key in the deployment secret store. Supply it as `STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY`; do not generate or rotate it during rollout. Verify restore access before maintenance. Losing or changing this key can make persisted encrypted credentials unusable.
4. Keep existing internal MediaMTX PUBLISH/READ principals provisioned as protected rollback-only secrets. They are not authorization fallbacks while `MTX_AUTHMETHOD=http`; the callback is the sole auth decision. Never use `authHTTPExclude` to bypass publish/read checks.
5. Pin the already-qualified image digests and validate the production Compose model. Provision the actual OIDC, database, Redis, Kafka, Agent, gateway and TLS-edge secrets independently. Do not put secret values in this repository or evidence.
6. Confirm the edge firewall, loopback/private service bindings, trusted proxy CIDRs and callback network/peer addresses on the actual host. Confirm operator access to logs and health without exposing internal routes.

## Coordinated rollout

MediaMTX `authMethod` is process-wide. This is a planned interruption, not a zero-downtime or per-Camera mixed-mode rollout.

1. Announce maintenance; pause Camera/Broadcast changes and new pipeline admissions. Capture a database backup and a value-free inventory of Camera ownership, active leases, credential generations and Broadcast IDs/URLs.
2. Gracefully stop/release active Camera pipelines through the existing authorized Stream/Camera control path. Do not delete Camera rows, leases, Broadcasts or credential rows. Confirm active publishers have drained before changing the auth mode.
3. Apply the production overlay using immutable images and `up --no-build`. Its required variables fail Compose interpolation when the encryption key or auth subnet/address values are missing. Stream Service also validates the key as canonical Base64 for exactly 32 bytes, validates the numeric MediaMTX callback peer and rejects mismatched mode pairs at startup.
4. Start the existing Compose dependencies and allow MediaMTX and Stream Service to become healthy. MediaMTX can start before the callback is ready, but HTTP auth fails closed; do not admit publishers until Stream Service health and callback configuration are confirmed.
5. Reacquire the inventoried Cameras through the normal control path. Verify each publisher is ready and that representative PUBLIC and authorized PRIVATE playback returns playlists and nonempty segments through Gateway. Check callback denials, Agent restart state, HLS failures, ownership, generation IDs and lease counts. Keep direct MediaMTX access private.
6. Resume admissions and normal changes only after the checks pass. Record timing as an observation; the 34.404-second E.4 isolated switch is not a production outage estimate.

## Rollback

Use `docker-compose.streaming.production.internal-rollback.yml` as the final Compose file in the same production stack, retaining the production resource, edge-binding and private-network overlay. The required production environment, preserved encryption key and legacy PUBLISH/READ secrets must still be present. The companion explicitly sets both Stream Service selectors and MediaMTX to `internal`.

1. Stop new admissions and gracefully release active pipelines. Keep the database and all credential, ownership, Broadcast and lease records intact.
2. Apply the base, production and rollback overlays together, in that order, using the same immutable images. Confirm both auth selectors resolve to `internal` before starting/recreating the two affected services.
3. Wait for health, reacquire the existing Cameras, and verify publisher readiness plus PUBLIC/PRIVATE playlists and segments. Confirm persisted scoped credential rows, ownership, Broadcast IDs/URLs and lease accounting remain present. The scoped credentials are not deleted by rollback.
4. Preserve logs and evidence without secrets; investigate before another scoped attempt. The isolated E.4 rollback took 22.108 seconds, which is not a production estimate.

If the Stream Service encryption key is unavailable, restore the exact backed-up key before Compose startup. Do not substitute a new key. If rollback itself cannot restore healthy publishing, keep admissions stopped and use the deployment's established database/config recovery procedure; do not edit ownership or lease rows manually.

## Credential compromise and established sessions

Retirement or revocation blocks new MediaMTX authentication but does not terminate an already-established RTSP session. Phase 3.4E acceptance verified this behavior and verified that the private MediaMTX Control API `POST /v3/rtspsessions/kick/{sessionId}` removes only the selected session. There is no automatic revoke-to-kick hook.

For a suspected credential compromise, first revoke the affected credential through the existing lifecycle path, then identify the exact RTSP session ID and Camera path using the approved private operator procedure. Verify the session-to-Camera mapping before issuing a targeted kick. The production Control API remains disabled and unpublished: a kick procedure must use an approved maintenance operation that enables it only on a private management path, with operator authorization, and disables it again afterward. Never publish port 9997 or expose the API through Nginx. If targeted private API access cannot be enabled safely and immediate termination is required, use the approved MediaMTX restart/reconnect incident procedure, understanding that this interrupts all active sessions.

## Acceptance and deployment gates

Reused evidence: Phase 3.4E verified missing-key and wrong-peer fail-closed startup, mismatched-mode rejection, private callback source enforcement, scoped PUBLISH/READ, PUBLIC/PRIVATE playback, preservation of Camera/Broadcast/lease/credential state through isolated rollout and rollback, and targeted single-session kick behavior. Phase 3.7B verified the reference TLS edge and its private-route policy, but used an API recorder rather than live Gateway/Stream playback.

Phase 3.7C focused static checks must validate the production Compose model with synthetic placeholders and prove Compose interpolation fails without the required auth address/subnet/key settings. Do not start this profile against the maintained deployment as part of the configuration check.

Still required on the actual deployment host: verify selected subnet/source boundaries and image fingerprints; provision real secrets; perform the controlled rollout and rollback rehearsal; verify live callback source and fail-closed behavior; verify PUBLIC/PRIVATE playback and hostile encrypted-key rejection through the actual TLS edge, Gateway and Stream Service; and record recovery/maintenance duration. These gates do not waive the separate open Phase 3.5 production TLS ingress and media sizing gates.
