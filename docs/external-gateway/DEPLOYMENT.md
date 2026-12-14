# Deployment status

Phase 4.2B.6c.2b installed the accepted customer platform on iMac and enabled the exact protected browser route allowlist through the External Gateway on VMware. The authenticated Agent tunnel is active. Runtime and route evidence, migration versions, network/volume names, image identities, commands, timing limitations and the remaining acceptance scope are in the [Phase 4.2B.6c.2b report](../PHASE_4_2B_6C2B_REPORT.md). The earlier Gateway PKI/runtime acceptance is in the [Phase 4.2B.6c.2a report](../PHASE_4_2B_6C2A_REPORT.md).

The staging browser origin is `https://browser.phase426b.test`, explicitly resolved to either iMac loopback or the private VMware Edge address `192.168.50.39`. Both endpoints use a dedicated staging-only CA. No system DNS, hosts file, firewall, or public listener was changed. Gateway and Agent stay on the accepted release identities and run as UID/GID `10001:10001`; Gateway HTTP remains loopback-only.

Customer installation root is `/opt/smart-surveillance/streaming-v4.2.6-demo.1`; Gateway state is `/home/tatarino/.local/share/smart-surveillance/external-gateway/v4.2.6-demo.1/`. Keep their staging credentials, CA keys, owner bootstrap file and Agent identity separate from Git and release metadata. Do not reuse the credentials from `phase425a1` or `phase38c-imac18-2`.

The installer did not regenerate valid credentials during the repeated ingress preparation. A full customer installer repeatability benchmark did not complete: the repeat attempt stalled in Kafka ACL/topic provisioning and the dedicated Kafka container was restarted and returned healthy. Do not claim installer idempotency or the 15-minute objective as accepted. Resolve that behavior and run the full repeatability, browser login and protected playback checks in Phase 4.2B.6c.3.

Staging certificate rotation remains operator-controlled and is documented in [`STAGING_TLS_ROTATION.md`](STAGING_TLS_ROTATION.md). It is separate from normal provisioning.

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
