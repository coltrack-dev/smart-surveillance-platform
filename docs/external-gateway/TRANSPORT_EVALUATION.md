# Phase 4.2A transport comparison

The experimental workspace now includes a bounded WebSocket binary-message byte-stream adapter and a minimal Yamux 0.13.10 exchange test over a real loopback WebSocket connection. Five adapter tests and the Yamux request/response test pass. This validates only a local transport slice; it is not a reusable authenticated tunnel, the shared comparison harness, or a benchmark. The transport decision remains provisional; see `TRANSPORT_BENCHMARK_RESULTS.md` and `TRANSPORT_DECISION.md`.

## Rust candidates to validate

- WebSocket + Yamux: Tokio, `tokio-tungstenite` (TLS WebSocket), `yamux`, `rustls`, `tokio-util` cancellation primitives, `bytes`.
- HTTP/2: Tokio, `h2` or Hyper HTTP/2 APIs, `hyper`, `rustls`, `tower` service composition, `tokio-util`.
- Pin reviewed versions in Cargo lockfile only in 4.2; check maintenance, license, security advisories and interoperability then. These are candidates, not approved dependencies.

## Common prototype shape

One agent-initiated mTLS connection carries control and reverse streams. Gateway creates a request stream toward the Agent only after hostname-to-installation ownership lookup. Agent accepts only streams from current authenticated connection and forwards to one configured local ingress origin. It never receives a caller-provided destination. First frame negotiates protocol version range, capabilities and limits; reject no-overlap and unknown mandatory fields. Connection has monotonically increasing generation; new authenticated generation atomically replaces old, and old streams are canceled.

Implemented adapter uses a Tokio duplex buffer (default 64 KiB), bounded binary chunks (maximum 1 MiB), and two owned pump tasks; message boundaries are hidden and close/error terminates the byte stream. Yamux test exercises a reverse-opened stream and request/response bytes. Yamux 0.13.10 sends its SYN lazily on first payload write; the test writes before awaiting remote acceptance. Text/other frames terminate the adapter. Production-grade close/error propagation and lifecycle behavior still need expanded tests. HTTP/2 uses a persistent client-initiated CONNECT/request stream per logical reverse stream; determine supported server push/CONNECT semantics without relying on intermediary behavior.

Use byte-based flow control end-to-end. Bounded per-stream and connection queues; pause reads when windows are exhausted; never buffer whole HLS/download bodies. Cancellation/reset must drop tasks and upstream body immediately. Slow browser/Agent/upstream must not starve other streams. Set explicit max header bytes, frame bytes, open streams per installation, total streams, pending queue, body idle deadline and connection memory budget. Prototype defaults are conservative and configurable; capacity numbers are not presumed.

## Acceptance criteria

Same harness and fixed request workloads for both candidates: negotiation success/failure, concurrent reverse streams, HTTP response streaming, WebSocket bidirectional echo, slow reader backpressure, client/upstream cancellation, disconnect recovery, stale generation rejection, bounded memory under stalled consumers, and graceful drain. Assert no non-idempotent automatic replay. Capture CPU, RSS, throughput, tail latency, connection setup, cancellation latency and fairness; report environment and repeatability. No load/soak at 4.1B; benchmark scope needs approval when executed.

Choose based on TCP 443 interoperability, Rust library maturity, bounded backpressure, cancellation correctness, reconnect and ownership clarity, operational debuggability and implementation burden. Do not freeze protocol from throughput alone. Include threat review before exposing prototype beyond isolated loopback environment.

## Dependency resolution snapshot

Experimental workspace resolved Tokio 1.54.1, `tokio-tungstenite` 0.28.0, `yamux` 0.13.10, `h2` 0.4.21, `tokio-rustls` 0.26.6, `rustls` 0.23.48, `tokio-util` 0.7.20 and `bytes` 1.12.2 in its lockfile. `cargo check --locked` and `cargo test --locked` pass; the test suite includes five actual loopback WebSocket adapter tests and one Yamux-over-WebSocket exchange. No TLS, mTLS, resource benchmark, TCP isolation test, session lifecycle test, or HTTP/2 prototype has been run.
