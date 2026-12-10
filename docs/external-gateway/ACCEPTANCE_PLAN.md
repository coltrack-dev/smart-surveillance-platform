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

Phase 4.2A.1.4a defined the TLS architecture. Phase 4.2A.1.4b implemented server-authenticated TLS; Phase 4.2A.1.4c adds a separate mandatory-mTLS Agent TLS configuration and Agent client configuration. Use isolated loopback listeners, ephemeral test CAs, and ephemeral leaf certificates; test keys are created in temporary directories and removed by the test harness. Server-only TLS remains separate for browser policy and isolated tests; it is never used as an Agent endpoint.

| ID | Scenario | Required result | Status |
| --- | --- | --- | --- |
| TLS-01 | Trusted server-only TLS handshake, matching hostname, no client certificate | TLS 1.3 and TLS 1.2 handshakes pass. Browser HTTPS application endpoint itself is not implemented, so this row is PARTIAL. | PARTIAL |
| TLS-02 | Agent WSS with trusted Gateway certificate, matching hostname, and trusted client certificate | TLS 1.3 and TLS 1.2 mTLS handshakes, WSS, peer-chain availability, and Yamux request/response succeed | PASS |
| TLS-03 | Agent connects without a client certificate | Agent TLS handshake is rejected; no WebSocket/Yamux session or policy fallback | PASS |
| TLS-04 | Agent presents a certificate from an untrusted CA | Agent TLS handshake is rejected before WebSocket/Yamux | PASS |
| TLS-05 | Agent does not trust the Gateway server certificate chain | Client rejects the TLS peer; no WSS/Yamux session is established | PASS |
| TLS-06 | Gateway certificate SAN does not match configured Agent hostname | Client rejects the TLS peer despite its otherwise trusted issuer | PASS |
| TLS-07 | Expired server certificate | Client rejects the TLS peer despite its otherwise trusted issuer | PASS |
| TLS-08 | Plaintext HTTP/WebSocket bytes sent to TLS-only listener | Connection is rejected without protocol downgrade | PASS |
| TLS-09 | HTTP forwarding over a valid mTLS-protected tunnel | Multiple HTTP requests use one authenticated physical WSS/Yamux session and preserve response payload integrity | PASS |
| TLS-10 | Existing transport regression suite after TLS adapter integration | All pre-TLS adapter, Yamux, forwarding, HTTP and resource tests remain passing | PASS |

Supplemental server-authenticated transport results (these do not satisfy the mTLS cases above):

| ID | Scenario | Result |
| --- | --- | --- |
| TLS-WSS-01 | WebSocket established over verified TLS | PASS |
| TLS-WSS-02 | Gateway-initiated Yamux request/response over WSS | PASS |
| TLS-WSS-03 | HTTP reverse forwarding over the encrypted server-authenticated WSS/Yamux tunnel | PASS |
| TLS-KEY-01 | Private-key loader rejects group/world-readable Unix key file | PASS |

The TLS suite adds three mTLS cases: valid client authentication at TLS 1.3 and TLS 1.2 (including peer chain inspection and Yamux exchange), missing client certificate rejection, and untrusted client certificate rejection. The HTTP forwarding case runs over mTLS and sends multiple requests through the same authenticated session. TLS-01 remains PARTIAL because the browser HTTPS application endpoint is not implemented. TLS-10 is updated only after the full workspace suite is executed.

Additional assertions: test TLS 1.3 negotiation and TLS 1.2 minimum compatibility; reject older protocol versions. Verify certificate chain, validity, hostname and client-auth EKU/key usage checks independently. Confirm private test keys are temporary and absent from Git status after test cleanup. A valid mTLS handshake must not be counted as installation or tenant authorization; certificate-to-installation binding is explicitly outside this acceptance phase.

Certificate trust authentication is not installation authorization: this phase does not map peer certificates to installation IDs or tenants. Keep enrollment, production certificate provisioning, certificate rotation/revocation, load-balancer identity assertions, installation authorization, browser OIDC, real HLS, and public-network TLS deployment acceptance as later gates.

### Phase 4.2A.1.4b historical validation

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused-dependency warnings remain for `h2` and `uuid`.
- `cargo test --locked --test tls_transport -- --nocapture` — PASS, 9/9 TLS tests.
- `cargo test --locked` — PASS, 47 integration tests total: the 38 existing tests plus 9 TLS tests.
- `git diff --check` — PASS.

### Phase 4.2A.1.4c current validation

- `cargo fmt --all` — PASS.
- `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused-dependency warnings remain for `h2` and `uuid`.
- `cargo test --locked --test tls_transport -- --nocapture` — PASS, 12/12 TLS tests, including TLS 1.2/1.3 mTLS, absent/untrusted client rejection, peer chain availability and mTLS HTTP forwarding.
- `cargo test --locked` — PASS, 50/50 integration tests: 47 previous tests plus 3 new mTLS tests.
- `git diff --check` — PASS.

Server-only TLS remains usable without a client certificate (TLS-01); the same unauthenticated client is rejected by the dedicated mTLS endpoint (TLS-03). The HTTP case sends two requests through one mTLS-authenticated physical WSS/Yamux session. All test listeners use loopback only; generated keys are temporary and removed by the test harness. No installation or tenant authorization is inferred from successful mTLS.
