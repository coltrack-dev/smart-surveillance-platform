# Transport decision

## Decision: provisional / insufficient implementation evidence

No production transport is selected in Phase 4.2A. WebSocket+Yamux has a minimal passing loopback byte-stream and reverse request/response test. HTTP/2 has no implementation. There is no comparative behavior or performance evidence, nor TLS/mTLS or session lifecycle acceptance. Selecting a production transport now would exceed the evidence.

HTTP/2 caveat: an outbound client connection does not authorize the server to create arbitrary request streams on that connection. A standards-compatible design needs an agent-initiated long-lived CONNECT channel with application framing/control messages that tell the Agent to open a second client-initiated CONNECT stream per logical request, or a reverse-stream extension explicitly negotiated by both peers. Ordinary HTTP/2 server push is not an equivalent generic request mechanism. This adds framing and lifecycle machinery and must be prototyped rather than assumed away.

Next gate: complete the 4.2A shared harness, execute TRANSPORT-01–16 identically for both transports, capture bounded resource behavior and measurements, then write an ADR selecting or retaining both candidates. Correctness, isolation, cancellation, slow-consumer behavior and maintainability outrank small throughput differences.
