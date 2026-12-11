# Acceptance plan

## Phase 4.2A.1.5c.3c.3c.2 — Active tunnel lookup

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 5/5 tests (ACTIVE-TUNNEL-01 through ACTIVE-TUNNEL-05).
- `git diff --check` — PASS.
- ACTIVE-TUNNEL-05 verified unknown lookup returns no handle; lookup of two independently authenticated installations preserved each trusted installation/tenant/fingerprint context and routed distinct bidirectional binary payloads only to the corresponding Agent. Both sessions remained operational through their lookup handles.
- ACTIVE-TUNNEL-02 and ACTIVE-TUNNEL-03 additionally verified that duplicate/capacity rejection leaves the original lookup entry and metadata intact, the rejected capacity installation remains absent, and deterministic bidirectional payload exchange through the original tunnel still succeeds. Rejected session driver termination assertions remain passing.
- Retargeted `cargo test --locked --test active_tunnel_registry -- --nocapture` after these assertions — PASS, 5/5 tests.
- The sandbox's first loopback attempt was denied; the targeted suite passed after loopback permission was granted. No full regression suite was run.

## Phase 4.2A.1.5c.3d.2a — ACTIVE-TUNNEL-06 removal and invalidation

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 6/6 tests (ACTIVE-TUNNEL-01 through ACTIVE-TUNNEL-06).
- `git diff --check` — PASS.
- ACTIVE-TUNNEL-06 verified pre-removal stream exchange, successful conditional removal, absent subsequent lookup, rejection through the original/clone/lookup handles, repeated removal returning false, and direct termination observation for both Yamux drivers while all handles remained alive. WebSocket pump termination was not directly observed.
- Initial sandbox loopback attempt was denied; targeted suite passed after permission was granted. Full regression was not run.

## Phase 4.2A.1.5c.3d.2b — ACTIVE-TUNNEL-07 republication and stale handles

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 7/7 tests (ACTIVE-TUNNEL-01 through ACTIVE-TUNNEL-07).
- `git diff --check` — PASS.
- ACTIVE-TUNNEL-07 verified capacity recovery after removal, successful publication of a new independently authenticated session for the same installation, false results for both stale removal attempts, stale-handle stream rejection, and successful binary request/reply through the new handle. Both old and new Gateway/Agent Yamux driver terminations were directly observed; WebSocket pump cleanup was not separately observed.
- Targeted tests required loopback permission. Full regression was not run.

## Phase 4.2A.1.5c.4a — ACTIVE-TUNNEL-08 concurrent duplicate publication

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 8/8 tests (ACTIVE-TUNNEL-01 through ACTIVE-TUNNEL-08).
- ACTIVE-TUNNEL-08 repeated independently five times — PASS, 1/1 on each run.
- `git diff --check` — PASS.
- Two barrier-synchronized publication attempts for the same installation produced exactly one winner and one `DuplicateInstallation`. The winning handle was selected from actual results, looked up, and exchanged exact binary request/reply payloads with its corresponding Agent. Both rejected-session Yamux drivers and the removed winner's drivers were directly observed terminating.
- Loopback access was permitted for the targeted runs. Full regression was not run.

## Phase 4.2A.1.5c.4a.2 — ACTIVE-TUNNEL-09 concurrent capacity enforcement

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 9/9 tests (ACTIVE-TUNNEL-01 through ACTIVE-TUNNEL-09).
- ACTIVE-TUNNEL-09 repeated independently five times — PASS, 1/1 on each run.
- `git diff --check` — PASS.
- Two barrier-synchronized sessions for different installations yielded exactly one publication and one `CapacityExceeded` (never duplicate). Lookup returned only the winner; its binary exchange with the matching Agent passed exact request/reply checks. Both rejected Yamux drivers and both winner drivers after removal were directly observed terminating.
- Loopback permission was used for targeted verification. Full regression was not run.

## Phase 4.2A.1.5c.4b — ACTIVE-TUNNEL-10 concurrent open/removal lifecycle

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 10/10 tests (ACTIVE-TUNNEL-01 through ACTIVE-TUNNEL-10A).
- ACTIVE-TUNNEL-10A repeated independently five times — PASS, 1/1 each run.
- Internal `removal_does_not_wait_for_entry_lock_and_pending_open_is_rejected` test repeated five times — PASS, 1/1 each run.
- `git diff --check` — PASS.
- 10B explicitly polled an open future to `Pending` while holding the entry mutex, synchronously removed/invalidated its entry without acquiring that mutex, then released the guard and observed `TunnelInactive`; a later open was also rejected. 10A exercised real loopback mTLS/Yamux handles and concurrent open/removal, bounded completion, post-removal rejection and direct termination observation for both Yamux drivers while handles remained retained. WebSocket pump tasks were not directly observed.
- Loopback permission was used. Full regression and cancellation-specific acceptance were not run.

## Phase 4.2A.1.5c.4c — ACTIVE-TUNNEL-11 cancellation safety

- `cargo fmt --all`, `cargo fmt --all -- --check`, `cargo check --locked --all-targets` — PASS; existing unused `h2` warning remains.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 11/11 (ACTIVE-TUNNEL-01 through ACTIVE-TUNNEL-10A and ACTIVE-TUNNEL-11C).
- ACTIVE-TUNNEL-11C repeated five times — PASS, 1/1 each run. Existing `resource_05c_cancelled_opens_and_rejected_inbound_release_admission` — PASS, 1/1.
- ACTIVE-TUNNEL-10B deterministic admission-boundary internal test repeated five times — PASS, 1/1 each run; `git diff --check` — PASS.
- 11C poll reached the Yamux reply wait with entry mutex uncontended; cancellation released the operation, all 64 application permits were subsequently obtainable, the 65th open was rejected at the existing limit, and a later data exchange succeeded. Yamux session remained operational; both drivers terminated after normal test removal.
- 11A publication cancellation while waiting for the private global map mutex — initially NOT VERIFIED; subsequently verified in the focused 11A section below.
- ACTIVE-TUNNEL-11B internal test `open_waiting_for_entry_mutex_can_be_cancelled_without_poisoning_session` — PASS, repeated five times (1/1 each run). A real authenticated mTLS/Yamux session was published; the private entry mutex was held, `open_stream` was explicitly polled to `Pending`, then dropped. After releasing the lock, lookup succeeded, a new stream exchanged exact bidirectional payloads, normal removal completed, and both Yamux drivers terminated.
- 11D cancellation while remove waits for the private global mutex — initially NOT VERIFIED; subsequently verified in the focused 11D section below. Source inspection confirms there is no asynchronous suspension between invalidation and map removal after lock acquisition.
- Full regression was not run. Loopback permission was used for targeted mTLS testing.

## Phase 4.2A.1.5c.3 — ACTIVE-TUNNEL-11A publication cancellation

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- Internal `publish_waiting_for_global_mutex_can_be_cancelled_without_consuming_capacity` — PASS, then repeated five additional times; 1/1 in every run.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 11/11 integration tests.
- `git diff --check` — PASS.
- ACTIVE-TUNNEL-11A used capacity 1 and a real authenticated loopback mTLS/Yamux session. The test held the private global `entries` mutex, explicitly polled `publish` to `Pending`, then dropped that actual future to cancel its owned authorized session. Once the mutex was released, public lookup returned `None`; the retained observers of that original cancelled session directly confirmed both Yamux drivers terminated within bounded timeouts, without explicitly closing the Agent first. A new independently authenticated session for the same installation then published successfully, demonstrating that cancelled publication consumed no capacity. Its stream exchanged exact binary payloads in both directions; normal removal was followed by bounded, direct observation of both Yamux drivers terminating. WebSocket pump cleanup was not directly observed and is inferred from the transport/session shutdown path.
- The suspension point is the await on the global registry mutex in `publish`; cancellation drops the future and its owned session before any map mutation. The critical section after mutex acquisition contains no await.
- Loopback permission was used. ACTIVE-TUNNEL-11D and full regression were NOT RUN at this checkpoint; 11D was verified in the focused section below.

## Phase 4.2A.1.5c.3c.4c.4 — ACTIVE-TUNNEL-11D removal cancellation

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains.
- Internal `remove_waiting_for_global_mutex_can_be_cancelled_without_invalidating_entry` — PASS, then repeated five additional times; 1/1 in every run.
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 11/11 integration tests.
- `git diff --check` — PASS.
- With capacity 1, a real authenticated loopback mTLS/Yamux session was published and its handle retained. The test held the private global `entries` mutex, explicitly polled `remove(&handle)` to `Pending`, then dropped the pending future. After unlocking, lookup still returned the original entry and the same handle opened a logical stream. Exact binary payloads were verified in both directions; the logical stream was closed.
- Normal removal returned `true`; subsequent lookup returned `None`, and opening through the retained handle returned `TunnelUnavailable`. Both Yamux driver observers directly confirmed termination within bounded timeouts.
- Source-level invariant (not a separate runtime cancellation observation): `remove` has one asynchronous suspension point, `self.entries.lock().await`. After acquisition, handle upgrade, invalidation in `remove_matching_entry`, map removal, unlock and drop are synchronous with no intervening `.await`. The runtime test exercises cancellation before mutex acquisition; it does not cancel between invalidation and map removal because no such suspension point exists.
- Test setup is shared with 11A through a private authenticated loopback mTLS/Yamux helper. No public registry state or authentication boundary was changed. Full regression and 11D cancellation at any hypothetical post-acquisition point were not run.

## Phase 4.2A.1.5c.3c.5 — Active Tunnel Registry final acceptance

**Status: PASS / CLOSED for the isolated Active Tunnel Registry prototype scope.** This final checkpoint supersedes earlier “full regression not run” notes above.

### Implementation review

- Authorized `AuthorizedGatewayYamuxSession` ownership transfers into the bounded registry; installation ID, tenant context and certificate fingerprint come from the authenticated session, never from publication request data.
- Publication is atomic under the global map mutex, enforces duplicate and configured capacity limits, and drops rejected sessions after releasing the lock. No network I/O or session await occurs while holding the global map mutex.
- Handles retain immutable trusted metadata and only a private `Weak` reference to session state. Conditional removal requires installation identity and exact private `Arc` state identity; stale handles cannot remove a later publication. Invalidation is irreversible.
- Stream opening uses the existing unified five-second timeout across entry-lock acquisition and Yamux admission. Cancellation tests cover registry mutex waits and stream permit/open waits without changing limits or deadlines.
- Existing mTLS identity authorization, registration handshake, WSS/Yamux transport construction and compile-fail API boundaries remain intact. No production implementation behavior changed in the final acceptance checkpoint; the only Rust diff is private test setup/tests and corrected explanatory comments.

### Verification

- `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; existing unused `h2` dependency warning remains unchanged.
- `cargo test --locked --all-targets` — PASS: 17 unit tests and 95 integration tests passed; 0 failed or ignored. `main.rs` contained 0 tests. The 95 integration cases were distributed across 11 test binaries, including 11 active tunnel registry tests.
- `cargo test --locked --doc` — PASS: 5 compile-fail doctests passed; 0 failed.
- Total executed: 117 passing test cases (17 unit, 95 integration, 5 doctest); no failures or ignored cases.
- `git diff --check` — PASS.

ACTIVE-TUNNEL-01 through 09, 10A/10B, and 11A through 11D are PASS in their documented scopes. Cancellation of publication and removal while waiting for the global mutex leaves registry state unchanged. The tests directly observed Yamux driver termination after cancelled publication and after normal removal. WebSocket pump termination was not directly observed in these registry scenarios and is not claimed.

Remaining limitations: automatic cleanup of disconnected published tunnels is not yet verified; automatic reconnect, generation fencing and installation-specific HTTP routing are not implemented; lookup is not end-user authorization; production deployment and WAN behavior are outside this acceptance scope. No production or Surveillance data/deployment was used, and no commit or push was made.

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

## Phase 4.2A.1.5c.3a — Authorized Yamux session API

The prototype now provides `RegisteredGatewayConnection::into_authorized_yamux_session`, which consumes the connection returned by successful mTLS authorization and registration. It transfers that WebSocket into the existing bounded `WsByteStream` and Gateway/server `YamuxSession`, retaining the registry-derived installation context and certificate fingerprint in a typed wrapper with private fields. The API has no independent transport/context constructor. Raw `YamuxSession` values remain available for transport experiments and are not typed as authorized sessions.

Current validation for this API: `cargo fmt --all` PASS; `cargo fmt --all -- --check` PASS; `cargo check --locked --all-targets` PASS with the existing unused `h2` warning; `cargo test --locked --test authorized_yamux_session -- --nocapture` PASS (AUTH-YAMUX-01, 1 passed, 0 failed); `git diff --check` PASS. The first in-sandbox test attempt was blocked by loopback permission; the exact filtered test passed when rerun with loopback permission.

AUTH-YAMUX-01 used the real loopback mTLS acceptor, trusted certificate registry, Gateway and Agent registration functions, and authorized session conversion. It verified Gateway/server and Agent/client roles through a successful Gateway-opened stream, exact deterministic binary payloads in both directions, registry-derived installation and tenant UUIDs, the authenticated certificate fingerprint, and termination of both Yamux drivers after closing the stream and dropping the sessions.

Required focused integration acceptance before session ownership is used: (1) only a successful registered Gateway connection can produce the authorized wrapper; (2) a raw/arbitrary WebSocket cannot be paired with an independently supplied context; (3) installation A's context remains bound to A's transport and cannot be applied to B's transport; (4) the wrapper exposes only bounded Yamux stream operations and metadata from the registration result; (5) the infallible consuming constructor either returns the complete wrapper or panics before exposing one, and dropping the wrapper terminates its WebSocket pumps and Yamux driver; and (6) the Gateway/server Yamux role and existing byte/stream limits remain unchanged. Ownership publication, routing, duplicate replacement, reconnect and generation fencing remain deferred.

## Phase 4.2A.1.5c.3b.2a — AUTH-YAMUX-02 public API boundary

Validation: `cargo fmt --all` PASS; `cargo fmt --all -- --check` PASS; `cargo check --locked --all-targets` PASS with the existing unused `h2` warning; `cargo test --locked --doc` PASS (5 compile-fail doctests, 0 failed); `git diff --check` PASS. No integration or full regression tests were run for this checkpoint.

The five compile-fail cases verify: direct struct construction of `RegisteredGatewayConnection` is blocked by private fields; direct struct construction of `AuthorizedGatewayYamuxSession` is blocked by private fields; consuming a registered connection prevents reuse by move semantics; `VerifiedAgentTls` cannot be constructed outside the TLS module; and `AuthenticatedAgentIdentity` cannot be fabricated through its private fingerprint field. Imports and type references compile far enough for each example to fail at the intended privacy or ownership boundary. The public API exposes borrowed trusted context and fingerprint getters but no setters, mutable fields, or transport/context conversion constructor.

## Phase 4.2A.1.5c.3b.2b — AUTH-YAMUX-03 installation context binding

Validation: `cargo fmt --all` PASS; `cargo fmt --all -- --check` PASS; `cargo check --locked --all-targets` PASS with the existing unused `h2` warning; `cargo test --locked --test authorized_yamux_session -- --nocapture` PASS (AUTH-YAMUX-01 and AUTH-YAMUX-03, 2 passed, 0 failed); `git diff --check` PASS. The focused test required loopback permission; no full regression suite was run.

AUTH-YAMUX-03 established two independent loopback mTLS and registration connections using distinct Agent certificates mapped to enabled installation A and B records with different tenant UUIDs. Both authorized Yamux sessions remained active concurrently. Each wrapper reported only its own registry-derived installation ID, tenant set and certificate fingerprint. Distinct binary requests and responses reached their corresponding Agent connection; while A's stream was active, Agent B accepted no stream. After closing A and observing both A Yamux drivers terminate, B completed another bidirectional stream exchange. Closing B then terminated both B drivers. This verifies transport/context association and isolation only; it does not test routing, end-user authorization, reconnect or generation fencing.

## Phase 4.2A.1.5c.3b.3 — AUTH-YAMUX-04 resource limits and lifecycle

Validation: `cargo fmt --all` PASS; `cargo fmt --all -- --check` PASS; `cargo check --locked --all-targets` PASS with the existing unused `h2` warning; `cargo test --locked --test authorized_yamux_session -- --nocapture` PASS (AUTH-YAMUX-01, AUTH-YAMUX-03 and AUTH-YAMUX-04, 3 passed, 0 failed); `git diff --check` PASS. Loopback permission was required. No limits were changed and no full regression suite was run.

AUTH-YAMUX-04 established a real registered mTLS session and opened all 64 application-level Gateway stream permits while accepting each corresponding stream promptly on the Agent side. The next open returned `application stream limit reached`, while an existing stream still carried an exact response. Closing and dropping one selected stream restored one permit; a replacement stream exchanged exact binary payloads. The installation UUID and certificate fingerprint remained unchanged. Dropping both sessions terminated their Yamux drivers, and the Agent WebSocket byte-stream observer confirmed pump task termination.

## Phase 4.2A.1.5c.3b.4 — Authorized Yamux session full regression

Validation: `cargo fmt --all -- --check` PASS; `cargo check --locked --all-targets` PASS with the existing unused `h2` warning; `cargo test --locked` PASS: 12 unit tests, 84 integration tests and 5 compile-fail doctests passed (101 total, 0 failed); `git diff --check` PASS. An initial sandbox run reached 12/12 unit tests but all 7 mTLS registration tests failed at loopback bind with `PermissionDenied`; rerunning the full command with loopback permission passed. No regression failure remained.

Cleanup evidence is scoped precisely: AUTH-YAMUX-04 directly observed termination of the Agent-side WebSocket pump tasks through `WsTaskObserver` and termination of both Yamux drivers through their observers. Gateway-side WebSocket pump cleanup follows from the driver dropping its owned byte stream, but was not independently observed with a Gateway pump observer. The existing resource/backpressure suite's dedicated task cleanup cases also passed in the full run.
