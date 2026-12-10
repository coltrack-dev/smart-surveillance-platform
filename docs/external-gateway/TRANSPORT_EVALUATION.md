# Phase 4.2A transport comparison plan

Keep WebSocket + Yamux as provisional candidate; compare with HTTP/2 reverse tunneling. No prototype or benchmark was run in 4.1B.

## Rust candidates to validate

- WebSocket + Yamux: Tokio, `tokio-tungstenite` (TLS WebSocket), `yamux`, `rustls`, `tokio-util` cancellation primitives, `bytes`.
- HTTP/2: Tokio, `h2` or Hyper HTTP/2 APIs, `hyper`, `rustls`, `tower` service composition, `tokio-util`.
- Pin reviewed versions in Cargo lockfile only in 4.2; check maintenance, license, security advisories and interoperability then. These are candidates, not approved dependencies.

## Common prototype shape

One agent-initiated mTLS connection carries control and reverse streams. Gateway creates a request stream toward the Agent only after hostname-to-installation ownership lookup. Agent accepts only streams from current authenticated connection and forwards to one configured local ingress origin. It never receives a caller-provided destination. First frame negotiates protocol version range, capabilities and limits; reject no-overlap and unknown mandatory fields. Connection has monotonically increasing generation; new authenticated generation atomically replaces old, and old streams are canceled.

WebSocket adaptation must turn binary WS messages into a bounded byte stream with partial reads/writes, preserving byte order; reject text frames. Define framing for stream ID, open metadata, data, half-close, reset and window updates. Yamux stream open maps to logical HTTP request stream; verify reverse initiation semantics and simultaneous opens. HTTP/2 uses a persistent client-initiated CONNECT/request stream per logical reverse stream; determine supported server push/CONNECT semantics without relying on intermediary behavior.

Use byte-based flow control end-to-end. Bounded per-stream and connection queues; pause reads when windows are exhausted; never buffer whole HLS/download bodies. Cancellation/reset must drop tasks and upstream body immediately. Slow browser/Agent/upstream must not starve other streams. Set explicit max header bytes, frame bytes, open streams per installation, total streams, pending queue, body idle deadline and connection memory budget. Prototype defaults are conservative and configurable; capacity numbers are not presumed.

## Acceptance criteria

Same harness and fixed request workloads for both candidates: negotiation success/failure, concurrent reverse streams, HTTP response streaming, WebSocket bidirectional echo, slow reader backpressure, client/upstream cancellation, disconnect recovery, stale generation rejection, bounded memory under stalled consumers, and graceful drain. Assert no non-idempotent automatic replay. Capture CPU, RSS, throughput, tail latency, connection setup, cancellation latency and fairness; report environment and repeatability. No load/soak at 4.1B; benchmark scope needs approval when executed.

Choose based on TCP 443 interoperability, Rust library maturity, bounded backpressure, cancellation correctness, reconnect and ownership clarity, operational debuggability and implementation burden. Do not freeze protocol from throughput alone. Include threat review before exposing prototype beyond isolated loopback environment.
