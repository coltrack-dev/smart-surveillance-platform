# Customer Camera Connectivity: Target Architecture

**Status:** proposed architecture, not implemented. Keep the central platform hosted and operated by us. Customer installs only a lightweight outbound-only Edge Agent.

## Logical view

```mermaid
flowchart LR
  subgraph Site[Customer network]
    Cam[RTSP / HLS / camera API]
    Edge[Customer Edge Agent\nlocal secrets + FFmpeg core]
    Cam -->|local outbound client connection| Edge
  end
  subgraph Platform[Hosted platform]
    Enroll[Enrollment and Agent Registry]
    Control[Agent Control Service]
    Ingress[Media Ingress Gateway]
    MTX[Private MediaMTX]
    Stream[Stream Service / demand coordinator]
    Auth[Identity and tenant authorization]
    CamAPI[Camera Service]
  end
  Admin[Customer admin] -->|OIDC| Auth
  Auth --> CamAPI
  Edge -->|outbound mTLS control session| Control
  Control --> Enroll
  Stream -->|authorized Start / Stop / Probe| Control
  Edge -->|outbound encrypted media publish| Ingress
  Ingress -->|private normalized RTSP| MTX
  MTX --> Stream
```

The control plane and media plane are separate. A healthy control session does not itself authorize media publish. The edge can reach only the platform control endpoint and media ingress endpoint, plus assigned local camera endpoints. It is not a subnet router, SOCKS proxy, VPN or generic reverse shell.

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

Use a dedicated outbound mTLS control stream (for example WebSocket over TLS or HTTP/2 streaming) for command/ack delivery. Keep Kafka behind the platform. Kafka remains suitable for platform events, not direct customer connectivity.

## Public source SSRF boundary

Server-side direct ingest accepts only RTSP, HLS HTTPS, and specifically supported camera API adapters. Resolve all A/AAAA/CNAME results and block loopback, link-local, RFC1918, carrier-grade NAT, multicast, reserved, metadata and platform service ranges unless a dedicated explicit private-source policy authorizes a customer-owned network path. Revalidate DNS at connection time, pin the selected IP to prevent rebinding, disable redirects or revalidate every redirect, prohibit arbitrary ports/protocol upgrades, apply egress firewall allowlists, response/timeout/size limits, and redact source URLs. Never allow a user URL to reach internal service names, Docker networks, cloud metadata, databases, Redis, Kafka, Keycloak, MediaMTX control API or management endpoints.

Customer Edge Agent local connectivity is a different trust case: it still restricts destinations to explicit assigned camera endpoints and supported ports; it cannot accept arbitrary LAN probes or act as a general proxy.

## Lifecycle consumers

Stream demand coordinator computes a desired pipeline while at least one authorized viewer lease, recording job, analytics job, health probe window or explicit operator pin requires it. Add grace periods for viewer churn and separate consumer ownership/authorization. A viewer disconnect must not stop a pipeline while recording/analytics demand remains. Conversely, a background analytics job cannot implicitly bypass tenant policy or quota.

Recording and analytics start as platform services with explicit tenant-scoped work requests. Their active leases are persisted and included in reconciliation. Current Surveillance consumers remain compatible; Streaming rollout requires separate tenant authorization and data retention design.

## Recovery

Agent reconnect uses bounded exponential backoff with jitter and fresh certificate validation. On reconnect, Agent reports its boot ID, last accepted command/generation and observed assigned pipelines. Platform sends a current signed snapshot; Agent applies only newer generations, stops revoked/unassigned work, and restarts desired work idempotently. Platform marks stale state `UNKNOWN`/`OFFLINE` after heartbeat timeout and does not infer a successful stop. Duplicate commands are idempotent. A server-side generation fence prevents stale sessions or late acknowledgements from overriding current state.

## Deployments

Initial acceptance: isolated Docker Compose project and a VMware VM representing the customer site. Central platform services stay in the hosted Compose/VMware platform environment. Customer VM contains only Edge Agent and optional local secret/config volume. Use synthetic cameras and isolated project/network/volumes. No Kubernetes is introduced.
