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

The prototype implements the registration boundary: authorize after successful mTLS and before WebSocket upgrade; then validate the preface protocol version and compare its claimed installation UUID to the authorized registry record. The registry result—not the preface—supplies the immutable installation context. A separate consuming API creates a typed authorized Yamux session only from that registered connection. That API does not itself publish tunnel/hostname ownership; the later Active Tunnel Registry and loopback routing prototype are accepted in the phase below. Never treat request-supplied installation or tenant selectors as identity or authorization. Full sequence and identity mechanism comparison are recorded in `ARCHITECTURE.md`.

## Lifecycle

1. Agent resolves configured agent endpoint and opens outbound TLS on TCP 443, validates server name and chain, presents its installation client certificate. Agent and browser endpoints are distinct logical listeners/SNI names (e.g. `agent.gateway.example` and `*.access.gateway.example`) even when sharing an IP/port. Agent SNI selects an mTLS-required TLS policy; browser SNI selects standard HTTPS and must never reach the agent protocol handler.
2. The prototype Gateway hashes the verified leaf certificate DER, resolves one enabled installation from the local registry before WebSocket upgrade, and fails closed on unknown or disabled identities.
3. After WSS upgrade, Agent sends a bounded registration preface with protocol version and claimed installation UUID. Gateway compares the claim to its resolved record; the claim is never authoritative. Only after acceptance may Gateway create Yamux and publish session ownership. The prototype now removes a published entry after its Yamux driver reports termination and fences delayed cleanup against a replacement using process-local entry `Arc` identity. This cleanup fence does not implement distributed connection-generation fencing or automatic session replacement. Browser SNI/Host maps only through registry to that installation's tunnel; the agent hostname has no browser route. Hostname mapping comes only from Gateway registry/config, never agent-supplied Host.
4. Each accepted browser request creates a logical stream with bounded metadata and body frames. Gateway sends request method, validated path/query, normalized headers, body length/streaming indication and request ID. Agent accepts only configured local API Gateway origin.
5. Agent forwards upstream status, normalized response headers, and bounded/streamed body. Flow control propagates through every layer; slow consumers pause reads and enforce deadlines.
6. WebSocket Upgrade is represented as a bidirectional stream after HTTP handshake; data frames, close code/reason and ping/pong are forwarded with frame/message limits.
7. Client disconnect, timeout, upstream reset or shutdown sends stream cancellation/reset, cancels tasks, drops body readers and releases permits. Cancellation is idempotent.
8. The Agent reconnect supervisor is implemented for the demonstrated loopback scope in Phase 4.2A.1.6b. It retries with capped exponential backoff, per-attempt AWS-LC system-CSPRNG jitter and fresh mTLS/installation authorization on every connection. Heartbeat and silent-blackhole detection remain unimplemented; pending TCP connect cancellation is source-inspected but not runtime-tested. Graceful shutdown is runtime-tested during backoff, TLS, WebSocket upgrade, registration and an active session.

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

Requirements: strict maximum frame/header/body buffering, concurrent stream cap, per-installation and global connection/request limits, idle and total deadlines, bounded queues, fair scheduling, backpressure, cancellation propagation, future heartbeat timeout, replay-safe reconnect (never replay non-idempotent requests automatically), and distributed generation fencing on every stream. The implemented process-local `Arc` identity check only fences a stale cleanup operation within one registry process; it is not distributed generation fencing. Define error codes and compatibility policy before wire freeze. Health state distinguishes connected, authenticated, draining and stale; logs use request/installation correlation IDs without credentials or query grant values.

Security audit confirmation for the current experimental protocol: TLS mTLS authenticates the Agent certificate; the registration UUID is only checked against the installation derived from that certificate. No registration field independently grants identity. HTTP/1.1 CL+TE input is decoded by Hyper and re-encoded on the tunnel hop; the observed upstream request used one chunked framing mode without Content-Length. Conflicting duplicate Content-Length was rejected. HTTP/2-specific behavior is not implemented or claimed.

For HTTP/2, the agent-initiated outbound connection alone cannot let the Gateway originate a new HTTP/2 request stream. Candidate A is a long-lived CONNECT control channel over which Gateway sends `OPEN(stream_id, metadata)` and Agent opens a new client-initiated CONNECT stream for data. Candidate B requires a negotiated reverse-stream extension and is not generic HTTP/2. Both still require application control framing, session ownership/generation, flow control across the control/data channels, cancellation mapping and reconnect fencing. Prototype Candidate A; do not describe this as ordinary server-initiated HTTP/2 multiplexing.

## Phase 4.2A.1.5c.3d — Installation-specific HTTP routing prototype

The loopback prototype now connects the existing HTTP/1.1 Gateway to `ActiveTunnelRegistry`. In registry mode the client supplies one canonical lowercase UUID using `x-experimental-installation-id`; this is only an experimental route selector and grants no identity or authorization. The Gateway calls `lookup`, then opens a stream only through the returned `ActiveTunnelHandle`. Unknown, removed, unavailable, capacity-limited, or timed-out routes fail closed without trying another installation. The selector is stripped before forwarding. Each Agent retains its own configured fixed upstream; neither request URL nor `Host` chooses a destination.

Both the existing single-session mode and registry-routed mode share the same HTTP request/response forwarding path, including streaming bodies, hop-by-hop filtering, fixed upstream `Host`, request-form rejection, client/queue limits, cancellation and response deadlines. The listener enforces loopback-only binding. Automatic cleanup removes a disconnected session after its Yamux termination observer fires. Runtime routing tests observed a generic 502 when stream opening sees a disconnected session and 404 after cleanup removes the installation from lookup. At this routing checkpoint the supervisor had not yet been implemented; Phase 4.2A.1.6b now accepts it for the demonstrated loopback scope. Production browser HTTPS termination, host-based production routing, end-user authorization, heartbeat, silent-blackhole detection, and distributed generation fencing remain outside this prototype.

Phase 4.2A.1.5 is **PASS / CLOSED** for the isolated loopback prototype only. Phase 4.2A.1.6a subsequently passed automatic cleanup and RECONNECT-01–06 acceptance. Phase 4.2A.1.6b now accepts the Agent reconnect supervisor for demonstrated loopback behavior; see the final lifecycle section below. Production use remains gated on HTTPS/browser ingress, end-user authorization, certificate lifecycle and active-session eviction, bounded configuration loading, connection admission controls, strict public HTTP framing policy, heartbeat, silent-blackhole detection, distributed generation fencing, WAN/deployment acceptance, and a separate recording authorization review.

## Phase 4.2A.1.6a — Automatic cleanup and reconnect acceptance

The active registry owns each authorized session through its map entry. Public handles keep a `Weak<ActiveTunnelState>` and copy only trusted installation metadata and the certificate fingerprint. The cleanup task waits for the Yamux termination observer and holds only weak references to the registry map and original entry. It then upgrades what remains and attempts removal under the map mutex using both installation ID and `Arc::ptr_eq`. It drops a removed entry only after releasing the mutex. No network or stream operation is performed while the global map mutex is held.

RECONNECT-01 verified automatic removal after abrupt loopback transport loss without an explicit `remove`; RECONNECT-02 verified capacity-one recovery; RECONNECT-03 verified authenticated republication and exact binary data exchange; RECONNECT-04 suspended the actual cleanup task and verified `EntryWeakUnavailable` and `EntryIdentityMismatch`, then awaited task completion; RECONNECT-05 verified stale handles cannot open or remove a new session; RECONNECT-06 verified another installation remains operational before, during and after A's recovery. The same certificate/fingerprint was used for A's reconnect scenarios, and separate certificate fingerprints remained isolated for installations A and B.

For RECONNECT-04, the barrier is immediately after `observer.wait_terminated()` and before the weak-reference upgrades/conditional removal. The normal-removal case releases the old entry's final strong reference, so the cleanup task reports `EntryWeakUnavailable`. A second pass temporarily retains the old private state `Arc`; after replacement publication, cleanup upgrades the old weak reference but the pointer-identity comparison rejects it with `EntryIdentityMismatch`. The replacement lookup and exact binary request/reply remain operational in both cases. This is process-local stale-cleanup fencing; it does not establish distributed generations or Agent reconnect.

All six RECONNECT scenarios and the final complete regression were **PASS / CLOSED** at the Phase 4.2A.1.6a checkpoint for the isolated loopback prototype. The later Phase 4.2A.1.6b supervisor acceptance and current full regression are recorded below.

## Phase 4.2A.1.6b — Agent supervisor lifecycle acceptance

The Agent performs one sequential connection attempt at a time: TCP connect, verified TLS/mTLS, WebSocket upgrade, bounded registration request/ACK, then Agent-side Yamux and forwarding. The Gateway independently authorizes the verified leaf-certificate SHA-256 fingerprint before WebSocket upgrade, compares the registration UUID to the registry-derived installation, and only then creates an authorized session. The ACK confirms registration only. Gateway publication is a later atomic `ActiveTunnelRegistry::publish` operation; a duplicate installation is rejected and its candidate session is dropped without replacing the current entry.

Retry defaults remain 500 ms initial, 30 s maximum, 30 s stable-session threshold and a 0.2 jitter fraction. Delays grow exponentially, cap at the configured maximum and retain the 1 ms minimum. Only a session reaching the stable threshold resets the exponent; connection/authentication time and teardown do not count. Every retry obtains new jitter bytes from the existing AWS-LC system CSPRNG, so independent processes do not share a fixed deterministic seed. Policy calculations remain unit-tested with explicit samples.

The supervisor bounds TCP connect at 5 s, client TLS handshake at 10 s, WebSocket upgrade at 5 s and registration at 5 s. Shutdown selects against pending TCP connect and the complete TLS/WebSocket/registration future. Runtime tests cover backoff and handshake cancellation, but pending TCP connect cancellation is verified by source inspection only. After an active session stops, the forwarder stops admission, aborts and joins owned forwarding tasks; the supervisor then awaits Yamux driver and WebSocket pump termination before retrying. Lifecycle observer messages are best-effort observations and are not proof of Gateway publication.

The transport carries each HTTP request once over its assigned logical stream. A physical interruption terminates the in-flight stream; the supervisor does not replay the request. No heartbeat or silent-blackhole detector exists, so an undetected half-open connection may remain until an operation or transport reports failure. The full Phase 4.2A.1.6b acceptance is limited to loopback networking; WAN behavior and production deployment remain unverified. Final full regression: 33 unit tests, 106 integration tests and 5 compile-fail doctests passed (144 total).
