# Tunnel protocol proposal

## Candidate comparison

| Transport | Strengths | Risks / work | MVP view |
|---|---|---|---|
| WebSocket TLS + Yamux | Outbound TCP 443; Rust async libraries; multiplexed streams, bidirectional WebSocket and per-stream cancellation | Yamux is an ecosystem protocol rather than HTTP proxy standard; WebSocket message framing/backpressure, ping ownership and reverse proxy compatibility need tested | Initial candidate, prototype first |
| HTTP/2 tunnel | Mature framing, flow control, stream reset, TLS ecosystem | CONNECT/extended CONNECT behavior through intermediaries, server/client Rust integration, long-lived connection policy | Strong alternative |
| QUIC | Multiplexing, stream reset, avoids TCP head-of-line between streams | UDP frequently blocked; deployment/firewall complexity | Out of MVP |

No custom cipher, key exchange, or authentication protocol. TLS 1.2+ (prefer 1.3) and X.509 mTLS; protocol framing must be versioned and bounded.

## Lifecycle

1. Agent resolves configured agent endpoint and opens outbound TLS on TCP 443, validates server name and chain, presents its installation client certificate. Agent and browser endpoints are distinct logical listeners/SNI names (e.g. `agent.gateway.example` and `*.access.gateway.example`) even when sharing an IP/port. Agent SNI selects an mTLS-required TLS policy; browser SNI selects standard HTTPS and must never reach the agent protocol handler.
2. Gateway validates certificate chain, EKU, validity, revocation state and installation binding. Agent sends protocol version range and opaque installation ID; Gateway returns negotiated version, session generation and limits or closes.
3. Gateway atomically registers the authenticated tunnel as current owner for that installation. New generation fences old session; old streams are canceled. Browser SNI/Host maps only through registry to that installation's tunnel; the agent hostname has no browser route. Hostname mapping comes only from Gateway registry/config, never agent-supplied Host.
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
