# Acceptance plan

No acceptance tests were run in Phase 4.1. This plan is for later isolated environments; never use production/Surveillance data or existing deployments.

## Gates

1. **Protocol:** version mismatch rejection; malformed frames; mTLS identity/install binding; simultaneous installations; stale generation fencing; bounded multiplexing; cancellation and backpressure; half-open detection; reconnect jitter; graceful drain; no unsafe request replay.
   **4.2A comparison:** implement isolated prototype adapters for WebSocket+Yamux and HTTP/2; same fixed upstream and test harness; measure setup, RSS, CPU, throughput, latency, fairness, cancellation and slow-consumer behavior. No WAN/public deployment. Current status: NOT RUN; see benchmark results.
2. **Isolation/security:** wrong/revoked certificate, hostname spoofing, cross-install tunnel selection, forged forwarding headers, request-smuggling ambiguity, SSRF/redirect attempts, arbitrary port attempts, resource exhaustion and redaction all fail safely. Confirm external LB mTLS boundary.
3. **Application:** inventory exact routes; authenticated REST and anonymous explicit routes only; tenant cross-access denied; STOMP CONNECT/subscription remains tenant-authorized; PUBLIC and PRIVATE live grant lifecycle unchanged; HLS grant never logged; Range/download and streaming bodies preserved; WebSocket disconnect propagates.
4. **OIDC/offline:** canonical issuer strategy and split-horizon resolution per `OIDC_ORIGIN_DESIGN.md`; disconnect WAN and External Gateway and verify local login, refresh, discovery/JWKS, admin and local live/archive playback. Then verify public redirect/Web Origins, cookie Secure/SameSite, login/callback/logout/refresh in browser.
5. **Operations/capacity:** Agent outage leaves local operation intact; Gateway outage causes bounded remote failure and reconnection; cert renewal/revoke; update/rollback; independent Compose profiles; multiple installations; target 10 cameras/20 viewers under measured bitrate, with explicit no-cache/no-transcode assertion.

## Evidence rules

Use isolated project names, networks, certificates and disposable data. Select focused tests by changed behavior; no full regression or load/soak without explicit approval. Record test case and invocation counts separately, PASS/FAIL/SKIPPED/NOT RUN, config/image versions, resource use and logs with secrets removed. Static Compose validation does not imply service startup acceptance. Public ingress and browser OIDC require an actual controlled test endpoint; source review is not runtime evidence.

## Phase 4.2A.1.4 — TLS/mTLS acceptance matrix

Phase 4.2A.1.4a defined the TLS architecture only. Phase 4.2A.1.4b implemented a server-authenticated TLS transport beneath WebSocket and Yamux, but not mTLS, installation authorization, or the production browser HTTPS endpoint. Use isolated loopback listeners, ephemeral test CAs, and ephemeral leaf certificates; test keys are created in temporary directories and removed by the test harness. The server-only TLS listener is an intermediate prototype and is not an authorized Agent endpoint.

| ID | Scenario | Required result | Status |
| --- | --- | --- | --- |
| TLS-01 | Trusted server-only TLS handshake, matching hostname, no client certificate | TLS 1.3 and TLS 1.2 handshakes pass. Browser HTTPS application endpoint itself is not implemented, so this row is PARTIAL. | PARTIAL |
| TLS-02 | Agent WSS with trusted Gateway certificate, matching hostname, and trusted client certificate | TLS mTLS and WebSocket establishment succeed | NOT RUN |
| TLS-03 | Agent connects without a client certificate | Agent TLS handshake is rejected; no plaintext or browser-policy fallback | NOT RUN |
| TLS-04 | Agent presents a certificate from an untrusted CA | Agent TLS handshake is rejected | NOT RUN |
| TLS-05 | Agent does not trust the Gateway server certificate chain | Client rejects the TLS peer; no WSS/Yamux session is established | PASS |
| TLS-06 | Gateway certificate SAN does not match configured Agent hostname | Client rejects the TLS peer despite its otherwise trusted issuer | PASS |
| TLS-07 | Expired server certificate | Client rejects the TLS peer despite its otherwise trusted issuer | PASS |
| TLS-08 | Plaintext HTTP/WebSocket bytes sent to TLS-only listener | Connection is rejected without protocol downgrade | PASS |
| TLS-09 | HTTP forwarding over a valid mTLS-protected tunnel | Existing HTTP forwarding semantics, streaming and failure behavior remain intact over encrypted transport | NOT RUN |
| TLS-10 | Existing transport regression suite after TLS adapter integration | All pre-TLS adapter, Yamux, forwarding, HTTP and resource tests remain passing | PASS |

Supplemental server-authenticated transport results (these do not satisfy the mTLS cases above):

| ID | Scenario | Result |
| --- | --- | --- |
| TLS-WSS-01 | WebSocket established over verified TLS | PASS |
| TLS-WSS-02 | Gateway-initiated Yamux request/response over WSS | PASS |
| TLS-WSS-03 | HTTP reverse forwarding over the encrypted server-authenticated WSS/Yamux tunnel | PASS |
| TLS-KEY-01 | Private-key loader rejects group/world-readable Unix key file | PASS |

The TLS suite contains nine tests: TLS-01 includes separate TLS 1.3 and TLS 1.2 handshake tests; TLS-05, TLS-06, TLS-07, TLS-08, TLS-WSS-01/02/03, and TLS-KEY-01 are the remaining cases. `TLS-02`, `TLS-03`, `TLS-04`, and mTLS-specific `TLS-09` remain NOT RUN because client certificate authentication and installation authorization are outside this implementation phase.

Additional assertions: test TLS 1.3 negotiation and TLS 1.2 minimum compatibility; reject older protocol versions. Verify certificate chain, validity, hostname and client-auth EKU/key usage checks independently. Confirm private test keys are temporary and absent from Git status after test cleanup. A valid mTLS handshake must not be counted as installation or tenant authorization; certificate-to-installation binding is explicitly outside this acceptance phase.

Keep enrollment, production certificate provisioning, certificate rotation/revocation, load-balancer identity assertions, installation authorization, browser OIDC, real HLS, and public-network TLS deployment acceptance as later gates.

### Phase 4.2A.1.4b current validation

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused-dependency warnings remain for `h2` and `uuid`.
- `cargo test --locked --test tls_transport -- --nocapture` — PASS, 9/9 TLS tests.
- `cargo test --locked` — PASS, 47 integration tests total: the 38 existing tests plus 9 TLS tests.
- `git diff --check` — PASS.

No production endpoints, services, or deployment profiles were started or changed. TLS listeners used by the test suite bind to loopback only.
