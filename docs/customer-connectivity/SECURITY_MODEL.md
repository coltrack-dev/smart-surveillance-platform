# Customer Camera Connectivity: Security Model

**Status:** proposed requirements. Existing platform guarantees described below are verified in repository documents/source but do not yet cover Customer Edge Agents.

## Principals and trust

| Principal | Credentials | Authority |
| --- | --- | --- |
| Tenant user | Keycloak/OIDC access token and active platform membership | Manage only tenant-owned Cameras and explicitly permitted operations. |
| Customer Edge Agent | Unique client certificate/private key or equivalent asymmetric workload identity | Report its own health and operate only cameras and publish paths assigned to its registered agent record. |
| Platform services | Existing workload identity and service credentials | Orchestrate assigned work and enforce ownership. |
| Camera/NVR | Customer-managed credentials held by Agent for local-only mode | Read the configured camera stream/API only. |
| Media endpoint | MediaMTX server identity plus scoped publish authorization | Accept only assigned path/protocol/expiry; a separate ingress adapter is conditional on unmet requirements. |

Agent identity is not a tenant user and cannot call arbitrary management APIs. The customer is not asked to deploy Keycloak, Kafka, PostgreSQL or Redis.

Initial control candidate is outbound mTLS WebSocket; HTTP/2/gRPC are alternatives. Validate certificate chain and identity at the control endpoint, fence concurrent/stale sessions, bind each certificate to one persisted Agent registration and reject Agent-supplied tenant authority. Control TLS and media encryption are separate gates. Phase A.1 distinguished FFmpeg builds: native 8.0.1/GnuTLS enforced RTSPS CA and hostname validation; pinned FFmpeg 7.1.1/OpenSSL accepted wrong-CA and wrong-host tests. SRT 1.13.1 accepted unique synthetic user/password principals scoped to distinct paths, per-path passphrases, and targeted active connection kick through its private Control API. SRT UDP behavior through NAT remains untested.

### Linux local storage qualification

The A.1.2 candidate uses `systemd-creds encrypt --with-key=host` and `LoadCredentialEncrypted=`. On the Customer VM's systemd 259.5, the synthetic credential was readable by the service UID, write-open failed with `EROFS`, and `nobody` received `EACCES` from inside the same live unit mount namespace after root confirmed the credential path existed there. The runtime credential mount was read-only `tmpfs` with `noswap`; the file was root:root mode `0440` with a named read ACL for the service UID, and its directory was root:root mode `0550` with a named traverse ACL. Thus the earlier mode-only flags were not a security failure: DAC mode bits alone did not represent the full ACL and mount boundary. Diagnostics had zero exact synthetic-value matches. Supplemental read-only inspection found the transient unit unloaded, no test processes or identity, and no runtime or encrypted test files. The initial evidence's `unit_stop` was caused by a redundant stop after the transient unit had already unloaded; that original FAIL evidence is retained alongside the supplemental cleanup PASS. The Agent would read the runtime credential file and pass secrets to libavformat through an in-process protected interface or stdin pipe, never process arguments or environment.

Threat model: protects against casual file disclosure, backups without the host key and unrelated unprivileged local users. It does not protect secrets from host root, kernel compromise, a compromised Agent process/service identity while credentials are loaded, memory inspection by privileged software, swap/core capture unless independently disabled, or physical theft when the host and its boot/unlock secrets are available. Host-key encryption is installation-bound; restoring encrypted blobs onto a rebuilt VM requires protected host-key recovery or source credential rotation. Backups must preserve ciphertext and the host key in separate access-controlled encrypted recovery channels; never export plaintext camera credentials. Credential rotation is the recovery path when key custody cannot be restored.

### Agent authorization and revocation

The Agent's identity is a registered mTLS certificate/public key bound to one tenant by the server. Tenant ownership is never accepted from a command as authority. A persisted Agent-to-Camera assignment gates a publisher-only media capability scoped to canonical path, protocol, credential generation and expiry. Reader credentials and publish capabilities are distinct; publisher capabilities cannot read.

The Agent Manager owns durable desired state, current Agent session epoch and per-camera generation. The existing Stream Service owns the media grant, 90-second publisher lease, 30-second renewals, expiry/revocation state and MediaMTX authorization callback. A reconciliation worker in that existing service, independent of Agent Manager availability, enumerates MediaMTX sessions, correlates exact path/generation/epoch ownership and kicks exact session IDs on revoke, expiry, lease loss, reconnect and service recovery. Callback expiry alone does not terminate an admitted session. Agent local lease expiry stops the publisher as a second enforcement layer, but revocation is not considered enforced until server reconciliation confirms the session is gone.

Rotation and revocation serialize per canonical camera path. Manager requests a media grant generation change; Stream Service fences the old generation, denies old/revoked reconnects, kicks the exact old session and admits the new generation only after the old session is absent. Every command carries command ID, expiry, Agent session epoch, camera generation and target media session ID. A delayed Stop/Kick is a no-op unless all identifiers still match current durable ownership and MediaMTX's current session. Reconciliation polls every 2 seconds; target upper bounds are 5 seconds from revoke/lease deadline to termination and 15 seconds to classify sessions after Manager or Stream Service restart. Agent Manager outage does not stop Stream Service grant expiry/revocation enforcement. During a complete Stream Service outage, the Agent's bounded local lease stops a functioning Agent's publisher; an orphaned publisher may survive until Stream Service recovers, when restart reconciliation must remove it within 15 seconds. This combined failure is a documented limit unless a separate failure-domain executor is later justified.

## Tenant and resource isolation

- Tenant ID is taken from the pending enrollment record and persisted assignment after authenticated enrollment. Ignore/reject tenant claims supplied by Agent messages.
- Every command is checked against active Agent identity, current tenant binding, Camera ownership, Agent-to-Camera assignment, capability, command expiry and current generation.
- Camera reassignment, tenant suspension, Agent disablement, credential rotation or camera deletion revokes affected command and media capabilities.
- Use opaque IDs and avoid cross-tenant existence leaks. Negative authorization returns generic not-found/denied outcomes and emits redacted audit events.
- Enforce one tenant per Agent identity. Supporting one appliance across multiple tenants requires explicit separate identities/partitions, not a broader token.
- Customer Agent receives no platform database, Redis, Kafka, Keycloak admin, Docker socket or general service credential.

## Enrollment, identity and revocation

Bootstrap enrollment is one-use, short-lived, rate-limited and tenant-bound. The Agent creates its key locally; the bootstrap secret must not become the long-term identity. Require proof of key possession, replay protection, clock/expiry validation and atomic enrollment consumption. Persist certificate fingerprint, issuing policy, tenant, agent state and audit timestamps.

**Agent Manager foundation (2026-12-23):** Tenant administrators create a 256-bit enrollment credential with a maximum 15-minute lifetime. Only a SHA-256 digest is stored. Redemption locks and consumes the row in the same transaction that registers a tenant-bound `PENDING_MTLS` agent, and requires an Ed25519 signature over the versioned enrollment message using the submitted public key. Replays, invalid proofs and expired credentials fail generically. The public key and its fingerprint are persisted; the one-time credential is not returned as a reusable credential. Enrollment edge rate limiting and operational request-volume limits remain to be integrated. Certificate issuance and cryptographic binding of the eventual mTLS certificate to the enrolled public key remain open; the foundation must not be represented as production machine authentication.

Management API tenant selection uses `X-Tenant-ID` only as a selector passed to the existing `TenantAuthorization` membership/permission check. The selected tenant and authenticated platform user are then used for all queries and event attribution. Camera assignment verifies the persisted owner from Camera Service's signed internal ownership API; the client-supplied camera ID never establishes tenant ownership. Agent Manager uses a separate short-lived workload issuer and the existing shared-secret validation path. Assignment, disable/revoke and desired-state changes produce non-secret audit events and do not include camera source credentials.

Revoke by disabling the registration, rejecting new handshakes and commands, invalidating publish tokens and closing active control/media sessions. Support certificate overlap for rotation and explicit session eviction. Existing External Gateway docs show manual offline certificate handling, but no automated enrollment/rotation/revocation workflow exists for this product.

## Customer secret custody

For customer-edge sources, camera/NVR RTSP/API credentials are configured and held only on the customer Agent. They must never be sent to Camera Service, Kafka, command payloads, platform logs, traces, metrics, enrollment service or crash reports. The platform stores only non-secret camera metadata, a custody mode and opaque credential version/reference. The Agent must use local encrypted/OS-protected storage and redact all probe/status output.

**Verified prototype boundary (Phase A.1.1):** the existing FFmpeg CLI interface is not an acceptable secret channel: Phase A.1 found publisher credentials in argv for both tested FFmpeg builds, and native SRT authentication errors echoed them in stderr. An isolated FFmpeg 8.0.1/libavformat 62 prototype accepted source and publisher credentials over stdin, rejected credential-bearing caller URLs, held credential-bearing URLs only in process memory, suppressed libavformat logs and made the process non-dumpable. A bounded run generated 20 synthetic username/password values and found zero exact matches in the publisher argv/environment snapshot, application/MediaMTX/callback logs, generic diagnostics, metrics or checked acceptance artifacts. Negative-auth and malformed-URL cases returned generic errors. The harness provisioned synthetic test state outside the customer VM and transported values to the process through its test channel; this did not verify customer-only persistence or at-rest protection. This is experimental evidence, not proof of durable secret storage, crash-handler behavior under all signals, memory erasure, host root isolation or production readiness. Do not substitute log redaction for removing secrets from argv/environment and restricting diagnostics.

For private sources, keep RTSP/API credentials exclusively on the customer Agent. Store encrypted locally with a customer-controlled or OS-protected key. Never send them to Camera Service, Kafka, platform logs, command payloads, metrics, crash reports or enrollment service. The platform stores only a credential reference/version and custody mode. Agent probe/status output must not include source URL, username, password, LAN address or camera API response body.

The existing Streaming Camera Service encrypts passwords at rest but can resolve/decrypt them into internal connection data. That is useful for current platform-hosted ingest and does **not** satisfy exclusive customer-side custody.

## Network restrictions

- Customer router: no inbound port or public address required. Agent initiates TLS connections outbound to exact published control/media hosts and ports.
- Control endpoint: mTLS, strict TLS validation, minimum protocol/cipher policy, bounded handshake and frame sizes, connection/rate quotas, heartbeat and idle timeout.
- Local targets: assignment-bound endpoint plus supported RTSP/HLS/API protocol and port. Deny arbitrary address discovery, subnet scanning, port forwarding and generic TCP/HTTP proxy operations.
- Media endpoint: separate hostname/port and identity from control. The Agent may publish only; it cannot read other paths or invoke MediaMTX API/configuration.
- Platform side: any optional ingress adapter has no route to customer LAN and forwards only authenticated canonical paths to private MediaMTX. Direct MediaMTX access is limited to publish endpoints and never exposes management APIs.

## Public camera SSRF and platform egress

For direct hosted-source mode, validate URI syntax and protocol, resolve and pin DNS answers, reject internal/reserved/metadata ranges, enforce port allowlists, re-evaluate DNS/redirect targets and use egress ACLs as a second boundary. Reject userinfo or redact it before logs. Do not follow HTTP redirects by default. Prevent URL parser ambiguity, IPv6/IPv4-mapped bypass, encoded host tricks, DNS rebinding, alternate schemes, proxy environment variables and cross-protocol redirects. Camera API support must be adapter-based with a fixed set of operations and strict response limits.

SSRF policy must be tested against a canary internal service and cloud metadata mock without touching real secrets or platform infrastructure. External Gateway browser routing is not a safe URL-fetch broker.

## Commands and protocol integrity

Commands are scoped, expiring and idempotent, with server-generated tenant/agent/camera binding and monotonic generation. Agent validates assigned camera and local credential reference before executing. Probe concurrency, pipeline count, CPU, memory, bandwidth, input resolution/FPS and output bitrate have per-agent limits. Reject stale/replayed commands; record command result with non-sensitive error category.

Kafka payloads never contain source credentials or media bearer tokens. If an internal Kafka command topic is selected, only a platform relay has broker access; enforce topic ACLs, schema validation, tenant owner lookup, per-agent ordering/fencing, durable outbox and DLT review.

## Media confidentiality and authorization

Phase A.1 and A.1.1 qualified direct publishing to MediaMTX 1.13.1 in isolated Compose: per-path publisher/read identities denied unauthorized path, cross-tenant and read/publish misuse. The A.1.1 test callback also denied an Agent/tenant mismatch and an unassigned same-tenant Agent, but it is test-only. The existing platform callback/service can validate tenant ownership, camera path, action, active/expired credential and secret; it has no Agent identity/assignment field, so production Agent binding remains unimplemented. A dedicated Media Ingress Gateway is not currently required by the tested auth path. Keep the MediaMTX Control API private and reachable only on the platform management network.

On pinned 1.13.1, changing callback state to revoked denied a fresh connection but did not terminate an active publisher. The A.1.2 isolated adapter prototype added durable revocation/lease state and real-session reconciliation. It passed 12 checks: lease renewal; expiry (0.627 s); explicit revocation (0.746 s); revoked reconnect denial; rotation; duplicate publisher rejection; stale IDs/delayed kicks; authorization-service outage; reconciler restart recovery (0.482 s); and injected MediaMTX API failure/recovery (0.821 s). All measured revocation/expiry/recovery times were below 5 seconds. The API-failure case retained REVOKED state instead of claiming CLOSED. Treat credential state/expiry enforcement and active-session termination as separate controls. Production revocation must reject new authorization, locate only the exact assigned camera/session, kick it, and reconcile the observed state; the Agent's bounded local lease must stop media if control is unavailable. Reconnection races and repeated session IDs require current-session lookup and fencing. This prototype is not production platform integration. Customer VM credential storage and final cleanup were accepted with supplemental evidence.

RTSPS must use a client build that validates both certificate chain and server identity. Native FFmpeg 8.0.1/GnuTLS passed the trusted-CA/IP-SAN test and rejected wrong CA and wrong hostname; the pinned FFmpeg 7.1.1 container accepted both invalid identities. Do not send plaintext RTSP across the Internet. SRT caller mode encrypted the test path and enforced configured per-path identity, but UDP/NAT, blocked UDP, loss and recovery are not yet qualified.

Phase A.1.1 supports an in-memory libavformat credential interface for the prototype, but the production integration remains open. RTSPS/TCP rotation passed after the prior session was fenced; a stale session identifier initially caused a bounded harness race, fixed by resolving the current session before kick. Treat control/credential revocation latency as measured only for the exact 0.313-second API-kick path, not callback revocation alone. Reconsider an ingress adapter only if MediaMTX's dynamic authorization, assignment binding, session enforcement or protocol support cannot satisfy reviewed requirements.

## Audit and observability

Audit enrollment, certificate rotation/revocation, tenant/Camera assignment changes, command acceptance/rejection/completion, media authorization, quota denials and Agent reconnects. Redact source URIs, credentials, tokens, query strings, LAN addresses where unnecessary, and HLS grants. Metrics use bounded labels: agent class/state and camera UUID only where privacy/volume policy allows; never label by URL, token, command ID, PID or user identity. Restrict metrics endpoints to platform monitoring networks.

## Threats and residual risks

Compromised Agent can read assigned cameras and customer-local credentials; scope assignment and local OS privileges accordingly. Compromised tenant admin can assign cameras within its tenant. Compromised control plane can command registered Agents. Stolen key permits that Agent's scoped access until revocation propagates. Media endpoint or optional ingress adapter compromise could accept unauthorized streams or affect availability. CGNAT/firewall egress restrictions, TLS inspection, clocks, camera firmware behavior and customer VM patching are operational risks. These require threat modeling and failure-injection acceptance before rollout.
