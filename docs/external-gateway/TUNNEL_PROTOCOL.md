# Tunnel protocol proposal

## Candidate comparison

| Transport | Strengths | Risks / work | MVP view |
|---|---|---|---|
| WebSocket TLS + Yamux | Outbound TCP 443; Rust async libraries; multiplexed streams, bidirectional WebSocket and per-stream cancellation | Yamux is an ecosystem protocol rather than HTTP proxy standard; WebSocket message framing/backpressure, ping ownership and reverse proxy compatibility need tested | Initial candidate, prototype first |
| HTTP/2 tunnel | Mature framing, flow control, stream reset, TLS ecosystem | CONNECT/extended CONNECT behavior through intermediaries, server/client Rust integration, long-lived connection policy | Strong alternative |
| QUIC | Multiplexing, stream reset, avoids TCP head-of-line between streams | UDP frequently blocked; deployment/firewall complexity | Out of MVP |

No custom cipher, key exchange, or authentication protocol. TLS 1.2+ (prefer 1.3) and X.509 mTLS; protocol framing must be versioned and bounded.

## TLS composition and trust boundary

The selected prototype composition is `TCP -> TLS -> WebSocket -> WsByteStream -> Yamux -> HTTP forwarding`, using the lockfile's `rustls 0.23.48`, `tokio-rustls 0.26.6`, and `tokio-tungstenite 0.28.0`. The Agent initiates TLS/WSS outbound on TCP 443. Before the WebSocket upgrade, it validates the Gateway certificate chain and the configured Agent endpoint hostname, and presents its client certificate. The Agent endpoint requires the client certificate; a separate browser HTTPS endpoint on a distinct SNI policy does not. TLS 1.3 is preferred and TLS 1.2 is the minimum. No plaintext fallback is permitted.

The Agent trust store is configured with the authorized Gateway server roots; the Gateway's Agent verifier uses a separate configured Agent CA. Verify validity dates, chain signatures, endpoint SAN on the client side, and client-auth EKU/key usage on the server side. An accepted client certificate does not by itself authorize an installation or any tenant. Phase 4.2A.1.5a selected the SHA-256 fingerprint of the verified leaf certificate as the Agent identity key. The experimental prototype now resolves it against a bounded trusted local registry after TLS and before WebSocket upgrade. After WebSocket establishment, a bounded registration preface supplies protocol version and a claimed installation UUID only for equality checking against the registry-derived identity. Yamux/session publication and HTTP forwarding are still outside this completed registration phase. Tenant authorization remains in existing platform services. Enrollment, production certificate issuance, automated renewal, and revocation infrastructure are outside this phase.

The preferred edge arrangement preserves Agent TLS through the load balancer (TLS passthrough), allowing the Gateway to validate the original client certificate. Terminating Agent TLS at a load balancer and establishing a separate backend mTLS hop authenticates the load balancer, not the original Agent. Such termination remains unsupported until original-certificate validation and an integrity-protected assertion bound to that connection are explicitly designed. Browser TLS termination may follow a separate trusted policy and is inside the user-credential trust boundary.

The prototype has separate server-only and mandatory-mTLS TLS configurations beneath its WebSocket/Yamux exchange. The Agent mTLS endpoint requires a client certificate chaining to the configured Agent CA, while the Agent verifies the configured Gateway CA and hostname. The server side derives peer identity only from a verified handshake. The authenticated registration flow maps the certificate fingerprint to an enabled installation before WebSocket upgrade and checks the preface UUID against that authorized installation. It returns the registry-derived installation and tenant context only after a valid acknowledgement. `RegisteredGatewayConnection::into_authorized_yamux_session` then consumes that registered transport and creates a Gateway-side Yamux session while retaining the context in an opaque typed wrapper; it does not publish ownership or perform routing. Certificate provisioning, rotation, revocation infrastructure and the production listener remain future work.

## Phase 4.2A.1.5a — Authorized tunnel registration design

Identity key: lowercase hex SHA-256 of the verified leaf certificate DER. Do not use Common Name or client-claimed identifiers as identity. A locally configured, bounded registry maps unique fingerprint(s) to exactly one installation UUID, its trusted tenant UUID set, and enabled state. Multiple fingerprints for one installation are allowed only during explicitly managed certificate overlap; a fingerprint cannot map to multiple installations. Invalid/duplicate configuration fails Gateway startup; unknown/disabled/ambiguous identity fails the connection closed.

The prototype implements the registration boundary: authorize after successful mTLS and before WebSocket upgrade; then validate the preface protocol version and compare its claimed installation UUID to the authorized registry record. The registry result—not the preface—supplies the immutable installation context. A separate consuming API creates a typed authorized Yamux session only from that registered connection. It does not publish tunnel/hostname ownership or perform forwarding. Never route using request-supplied installation or tenant headers. Full sequence and identity mechanism comparison are recorded in `ARCHITECTURE.md`.

## Lifecycle

1. Agent resolves configured agent endpoint and opens outbound TLS on TCP 443, validates server name and chain, presents its installation client certificate. Agent and browser endpoints are distinct logical listeners/SNI names (e.g. `agent.gateway.example` and `*.access.gateway.example`) even when sharing an IP/port. Agent SNI selects an mTLS-required TLS policy; browser SNI selects standard HTTPS and must never reach the agent protocol handler.
2. The prototype Gateway hashes the verified leaf certificate DER, resolves one enabled installation from the local registry before WebSocket upgrade, and fails closed on unknown or disabled identities.
3. After WSS upgrade, Agent sends a bounded registration preface with protocol version and claimed installation UUID. Gateway compares the claim to its resolved record; the claim is never authoritative. Only after acceptance may Gateway create Yamux and publish session ownership. Future generation fencing/session replacement remains deferred. Browser SNI/Host maps only through registry to that installation's tunnel; the agent hostname has no browser route. Hostname mapping comes only from Gateway registry/config, never agent-supplied Host.
4. Each accepted browser request creates a logical stream with bounded metadata and body frames. Gateway sends request method, validated path/query, normalized headers, body length/streaming indication and request ID. Agent accepts only configured local API Gateway origin.
5. Agent forwards upstream status, normalized response headers, and bounded/streamed body. Flow control propagates through every layer; slow consumers pause reads and enforce deadlines.
6. WebSocket Upgrade is represented as a bidirectional stream after HTTP handshake; data frames, close code/reason and ping/pong are forwarded with frame/message limits.
7. Client disconnect, timeout, upstream reset or shutdown sends stream cancellation/reset, cancels tasks, drops body readers and releases permits. Cancellation is idempotent.
8. Heartbeat detects half-open tunnels. Reconnect uses capped exponential backoff with jitter and certificate revalidation. Graceful shutdown stops admission, drains within deadline, then resets remaining streams.

```mermaid
sequenceDiagram
 participant A as Agent
 participant G as External Gateway
 participant B as Browser
 participant U as Local API Gateway
 A->>G: TLS mTLS + version range + installation ID
 G-->>A: negotiated version + generation + limits
 B->>G: HTTPS request for bound hostname
 G->>A: logical stream: request metadata/body
 A->>U: fixed-origin HTTP request
 U-->>A: status/headers/body
 A-->>G: response stream
 G-->>B: HTTPS response
 B-xG: disconnect
 G-xA: cancel stream
```

Requirements: strict maximum frame/header/body buffering, concurrent stream cap, per-installation and global connection/request limits, idle and total deadlines, bounded queues, fair scheduling, backpressure, cancellation propagation, heartbeat timeout, replay-safe reconnect (never replay non-idempotent requests automatically), and generation fencing on every stream. Define error codes and compatibility policy before wire freeze. Health state distinguishes connected, authenticated, draining and stale; logs use request/installation correlation IDs without credentials or query grant values.

For HTTP/2, the agent-initiated outbound connection alone cannot let the Gateway originate a new HTTP/2 request stream. Candidate A is a long-lived CONNECT control channel over which Gateway sends `OPEN(stream_id, metadata)` and Agent opens a new client-initiated CONNECT stream for data. Candidate B requires a negotiated reverse-stream extension and is not generic HTTP/2. Both still require application control framing, session ownership/generation, flow control across the control/data channels, cancellation mapping and reconnect fencing. Prototype Candidate A; do not describe this as ordinary server-initiated HTTP/2 multiplexing.
