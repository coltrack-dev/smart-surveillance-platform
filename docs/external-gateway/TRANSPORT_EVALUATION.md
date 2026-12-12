# Phase 4.2A transport comparison

> Historical comparison evidence below is retained as recorded at its checkpoint. Registration protocol acceptance and the current full-suite results are appended at the end of this document.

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

## Phase 4.2A.1.2d resource acceptance

The experimental implementation configures a 64-stream application admission limit per session, a separate native Yamux hard limit of 128 streams, a 32-entry pending outbound command queue, and a default 32-entry accepted inbound queue (tests use smaller capacities). Yamux initial stream credit is 256 KiB; the configured connection receive-window cap is 128 × 256 KiB = 32 MiB. These are protocol/configuration limits, not measured process RSS bounds.

The WebSocket adapter uses a 64 KiB duplex buffer, maximum frame/message/outbound binary chunk of 64 KiB, 32 KiB write buffer, 256 KiB maximum write buffer and 64 KiB read buffer. Larger byte streams use multiple bounded binary messages. Yamux 0.13.10 creates outbound handles locally and emits SYN on the first nonempty write; a returned handle does not prove peer acceptance.

Inbound delivery is nonblocking. When the bounded accepted queue is full, the driver drops the newly accepted managed stream, terminating/resetting it and releasing its application permit while continuing to poll the connection. Application admission remains separate from the higher Yamux hard limit. Canceling a pending open is handled as a driver event so the command queue is polled again; RAII releases its permit. RESOURCE-05C verifies close/drop, canceled open, application admission rejection, queue overflow and reuse of all four test slots simultaneously.

RESOURCE-01–06 loopback tests cover slow-consumer `Poll::Pending`, independent control streams, 1,000 sequential churn cycles, 50 × 20 concurrent churn, physical TCP proxy abort, pending reads/writes/opens, task completion and a fresh independent session. The suite contains 23 integration tests: 8 WebSocket adapter tests, 9 backpressure/resource tests, 1 basic Yamux test and 5 concurrent Yamux tests; WS-LIMIT-01 through WS-LIMIT-03 are included in the adapter suite. Lifecycle observers report completion of both WebSocket pumps and the Yamux driver; they do not abort tasks. A pending open may race and return a local handle before the driver observes TCP loss; the test verifies its terminal behavior after session termination and does not treat it as remotely established.

At this early resource checkpoint, measured process RSS limits, production throughput, long-duration video streaming capacity, reconnect, cleanup, heartbeat, and security had not yet been accepted. Later sections record the completed loopback scopes. Loopback tests are not public-network capacity qualification.

## Phase 4.2A.1.3 reverse forwarding acceptance

This section records the completed loopback reverse-forwarding prototype. It supersedes earlier statements above that the prototype only contained a Yamux exchange and had not yet validated HTTP or lifecycle behavior. The transport decision remains a prototype result; none of these loopback checks establishes public deployment readiness.

### Data path

```mermaid
flowchart LR
  Browser[HTTP/1.1 client] -->|loopback HTTP endpoint| Gateway[HttpGateway]
  Gateway -->|one Yamux stream per request| Session[Gateway YamuxSession]
  Session <-->|single WebSocket byte stream| AgentSession[Agent YamuxSession]
  AgentSession --> Forwarder[TcpForwarder]
  Forwarder -->|one fixed configured TCP address per stream| Upstream[Local HTTP or TCP upstream]
```

`HttpGateway` terminates an experimental loopback HTTP/1.1 connection, requests a logical stream from its bounded stream broker, and runs Hyper's HTTP/1 client over that stream. On the installation side, `TcpForwarder` accepts the stream and connects only to its configured `SocketAddr`; callers cannot select a destination. The forwarder uses Tokio `copy_bidirectional_with_sizes`, so request and response bytes flow incrementally with half-close propagation. Forwarding tasks are owned by a `JoinSet`; the Gateway owns its HTTP client connection tasks and each response body owns the upstream Hyper connection driver until completion or cancellation.

### HTTP behavior and configured bounds

The prototype preserves the request method and origin-form path/query, forces HTTP/1.1 on the upstream request, and replaces the client `Host` value with the configured upstream authority. It removes standard hop-by-hop headers and every header named by `Connection` on both request and response. It rejects `CONNECT`, requests with a scheme or authority (including absolute-form proxy targets), an `Upgrade` header, and a `Connection` token naming `upgrade` with `400 Bad Request`. Existing tests exercise fixed Host replacement and nominated-header filtering. The request-form rejection paths are verified by source inspection, but do not have dedicated HTTP integration assertions in this phase.

Ordinary upstream HTTP statuses and permitted end-to-end headers are relayed. Failure to open a Yamux stream, establish the HTTP/1 handshake, or obtain upstream response headers before the configured deadline maps to `502 Bad Gateway`. Once response headers have been returned to the client, the status is committed: a truncated upstream or tunnel-failed body surfaces as a body error/incomplete body and is not rewritten to 502.

Current prototype constants:

| Resource | Configured value |
| --- | ---: |
| HTTP client connections per Gateway listener | 64 |
| Pending HTTP-to-Yamux stream requests | 32 |
| Yamux application active streams per physical session | 64 |
| Native Yamux hard stream limit | 128 |
| Pending outbound Yamux stream commands | 32 |
| Queued accepted inbound Yamux streams | 32 |
| WebSocket duplex buffer | 64 KiB |
| WebSocket frame, message and outbound binary chunk | 64 KiB each |
| WebSocket write buffer / maximum write buffer / read buffer | 32 / 256 / 64 KiB |
| Per-direction TCP forwarding copy buffer | 16 KiB |
| Upstream TCP connect timeout | 3 seconds |
| Yamux open timeout | 5 seconds |
| HTTP handshake / response-header timeout | 10 seconds |
| Forwarding tasks | 64 |

These are configured bounds, not measured aggregate RSS or a total-memory proof. HTTP request and response bodies are streamed; the prototype does not intentionally collect arbitrary bodies in full.

### Cancellation, completion events and lifecycle

HTTP-09 and HTTP-10 cancel client work during response streaming and request upload. Dropping the HTTP response body drops its driver guard and aborts the associated Hyper connection driver; stream ownership then unwinds through the Yamux managed stream, and the Agent forwarding task exits. The tests wait on observers for HTTP connection/upstream/Yamux counts and forwarding task counts, verify stream reuse through subsequent requests, and keep unrelated requests working.

`ForwardResult` completion events are informational only. They are not used to own, join, cancel, or release forwarding tasks. The bounded event channel is written with `try_send`; a full or closed channel drops that report and cannot stall the forwarding loop. The observer's completion counter records report attempts, not successful receipt by a consumer. Task ownership and cleanup instead come from the forwarding `JoinSet` and per-task RAII guard.

Lifecycle observers expose task state transitions: WebSocket pump counters decrement as each pump exits, the Yamux observer is signaled when the connection driver exits, HTTP task counters are guarded by the connection/Hyper/Yamux task lifetimes, and forwarding counters are guarded by each owned forwarding task and the `serve` loop. Tests await these state changes with bounded timeouts; EOF alone is not treated as proof that the tasks have terminated. On abrupt physical tunnel loss, active bodies terminate, the two Yamux drivers and WebSocket pumps exit, forwarding and HTTP task counters become quiescent, and subsequent requests fail with 502. Later loopback acceptance verifies automatic cleanup, Agent reconnect and native heartbeat; interrupted requests are not replayed.

### Acceptance matrix

| Coverage | Result in the prototype suite |
| --- | --- |
| FORWARD-01 — fixed-upstream bidirectional forwarding | Covered by loopback integration test |
| FORWARD-02 — ten concurrent streams on one session | Covered by loopback integration test |
| FORWARD-03 — unavailable upstream and session survival | Covered by loopback integration test |
| HTTP-01–04 — GET, POST, concurrent requests, upstream statuses/failure | Covered by loopback integration tests |
| HTTP-05–08 — large incremental response/request, early delivery, slow-client isolation | Covered by loopback integration tests |
| HTTP-09–10 — cancellation during response and upload | Covered with lifecycle and resource recovery observers |
| HTTP-11 — upstream disconnect after response commit | Covered; status remains committed and body is observed truncated/erroring |
| HTTP-12 — physical tunnel loss during HTTP streams | Covered with abortable TCP proxy and task observers |
| Full experiment workspace suite | 38 integration tests; current rerun result recorded below |
| HTTP forwarding suite repeated three times | Current rerun results recorded below |

The tests use synthetic loopback upstreams, not the platform's real HLS, Keycloak, camera, or recording services. `TRANSPORT_BENCHMARK_RESULTS.md` contains the separate transport prototype limitations and measurements status.

### Current verification

The implementation-level review above was paired with these Phase 4.2A.1.3e commands:

- `cargo fmt --all -- --check` — passed.
- `cargo check --locked --all-targets` — passed. Cargo emitted existing unused-dependency warnings for `anyhow`, `h2`, `rcgen`, `rustls-pemfile`, and `uuid`; no compile errors occurred.
- `cargo test --locked` — passed: 38 integration tests across six integration test binaries (3 forwarding, 12 HTTP, 8 WebSocket adapter, 9 resource/backpressure, 1 basic Yamux, and 5 concurrent Yamux). No unit or doc tests were defined.
- `cargo test --locked --test http_forwarding -- --nocapture` — passed three consecutive runs, 12/12 each (36 test invocations, no failures).
- `git diff --check` — passed.

Repeated HTTP output confirmed 64 MiB incremental response verification, 32 MiB incremental upload verification, HTTP-08 producer backpressure after approximately 5.3 MiB, and successful HTTP-09–12 cancellation/failure recovery on each run. Those byte counts describe test payload progress, not process memory measurements. The full suite and repeats used local synthetic services only.

### Remaining limitations

The prototype does not establish:

- TLS/mTLS security or installation identity authentication.
- Production reconnect operations or distributed connection-generation fencing; loopback reconnect and process-local stale-cleanup fencing are accepted in later sections.
- Production HTTP security hardening.
- Real HLS or Keycloak integration, including browser OIDC behavior.
- Browser WebSocket/STOMP upgrade forwarding.
- Production throughput, long-duration video capacity, or measured RSS.

The listener is loopback-only and the prototype must not be exposed publicly. Real deployment integration and security acceptance remain later-phase work.

## Phase 4.2A.1.5c.2d — Authenticated registration protocol acceptance

The authenticated registration implementation is committed as `aa5a494`; the codec and WebSocket handshake were committed in `156b539`. The protocol is a bounded binary WebSocket message: type `0x01`, version `1`, and a 16-byte installation UUID (18 bytes total). Acknowledgement and rejection are two-byte type/version messages. The installation UUID is only a consistency claim; authorization comes from the verified leaf certificate fingerprint mapped to an enabled registry entry before WebSocket upgrade.

| Acceptance item | Existing test evidence | Result |
| --- | --- | --- |
| Protocol version 1 accepted | Codec round-trip, single binary request framing, AUTH-REG-01 | PASS |
| Unsupported version rejected | Codec unit test for unsupported version | PASS |
| Malformed/truncated message rejected | Codec tests and registration handshake malformed request/ACK tests | PASS |
| Oversized request rejected | Codec unit test rejects any request other than the exact 18-byte length | PASS |
| Registration timeout | Handshake test observes `RegistrationHandshakeError::Timeout` at the five-second deadline | PASS |
| Installation claim mismatch | Handshake UUID mismatch test and AUTH-REG-04 (`InstallationMismatch`; Agent receives rejection) | PASS |
| Registry lookup before WebSocket upgrade | AUTH-REG-02/03; Gateway reports authorization rejection after mandatory mTLS; source order confirms lookup precedes upgrade | PASS |
| Transport continuity, no preface leakage | AUTH-REG-06 sends first application bytes immediately after ACK, checks both binary payloads exactly, and verifies context/fingerprint association | PASS |
| Rejection cleanup | Malformed and mismatch handshake task outcomes; AUTH-REG-02/05 task termination; AUTH-REG-06 orderly close and task completion | PASS |
| Bounded WebSocket upgrade | `auth_reg_websocket_upgrade_times_out_for_authenticated_idle_peer` authenticates mTLS then stalls before HTTP upgrade; Gateway times out at five seconds | PASS |

### Current full regression

For the authenticated registration checkpoint, the following commands passed:

- `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; one warning remains for the intentionally retained unused `h2` dependency.
- `cargo test --locked` — PASS: 12 unit tests and 81 integration tests passed; 0 failed. The test binaries reported 0 doc tests. Total executed cases: 93 passed.
- `git diff --check` — PASS.

The first in-sandbox full test invocation was blocked by loopback socket permissions. Repeating the same full regression with loopback permission passed. AUTH-REG-01 through AUTH-REG-06 are all included in the successful run.

### Scope and remaining limitations

This acceptance establishes the prototype mTLS-to-registry-to-WebSocket registration boundary only. It does not create authorized Yamux sessions, publish tunnel ownership, perform installation-specific routing, or provide reconnect/generation fencing. Production certificate enrollment/rotation/revocation, public listener/deployment security, and real external network behavior remain NOT RUN. No platform service or Compose deployment was changed.

## Phase 4.2A.1.5c.3b.4 — Authorized Yamux session regression

The authorized Yamux session checkpoints AUTH-YAMUX-01 through AUTH-YAMUX-04 are **PASS / CLOSED** for the prototype integration scope. Full verification from the prototype Cargo workspace: `cargo fmt --all -- --check` PASS; `cargo check --locked --all-targets` PASS; `cargo test --locked` PASS with 12 unit tests, 84 integration tests and 5 compile-fail doctests (101 passed, 0 failed); `git diff --check` PASS. Cargo retains the existing unused `h2` dependency warning. The first sandbox test attempt could not bind loopback sockets; the complete repeated run with loopback permission passed.

AUTH-YAMUX-01 verified authenticated registration, authorized session conversion and bidirectional stream bytes. AUTH-YAMUX-02 passed all five compile-fail API boundary doctests. AUTH-YAMUX-03 verified distinct installation/tenant/fingerprint contexts on concurrent independently registered transports and isolation after closing A. AUTH-YAMUX-04 exhausted all 64 application permits, observed rejection without tunnel termination, verified an active stream, capacity recovery and replacement payload integrity. The Agent WebSocket pump tasks were directly observed terminating via `WsTaskObserver`; both Yamux drivers terminated through their observers. Gateway-side pump termination is inferred from the driver dropping its owned `WsByteStream`, not independently observed.

This closure does not implement tunnel ownership publication, active tunnel registry, request routing, reconnect/generation fencing, production certificate revocation, production listeners, or deployment security. These remain later acceptance work.

## Phase 4.2A.1.4 — Experimental TLS/mTLS acceptance

The transport prototype now composes `TCP -> TLS -> WebSocket -> WsByteStream -> Yamux -> HTTP forwarding`. It uses the existing locked dependencies: `rustls 0.23.48`, `tokio-rustls 0.26.6`, `tokio-tungstenite 0.28.0`, and `rustls-pemfile 2.2.0`; ephemeral test identities use `rcgen 0.14.12`. No TLS dependency version changed. All Rustls builders select the AWS-LC crypto provider explicitly and allow TLS 1.2 and 1.3 only.

The experimental Agent endpoint has a dedicated Rustls `WebPkiClientVerifier` with mandatory client certificates and an explicit Agent CA trust store. Agent client configuration independently trusts configured Gateway roots, performs standard chain and hostname validation, and presents its client certificate. Server-only TLS remains a separate configuration for isolated tests/browser policy; rejected Agent authentication never falls back to that configuration or plaintext. The verified client certificate chain is available only after successful server-side handshake. It proves certificate peer authentication, not installation or tenant authorization.

Certificate and key loading accepts regular PEM files up to 1 MiB. On Unix, private keys must be owned by the effective process user with mode 0400 or 0600; files are opened with `O_NOFOLLOW`, `O_CLOEXEC`, and `O_NONBLOCK`, checked by opened-descriptor metadata and device/inode, and read with a 1 MiB plus one-byte bound. Non-Unix private-key loading fails closed. Trusted parent directories remain an operational requirement. TLS handshake timeout is 10 seconds. Server resumption storage, TLS 1.3 tickets, early data and half-RTT are disabled; client resumption and early data are disabled.

TLS-01 through TLS-20 are accepted for the experimental Agent tunnel scope, with TLS-01 PARTIAL because the browser HTTPS listener is not implemented. Negative tests cover absent/untrusted/expired/not-yet-valid/wrong-EKU certificates, incomplete chains, wrong endpoint CA, key mismatch, plaintext, symlink/oversized key files, and a stalled handshake. Rejected TLS handshakes do not construct a WebSocket/Yamux session. A valid mTLS WSS/Yamux session carries multiple HTTP requests and works after a rejected peer.

Phase 4.2A.1.4e verification: `cargo fmt --all -- --check`, `cargo check --locked --all-targets`, `cargo test --locked`, and `git diff --check` passed. The TLS integration suite passed 22/22 in three consecutive runs (66 invocations); the full experiment workspace passed 60/60 integration tests. Cargo continues to report existing unused dependency warnings for `h2` and `uuid`.

This closes only experimental Agent-tunnel TLS/mTLS acceptance. Production browser HTTPS ingress, installation identity binding and tenant authorization, certificate issuance/rotation/revocation, handshake admission and DoS protection, trusted directory deployment, reconnect/generation fencing, external load-balancer identity, and production performance/WAN behavior remain unimplemented and unverified. No public listener or platform service was changed.

## Phase 4.2A.1.5c.3c.5 — Active Tunnel Registry final acceptance

The Active Tunnel Registry prototype is **PASS / CLOSED** for its isolated acceptance scope. This checkpoint supersedes the earlier AUTH-YAMUX statement that active tunnel ownership publication remained deferred. The registry now owns only authenticated `AuthorizedGatewayYamuxSession` values, keyed by the installation ID in their trusted context. Duplicate and capacity rejection preserve the existing entry; publication is atomic. Restricted handles carry immutable authorized metadata and weak session access. Conditional removal checks exact entry state identity, invalidates it irreversibly, and protects a later publication from stale handles.

The full prototype workspace regression passed: `cargo fmt --all -- --check`; `cargo check --locked --all-targets`; `cargo test --locked --all-targets` with 17 unit and 95 integration tests passed (0 failed/ignored; `main.rs` had 0 tests); `cargo test --locked --doc` with 5 compile-fail doctests passed; and `git diff --check`. Total: 117 passed cases. Cargo continues to emit the existing unused `h2` dependency warning. The active tunnel registry integration binary passed 11/11. ACTIVE-TUNNEL-01 through 09, 10A/10B and 11A through 11D passed in their recorded scopes, including concurrent publication/removal, capacity limits, bidirectional binary payload integrity, stale-handle rejection, and deterministic cancellation at the global map, per-entry, and Yamux admission wait boundaries.

Cancellation while `publish` or `remove` awaits the global mutex leaves the map unchanged. Once `remove` acquires the map mutex, invalidation and map removal are synchronous with no intervening await; this is a source-level invariant, while the runtime cancellation test covers waiting before acquisition. Stream opening retains the single five-second deadline across entry-lock wait and Yamux open. Gateway and Agent Yamux driver termination after cancellation/removal was directly observed through bounded observers. Registry tests did not directly observe WebSocket pump task termination; pump cleanup is inferred from transport ownership and is not counted as directly verified.

At the registry-only checkpoint, automatic cleanup of disconnected published tunnels was not yet verified; automatic reconnect, generation fencing and installation-specific HTTP routing were not implemented; registry lookup was not end-user authorization; and production deployment and WAN behavior remained outside scope. The subsequent routing checkpoint below implements only the isolated loopback routing prototype; it does not change the other limitations.

## Phase 4.2A.1.5c.3d — Installation-specific HTTP routing

The prototype now connects the existing HTTP Gateway to the accepted Active Tunnel Registry while preserving its single-session mode and shared HTTP forwarding implementation. The registry-routed listener remains loopback-only. A strict canonical UUID in `x-experimental-installation-id` selects the authorized handle; the Gateway calls `lookup` and `open_stream`, strips the selector before forwarding, and never retries or falls back to another installation. This client-controlled selector is a routing hint only and is not authentication or end-user authorization. Each Agent continues to connect through its configured fixed upstream; request targets and Host headers cannot select a destination.

ROUTE-01 through ROUTE-06 passed with two independently authenticated loopback mTLS/Yamux sessions and distinct fixed upstreams. Tests verified each installation's exclusive response marker and upstream hit count, unknown-ID no-fallback behavior, four concurrent isolated requests, continued B service after removing A, and incremental exact-integrity delivery of a gated 2 MiB response through A. Missing/malformed selector and sanitized HTTP error mapping were also verified. The selector was confirmed absent at both upstreams.

Final focused validation: format and all-target check passed; three HTTP Gateway selector/error unit tests passed; the existing HTTP forwarding suite plus routing acceptance passed 13/13; active tunnel registry integration tests passed 11/11; `git diff --check` passed. The existing unused `h2` warning remains. The full regression was not rerun for this phase. Existing streaming, hop-by-hop filtering, fixed Host authority, request and connection limits, cancellation, deadlines, status propagation, and rejection of CONNECT/Upgrade/absolute-form requests remain covered by shared forwarding logic and the existing HTTP suite.

## Phase 4.2A.1.5c.3e — Authorized tunnel end-to-end acceptance

Runtime registry-mode acceptance observed HTTP 400 for missing/malformed/duplicated selectors, 404 for unknown installation, 503 when A's 64 per-session Yamux permits were held, 504 while the authenticated session mutex was deterministically retained, and 502 for both an unavailable fixed Agent upstream and abrupt physical loss of the selected A tunnel. Error bodies remained generic and did not disclose the upstream address or transport/registry metadata. Requests for failed selectors/tunnels did not fall back; healthy B stayed operational during A capacity exhaustion and after A's physical disconnect.

Registry mode also forwarded a gated 2 MiB binary upload incrementally and verified every byte at A's upstream. A gated 2 MiB response preserved exact payload integrity after incremental delivery. Dropping a client's response body terminated the upstream body producer; a subsequent A request succeeded. A separate abortable loopback TCP proxy was cut during an active response: only the verified initial 16 KiB arrived, both A Yamux drivers were directly observed terminating, future A access returned 502, and B still succeeded. This verifies abrupt transport disconnect behavior; silent network failure remains outside scope. WebSocket pump cleanup is inferred, not directly observed.

The registry-mode HTTP open semaphore is global to the listener (32 permits), not installation-specific. Runtime test-only instrumentation verified 32 permits acquired and 32 callers waiting with all 64 HTTP connection tasks active. A 33rd valid operation waited instead of bypassing admission; a missing selector still returned 400 before waiting. Cancellation of an acquired A open transferred a permit to queued B, which completed while A's session lock remained held. This confirms global cross-install head-of-line delay and cancellation recovery.

Source inspection establishes permit lifetime: selector parsing precedes acquisition; the permit is held across registry lookup and `handle.open_stream()` and released when stream opening returns or the future is cancelled, errors, or times out. It does not cover the upstream HTTP handshake, request forwarding, or response streaming. Excess requests wait asynchronously rather than receiving an admission rejection. The listener accepts no more than 64 connection tasks, and HTTP/1.1 has one service request active per connection, so no more than 64 application request operations can be admitted or queued at once. The runtime test reached that bound as 32 acquired plus 32 waiting. Additional TCP clients can remain in the OS listener backlog. Single-session mode uses a 32-entry mpsc queue and sequential Gateway opens; its send waiters are likewise bounded by the 64 connection tasks. Each Yamux session has a separate 64-stream capacity. The global semaphore can delay healthy installations when another installation's opens are slow; no per-installation fairness was added.

At this HTTP admission checkpoint, automatic cleanup, reconnect and heartbeat were not yet accepted. Later sections record loopback acceptance for those capabilities. The loopback selector is not end-user authorization; production HTTPS/browser ingress, WAN behavior and production deployment remain unverified. Phase 3e.2 passed formatting, `cargo check --locked --all-targets`, the deterministic admission test on its initial run plus five consecutive repeats, all targets (22 unit + 96 integration tests), 5 compile-fail doctests, and `git diff --check`. The phase is **PASS / CLOSED** for its experimental loopback scope; production and WAN limitations remain open.

## Phase 4.2A.1.5e — Final closure

The authorized tunnel phase is **PASS / CLOSED** for the isolated experimental loopback prototype, based on 23 unit tests, 97 integration tests, and 5 compile-fail doctests (125 total) in the latest complete regression. This status does not authorize public exposure. Remaining production gates are disconnected-tunnel cleanup; reconnect and generation fencing; HTTPS/browser ingress and end-user authorization; certificate issuance, rotation, revocation and active-session eviction; bounded configuration bytes before deserialization; production admission controls; a strict public HTTP framing policy; WAN/deployment acceptance; and separate recording authorization review.

## Phase 4.2A.1.5d — Authorized tunnel security audit

The focused audit found no Critical or High defect. A Medium local-configuration finding was fixed by capping tenant IDs and certificate fingerprints at 64 each per installation. The 1,024-installation limit remains; nested limits reduce validation CPU and retained registry data but do not replace an input-byte limit in a future config loader.

HTTP security evidence now includes runtime rejection of CONNECT, absolute-form and Upgrade without upstream access, plus a CL+TE case observed as one normalized chunked upstream request (no Content-Length) and conflicting duplicate Content-Length rejected with 400. Existing tests continue to cover selector removal, no fallback, fixed destination/Host, hop-by-hop filtering, cancellations and sanitized errors. Hyper's normalization evidence is limited to the tested cases and is not an exhaustive request-smuggling audit.

Audit validation passed: formatting, all-target check, full regression (23 unit + 97 integration tests), 5 compile-fail doctests, and `git diff --check`. Total: 125 passed, 0 failed. The existing unused `h2` warning remains unchanged.

Authentication remains certificate identity, not end-user authorization. Installation routing remains separate from tenant authorization. The selector is untrusted and accepted only by the loopback prototype. Existing application authorization stays authoritative; recording access requires its own authorization review before any production route. Production HTTPS/browser ingress, user authorization, disconnected-entry cleanup, reconnect/generation fencing, certificate lifecycle/revocation, production connection admission, WAN and deployment acceptance remain outstanding.

Registry-routed errors use static client-safe responses: selector missing/malformed (400), unknown installation (404), unavailable/invalidated tunnel (502), stream capacity exhaustion (503), stream-open timeout (504), and upstream connection failure (502). No transport or registry internals are returned. At this registry-routing checkpoint automatic cleanup of disconnected published tunnels, reconnect, generation fencing, production browser HTTPS termination and production host-based routing were not implemented. Later loopback acceptance verified automatic cleanup and the Agent reconnect supervisor; generation fencing across processes and production routing remain unimplemented. Registry selection is not end-user authorization. Production deployment and WAN behavior remain outside acceptance.

## Phase 4.2A.1.6a — Automatic cleanup and generation-fencing final acceptance

The prior Phase 4.2A.1.5 final regression count of 125 is historical and is superseded for the prototype workspace by this checkpoint. `cargo test --locked` passed 24 unit tests, 99 integration tests and 5 compile-fail doctests: **128 passed, 0 failed**. `cargo fmt --all -- --check`, `cargo check --locked --all-targets`, and `git diff --check` passed. The all-target check retained the existing unused `h2` dependency warning; `h2` was left unchanged. Loopback networking permission was used for the complete regression.

Automatic cleanup is runtime verified for abrupt transport disconnection: the cleanup task waits on the Yamux termination observer, then conditionally removes the installation entry. Its captured registry and entry references are `Weak`; the session itself is owned by the entry state, so the detached task does not keep the registry or session alive. Cleanup uses installation identity plus `Arc::ptr_eq` on the original entry under the map mutex. The synchronous critical section performs only in-memory state checks, invalidation and map removal; it performs no network I/O or session operation.

RECONNECT-01 through RECONNECT-06 passed. Evidence covers automatic cleanup without explicit removal, capacity-one recovery, authenticated republication, delayed cleanup, stale handles and two-installation isolation. RECONNECT-04 paused the actual cleanup task after observer termination and directly awaited its `JoinHandle`. After ordinary removal, it reported `EntryWeakUnavailable`; with an old state `Arc` deliberately retained during replacement, it reported `EntryIdentityMismatch`. In both branches the replacement remained in lookup and exchanged exact binary payloads. Duplicate publication of a still-live installation continues to be rejected by the existing registry path; concurrent duplicate and capacity integration tests passed in the final run.

HTTP behavior is fail closed around cleanup. Runtime route acceptance observed sanitized 502 when an already-selected disconnected handle could not open a stream, and 404 after cleanup removed the installation from lookup. The other installation continued serving requests. At this cleanup checkpoint, silent blackhole detection was not yet implemented; Phase 4.2A.1.7 later verified heartbeat-triggered cleanup and recovery over a loopback proxy that kept both physical sockets open.

Phase 4.2A.1.6a is **PASS / CLOSED** for the experimental loopback acceptance scope as of that checkpoint. Phase 4.2A.1.6b subsequently accepted the Agent reconnect supervisor and Phase 4.2A.1.7 accepted heartbeat for demonstrated loopback behavior. Distributed generation fencing, WAN acceptance and production deployment remain open. The process-local `Arc` identity check prevents an old cleanup task from deleting a replacement in this registry process; it does not coordinate multiple Gateway processes. Production HTTPS/browser ingress and end-user authorization remain outside this prototype scope.

## Phase 4.2A.1.6b — Agent supervisor acceptance

The prototype now owns a sequential Agent connection lifecycle: TCP connect, verified TLS/mTLS, WebSocket upgrade, installation registration, then Agent-side Yamux and forwarding. The Gateway resolves the verified client certificate fingerprint to an enabled installation before WebSocket upgrade and checks the registration claim against that record. Registration ACK is not Gateway publication; the Gateway publishes the authorized session separately, and duplicate active installation attempts are rejected without replacing the existing session.

Retry policy defaults remain unchanged: 500 ms initial delay, 30 s maximum, 30 s stable-session threshold and 0.2 jitter fraction. Delay grows exponentially, caps at the maximum and respects the 1 ms floor. Only active time at or beyond the stable threshold resets the exponent. Each retry draws fresh bytes from the existing AWS-LC system CSPRNG; independently started processes no longer begin from the same fixed seed. Policy calculations remain deterministic under explicit test samples. A secure-random-source failure returns an error instead of selecting predictable jitter.

Connection deadlines remain bounded at 5 s for TCP connect, 10 s for TLS, 5 s for WebSocket upgrade and 5 s for registration. Shutdown cancels the TCP connect and handshake/registration futures by source structure. Runtime cancellation is accepted for active forwarding, backoff, TLS, WebSocket upgrade and registration. Pending TCP connect cancellation remains runtime-unverified. Forwarding shutdown stops stream admission, aborts and joins its child tasks, and the supervisor then waits for Yamux and WebSocket pump termination before retry. A broken tunnel does not trigger automatic replay of its in-flight HTTP request.

The focused supervisor suite passed 9 unit tests and 7 integration tests; the three new SUPERVISOR-05 handshake cases and two SUPERVISOR-06 ownership/authentication cases each passed five repeats. The full locked regression passed 33 unit tests, 106 integration tests and 5 compile-fail doctests (144 total). Formatting, all-target compile-check and `git diff --check` passed. These are loopback results, not throughput or WAN qualification.

Remaining limitations are pending TCP connect runtime coverage, WAN behavior, production deployment, production HTTPS/browser ingress, production certificate lifecycle, and distributed generation fencing. Heartbeat and silent-blackhole detection were accepted in Phase 4.2A.1.7 for the loopback prototype. No full production readiness claim follows from the accepted loopback lifecycle tests.

## Phase 4.2A.1.8 — Final transport prototype acceptance

**Phase 4.2A transport prototype: PASS / CLOSED for the demonstrated isolated loopback scope.** The final `CARGO_BUILD_JOBS=1 RUST_TEST_THREADS=1 cargo test --locked` run passed 33 unit tests, 116 integration tests and 5 compile-fail doctests: **154 passed, 0 failed, 0 ignored**. Formatting, `cargo check --locked --all-targets` and `git diff --check` passed. The existing unused `h2` warning remains; no `h2` code/dependency changes were made.

The accepted scope includes WebSocket transport/Yamux, bounded resource limits and backpressure, TCP and HTTP forwarding, TLS/mandatory mTLS, installation authorization and registration, active registry/routing, tested security boundaries, automatic cleanup with process-local stale-cleanup fencing, Agent reconnect, end-to-end HTTP recovery, native heartbeat and silent-blackhole recovery, installation isolation, and shutdown/task ownership. The integrated blackhole/shutdown/isolation scenario passed five consecutive repetitions; one-way traffic loss passed in both directions. The user-facing installation selector is not authorization; Gateway-side end-user/tenant authorization is not implemented in the prototype.

### Remaining production integration work

- Build and configure production Gateway and Agent executables; load secrets and bounded production configuration safely.
- Expose public HTTPS ingress and a separate Agent mTLS endpoint with secure installation routing and end-user authorization.
- Provide certificate provisioning, rotation, revocation and active-session eviction procedures; define production connection admission limits.
- Integrate with the platform's local ingress, Keycloak, UI, API and HLS paths; define deployment, monitoring, operations, update and rollback.
- Perform real-network/WAN acceptance and measure the demonstration target of 10 cameras and 10–20 viewers before production-scale infrastructure.

Pending TCP connect cancellation was verified by source inspection but has no dedicated runtime test. A sufficiently prolonged bounded write/backpressure wait terminates an otherwise connected transport. No HTTP request replay, production HTTPS ingress, WAN qualification, distributed registry or deployment acceptance is claimed. Phase 4.2B should prioritize a working demonstration deployment with the existing application path, then operational integration, then measured real-network capacity; production-scale infrastructure is not a prerequisite for the demonstration.
