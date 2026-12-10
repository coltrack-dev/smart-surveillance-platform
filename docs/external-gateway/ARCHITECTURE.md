# Architecture

## Decision

Add two separately built Rust programs: a public `external-gateway` and an optional per-installation `gateway-agent`. The Agent initiates mutually authenticated TLS to the Gateway over TCP 443. Gateway terminates the agent tunnel, accepts browser HTTPS at an installation hostname, and forwards only HTTP requests over logical tunnel streams to one fixed local HTTP ingress. Source audit disproved Java API Gateway as a complete upstream: production has separate player, API and Keycloak hostnames, while the player serves static SPA and Keycloak publishes an issuer origin. The local ingress is a separately deployed Nginx/reverse-proxy component; it routes to existing frontend, broadcast player, Keycloak and Java Gateway without duplicating authorization. The Agent remains application-independent and knows only its fixed ingress origin.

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

Initial upstream is one configured local HTTP origin at the dedicated ingress, not caller-selected destinations. Preserve validated paths and query strings; no arbitrary TCP. Public HTTPS and OIDC issuer strategy is detailed in [OIDC_ORIGIN_DESIGN.md](OIDC_ORIGIN_DESIGN.md). Local and remote clients use one canonical HTTPS issuer; local DNS resolves it to local Keycloak/ingress, preserving operation offline.

The local ingress has separate logical vhosts/routes for SPA, API, playback and canonical identity host. Public path/method policy is in [INTEGRATION_ROUTES.md](INTEGRATION_ROUTES.md); it is deliberately narrow. No blanket exposure of the Java Gateway route table.

No WebRTC, HLS cache, QUIC production transport, direct MediaMTX access, or demonstration-only unauthenticated route exposure in MVP.
