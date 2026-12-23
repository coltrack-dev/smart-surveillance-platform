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

Before production onboarding, add edge/API rate limits to enrollment redemption, deploy a workload secret with isolated grants, integrate certificate issuance and revocation, expose authenticated agent control sessions, and connect durable desired-state changes to a versioned command/outbox contract. PostgreSQL role grants and service-level database credentials must be installed with the deployment configuration; this code only namespaces its Flyway objects and SQL under `agent_manager`.
