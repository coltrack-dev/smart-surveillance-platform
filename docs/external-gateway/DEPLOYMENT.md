# Deployment proposal

Phase 4.2B.6a component image builds, initial role Compose profiles, mount/network boundaries and observed runtime limitations are documented in [`PACKAGING.md`](PACKAGING.md). The profiles are local deployment templates and have passed Compose config validation; the production render/provisioning workflow remains Phase 4.2B.6 work.

Two independent Compose profiles/repositories or clearly separated Compose projects; no change to existing profiles.

```mermaid
flowchart TB
 subgraph Public host
 LB[Optional TLS load balancer]
 EG[External Gateway :443]
 Registry[(Installation and hostname registry)]
 LB --> EG
 EG --> Registry
 end
 subgraph Customer host
 Agent[Gateway Agent: outbound TCP 443 only]
 API[Existing API Gateway]
 Agent --> API
 Agent -->|mTLS tunnel, outbound| EG
 end
 Browser -->|HTTPS :443| LB
```

Public profile exposes TCP 443 only; no database/service/admin ports on public interfaces. Registry persistence and backup are required; storage technology is unresolved. Agent profile is opt-in and attaches only to a network that can reach the API Gateway; it publishes no ports and has no access to database, Kafka, MediaMTX, or other service networks. Do not edit the existing platform Compose files. No paid relay/service, Kubernetes, GPU or CI execution.

Corrected local topology: Agent attaches to a dedicated `gateway-agent` network and can reach only the local ingress listener. Local ingress has narrowly scoped connectivity to frontend/player static servers, Keycloak protocol endpoints and Java Gateway; no direct database, Kafka or MediaMTX connectivity. The dedicated ingress may be host-managed Nginx following `deploy/nginx/streaming-edge.conf.example`, or a future separately versioned local Compose profile; this phase chooses the host-managed ingress as the least invasive initial deployment because it already exists in the maintained production topology. It must listen on LAN/local address and have local TLS. Do not expose its port on WAN. Current demo/streaming mappings are development or loopback bindings, not instructions to publish them publicly.

External Gateway separates Agent mTLS SNI/endpoint from browser HTTPS SNI/endpoint. Agent endpoint performs original client cert validation. Browser wildcard certificate covers installation access hostnames. Hostnames are registered to installation IDs and current tunnel generation; unknown SNI/Host is rejected. A terminating LB is trusted only as an exact peer for browser forwarded headers; it does not substitute for Agent identity validation.

Enrollment is locally initiated: administrator creates enrollment request, approves public hostname and installation, provisions certificate/config, validates hostname/upstream and certificate permissions, then starts Agent. Validation checks schema/version, fixed upstream allowlist, TLS paths, hostname uniqueness, limits and secret file permissions without printing secret values. Health checks report liveness, tunnel/auth state and upstream reachability without exposing credentials.

Updates use versioned images and explicit operator rollout. Backup registry/config/certificate revocation state; stage new Gateway/Agent versions, check protocol compatibility and health, switch/drain, and retain previous image/config for rollback. Rollback revokes newly compromised credentials where applicable and must not restore stale certificate state. Exact scripts and atomicity are Phase 4.6 work.

Demonstration target is up to 10 cameras and 20 concurrent viewers per installation, multiple installations, no transcoding and no HLS cache. These are qualification targets, not established capacity. Measure tunnel overhead, HLS bitrate, slow clients, long responses, reconnect storms and aggregate Gateway limits before claiming capacity.
