# Architecture

## Decision

Add two separately built Rust programs: a public `external-gateway` and an optional per-installation `gateway-agent`. The Agent initiates mutually authenticated TLS to the Gateway over TCP 443. Gateway terminates the agent tunnel, accepts browser HTTPS at an installation hostname, and forwards only HTTP requests over logical tunnel streams to a fixed local platform entry point (the existing API Gateway). It neither becomes an application gateway nor has access to internal service addresses. Each tunnel is owned by one authenticated installation ID; tenant IDs remain application authorization data and one installation may contain many tenants.

WebSocket plus Yamux over WebSocket/TLS is the MVP candidate because it fits outbound TCP 443 and offers multiplexed bidirectional streams in the Rust ecosystem. This is provisional: HTTP/2 CONNECT/extended CONNECT has standardized framing and flow control but proxy/intermediary support and Rust integration need a prototype; QUIC offers multiplexing and cancellation but UDP reachability violates the compatibility baseline. Compare all three in Phase 4.2 before freezing the wire protocol. Avoid custom cryptography.

```mermaid
flowchart LR
 Browser -->|HTTPS installation.example| Edge[External Gateway: TLS and host router]
 Edge -->|owned logical stream| Tunnel[Agent mTLS tunnel]
 Tunnel --> Agent[Gateway Agent]
 Agent -->|HTTP only, fixed address| Local[Existing API Gateway]
 Local --> FE[Frontend / Broadcast player]
 Local --> App[Existing application services]
 App --> KC[Keycloak]
```

The public hostname routes the complete browser origin through the installation tunnel. Keep the API Gateway's routes and policy authoritative; never publish internal service ports. Agent failure removes remote availability while cameras, local clients, ingest, storage, and existing local OIDC continue operating.

TLS terminates at the External Gateway for browser HTTPS and at the Gateway/Agent boundary for agent mTLS. The Gateway can observe browser credentials, cookies, bearer tokens, and decrypted HTTP/HLS bodies. The Agent and local API Gateway see forwarded HTTP and user credentials. Video bytes are not stored or transformed, but are readable to these components. End-to-end browser TLS to the local installation would require a different SNI/certificate model and is not the MVP.

## Integration boundary

Initial upstream is one configured local HTTP origin at the API Gateway, not caller-selected destinations. Preserve paths and query strings; no arbitrary TCP. Public HTTPS origin and OIDC issuer must be consistent: preferred design uses a canonical public Keycloak issuer reachable from both public browsers and the local services, with local DNS/split-horizon routing as needed. A single issuer cannot safely vary by access path. If this cannot be achieved, separate public/local origins will need explicit OIDC client and redirect design before rollout.

No WebRTC, HLS cache, QUIC production transport, direct MediaMTX access, or demonstration-only unauthenticated route exposure in MVP.
