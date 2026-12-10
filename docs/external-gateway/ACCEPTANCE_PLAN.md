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
| TLS-11 | Expired client certificate | Mandatory mTLS verifier rejects the Agent before WebSocket/Yamux | PASS |
| TLS-12 | Not-yet-valid client certificate | Mandatory mTLS verifier rejects the Agent before WebSocket/Yamux | PASS |
| TLS-13 | Client certificate has server-only EKU | Mandatory mTLS verifier rejects the certificate | PASS |
| TLS-14 | Server certificate has client-only EKU | Agent's standard server verifier rejects the Gateway | PASS |
| TLS-15 | Client chain omits a required intermediate | Gateway rejects the incomplete chain | PASS |
| TLS-16 | Certificate/private-key pair mismatch | Rustls configuration builder rejects the pair before listening/connecting | PASS |
| TLS-17 | Client certificate chains only to the Gateway/server CA, while Agent verifier trusts its separate Agent CA | Agent endpoint rejects the certificate | PASS |
| TLS-18 | Unix key loader receives a symlink or material over 1 MiB | Loader rejects both inputs without parsing key material | PASS |
| TLS-19 | Peer opens TCP and sends no TLS handshake | Handshake times out at 10 seconds and accept task terminates | PASS |
| TLS-20 | Resumption and early-data policy | Source/config assertions confirm disabled session storage/tickets/0-RTT; valid mTLS still works | PASS |

Supplemental server-authenticated transport results (these do not satisfy the mTLS cases above):

| ID | Scenario | Result |
| --- | --- | --- |
| TLS-WSS-01 | WebSocket established over verified TLS | PASS |
| TLS-WSS-02 | Gateway-initiated Yamux request/response over WSS | PASS |
| TLS-WSS-03 | HTTP reverse forwarding over the encrypted server-authenticated WSS/Yamux tunnel | PASS |
| TLS-KEY-01 | Private-key loader rejects group/world-readable Unix key file | PASS |

TLS-01 remains PARTIAL because the browser HTTPS application endpoint is not implemented. Certificate trust authentication is not installation authorization: this phase does not map peer certificates to installation IDs or tenants. The negative certificate cases use isolated ephemeral roots and verify that the server does not construct WebSocket/Yamux on failed TLS acceptance. TLS-19 uses the common handshake helper and confirms its owning task completes after timeout.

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

### Phase 4.2A.1.4e final experimental TLS acceptance

- TLS-01 through TLS-20: PASS for the experimental Agent tunnel cases, except TLS-01 remains PARTIAL because the browser HTTPS listener is not implemented. TLS-10 is confirmed by the full 60-test workspace run.
- `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused dependency warnings remain for `h2` and `uuid`.
- `cargo test --locked --test tls_transport -- --nocapture` — PASS, 22/22 on each of three consecutive runs (66 invocations, no failures).
- `cargo test --locked` — PASS, 60/60 integration tests.
- `git diff --check` — PASS.

Coverage includes TLS 1.2/1.3, normal server name and chain validation, mandatory Agent client authentication, distinct Gateway and Agent trust roots, validity and EKU checks, incomplete chains, key/certificate mismatch, plaintext rejection, 10-second idle-handshake timeout, authenticated peer chain access, bounded file loading, disabled resumption/tickets/early data/half-RTT, and HTTP forwarding over mTLS. Rejected handshakes return before WebSocket/Yamux creation; an authenticated session remains functional after a rejected peer. These results close only the experimental Agent tunnel acceptance.

Explicitly deferred: production browser HTTPS ingress; installation or tenant authorization from certificates; installation identity binding; production certificate issuance, rotation, revocation and active-session eviction; production handshake admission/DoS controls; reconnect and generation fencing; trusted-directory deployment validation; and production performance, WAN, or silent-network-failure behavior. Do not infer these from loopback tests.

### Phase 4.2A.1.4d security audit validation

- `cargo fmt --all` — PASS.
- `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused-dependency warnings remain for `h2` and `uuid`.
- `cargo test --locked --test tls_transport -- --nocapture` — PASS, 22/22 TLS integration tests; includes the TLS-11 through TLS-20 cases above.
- `cargo test --locked` — PASS, 60/60 integration tests: 50 previous tests plus 10 audit tests.
- `git diff --check` — PASS.

Source inspection confirmed Rustls's default TLS 1.3 early-data allowance is zero, but server builders send TLS 1.3 tickets by default and maintain a TLS 1.2 session store. This implementation now disables session resumption on both client and server configs, disables TLS 1.3 tickets, keeps early data at zero, and disables half-RTT server data. Unix file opening now includes `O_NOFOLLOW`, `O_CLOEXEC`, and `O_NONBLOCK`; opened-fd metadata and same-inode checks remain, and reads are bounded to 1 MiB plus one detection byte. The implementation still assumes trusted parent directories and does not provide production CA lifecycle, revocation, installation authorization, or DoS admission controls. Test results establish behavior for the listed cases, not production security readiness.

## Phase 4.2A.1.5a — Installation identity binding architecture acceptance

Historical architecture checkpoint: at that time REG-01 through REG-10 were **NOT RUN** and no registry, authorization gate, or registration preface was implemented. The later Phase 4.2A.1.5c implementation and its current evidence are recorded in the acceptance section below. The historical TLS-02 and TLS-09 results remain TLS-only evidence and are not substituted for registration acceptance.

| ID | Scenario | Required result | Status |
| --- | --- | --- | --- |
| REG-01 | Valid certificate fingerprint mapped to enabled installation | Resolve exactly one registry record; allow registration after claimed ID matches | NOT RUN |
| REG-02 | Trusted certificate fingerprint absent from registry | Reject before WebSocket upgrade | NOT RUN |
| REG-03 | Certificate registered to installation A claims installation B | Reject before Yamux/session publication | NOT RUN |
| REG-04 | Attempted cross-tenant registration | Ignore/reject claimed tenant; derive ownership only from registry; never bypass application authorization | NOT RUN |
| REG-05 | Unknown claimed installation | Reject; client claim cannot create or select a registry entry | NOT RUN |
| REG-06 | Disabled installation | Reject before WebSocket/Yamux operation | NOT RUN |
| REG-07 | Missing/malformed certificate fingerprint or malformed client identity metadata | Reject fail-closed; never fall back to CN or client-supplied identity | NOT RUN |
| REG-08 | Duplicate fingerprint ownership or ambiguous registry configuration | Refuse startup or reject connection; no arbitrary record selection | NOT RUN |
| REG-09 | Rejected registration attempts forwarding | No Yamux driver, registered tunnel, route ownership, or upstream forwarding becomes operational | NOT RUN |
| REG-10 | Authorized installation carries HTTP request | Complete HTTP forwarding only after registry authorization and registration acceptance | NOT RUN |

The architecture and security documents retain the broader design and later integration work. The prototype registration acceptance below does not establish production deployment, authorized Yamux sessions, tunnel ownership, browser routing, or HTTP forwarding.

## Phase 4.2A.1.5c.2d — Registration protocol acceptance

The authenticated registration checkpoint is commit `aa5a494` (`feat(experiments): integrate authenticated agent registration`). It follows the already committed codec/handshake checkpoint `156b539`. Current full-regression evidence is from the `prototype` Cargo workspace and synthetic loopback peers only.

| PREFACE criterion | Evidence | Result |
| --- | --- | --- |
| Supported protocol version (v1) | `registration_codec::registration_request_round_trip`; `registration_request_codec_is_sent_as_a_single_binary_message`; AUTH-REG-01 | PASS |
| Unsupported protocol version rejected | `registration_codec::rejects_unsupported_protocol_version` | PASS |
| Malformed registration rejected | `registration_codec::rejects_truncated_message`, `registration_codec::rejects_invalid_message_type`; `registration_handshake::malformed_request_is_rejected` | PASS |
| Oversized registration rejected | `registration_codec::rejects_oversized_message` (exact request length is enforced) | PASS |
| Registration deadline | `registration_handshake::registration_times_out_after_five_seconds` observes `Timeout` after the configured five-second deadline | PASS |
| Claimed installation UUID mismatch rejected | `registration_handshake::uuid_mismatch_is_rejected_and_connection_fails`; AUTH-REG-04 distinguishes `InstallationMismatch` from TLS and registry errors | PASS |
| Registry authorization occurs before WebSocket upgrade | AUTH-REG-02/03 receive the generic `Unauthorized(AgentNotAuthorized)` Gateway result after successful mTLS; implementation order is registry `authorize` before `upgrade_websocket` | PASS |
| Successful registration preserves transport and authorized context | AUTH-REG-01/06; exact binary payloads in both directions; AUTH-REG-06 verifies the context and fingerprint on the same Gateway WebSocket | PASS |
| Rejection closes the registration path and tasks terminate | malformed request and UUID mismatch handshake tests; AUTH-REG-02/05 Gateway task termination; AUTH-REG-06 close completion | PASS |
| WebSocket upgrade deadline | `auth_reg_websocket_upgrade_times_out_for_authenticated_idle_peer`: valid mTLS, no HTTP upgrade request, Gateway returns its bounded five-second upgrade timeout | PASS |

Current validation: `cargo fmt --all -- --check` PASS; `cargo check --locked --all-targets` PASS; `cargo test --locked` PASS (12 unit, 81 integration, 0 doc tests; 93 total passed, 0 failed); `git diff --check` PASS. The full suite required loopback permission outside the sandbox. Cargo reports the existing unused `h2` dependency warning; the dependency remains unchanged.

Acceptance is limited to the experimental registration protocol. Authorized Yamux/session creation, ownership publication, routing, reconnect/generation fencing, production certificate lifecycle, production listeners, and deployment security remain NOT RUN / deferred.
