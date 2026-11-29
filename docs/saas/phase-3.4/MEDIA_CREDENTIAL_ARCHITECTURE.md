# Phase 3.4E — Media Credential Architecture

## Status and scope

Design only (2026-11-29). Phase 3.4D remains PASS / CLOSED. No runtime acceptance or application changes are part of this document. The deployed Streaming image is pinned to MediaMTX 1.13.1; the conclusions below are tied to that version's tagged [`mediamtx.yml`](https://github.com/bluenviron/mediamtx/blob/v1.13.1/mediamtx.yml), not to newer API features.

## Current credential lifecycle

| Stage | Current Streaming behavior | Exposure / limitation |
|---|---|---|
| Issuance | Operators generate `STREAMING_MEDIA_PUBLISH_*` and `STREAMING_MEDIA_READ_*` values outside the application. No application endpoint issues them. | No per-tenant or per-camera identity; no automated rotation owner. |
| Configuration | Compose interpolation passes values into MediaMTX's `MTX_AUTHINTERNALUSERS_0_*` and `_1_*` environment, Stream Service environment and Agent probe environment. | Values are visible to Docker administrators through container configuration/inspection. No external secret manager is configured by these Compose files. |
| Storage | MediaMTX keeps its internal principals in effective runtime configuration; Compose supplies their password fields. Stream Service keeps the publisher base URL/read values in process configuration. The Agent receives the publisher URL with its pipeline command and the shared read credential for output probing. | Values exist in container environment and process memory. The publisher URL is redacted from Agent status after the Phase 3.4B fix, but operational tooling still must not dump environment or command payloads. |
| Use | Publish principal has `publish` on canonical UUID/UUID paths. Read principal has `read` on canonical and UUID-only paths. Agent uses publish URL for FFmpeg and read credential for its output probe. Broadcast uses the read principal for upstream HLS through the authorized proxy. | Credentials are action-separated but shared across all tenants/resources allowed by each ACL. A leaked reader can read any active permitted path from the private network. |
| Logging/API | Agent status redacts RTSP user/password; public playback receives a short-lived app grant, not the MediaMTX credential. Phase 3.4D evidence scan passed. | Compose/Docker inspection, verbose HTTP traces, unredacted exception fields, or future helper evidence remain exposure paths. |
| Revocation | No credential record or revocation API exists. Operators replace Compose values; this may require MediaMTX/Agent/Stream Service reconfiguration or restart. | There is no tested overlap protocol, immediate principal revocation, or established-session termination guarantee. |

Surveillance/demo is a separate compatibility profile. `docker-compose.demo.yml` retains the unauthenticated RTSP publish base and its existing read defaults; `docker/mediamtx.yml` is not the Streaming auth baseline. Phase 3.4E must not silently change that profile.

## MediaMTX 1.13.1 mechanisms

The tagged configuration shipped for 1.13.1 lists exactly three authentication modes: `internal`, `http`, and `jwt`. The tagged sample also defines actions `publish`, `read`, `playback`, `api`, `metrics`, and `pprof`, path restrictions including regex paths, and the HTTP/JWT configuration fields. See [MediaMTX v1.13.1 configuration](https://github.com/bluenviron/mediamtx/blob/v1.13.1/mediamtx.yml) and [MediaMTX authentication documentation](https://mediamtx.org/docs/features/authentication). The latter is a living page; implementation must use the pinned tagged configuration/API behavior.

| Mechanism | Isolation and role separation | Rotation / revocation | Availability and operations | Suitability |
|---|---|---|---|---|
| Internal users | `authInternalUsers` supports distinct user entries, actions and path expressions. It can express exact tenant/camera paths and separate publish/read principals. Current deployment instead has one broad publisher and reader. | Requires adding a next principal while retaining old, then updating clients and removing old. Runtime config changes need confirmation on 1.13.1; current deployment has API disabled. Recreate/restart can interrupt sessions. | No auth service dependency; static config distribution and safe reload/restart are operational responsibilities. Dynamic per-camera principals make a large config and management plane. | Useful static baseline; insufficiently simple for per-resource issue/revoke at current scale unless runtime user management is implemented and tested. |
| External HTTP | MediaMTX calls the configured endpoint on each authentication attempt and supplies user, password/token, action, path, protocol, IP and request metadata. The endpoint can match an action-specific credential to an exact resource and authoritative owner. | Central record can accept old and next credential during overlap and reject old after retirement. Can revoke without config reload. Does not itself terminate already authenticated RTSP sessions. | Each new RTSP auth and each authenticated HLS request depends on the endpoint. Non-2xx rejects authentication; endpoint/network/database failure must return denial. Adds a request to Stream Service and must be capacity-tested. | Recommended first implementation: dynamic per-resource scope and prompt revocation without adding a microservice. Keep the callback internal and independent of public API routes. |
| JWT/JWKS | 1.13.1 supports `mediamtx_permissions` (configurable claim key) containing action/path grants, plus optional issuer/audience checks. It can provide resource/action scope if a trusted issuer mints a token after persisted-owner authorization. | Expiry bounds validity; key overlap is issuer/JWKS operational work. Individual token revocation is not immediate unless tokens are short-lived or an online denylist is added. Changing signing keys may affect every token. | MediaMTX validates locally after obtaining JWKS. Avoids an auth HTTP call per segment. The v1.13.1 sample enables JWT in HTTP query (`authJWTInHTTPQuery: true`) and labels it a security risk; production design must explicitly disable query tokens and keep grants out of URLs/logs. | Viable alternative if an existing trusted issuer can mint media-specific claims. Current Identity/Keycloak integration issues user JWTs and membership decisions but no inspected capability currently mints exact MediaMTX action/path grants. A custom issuer/JWKS endpoint adds signing/key lifecycle work. |

The v1.13.1 sample does not establish that changing internal users hot-reloads auth state, that an established RTSP session is disconnected when a credential is removed, or that JWT/JWKS key rotation gives immediate token revocation. Do not rely on these behaviors until focused acceptance proves them. Later MediaMTX releases advertise internal-user Control API endpoints; do not rely on APIs introduced after 1.13.1.

## Recommendation

Use MediaMTX `authMethod: http` with an internal authentication handler implemented within the existing Stream Service. Do not add a standalone microservice. Keep MediaMTX on the private Compose network, keep its Control API disabled, and do not expose its RTSP/HLS ports publicly. The handler is a narrow machine-to-machine endpoint, not a public playback route.

The credential store/handler should maintain opaque credentials bound to `(tenantId, cameraId, action, credentialVersion)`; store only verifier material for authentication and encrypted material only where the trusted Stream Service must recover the active secret to provision an Agent/proxy. Use the repository's established secret-management facility if one is introduced; today Compose environment values are the only observed configuration mechanism. Minimize secret lifetime in memory and never serialize credential values into Kafka, API responses, status, logs, traces or evidence.

On issuance, Stream Service obtains the Camera's persisted owner through its signed internal Camera lookup. The path supplied by MediaMTX is parsed as exactly either canonical `tenantUUID/cameraUUID` or the documented UUID-only compatibility alias. Canonical tenant must equal the persisted owner; alias resolution looks up the Camera by UUID and uses its persisted owner. Malformed, extra-component, encoded, traversal-like or ambiguous paths fail closed. A credential's stored tenant, Camera and action must exactly match the resolved resource and MediaMTX action. The path is never authority by itself. If owner lookup is unavailable, authentication fails closed. Any cache requires an explicit bounded TTL plus invalidation/recheck semantics and must not outlive credential revocation or owner changes.

Use separate credentials for `publish` and `read`, scoped at minimum to one Camera; publish cannot authorize read and read cannot authorize publish. Tenant-level credentials are not the default because a tenant-wide principal expands blast radius to every camera. If a future deployment needs a tenant principal, it must be an explicit separate principal type with exact tenant path restriction, action restriction, and acceptance evidence. The Agent's output probe remains a separately named, read-only credential for the same Camera; it is not permission implied by the publishing credential. Broadcast obtains a narrowly scoped reader credential only after its existing persisted Broadcast/grant checks and continues using the existing protected proxy. The permanent public watch URL does not contain a MediaMTX secret or become a MediaMTX path.

Phase 3.4D's persisted Broadcast/Camera ownership, canonical path resolver, PUBLIC/PRIVATE policy, short-lived app grants, grant revocation, quotas, and shared StreamManager leases remain authoritative and unchanged. MediaMTX authorization is an additional internal boundary, never a replacement for those checks.

## Alternatives and trade-offs

1. **Continue static internal users:** lowest runtime dependency, but shared principals remain broad and per-camera lifecycle requires config generation/reload. Accept only as a documented transitional state, not E completion.
2. **Internal user per tenant/camera:** path and action ACLs can be precise, but principals/passwords and reloads grow with resource count. A credential manager would still be needed to push the list and handle overlap; 1.13.1 hot-change/session behavior is unproven.
3. **External HTTP handler in Stream Service (recommended):** uses existing resource and membership integration, exact action/path policy, central overlap/revoke, and no added service. Costs a synchronous dependency on every MediaMTX auth attempt, new credential persistence/secret handling, and careful protection against the MediaMTX→Stream→Camera lookup amplifying segment traffic. Keep the callback implementation narrow and capacity-test it.
4. **JWT issuer/JWKS:** efficient local validation and exact action/path claims, but Identity Service currently has no inspected MediaMTX claim-issuance contract. Short TTL limits but does not eliminate revocation delay; JWKS cache/key overlap and query token handling need dedicated acceptance. Consider if per-segment HTTP callback cost proves unacceptable.
5. **Per-tenant MediaMTX instances or new media-auth service:** rejected for this phase absent a demonstrated isolation or scale requirement; adds deployment and failure domains.

## Existing MediaMTX and Identity capabilities

MediaMTX 1.13.1 supports the three mechanisms above; internal-user Control API management advertised by newer releases is not assumed here. Compose currently disables the Control API. Keep it disabled unless a separately authenticated internal management design is approved.

Identity Service persists organizations/memberships, applies membership/permission checks, and provides the OIDC/JWT trust already consumed by Stream Service. The reviewed code exposes organization and membership APIs; no MediaMTX-specific token, credential vault, custom `mediamtx_permissions` issuer, or media credential rotation API was found. Reuse Identity for user membership and authorization, not as an assumed media credential issuer. Stream Service already resolves persisted Camera ownership and owns Broadcast/session policy, making it the narrowest current host for the proposed internal MediaMTX callback and credential lifecycle. Verify exact persistence ownership and deletion/update invalidation paths during implementation before choosing tables.

## Compatibility and failure policy

- Canonical OIDC path: exact persisted owner and Camera match are mandatory.
- UUID-only legacy alias: accept only for an existing resource resolved from Camera Service; apply the same credential action/resource check and owner policy. It is not an authorization bypass and is read compatibility only for newly-authenticated OIDC access.
- Surveillance/demo: preserve its existing deployment mode/path separately. Do not let its legacy credentials authenticate against Streaming tenant paths.
- Unknown/deleted/unassigned resource, owner mismatch, malformed path, expired/retired credential, unknown action, timeout, dependency error or parse ambiguity: deny. Do not fall back to a broad shared principal.
- Do not create a second StreamManager worker for an alias. StreamManager remains keyed by Camera UUID; paths are only media namespace resolution and retain existing leases.

## Sources

- [Pinned MediaMTX 1.13.1 configuration](https://github.com/bluenviron/mediamtx/blob/v1.13.1/mediamtx.yml)
- [MediaMTX authentication documentation](https://mediamtx.org/docs/features/authentication) (living documentation; version-specific fields checked against the pinned config)
- Repository: `docker-compose.streaming.yml`, `docker/mediamtx.streaming.yml`, `docker-compose.demo.yml`, Stream Service `StreamManager`, `CameraClient`, Broadcast playback controller/service, and Ingest Agent RTSP redaction/probe implementation.
