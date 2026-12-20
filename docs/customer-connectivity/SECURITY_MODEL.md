# Customer Camera Connectivity: Security Model

**Status:** proposed requirements. Existing platform guarantees described below are verified in repository documents/source but do not yet cover Customer Edge Agents.

## Principals and trust

| Principal | Credentials | Authority |
| --- | --- | --- |
| Tenant user | Keycloak/OIDC access token and active platform membership | Manage only tenant-owned Cameras and explicitly permitted operations. |
| Customer Edge Agent | Unique client certificate/private key or equivalent asymmetric workload identity | Report its own health and operate only cameras and publish paths assigned to its registered agent record. |
| Platform services | Existing workload identity and service credentials | Orchestrate assigned work and enforce ownership. |
| Camera/NVR | Customer-managed credentials held by Agent for local-only mode | Read the configured camera stream/API only. |
| Media ingress | Dedicated server identity plus scoped publish authorization | Accept only assigned path/protocol/expiry and forward to private MediaMTX. |

Agent identity is not a tenant user and cannot call arbitrary management APIs. The customer is not asked to deploy Keycloak, Kafka, PostgreSQL or Redis.

## Tenant and resource isolation

- Tenant ID is taken from the pending enrollment record and persisted assignment after authenticated enrollment. Ignore/reject tenant claims supplied by Agent messages.
- Every command is checked against active Agent identity, current tenant binding, Camera ownership, Agent-to-Camera assignment, capability, command expiry and current generation.
- Camera reassignment, tenant suspension, Agent disablement, credential rotation or camera deletion revokes affected command and media capabilities.
- Use opaque IDs and avoid cross-tenant existence leaks. Negative authorization returns generic not-found/denied outcomes and emits redacted audit events.
- Enforce one tenant per Agent identity. Supporting one appliance across multiple tenants requires explicit separate identities/partitions, not a broader token.
- Customer Agent receives no platform database, Redis, Kafka, Keycloak admin, Docker socket or general service credential.

## Enrollment, identity and revocation

Bootstrap enrollment is one-use, short-lived, rate-limited and tenant-bound. The Agent creates its key locally; the bootstrap secret must not become the long-term identity. Require proof of key possession, replay protection, clock/expiry validation and atomic enrollment consumption. Persist certificate fingerprint, issuing policy, tenant, agent state and audit timestamps.

Revoke by disabling the registration, rejecting new handshakes and commands, invalidating publish tokens and closing active control/media sessions. Support certificate overlap for rotation and explicit session eviction. Existing External Gateway docs show manual offline certificate handling, but no automated enrollment/rotation/revocation workflow exists for this product.

## Customer secret custody

For private sources, keep RTSP/API credentials exclusively on the customer Agent. Store encrypted locally with a customer-controlled or OS-protected key. Never send them to Camera Service, Kafka, platform logs, command payloads, metrics, crash reports or enrollment service. The platform stores only a credential reference/version and custody mode. Agent probe/status output must not include source URL, username, password, LAN address or camera API response body.

The existing Streaming Camera Service encrypts passwords at rest but can resolve/decrypt them into internal connection data. That is useful for current platform-hosted ingest and does **not** satisfy exclusive customer-side custody.

## Network restrictions

- Customer router: no inbound port or public address required. Agent initiates TLS connections outbound to exact published control/media hosts and ports.
- Control endpoint: mTLS, strict TLS validation, minimum protocol/cipher policy, bounded handshake and frame sizes, connection/rate quotas, heartbeat and idle timeout.
- Local targets: assignment-bound endpoint plus supported RTSP/HLS/API protocol and port. Deny arbitrary address discovery, subnet scanning, port forwarding and generic TCP/HTTP proxy operations.
- Media endpoint: separate hostname/port and identity from control. The Agent may publish only; it cannot read other paths or invoke MediaMTX API/configuration.
- Platform side: ingress gateway has no route to customer LAN. Media gateway forwards only authenticated canonical paths to private MediaMTX.

## Public camera SSRF and platform egress

For direct hosted-source mode, validate URI syntax and protocol, resolve and pin DNS answers, reject internal/reserved/metadata ranges, enforce port allowlists, re-evaluate DNS/redirect targets and use egress ACLs as a second boundary. Reject userinfo or redact it before logs. Do not follow HTTP redirects by default. Prevent URL parser ambiguity, IPv6/IPv4-mapped bypass, encoded host tricks, DNS rebinding, alternate schemes, proxy environment variables and cross-protocol redirects. Camera API support must be adapter-based with a fixed set of operations and strict response limits.

SSRF policy must be tested against a canary internal service and cloud metadata mock without touching real secrets or platform infrastructure. External Gateway browser routing is not a safe URL-fetch broker.

## Commands and protocol integrity

Commands are scoped, expiring and idempotent, with server-generated tenant/agent/camera binding and monotonic generation. Agent validates assigned camera and local credential reference before executing. Probe concurrency, pipeline count, CPU, memory, bandwidth, input resolution/FPS and output bitrate have per-agent limits. Reject stale/replayed commands; record command result with non-sensitive error category.

Kafka payloads never contain source credentials or media bearer tokens. If an internal Kafka command topic is selected, only a platform relay has broker access; enforce topic ACLs, schema validation, tenant owner lookup, per-agent ordering/fencing, durable outbox and DLT review.

## Media confidentiality and authorization

Preferred target: a dedicated encrypted publisher transport from Agent to a media ingress gateway, with per-camera publish-only credentials bound to a tenant/camera canonical path and short expiry/rotation. Gateway forwards over private network to MediaMTX, whose existing scoped callback remains the downstream path authorization boundary where compatible. Media credentials must be secret-store backed, excluded from URLs/logs and revoked on assignment change. Verify source and target TLS identities and defend against path confusion and duplicate publishers.

If direct RTSPS publishing proves interoperable with supported customer networks and central MediaMTX configuration, it may remove a gateway hop. It remains contingent on explicit TLS, publish-only auth, path ACL and operational qualification. Do not use plaintext RTSP across the Internet.

## Audit and observability

Audit enrollment, certificate rotation/revocation, tenant/Camera assignment changes, command acceptance/rejection/completion, media authorization, quota denials and Agent reconnects. Redact source URIs, credentials, tokens, query strings, LAN addresses where unnecessary, and HLS grants. Metrics use bounded labels: agent class/state and camera UUID only where privacy/volume policy allows; never label by URL, token, command ID, PID or user identity. Restrict metrics endpoints to platform monitoring networks.

## Threats and residual risks

Compromised Agent can read assigned cameras and customer-local credentials; scope assignment and local OS privileges accordingly. Compromised tenant admin can assign cameras within its tenant. Compromised control plane can command registered Agents. Stolen key permits that Agent's scoped access until revocation propagates. Media ingress compromise could accept unauthorized streams or affect availability. CGNAT/firewall egress restrictions, TLS inspection, clocks, camera firmware behavior and customer VM patching are operational risks. These require threat modeling and failure-injection acceptance before rollout.
