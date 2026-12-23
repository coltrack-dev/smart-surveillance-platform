# Agent Manager Service Foundation

This document describes the initial hosted management API in `services/agent-manager-service`. The service is a single Spring Boot application with logical enrollment, registry, assignment, desired-state, lifecycle, audit and control-session state modules. It does not introduce a new microservice dependency.

## Versioned management API

Management requests require an OIDC bearer token and `X-Tenant-ID`. The header selects the caller's current tenant context; `TenantAuthorization` resolves the user's active membership and required permission from the platform Identity database. The service never accepts a tenant ID in a JSON body. Agent and camera records are queried using the resolved tenant ID. The one-time enrollment response must be served only through the platform's TLS ingress with request/response body logging disabled.

| Method and path | Permission | Purpose |
|---|---|---|
| `POST /api/v1/enrollments` | `agent.manage` | Create a tenant-bound enrollment for an agent name. The 256-bit credential is returned once with `Cache-Control: no-store`; only its SHA-256 digest is persisted. Maximum lifetime is 15 minutes. |
| `POST /api/v1/enrollments/redeem` | One-time credential plus Ed25519 proof | Consume the credential atomically, bind an agent identity candidate and return its opaque ID and key fingerprint. Response state is `PENDING_MTLS`; no reusable access token is issued. |
| `GET /api/v1/agents` | `agent.read` | List agents in the selected tenant. |
| `GET /api/v1/agents/{agentId}` | `agent.read` | Retrieve tenant-owned agent lifecycle and connectivity state. |
| `GET /api/v1/agents/{agentId}/status` | `agent.read` | Retrieve lifecycle, connectivity, session epoch and last heartbeat timestamp. |
| `GET /api/v1/agents/{agentId}/desired-state` | `agent.read` | Retrieve assigned cameras and desired state generations. |
| `PUT /api/v1/agents/{agentId}/cameras/{cameraId}` | `agent.manage` | Assign an active camera after checking persisted Camera Service ownership. |
| `DELETE /api/v1/agents/{agentId}/cameras/{cameraId}` | `agent.manage` | Remove an assignment. |
| `PUT /api/v1/agents/{agentId}/cameras/{cameraId}/desired-state` | `agent.manage` | Set `RUNNING` or `STOPPED`; generation increments only when state changes. |
| `POST /api/v1/agents/{agentId}/disable` | `agent.manage` | Disable an agent and advance its session epoch. |
| `POST /api/v1/agents/{agentId}/revoke` | `agent.manage` | Revoke an agent and advance its session epoch. |

Enrollment redemption accepts `credential`, `publicKey` and `proof` as base64url values. `publicKey` is an Ed25519 SubjectPublicKeyInfo encoding. `proof` signs the ASCII message `AGENT_MANAGER_ENROLLMENT_V1\n{credential}\n{sha256-hex-of-base64url-publicKey}`. The tenant and agent name come exclusively from the stored enrollment. Invalid, expired and consumed credentials return the same `INVALID_ENROLLMENT` response. Request/response caching is disabled for credential responses.

## Persistence and concurrency

Flyway migration `V1__agent_manager_foundation.sql` creates the isolated `agent_manager` schema with enrollment, agent, agent-camera assignment and lifecycle event tables. Agent rows include lifecycle, enrollment public-key fingerprint, control session epoch, connection time and last heartbeat. Assignments hold durable desired state and per-camera monotonic generation. Foreign keys bind assignments to an agent within the same tenant; Camera Service remains the authoritative owner of camera records.

Enrollment redemption locks the stored digest row, checks expiry/consumption, marks it consumed and inserts the agent in one transaction. A replay or concurrent loser cannot create a second identity. Session admission locks the agent row, rejects disabled/revoked state and a changed established identity fingerprint, then increments the epoch. Heartbeats update only the active agent row with the current epoch. A stale epoch cannot refresh connectivity.

Security lifecycle events store event type, tenant/agent IDs, actor ID where applicable, timestamp and small non-secret metadata. Credentials, proof material and camera source credentials are not written to audit metadata.

## Service integration and remaining work

Camera assignment calls Camera Service's existing internal ownership endpoint using a short-lived, scoped Agent Manager workload JWT. The signing secret must be shared with the Camera Service verifier through the existing secret configuration path. This change adds the narrowly scoped Agent Manager issuer to the existing ownership-lookup validator; the tenant workload decoder and media credential behavior are unchanged.

The enrollment result is not an authenticated control session. Certificate issuance/rotation and binding the enrolled key to an mTLS client certificate remain open. Agent-authenticated status/heartbeat ingress and outbound mTLS WebSocket delivery are also open; no unauthenticated substitute control endpoint is exposed. Stream Service remains the owner of media grants, MediaMTX authorization and session reconciliation. Agent Manager does not issue media credentials or terminate MediaMTX sessions.

The current control-plane implementation has additional APIs and a versioned mTLS channel described below. The older foundation-only status above is retained to explain the initial implementation and is superseded by this section.

## Secure identity and versioned control protocol

Successful redemption issues an X.509 client certificate from the Agent Manager local PKCS#12 CA. The certificate includes the agent UUID CN and tenant/agent URI SAN, client authentication EKU and a short configurable lifetime. Its public key must equal the Ed25519 key proven during enrollment. The certificate is returned once with `Cache-Control: no-store`, persisted by fingerprint/serial, and becomes operational only after an authenticated mTLS session. Management routes allow an authorized tenant administrator to rotate using a new-key proof or revoke by serial. Revoked, expired, disabled and revoked-agent identities fail admission. Renewal occurs over the current control channel, invalidates the old certificate and session epoch, and requires reconnection with the replacement.

Enrollment uses database-backed fixed-window limits: five enrollment creations per authenticated administrator and ten redemption attempts per remote source address per minute by default. Configure trusted proxy handling before depending on source-address limits behind a reverse proxy. Server startup defaults to TLS enabled and requires configured server key store and client CA trust store; there is no non-TLS control fallback.

The agent initiates a WebSocket connection to `/control/v1` over TLS with a client certificate. Protocol version is `1.0`; unknown major versions, unexpected message schemas, stale epochs, and client-supplied `agentId` or `tenantId` close the session. Identity and tenant always come from the verified certificate fingerprint and its database record.

| Direction | Type | Required fields | Behavior |
|---|---|---|---|
| Server → Agent | `SESSION_ESTABLISHED` | `protocolVersion`, `agentId`, `tenantId`, `sessionEpoch` | Announces server-derived identity and the current fencing epoch. |
| Server → Agent | `DESIRED_STATE_SYNC` | `protocolVersion`, `sessionEpoch`, `assignments[]` | Snapshot of current assignments and desired generations, including `assigned=false` tombstones. |
| Server → Agent | `COMMAND` | `protocolVersion`, `sessionEpoch`, `commandId`, `cameraId`, `generation`, `action`, `expiresAt` | Durable `START`, `STOP` or `UNASSIGN` work. Agent must reject expired or stale-generation work and ACK idempotently. |
| Agent → Server | `HEARTBEAT` | `protocolVersion`, `sessionEpoch` | Refreshes heartbeat only for the authenticated current epoch. Server replies `HEARTBEAT_ACK`. |
| Agent → Server | `COMMAND_ACK` | `protocolVersion`, `sessionEpoch`, `commandId`, `generation`, `state`, optional `errorCode` | State is `ACCEPTED`, `RUNNING`, `COMPLETED` or `REJECTED`; server replies `COMMAND_ACKNOWLEDGED` with `APPLIED` or `REPLAY`. |
| Agent → Server | `CERTIFICATE_RENEW` | `protocolVersion`, `sessionEpoch` | Issues `CERTIFICATE_RENEWED` containing replacement PEM, serial, fingerprint and expiry, then closes the session for reconnect. |

Opening a concurrent/new connection increments the persisted session epoch, closes any older WebSocket and rebuilds pending commands from durable assignment/desired state. Heartbeats and acknowledgements from prior epochs are rejected. At 45 seconds without heartbeat, the timeout scheduler atomically clears connectivity and advances the epoch before disconnecting the socket. Outbox rows persist across restart; reconnect supersedes old-epoch rows and reconstructs commands from the latest assignment tombstones and desired state. Command acknowledgement is tenant/agent/epoch/generation scoped and replay-safe.

## Implemented boundary and remaining integration

Agent Manager owns registration, tenant binding, assignments, desired state, session identity and command delivery. Camera ownership remains validated through Camera Service's internal ownership API. Stream Service remains sole owner of media grants, MediaMTX authorization and session reconciliation. PostgreSQL migrations V2 and V3 add certificates, rate limits, durable command outbox and assignment tombstones; migrations and runtime grants are exercised against PostgreSQL Testcontainers.

Remaining before production onboarding: protect and rotate the CA/server TLS secrets with the deployment's approved secret mechanism; configure deployed PostgreSQL service-role grants and trusted proxy address handling; add command execution semantics; publish a Rust client implementation and run cross-language protocol interoperability tests. No production Rust agent or UI is part of this service foundation.

## D.3 Stream Service media capability contract

This section supersedes the earlier foundation-only statement that media capability integration was open. The Agent still connects only through the outbound mTLS `/control/v1` protocol 1.0. The server derives agent and tenant from the authenticated certificate/session; the agent sends camera ID, current assignment generation and control session epoch, but never an authority-bearing agent ID or tenant ID.

| Direction | Type | Required fields | Behavior |
|---|---|---|---|
| Agent → Manager | `MEDIA_CAPABILITY_REQUEST` | `protocolVersion`, `sessionEpoch`, `cameraId`, `assignmentGeneration` | Requests publication capability for the authenticated current session. |
| Manager → Agent | `MEDIA_CAPABILITY` | `cameraId`, `assignmentGeneration`, `sessionEpoch`, `credentialId`, `username`, `password`, `path`, `leaseExpiresAt`, `renewAfterSeconds` | One camera, canonical path and publish-only credential; lease is 90 seconds and renewal guidance is 30 seconds. Secret travels only over the authenticated control channel. |
| Manager → Agent | `MEDIA_CAPABILITY_PENDING` | `cameraId`, `retryAfterSeconds` | A prior publisher session is being fenced or terminated; retry after 2 seconds. |
| Agent → Manager | `MEDIA_LEASE_RENEW` | `protocolVersion`, `sessionEpoch`, `cameraId`, `assignmentGeneration`, `credentialGeneration` | Renews only the exact current binding; stale epoch/generation is rejected. |
| Agent → Manager | `MEDIA_CAPABILITY_REVOKE` | `protocolVersion`, `sessionEpoch`, `cameraId`, `assignmentGeneration`, `credentialGeneration` | Revokes the caller's current binding. Manager lifecycle/unassignment also requests revocation; reconciliation is the durable fallback. |
| Agent → Manager | `PUBLICATION_STATE` | `protocolVersion`, `sessionEpoch`, `cameraId`, `assignmentGeneration`, `credentialGeneration`, `state` | Reports observed `STARTING`, `PUBLISHING`, `STOPPED` or `FAILED`; the report grants no authorization. |

Manager calls Stream Service `POST` and `PUT /internal/v1/agent-media/capabilities`, `DELETE /internal/v1/agent-media/capabilities`, and `PUT /internal/v1/agent-media/capabilities/observed`. These calls use a short-lived signed workload JWT with audience `stream-service`, scope `agent-media:write`, and tenant/agent/camera/assignment-generation/session-epoch claims. Stream Service verifies the assertion and independently checks the current Manager assignment/session snapshot before issuing and authorizing a MediaMTX publish. It checks persisted Camera Service ownership and remains authoritative for credential generations, lease expiry and session closure.

The capability response is non-cacheable. The username identifies the persisted media credential; the password is the existing encrypted-at-rest credential secret. It authorizes PUBLISH only on the canonical camera path; playback actions and other paths fail. Expiry, disablement, revocation, unassignment or generation/epoch change fences reconnects and triggers exact-session termination through the private MediaMTX Control API. The Agent must stop locally at lease expiry, but server enforcement does not depend on cooperative shutdown. Control API failures retain pending durable session state for retry.

Protocol 1.0 uses a 90-second lease, 30-second renewal interval, 2-second reconcile interval, 5-second revocation/termination target and 15-second restart-session classification target. The future Rust client must treat credentials as ephemeral secrets, avoid URL/diagnostic/log exposure, renew before expiry, and discard a capability after any epoch or assignment-generation change. Deployed TLS/CA custody, runtime DB grants and cross-language interoperability remain release gates.
