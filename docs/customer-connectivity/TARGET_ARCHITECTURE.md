# Customer Camera Connectivity: Target Architecture

**Status:** Phase A architecture approved in principle; product implementation is not present. Keep the central platform hosted and operated by us. Customer installs only a lightweight outbound-only Edge Agent.

## Logical view

```mermaid
flowchart LR
  subgraph Site[Customer network]
    Cam[RTSP / HLS / camera API]
    Edge[Customer Edge Agent\nlocal secrets + FFmpeg core]
    Cam -->|local outbound client connection| Edge
  end
  subgraph Platform[Hosted platform]
    Manager[agent-manager-service\nlogical registry / enrollment / assignment / control / reconcile modules]
    MTX[Private MediaMTX]
    Stream[Stream Service / demand coordinator]
    Auth[Identity and tenant authorization]
    CamAPI[Camera Service]
  end
  Admin[Customer admin] -->|OIDC| Auth
  Auth --> CamAPI
  Edge -->|outbound mTLS WebSocket candidate| Manager
  Stream -->|authorized Start / Stop / Probe| Manager
  Edge -->|outbound encrypted media publish| MTX
  MTX --> Stream
```

The control plane and media plane are separate. A healthy control session does not itself authorize media publish. Registry, enrollment, assignment, control-session management, dispatch and reconciliation are logical modules in the implemented Java Spring Boot `agent-manager-service`, not separate microservices. The current management foundation owns enrollment, tenant-bound agent records, assignment and durable desired-state generation. Its mTLS session endpoint, WebSocket delivery and Stream Service media capability integration remain open. Reuse hosted PostgreSQL with isolated schema/database ownership and grants. The agent can reach only the control endpoint, the qualified media endpoint and assigned local camera endpoints. It is not a subnet router, SOCKS proxy, VPN or generic reverse shell. Phase A.1 directly qualified MediaMTX 1.13.1 path authorization and targeted active session kick for RTSPS and SRT, so a dedicated ingress adapter is not currently required. Use an FFmpeg build with proven TLS peer validation for RTSPS; the tested pinned 7.1.1 build failed that requirement. Phase A.3 qualified outbound RTSPS/TCP over controlled laboratory NAT; real ISP CGNAT remains unqualified. Product credentials still require a protected non-CLI interface. Add an ingress adapter only if dynamic authorization, isolation or protocol needs cannot be met by MediaMTX.

The separate Rust `customer-edge-agent` executable shares a future internal Rust media library with the existing Video Ingest Agent. It has no inbound listener. Initial setup uses a CLI one-time enrollment flow and local camera credential configuration. Customer credentials stay on the customer side. Defer a local administrative web UI. No PostgreSQL, Kafka, Redis, Keycloak or other platform service is installed at the customer site.

### Authorization and session ownership

Reuse the existing Stream Service media credential callback and `MediaCredentialService` as the media authorization authority. Extend the server-side record and callback contract with registered Agent ID, tenant derived from persisted enrollment, Agent-to-Camera assignment, canonical path, publish-only action, credential generation, expiry and revocation state. Agent Manager owns registration, assignment, desired state, current control-session epoch and generation. Stream Service owns media grants and bounded publisher leases. No camera source credential or media password appears in a cloud control message.

Use one 90-second publisher execution lease renewed every 30 seconds for initial qualification. The Agent enforces its local deadline and terminates its publisher when renewal is lost. MediaMTX callback expiry only denies fresh connections; it does not close existing sessions. A Stream Service reconciliation worker, independent of Agent Manager availability, runs every 2 seconds, enumerates MediaMTX RTSPS sessions and correlates exact session IDs with durable path/generation/epoch ownership. It kicks sessions on explicit revoke, credential expiry, assignment removal, lease expiry, Agent reconnect and service recovery. Target termination bound is 5 seconds and restart classification bound is 15 seconds. The MediaMTX management API stays private.

Commands are idempotent and expire. Every stop or kick is fenced by command ID, Agent session epoch, camera generation and MediaMTX session ID. A stale session ID, delayed command or previous epoch cannot terminate a newer session, even when it targets the same path. Per-camera rotation is serialized: revoke old generation, reject old reconnect, reconcile the old session absent, then permit the new generation. Same-path concurrent publishers are rejected. Agent Manager outage leaves Stream Service expiry/revocation reconciliation active. During complete Stream Service outage, new publication fails closed at MediaMTX when callback access fails and a functioning Agent stops at local lease expiry. If both Stream Service and Agent are unavailable, an existing media session may survive until Stream Service recovery; startup reconciliation must remove it within 15 seconds. This failure is not fully bounded during the outage and remains a risk to resolve before production.

## Connection scenarios

### Publicly reachable source

The hosted platform may ingest a public RTSP/HLS source only through an egress broker with strict URL/IP policy, DNS pinning, redirect denial, protocol allowlist and isolated network controls. If credentials must remain customer-local, this scenario is submitted to an Edge Agent despite public reachability. Direct server-side camera registration remains a separately governed mode with stronger SSRF controls.

### Private/NAT/CGNAT source

The Agent opens outbound authenticated control and media sessions to platform endpoints. It connects to only cameras assigned to that Agent. No customer router port-forwarding or public IP is needed. Platform commands flow over the established session or a server-initiated logical channel; no inbound customer listener is required.

## Enrollment and binding

1. Tenant administrator signs into the hosted platform and creates an enrollment request scoped to a tenant and expiry.
2. Platform creates a one-time, short-lived bootstrap code or QR payload; it is not a reusable API key.
3. Agent generates its private key locally. A registration exchange binds the public key to the pending enrollment using the one-time code, proof of key possession and expiry/replay checks.
4. Platform atomically records `agent_id`, certificate/public-key fingerprint, tenant ID, status, capabilities, last-seen and policy version. Tenant is assigned by server-side enrollment record, never accepted from Agent input.
5. Tenant administrator explicitly assigns Camera IDs to the Agent. The platform issues narrow per-agent/per-camera capabilities. Reassignment, camera deletion, tenant suspension or Agent revocation invalidates future commands and media credentials.
6. Customer credentials are entered/configured on the customer side and encrypted locally using OS-protected storage where available. The platform stores only non-secret metadata and credential custody mode for customer-local connections.

Existing tenant Camera authorization and OIDC remain the user-facing authority. Agent machine identity cannot create membership or cross tenant assignments.

## Control, desired state and commands

Platform-owned state stores `desired_generation`, assigned agent, requested consumers and policy. Commands carry a unique ID, tenant ID, agent ID, camera ID, generation, action, expiry, idempotency key, and constrained media parameters. The server derives the IDs from the persisted assignment and signs or transmits them only over the authenticated control session.

- **Start:** reconcile to active demand; capability must allow that Camera and a specific central publish path.
- **Stop:** only the current generation can stop the matching pipeline; stale stops are rejected.
- **Probe:** bounded, rate-limited local connectivity/codec probe; result redacted and URL-free.
- **Status:** periodic heartbeat plus command acknowledgements and observed pipeline states. Status is an observation; it does not alter assignments.

Use outbound mTLS WebSocket as the initial control candidate. HTTP/2 or gRPC streaming remain alternatives. Commands have monotonically increasing per-camera generation, globally unique command ID, idempotency key, expiry, assigned tenant/agent/camera scope, action, and bounded execution lease. Agent accepts only the current session epoch and newer generation; stale Start and Stop are rejected. Acknowledgements distinguish received, accepted, running, terminal and rejected/expired. Desired state is durable in the manager; delivery is at-least-once and handlers are idempotent. Leases renew only while current desired state authorizes the pipeline and have a bounded expiry. Following control-plane loss, an Agent may publish only until its current lease expires, then must stop publishing customer media. On reconnect, the manager fences prior sessions, sends a current snapshot and reconciles observed state. Kafka remains internal to the platform and never becomes the edge delivery guarantee.

## Public source SSRF boundary

Hosted direct public-camera ingest is a separate work package and is not authorized in Phase A. Its policy must cover the initial RTSP/HLS URL, every nested HLS master/media playlist, segment URI, byte-range request and encryption-key URL. Resolve and validate every hop and address, block loopback/link-local/RFC1918/CGNAT/multicast/reserved/metadata/platform ranges, deny redirects or revalidate them, pin DNS answers, constrain schemes and ports, and use egress firewall allowlists. Prevent parser confusion and credential leakage. Never allow user-controlled URL resolution to reach internal service names, Docker networks, databases, Redis, Kafka, Keycloak, MediaMTX admin API or other management endpoints. Do not accept arbitrary public URLs until this work package passes independent security review.

Customer Edge Agent local connectivity is a different trust case: it still restricts destinations to explicit assigned camera endpoints and supported ports; it cannot accept arbitrary LAN probes or act as a general proxy.

## Lifecycle consumers

Stream demand coordinator computes a desired pipeline while at least one authorized viewer lease, recording job, analytics job, health probe window or explicit operator pin requires it. Add grace periods for viewer churn and separate consumer ownership/authorization. A viewer disconnect must not stop a pipeline while recording/analytics demand remains. Conversely, a background analytics job cannot implicitly bypass tenant policy or quota.

Recording and analytics start as platform services with explicit tenant-scoped work requests. Their active leases are persisted and included in reconciliation. Current Surveillance consumers remain compatible; Streaming rollout requires separate tenant authorization and data retention design.

## Recovery

Agent reconnect uses bounded exponential backoff with jitter and fresh certificate validation. On reconnect, Agent reports its boot ID, last accepted command/generation and observed assigned pipelines. Platform sends a current signed snapshot; Agent applies only newer generations, stops revoked/unassigned work, and restarts desired work idempotently. Platform marks stale state `UNKNOWN`/`OFFLINE` after heartbeat timeout and does not infer a successful stop. Duplicate commands are idempotent. A server-side generation fence prevents stale sessions or late acknowledgements from overriding current state.

## Deployments

Initial acceptance: isolated Docker Compose project and a VMware VM representing the customer site. Central platform services stay in the hosted Compose/VMware platform environment. Customer VM contains only Edge Agent and optional local secret/config volume. Use synthetic cameras and isolated project/network/volumes. No Kubernetes is introduced.
