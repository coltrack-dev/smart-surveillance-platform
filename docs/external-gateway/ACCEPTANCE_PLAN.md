# Acceptance plan

## Phase 4.2B.1 — Production transport core extraction

**Structure:** `gateways/gateway-transport-core` is a standalone Cargo package (`gateway-transport-core`) with `src/lib.rs`, production transport modules, integration tests, and its own `Cargo.lock`. The repository intentionally has no new root Cargo workspace. Future `external-gateway` and `gateway-agent` executables can each depend on this package by path, without coupling to `experiments/` or the Java services / `agents/video-ingest-agent`.

The accepted Phase 4.2A source and its 13 integration test targets were promoted to the production package. The experiment directory and this append-only historical acceptance record remain intact. Public module APIs retain verified construction paths: Agent identity comes from TLS peer certificate verification and fingerprint authorization; registration resolves installation identity before a registered connection can create the authorized Yamux session. Test probes and unchecked constructors remain crate-private. The library currently exposes module-level interfaces needed by the future consumers; test-only observers are confined to integration tests or crate-private APIs.

**Validation:** `cargo fmt --manifest-path gateways/gateway-transport-core/Cargo.toml -- --check` — PASS; `CARGO_BUILD_JOBS=1 cargo check --manifest-path gateways/gateway-transport-core/Cargo.toml --locked --all-targets` — PASS; `CARGO_BUILD_JOBS=1 RUST_TEST_THREADS=1 cargo test --manifest-path gateways/gateway-transport-core/Cargo.toml --locked` — PASS: 33 unit tests, 116 integration tests, and 5 compile-fail doctests (154 passed, 0 failed, 0 ignored); `git diff --check` — PASS. The isolated full-regression run initially encountered `UnexpectedEof` in `heartbeat_02`; its exact isolated rerun passed, and a complete sequential rerun passed all 154 cases. The `h2` dependency and source remain unchanged; Cargo emits the pre-existing unused-dependency warning. Test count matches the accepted Phase 4.2A baseline exactly, with all real transport targets preserved.

**Remaining integration:** executable composition/configuration, production certificate provisioning and rotation, public HTTPS ingress/browser authorization, deployment/operations, and WAN acceptance remain future work. No Gateway or Agent executable is added by this phase.

## Phase 4.2B.2 — Executable composition (implementation in progress)

Two independent packages now exist at `gateways/external-gateway` and `gateways/gateway-agent`, each depending on `gateway-transport-core` by local path. The Gateway composes mandatory mTLS, installation fingerprint authorization, authenticated registration, authorized Yamux and active-tunnel publication; it bounds concurrent handshake tasks and binds the existing HTTP routing component only to a loopback address. The Agent composes the existing verified TLS client configuration and reconnect supervisor with fixed socket/upstream settings. Both accept a 64 KiB bounded UTF-8 `key=value` config and reject duplicate/unknown keys. They handle Ctrl-C and Unix SIGTERM.

**Checks executed so far:** Gateway `CARGO_BUILD_JOBS=1 cargo check --locked --offline` — PASS; Agent `CARGO_BUILD_JOBS=1 cargo check --offline` — PASS (the lockfile was generated offline after adding the direct `tokio-rustls` dependency); `git diff --check` — PASS. Formatting was applied to both packages. These are compile/static results only.

**Not yet accepted:** no actual process-level loopback acceptance has been run. In particular, invalid-config startup, unauthorized certificate rejection, authorized Agent publication, HTTP GET/POST and concurrent payload routing, reconnect after Gateway restart, duplicate installation, bounded-handshake behavior, installation isolation, and clean process shutdown are NOT RUN. The Gateway currently has one configured installation entry, and its loopback HTTP listener uses the library's experimental installation-selector routing; it is not an Internet-facing listener. Shutdown/task-join behavior needs runtime verification and refinement before this phase can be marked closed. No runtime acceptance or phase closure is claimed here.

## Phase 4.2B.2c.2 — Multi-installation loopback routing

The Gateway accepts repeated `installation=INSTALLATION_UUID|TENANT_UUID|FINGERPRINT[,FINGERPRINT...]` entries, while retaining the previous single-installation keys. It constructs the existing `InstallationRegistry`; canonical UUID, tenant, enabled-state, fingerprint format, duplicate installation and duplicate fingerprint rules remain owned by that registry. Configuration remains bounded to 64 KiB and unknown keys remain rejected. The two-installation example is `gateways/external-gateway/example.conf`.

**Runtime evidence:** one built Gateway and two independently mTLS-authenticated Agent processes were started against ephemeral loopback CA/certificates and two local HTTP upstreams. Gateway log: `event=gateway_started ... installations=2`, followed by two `event=tunnel_published` records. GET responses were `upstream-A-get-exact` and `upstream-B-get-exact` for their respective installation selectors. Binary POST requests containing NUL returned `upstream-A:binary-0-\x00-exact` and `upstream-B:binary-1-\x00-exact` exactly. Twenty interleaved concurrent GET requests returned only the corresponding upstream marker. Agent A received SIGTERM and exited 0; Agent B continued returning its exact response. Gateway and Agent B then received SIGTERM and each exited 0. All test processes and both upstream fixtures were stopped. Loopback HTTP requests bypassed inherited proxy settings.

**Validation:** Gateway configuration unit tests 2/2 PASS; Gateway `cargo check --locked --all-targets` PASS; Gateway formatting and `git diff --check` PASS. The full transport regression was not run. Invalid config size boundary, unauthorized Agent, duplicate process-level installation, reconnect, and handshake saturation remain NOT RUN.

## Phase 4.2B.2d.1 — Process-level recovery and authorization

Reused the existing `/tmp/phase42b2c2-ae0efxjy` two-installation certificates/configuration and built Gateway/Agent binaries; no source or binary rebuild was needed. Both Agents initially routed exact GET and binary POST bodies to their own upstreams. Gateway was sent SIGTERM and restarted on the same TCP/loopback HTTP addresses while both Agent processes remained alive. Both autonomously reconnected; fresh Gateway logs contained two more `event=tunnel_published` records (four total across the two Gateway lifetimes). Exact GET and NUL-containing POST payloads passed for both installations after restart.

A third Agent used a valid CA-signed certificate with an unauthorized fingerprint and was rejected with `Unauthorized(AgentNotAuthorized)`; the authorized tunnels continued routing. A second CA-signed certificate explicitly authorized for Installation A then repeatedly attempted the already active installation. Gateway logged repeated `DuplicateInstallation` publication rejections; the original A Agent continued exact GET/POST responses, and B remained operational. The Gateway log recorded nine rejection events during these repeated attempts; not all were duplicate rejects because the unauthorized Agent also retried. All six process instances started during the scenario, including both Gateway lifetimes, exited with status 0 after SIGTERM. Test upstreams were stopped and temporary listeners released. Loopback requests used a proxy-free HTTP opener.

This process run accepts Gateway restart/reconnect, valid-CA unauthorized fingerprint rejection, duplicate installation non-replacement and continued installation isolation for this loopback fixture. It does not accept handshake saturation or WAN behavior. No transport regression was run.

## Phase 4.2B.2d.2 — Configuration rejection and handshake admission

Actual Gateway binary invalid-config runs all exited 1 before the `gateway_started` log/listener startup for: file over 64 KiB, unknown key, invalid installation UUID, invalid tenant UUID, invalid fingerprint, duplicate installation UUID, duplicate fingerprint across installations, and non-loopback HTTP bind. Actual Agent binary likewise exited 1 before `agent_started` for: file over 64 KiB, unknown key, invalid installation UUID and invalid Gateway socket address. No runtime listeners were opened by the invalid Gateway configurations.

For bounded admission, Gateway ran with `max_handshakes=1`, one authorized Agent tunnel, and one TCP peer holding a partial TLS record. Four additional TCP connections were closed; Gateway logged four `connection_rejected reason=admission_full` events. The established installation A HTTP route continued returning its exact `admission-live` body during saturation. After closing the partial handshake socket, a second authorized Agent (installation B) connected and published; B returned the distinct exact `admission-B` response, demonstrating admission capacity recovery. Gateway and both Agent processes exited 0 on SIGTERM. All temporary sockets and local upstream servers were closed.

The HTTP test client disabled inherited proxy settings. No full transport regression was run. This acceptance uses actual process binaries and loopback fixtures; it does not establish WAN admission behavior.

## Phase 4.2B.2e — Final executable regression

Final checks were run against the current source for all three independent Cargo packages. Formatting (`cargo fmt --all -- --check`) and `cargo check --locked --all-targets` passed for `gateway-transport-core`, `external-gateway`, and `gateway-agent`. Full `cargo test --locked` results: transport-core **155 passed** (34 unit tests, 116 integration tests, 5 compile-fail doctests), Gateway **2 passed**, Agent **0 tests defined / no failures**. No tests were ignored. The production transport crate retains the existing unused `h2` dependency warning; its manifest entry was not changed. Experimental compatibility facade `cargo check --locked` passed with existing unused-workspace-dependency warnings.

Final review: the two executables use only the local `gateway-transport-core` transport implementation. Production heartbeat defaults remain 15 s / 10 s. Agent mTLS is mandatory, Gateway HTTP ingress rejects non-loopback binds, and handshake admission is finite/configurable (default 64; maximum 1,024). Configuration reads stop at 64 KiB before parsing. Graceful Gateway shutdown joins registration tasks, removes active tunnel handles, drains HTTP connections for two seconds then aborts/joins remaining connections, and has a five-second HTTP-task forced-abort fallback. Agent shutdown signals the existing supervisor and waits up to five seconds. No temporary certificates, runtime fixture files or diagnostic instrumentation were added to the repository; ephemeral runtime materials remained under `/tmp`.

Process acceptance is actual executable evidence but only on loopback. WAN timing and deployment behavior are unqualified. Public browser HTTPS ingress, end-user authorization/routing, certificate provisioning/rotation/revocation, and deployment packaging/operations remain deferred. The Gateway loopback HTTP selector remains a demonstration route hint, not public authorization. No Phase 4.2B.3 work is included.

## Phase 4.2B.3a — Nginx edge validation and runtime smoke

**Status: PASS for the isolated loopback edge smoke only; public deployment remains NOT ACCEPTED.** The existing edge example was concretized with temporary certificates/configuration and validated in the pinned official image `nginx:1.28.0-alpine` (digest `sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284`). `nginx -V` reported built-in `--with-stream` and `--with-stream_ssl_preread_module`; `nginx -t` reported syntax OK and configuration test successful. No system Nginx was installed and no existing application container was changed.

Nginx ran as a dedicated container with host networking so its upstream connection reached the Gateway HTTP listener still bound exclusively to `127.0.0.1`. Every test listener used a temporary unprivileged loopback port (front `127.0.0.1:40683` in the recorded run); the fixture did not expose a public socket. The existing Gateway/Agent executable binaries and previously generated, still-valid two-Agent mTLS fixture were reused. A separate temporary browser CA and a SAN certificate for `browser-a.example.invalid` and `browser-b.example.invalid` were used. Both browser hosts resolved to independent fixed Agent upstreams.

**Runtime evidence:** Gateway logged `event=gateway_started ... installations=2` followed by two `event=tunnel_published` records. Browser TLS validation with the temporary browser CA succeeded. GET returned `200 upstream-A-get-exact` for A and `200 upstream-B-get-exact` for B. Binary POST returned `200 upstream-A:phase42b3a-binary-A-\x00\xff-exact` and `200 upstream-B:phase42b3a-binary-B-\x00\xfe-exact`; comparisons were byte-for-byte. Sending installation B's selector header to browser host A still returned A's exact response. A browser request using the Agent CA instead of the browser CA failed certificate validation. Host A SNI with Host B returned `421 Misdirected Request`. Unknown SNI was closed before a server certificate was presented; Nginx logged an empty dynamic upstream and transferred zero bytes. An Agent TLS/WebSocket request without a client certificate received TLS alert `certificate required`, no WebSocket `101`, and Gateway logged `peer sent no certificates`; both authorized tunnels remained published. Gateway, both Agents and the Nginx container exited with code 0 after bounded SIGTERM/stop cleanup. Proxy settings were bypassed for the loopback browser requests.

This used temporary echo upstreams as an isolated routing fixture. No real protected application route or user session was exercised, so this is not user/tenant authorization acceptance. Existing application authorization remains authoritative and production paths without it must stay denied. At the 3a checkpoint, duplicate Host, ambiguous framing, unsupported Upgrade/CONNECT, and recording/internal route cases were still pending; Phase 4.2B.3b records their loopback results. Public certificates/binds, rate policy, browser session/OIDC, Keycloak/HLS, WAN behavior and certificate lifecycle remain unaccepted. Hostname-to-installation mapping and Agent mTLS are not browser user authorization.

## Phase 4.2B.3b — HTTP ingress security acceptance

**Status: PASS for raw HTTP parser/security cases and production fail-closed behavior on the isolated loopback fixture.** Reused the Gateway/Agent binaries, the accepted two-installation mTLS fixture and the same pinned Nginx image digest. Both the final production example and a temporary test-only overlay passed `nginx -t`. The overlay existed only under `/tmp`; it added one `/__phase42b3b_test__/` route to exercise the existing named proxy/header policy through temporary echo upstreams. Production configuration was tested unchanged and never enabled this route.

Raw HTTPS request results through the overlay: duplicate Host, conflicting duplicate Content-Length, Content-Length plus Transfer-Encoding, invalid Content-Length framing, CONNECT, absolute-form request target, unsupported WebSocket Upgrade, missing Host and malformed Host each returned HTTP 400. Before the fix, absolute-form returned HTTP 200 and incremented upstream A's request count. After the fix, all nine cases returned 400 and the A/B counter delta was `[0, 0]`.

The overlay's positive controls returned exact GET bodies for A and B and exact binary POST bodies including NUL and non-UTF-8 bytes. A request with duplicate forged installation selectors still routed to host A's configured upstream. The upstream observed `Host: localhost:<fixed-upstream-port>`, `X-Forwarded-For: 127.0.0.1`, `X-Real-IP: 127.0.0.1`, `X-Forwarded-Host: browser-a.example.invalid`, `X-Forwarded-Proto: https`, and `X-Forwarded-Port: 443`. It did not receive `Forwarded`, the client selector, spoofed `X-Tenant-ID`, `X-User-ID`, `X-Authenticated-User`, `X-Auth-Request-User`, `X-Remote-User`, `X-Forwarded-Client-Cert`, or the forged X-Forwarded/X-Original/X-Rewrite values.

Recording route variants (case changes, encoded slashes, dot segments, duplicate slashes and legacy recording paths) and internal/actuator/metrics/prometheus/acceptance variants returned 404 in the overlay, with upstream counter delta `[0, 0]`. The production example was then started without the test overlay: `/api/v1/cameras`, `/api/v1/broadcasts`, `/api/v1/recordings`, `/api/playback/...`, `/broadcast-play/...`, `/ws`, the OIDC discovery path, and an unmatched path all returned 404; both upstream counters remained `[0, 0]`. This confirms the sample is fail-closed for application routes until an authorization-aware route allowlist is explicitly integrated.

The demonstrated corrections are limited to the edge example: reject absolute-form request targets; make the default browser location return 404; keep the proxy target as an inaccessible named location for future reviewed routes; and strip tenant/user/client-certificate identity headers in addition to overwriting forwarding identity. Nginx config validation passed. Both Agents returned code 0 on SIGTERM; Gateway and the two Nginx containers were stopped, and a filtered `docker ps -a` check found no remaining test containers. Temporary upstream listeners and certificates were removed. No transport source, executable binary or dependency changed.

**Remaining limitations:** no real user/session authentication, tenant authorization, Keycloak, HLS, public DNS/TLS, WAN or deployment was exercised. No application route is enabled by the sample pending explicit authorization integration. Duplicate Host and framing cases were checked against this Nginx version only. Production certificate lifecycle, ingress rate policy, duplicate-header behavior beyond the listed probes and deployment firewall/source trust remain open. The earlier Phase 4.2B.3a basic TLS/SNI acceptance was not repeated; GET and binary POST were repeated because the ingress configuration changed.

## Phase 4.2B.4 — Certificate provisioning and installation registration

**Status: PASS for the administrative CLI and isolated loopback process acceptance.** Added `gateways/gateway-admin`, a standalone CLI using the existing `gateway-transport-core` installation registry and certificate fingerprint type. It creates/inspects the Agent CA, registers installations and tenant metadata, generates the Agent-side key/CSR, issues constrained client certificates, authorizes/removes certificate fingerprints, and emits validated Gateway/Agent configurations. The new Gateway `registry_mode=explicit` supports deliberate empty-registry fail-closed operation. Gateway configuration now accepts the existing comma-separated tenant-set representation on each authorized installation line.

**Focused test results:** `cargo test --offline --locked --manifest-path gateways/gateway-admin/Cargo.toml` — **4 passed, 0 failed**; `cargo test --offline --locked --manifest-path gateways/external-gateway/Cargo.toml` — **4 passed, 0 failed**, including validation of the checked-in explicit multi-tenant Gateway example and empty explicit registry mode. The first admin test attempt exposed a missing newline in the generated unit-test fixture; after correcting that fixture, all four tests passed. No transport-core source or tests changed, so the full transport-core regression was not repeated.

**Actual executable process evidence:** built `gateway-admin`, `external-gateway`, and `gateway-agent` from their package lockfiles. With fresh temporary OpenSSL credentials, the actual CLI created and inspected a 30-day Agent CA; two canonical installations were registered and received independently generated installation-side RSA keys/CSRs and 2-day client certificates. Admin export produced mode-0600 explicit Gateway configuration with two authorized installations. The actual Gateway logged `event=gateway_started ... installations=2`, then two `event=tunnel_published` events. Both actual Agent processes authenticated using mandatory mTLS. Through the loopback Gateway listener, GET returned the exact distinct upstream bodies for A and B, and binary POST bodies containing NUL and non-UTF-8 bytes were returned byte-for-byte with their respective upstream markers.

**Rotation and authorization evidence:** issued a new A key/certificate while the old fingerprint remained authorized; exported the overlap and restarted Gateway before switching A (the Gateway registry is a startup snapshot). Both old Agent A and unaffected B reconnected under the overlap. After stopping old A, the new certificate published and both installations continued returning their exact upstream responses. Removed the old fingerprint, exported final authorization, and restarted Gateway; both Agents reconnected and exact binary POSTs still passed. A process using A's old CA-signed certificate was rejected with `Unauthorized(AgentNotAuthorized)` after the restart; B continued routing, and A reconnected after restarting it with the new certificate. A third certificate signed by the same Agent CA but with its fingerprint removed from authorization was also rejected while A and B remained operational. Invalid UUID and duplicate installation registration commands returned nonzero. The CA-signed-but-unregistered test used a pending third installation, so its certificate SAN/UUID were valid while its fingerprint was absent from Gateway authorization.

The final process run observed 9/9 child-process exit codes `0` after SIGTERM. The fixture used only 127.0.0.1 listeners, temporary independent Agent and Gateway trust roots, two fixed HTTP upstreams, and an isolated temporary admin state directory. It created no repository credentials or runtime data. Sanitized Gateway lifecycle output included startup, tunnel publication and unauthorized Agent rejection; no payload, key or certificate material was logged. The first sandbox attempt could not bind loopback and was cleaned; the accepted run used the explicitly permitted isolated loopback execution. Two exploratory runtime attempts had fixture sequencing errors (applying overlap only after the switch, then stopping a stale process handle); correcting the fixture produced the successful run above and did not require a product change.

A separate actual CLI run checked the rollback authorization path and output permissions: Agent CA private key and Agent private key were mode `0600`, CSR was mode `0644`, existing CA output was not overwritten, duplicate authorization/installation and malformed UUIDs were rejected, and a previously removed certificate could be re-authorized after CA/EKU/SAN validation. Temporary credentials were removed with their fixture directory.

Focused review added a pre-issuance check that the Agent CA certificate is a valid self-signed CA with the required constraints/key usage and that its public key matches the mode-0600 signing key. The CLI suite remained **4/4 PASS** after this change. A post-review actual process smoke created a fresh CA, issued an Agent certificate after those checks, published the mTLS tunnel, returned exact GET and binary POST payloads, and observed Gateway and Agent SIGTERM exit codes `0/0`. Its one-installation fixture supplemented, rather than replaced, the preceding two-installation rotation/revocation process run.

**Operational model and limitations:** administrative records/config are bounded to 64 KiB, state is mode 0600 in a mode-0700 directory, CLI writers use a local create-new lock, and state/config writes use atomic replacement. CA and Agent keys are unencrypted PEM mode 0600; the CA key must remain in offline administrative custody outside runtime deployments. Encrypted backup/HSM custody is an operator responsibility. Fingerprint removal is not CRL/OCSP revocation and takes effect only after the exported config is installed and Gateway restarts; that restart terminates all active sessions and unaffected Agents reconnect. No live registry reload, selective active-session eviction, public enrollment API, automated key delivery, or uninterrupted rotation is implemented. Rotation requires one active Agent per installation and a Gateway restart to apply each configuration stage. Browser TLS provisioning is separate. Operator commands, rollback, state concurrency assumptions, and residual limits are documented in [`GATEWAY_ADMIN.md`](GATEWAY_ADMIN.md). Acceptance remains loopback-only; WAN qualification, production key custody/deployment, browser user authorization and full platform integration remain open.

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

Remaining limitations at the registry checkpoint: automatic cleanup of disconnected published tunnels is not yet verified; automatic reconnect, generation fencing and installation-specific HTTP routing were not yet implemented; lookup is not end-user authorization; production deployment and WAN behavior are outside this acceptance scope. No production or Surveillance data/deployment was used, and no commit or push was made.

## Phase 4.2A.1.5c.3d — Installation-specific HTTP routing

The existing HTTP/1.1 forwarding pipeline now supports two modes: the original single-session experimental mode and registry-routed mode. `HttpGateway::serve_with_registry` accepts an `Arc<ActiveTunnelRegistry>` and remains loopback-only. In registry mode, the client supplies exactly one canonical lowercase UUID in `x-experimental-installation-id`; the Gateway parses it, removes the header, calls `ActiveTunnelRegistry::lookup`, and opens the stream only through that handle. Missing, malformed, duplicate or unknown selectors fail closed. No alternate installation is tried.

The selector is untrusted routing input for this isolated prototype. It does not establish Agent identity, user identity, tenant membership, or authorization. Agent identity and installation metadata still come only from the existing mTLS/registration boundary. The selector never chooses an upstream: each Agent's existing `TcpForwarder` remains configured with its own fixed local `SocketAddr`, and the Gateway retains the configured fixed upstream `Host`. The selector is stripped before the Agent/upstream receives the request. Existing platform user and tenant authorization remains required outside this prototype.

| Route scenario | Runtime evidence | Result |
| --- | --- | --- |
| ROUTE-01 — A reaches only upstream A | Two independently authenticated sessions; response marker and per-upstream hit counts | PASS |
| ROUTE-02 — B reaches only upstream B | Distinct response marker and hit counts | PASS |
| ROUTE-03 — unknown installation rejected | 404 with unchanged upstream hit counts; missing, malformed and duplicated selectors returned sanitized 400 | PASS |
| ROUTE-04 — concurrent A/B requests remain isolated | Four concurrent requests returned the matching installation-specific markers | PASS |
| ROUTE-05 — removal prevents later A use while B remains live | Removed A returned 404 without upstream access; B still returned its own marker | PASS |
| ROUTE-06 — incremental response through selected tunnel | A's gated 2 MiB body delivered an initial verified chunk before release, then all bytes matched the deterministic pattern | PASS |

HTTP errors in registry mode: missing selector `400 installation selector required`; malformed/duplicate selector `400 invalid installation selector`; unknown installation `404 installation tunnel not found`; unavailable/invalidated handle `502 installation tunnel unavailable`; stream capacity exhaustion `503 installation stream capacity exhausted`; stream-open timeout `504 installation stream open timed out`; upstream connection failure `502 upstream connection failed`. Bodies are static and contain no certificate, registry, credential, or transport details. If removal wins before lookup, the installation is unknown (404); if a handle was selected and invalidation wins before open, it is unavailable (502). Legacy single-session mode retains its previous `502 gateway tunnel unavailable` body.

### Phase 4.2A.1.5c.3e — Authorized tunnel end-to-end acceptance

Runtime evidence extends the two-installation route test with a third independently authenticated session whose fixed Agent upstream is closed. Actual loopback HTTP responses were observed: unknown installation 404; missing, malformed and duplicated selector 400; exhausted A stream permits 503; held-session open timeout 504; abrupt physical loss of selected A tunnel 502; unavailable fixed Agent upstream 502. Response bodies were the documented static messages and contained no upstream address, credential, certificate fingerprint, or registry/transport details. Unknown, invalid-selector, capacity and tunnel-loss failures did not route to another installation. The unavailable-upstream case likewise returned the generic 502 and left both healthy upstream hit counts unchanged.

The per-session 64 Yamux stream permits were held deterministically through authorized handles. A's request returned 503, B continued successfully, and dropping the held streams restored A. An incremental 2 MiB binary request was verified byte-for-byte by A's upstream, which observed the first chunk before the request producer gate was released. For response cancellation, the client consumed one verified chunk and dropped the body; the gated upstream producer was then dropped, and a subsequent A request succeeded. For physical tunnel loss, an abortable TCP proxy closed both sockets during a separately gated response; the response terminated after the verified 16 KiB prefix, both A Yamux drivers terminated under bounded observers, a later A request returned 502, and B remained available. These are abrupt disconnect results, not evidence about silent network failure. Yamux termination was directly observed; WebSocket pump cleanup remains inferred and is not claimed as directly observed.

| Scenario | Result |
| --- | --- |
| Runtime HTTP errors listed above, with sanitized bodies and no fallback | PASS |
| Per-session stream capacity exhaustion and recovery; B stays available | PASS |
| Registry-mode incremental request and response integrity | PASS |
| Client cancellation during response streaming and subsequent resource recovery | PASS |
| Abrupt physical loss during active response; A fails closed and B remains available | PASS |
| Exact saturation of all 32 global pending-open semaphore permits and runtime proof of the queue bound | PASS — private test observer confirmed 32 acquired plus 32 waiting opens and 64 active HTTP connections |
| Excess valid request waits, malformed selector still returns 400, cancellation recovers a permit | PASS — 33rd valid request remained pending; missing selector returned 400; cancelling an acquired A open allowed queued B to complete |
| Cross-installation admission isolation/availability implication | PASS — B was queued behind A's global permits, then completed after cancellation while A's session lock remained held |

Admission source inspection and runtime instrumentation establish the exact lifecycle. Registry mode parses/rejects the selector before admission, then acquires one of 32 global permits before registry lookup. The permit covers lookup plus `handle.open_stream()` including its per-entry lock and Yamux stream creation. It is released on return, error, timeout, or cancellation; it does not cover upstream HTTP connection handshake, request-body forwarding, or response streaming. Excess callers wait asynchronously rather than being rejected while the semaphore is open. Cancellation of a waiting caller removes it from the wait queue; cancellation of an admitted request releases its RAII permit, directly verified by a queued request acquiring it.

The test-only private observer confirmed 32 acquired and 32 waiting registry opens while 64 HTTP connection tasks were active. It also confirmed a valid 33rd request waited, malformed selector returned 400 before semaphore acquisition, and cancellation transferred admission to a queued request. The 64-operation bound follows from the listener accepting only while fewer than `MAX_HTTP_CLIENT_CONNECTIONS` (64) connection tasks are in its `JoinSet`; Hyper HTTP/1.1 runs one service request at a time on each connection. Thus at most 64 request handlers can be acquiring or waiting: 32 permit holders plus at most 32 waiters. Additional TCP clients can remain in the OS listener backlog but do not create Gateway request futures. In single-session mode, the bounded channel holds 32 stream requests; excess sends wait in at most the same 64 active HTTP/1.1 connection handlers, while the Gateway drains opens sequentially. The total application-level in-flight request bound is therefore also 64, with a different queue shape.

The semaphore is global, not installation-specific: runtime acceptance confirmed a healthy B request waited while A occupied all permits. This creates cross-install head-of-line delay under slow opens. After cancellation released an A permit, B succeeded while A's entry lock was still retained. No per-installation fairness or scheduling was added. The separate per-session Yamux stream limit remains 64.

Validation during Phase 3e.2: `cargo fmt --all` — PASS; `cargo fmt --all -- --check` — PASS; `cargo check --locked --all-targets` — PASS with the existing unused `h2` warning; deterministic admission test — PASS on the initial run and five additional consecutive runs; `cargo test --locked --all-targets` — PASS, 22 unit tests and 96 integration tests (118 total); `cargo test --locked --doc` — PASS, 5 compile-fail doctests; `git diff --check` — PASS. Total: 123 passing unit, integration and doctests. The earlier HTTP forwarding suite remains 13/13 and Active Tunnel Registry suite 11/11 in the full regression. **Phase 4.2A.1.5c.3e is PASS / CLOSED** for the experimental loopback acceptance. Existing limitations remain: the listener is loopback-only and selector is not end-user authorization; production HTTPS/browser ingress, automatic disconnected-entry cleanup, reconnect, generation fencing, WAN behavior and production deployment remain unverified or unimplemented.

The implementation reuses the existing proxy request/response code, streaming bodies, header filtering, fixed authority, connection limit, 32-entry pending stream bound, cancellation and timeout behavior. No production HTTPS termination, host-derived production routing, user authorization, reconnect, generation fencing, HTTP/2, or caching was added. The listener rejects non-loopback binds.

## Phase 4.2A.1.5d — Authorized tunnel security audit

Audit result: **PASS for the isolated loopback prototype**, with no Critical or High finding. One Medium local trusted-configuration resource issue was corrected by limiting each installation to 64 tenant IDs and 64 authorized certificate fingerprints. The caller still allocates the input vectors before registry validation; any future config reader must cap input bytes before deserialization. This is not a remotely reachable resource-exhaustion path in the current prototype.

Runtime security tests verify the existing mandatory mTLS, separate trust-root inputs, authenticated-leaf fingerprint identity, authorization before WebSocket upgrade, registration claim binding, disabled/unknown rejection, and inability to publish without the authorized session wrapper. Existing certificate tests confirm two leaf certificates sharing a public key yield distinct DER fingerprints. Rotation remains explicit trusted configuration overlap only.

New HTTP negative testing verifies CONNECT, absolute-form and Upgrade return 400 without opening an upstream connection. A CL+TE request was accepted by Hyper's parser, then observed at the upstream with only `Transfer-Encoding: chunked`, no `Content-Length`, and the decoded body; the forwarding hop therefore emitted one framing mode. Conflicting duplicate Content-Length returned 400 without upstream access. This is evidence for these tested inputs, not exhaustive parser fuzzing. Existing tests cover strict selector parsing/removal, no fallback, fixed upstream, hop-by-hop and Connection-nominated header filtering, streaming cancellation and sanitized failures.

Trust boundaries remain explicit: Agent authentication is not end-user authorization; installation routing is not tenant authorization; the experimental selector is untrusted; the loopback listener is not production public ingress; platform authorization remains authoritative. Recording access must not be routed externally without its separate authorization review. Mandatory production requirements remain HTTPS/browser ingress, user and tenant authorization, disconnected-entry cleanup, reconnect/generation fencing, certificate issuance/rotation/revocation and session eviction, production connection admission controls, and WAN/deployment acceptance.

Validation: `cargo fmt --all` and `cargo fmt --all -- --check` — PASS; `cargo check --locked --all-targets` — PASS with the existing unused `h2` warning; new nested-config bound unit test — PASS; new HTTP negative integration test — PASS; `cargo test --locked --all-targets` — PASS, 23 unit tests and 97 integration tests (120 total); `cargo test --locked --doc` — PASS, 5 compile-fail doctests; `git diff --check` — PASS. Total: 125 passing tests, 0 failures. The existing `h2` warning is unchanged.

## Phase 4.2A.1.5e — Authorized tunnel final closure

**Phase 4.2A.1.5 is PASS / CLOSED for the isolated experimental loopback prototype.** The accepted implementation, end-to-end routing/admission evidence, and focused security audit were reviewed together. The latest complete regression recorded above passed 23 unit tests, 97 integration tests, and 5 compile-fail doctests (125 total); no Critical or High findings were identified, and the Medium trusted-configuration collection bound was corrected. This closure does not imply production readiness.

Outstanding requirements: automatic cleanup of disconnected tunnels; reconnect and generation fencing; production HTTPS/browser ingress and end-user authorization; certificate issuance, rotation, revocation, and active-session eviction procedures; bounded production configuration input before deserialization; production connection admission controls; a strict public HTTP ingress framing policy; WAN and production deployment acceptance; and a separate recording authorization review. The experimental selector remains untrusted, and the loopback listener must not be exposed publicly.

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

## Phase 4.2A.1.6a.3.2 — RECONNECT-01–03 acceptance

- Test: `reconnect_01_to_03_physical_loss_cleanup_capacity_and_republication` in `tests/active_tunnel_registry.rs`.
- `cargo fmt --all` — PASS; `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; Cargo reported the existing unused `h2` dependency warning, and `h2` was left unchanged.
- Focused RECONNECT test — PASS, 1/1. `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 12 passed, 0 failed.
- Focused RECONNECT test repeated five additional times — PASS, 1/1 on each run (5/5).
- `git diff --check` — PASS.
- RECONNECT-01: after the abortable TCP proxy is physically disconnected, both Yamux observers report termination. The test waits until `registry.lookup(INSTALLATION)` returns `None` and asserts the entry is absent; no explicit `registry.remove` is called for the disconnected old session.
- RECONNECT-02: the registry has capacity 1. Following automatic removal of the old session, publication of the replacement succeeds, demonstrating recovered capacity.
- RECONNECT-03: the replacement uses the same installation ID and completes the existing mTLS/registration path. The new session exchanges exact binary request bytes `reconnected\0\x80\xfe` and reply bytes `reply\0\xff\x01`, verified with byte-for-byte equality.
- All network activity was confined to loopback and executed with loopback permission. No production code, resource limits, deadlines, authentication checks, dependencies, or `h2` configuration were changed. The full regression suite was not run.

## Phase 4.2A.1.6a.4 — RECONNECT-05–06 stale handles and installation isolation

- RECONNECT-05 extends `reconnect_01_to_03_physical_loss_cleanup_capacity_and_republication`: the original published handle and a clone are retained across physical disconnection, automatic cleanup, and republication for the same installation.
- Both stale handles reject `open_stream` with `TunnelInactive` or `TunnelUnavailable`; `registry.remove` returns `false` for each. Lookup continues to return the current entry, and the republished handle completes exact binary request/reply exchange.
- RECONNECT-06 is covered by `reconnect_06_failure_of_one_installation_preserves_the_other`, using separate authenticated certificate fingerprints and a capacity-2 registry. Installation B exchanges exact binary payloads before A's disconnection, after A is automatically removed, and after a new mTLS-authenticated A session is published. B's registry lookup retains its fingerprint and B's existing handle remains operational at each checkpoint. The replacement A session also completes an exact bidirectional binary exchange.
- Both RECONNECT tests — PASS, 2/2 in the focused run; the complete `active_tunnel_registry` integration suite — PASS, 13/13 after formatting.
- Both RECONNECT tests repeated five additional times — PASS, 2/2 on each run (10/10 repeated test executions).
- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS; `cargo check --locked --all-targets` — PASS with the existing unused `h2` dependency warning; `git diff --check` — PASS. `h2` remains unchanged.
- Loopback permission was used for all runtime integration runs. No production code, registry design, limits, deadlines, authentication boundaries, dependencies or full regression suite were changed/run.

## Phase 4.2A.1.6a.5 — RECONNECT-04 delayed automatic cleanup fencing

- Test: `active_tunnel_registry::tests::reconnect_04_delayed_cleanup_cannot_remove_republished_session` in `src/active_tunnel_registry.rs`.
- The test-only gate is captured by the real cleanup task at publication and suspends it immediately after `observer.wait_terminated()` and before registry/entry `Weak` upgrades and `remove_matching_entry`. Two-party Tokio barriers signal arrival and release; the test receives and awaits each cleanup task's actual `JoinHandle` and checks its reported branch outcome.
- Main scenario (A1 → A2): A1 is established through the real mTLS registration path and the existing `AbortableTcpProxy`; aborting the proxy directly terminates both Yamux drivers. Once the cleanup task is suspended, the test explicitly removes A1, publishes A2 through a new authenticated connection using the same trusted certificate/fingerprint, and releases the old task. Its observed result is `EntryWeakUnavailable`: A1's entry state has no remaining strong owner and the cleanup `Weak` cannot upgrade. The task completes, lookup returns A2, A2 exchanges exact binary request/reply bytes, its handle is removed normally, and both drivers terminate.
- Additional identity-mismatch branch (A3 → A4): the test temporarily retains A3's private state `Arc`, then repeats physical disconnect, cleanup suspension, explicit removal and same-certificate republication. On release, the stale cleanup successfully upgrades its old entry `Weak`, reaches `remove_matching_entry`, and reports `EntryIdentityMismatch` against A4's current state. A4 remains findable and exchanges exact binary payloads; A3's invalidated handle cannot open a stream. A4 is removed normally and both drivers terminate.
- `cargo test --locked --lib active_tunnel_registry::tests::reconnect_04_delayed_cleanup_cannot_remove_republished_session -- --nocapture` — PASS, 1/1; repeated five times — PASS, 1/1 each (5/5).
- `cargo test --locked --test active_tunnel_registry -- --nocapture` — PASS, 13/13. `cargo test --locked --test http_forwarding -- --nocapture` — PASS, 14/14.
- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS; `cargo check --locked --all-targets` — PASS with the existing unused `h2` warning; `git diff --check` — PASS. `h2` remains unchanged.
- Runtime networking used loopback permission only. The suspension hook, outcome reporting and task-handle observation are private `cfg(test)` instrumentation; production cleanup ownership, Weak/Arc fencing, limits, deadlines and public API are unchanged. Full regression was not run.

## Phase 4.2A.1.6a.6 — Automatic tunnel cleanup and generation-fencing final acceptance

**Status: PASS / CLOSED for the isolated prototype acceptance scope.** This checkpoint supersedes the earlier per-scenario notes that full regression had not yet run.

### Lifecycle review

- `publish` stores the authorized session in the map-owned `ActiveTunnelState`. The returned public handle and the detached cleanup task retain `Weak` references; the cleanup task also owns only a Yamux termination observer. It does not strongly own the registry map or entry/session.
- When the Yamux driver reports termination, cleanup upgrades the weak map and entry references. Under the global map mutex it calls the synchronous `remove_matching_entry` transition, which requires both the same installation ID and `Arc::ptr_eq` with the original entry state. It invalidates/removes only that entry and drops the removed owner after unlocking.
- The cleanup path performs no network operation, session open/close, or await while holding the global registry mutex. A still-live duplicate installation remains rejected; duplicate-concurrency acceptance passed. Capacity-one republication after automatic removal passed and demonstrated capacity recovery.
- This `Arc` identity check is process-local stale-cleanup fencing. It is not a distributed generation number, does not coordinate multiple Gateway processes, and does not replace a future connection-generation protocol.
- Authentication remains unchanged: only an mTLS-authenticated registration can produce the authorized Yamux session accepted by the registry. Installation identity and tenant context come from that authenticated session. Installation-isolation acceptance passed.

### Runtime evidence and HTTP behavior

- RECONNECT-01: physical loopback transport loss terminated both Yamux drivers; lookup observed automatic entry removal without explicit removal.
- RECONNECT-02: capacity-one registry accepted a replacement after automatic cleanup.
- RECONNECT-03: the same installation completed a new mTLS registration and exact bidirectional binary payload exchange.
- RECONNECT-04: the real cleanup task was suspended by two-party barriers after `observer.wait_terminated()` and before weak-reference upgrades/conditional removal. The test awaited the cleanup task's actual `JoinHandle`. Ordinary removal produced `EntryWeakUnavailable`; a second pass retaining the old `Arc` through replacement produced `EntryIdentityMismatch`. The replacement stayed published and exchanged exact binary payloads in both cases.
- RECONNECT-05: retained old handle and clone could not open streams and both removal attempts returned false; lookup and payload exchange through the replacement succeeded.
- RECONNECT-06: with capacity 2, installation B exchanged exact binary payloads before A's disconnect, after A's automatic cleanup, and after A's authenticated republication. B's fingerprint and existing handle remained valid throughout.
- HTTP runtime routing observed sanitized 502 when a selected disconnected handle could not open a stream, and 404 after automatic cleanup removed it from lookup. The healthy installation remained available. This acceptance covers abrupt loss detected by the Yamux driver; it does not establish silent-blackhole detection or cleanup timing when the transport has not reported termination.

### Final validation

- `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; the existing unused `h2` dependency warning remains and `h2` is unchanged.
- `cargo test --locked` — PASS: **24 unit tests, 99 integration tests, 5 compile-fail doctests; 128 passed, 0 failed**. Integration breakdown: active tunnel registry 13, authenticated registration 7, authorized Yamux session 3, forwarding 3, HTTP forwarding 14, registration handshake 7, TLS transport 29, WebSocket stream 8, Yamux backpressure 9, Yamux basic 1, Yamux concurrent 5.
- `git diff --check` — PASS. Loopback permission was used for the full runtime suite. No dependencies, limits, deadlines, production code behavior or `h2` settings were changed. No commit or push was made.

Remaining limitations at this Phase 4.2A.1.6b checkpoint: no heartbeat or silent-blackhole detection had yet been accepted; no distributed generation fencing; WAN and production deployment acceptance remained pending. Phase 4.2A.1.7 later accepted heartbeat and silent-blackhole detection for the loopback prototype. Production HTTPS/browser ingress, end-user authorization, certificate lifecycle and operational controls remain outside prototype acceptance.

## Phase 4.2A.1.6b.2 — SUPERVISOR-04 stable-session backoff acceptance

**SUPERVISOR-04: PASS / CLOSED for deterministic retry-policy acceptance.** Other supervisor runtime scenarios remain open; the historical checkpoint above is preserved.

- Active duration starts after successful authenticated registration and Agent-side Yamux creation, immediately before polling forwarding. It ends when the active serving select completes, before forwarding teardown and the Yamux termination wait. TCP, TLS, WebSocket upgrade and registration durations are excluded. Agent-side establishment and registration ACK do not prove Gateway-side publication.
- Failed attempts supply no active duration and preserve the current exponent. Sessions below the stable threshold preserve it; sessions reaching or exceeding the threshold reset it before calculating the next retry. The existing increment after each retry calculation remains in place.
- Defaults remain initial 500 ms, maximum 30 s, stable threshold 30 s and jitter fraction 0.2. Jitter spans 80–120% of the capped exponential base, with the final delay capped at the maximum and the existing 1 ms floor.
- `cargo test --locked --lib reconnect_supervisor::tests` — PASS: 7 test cases, 0 failed, 0 ignored; 24 unrelated tests filtered out. Five added tests cover failed attempts, explicit long establishment plus short active duration, repeated short sessions, the stable threshold boundary, and jitter/maximum bounds across exponents including `u32::MAX`. The two existing tests cover exponential growth and invalid configuration. Policy tests use explicit durations and deterministic samples without sleeps or networking.
- `cargo fmt --all`, `cargo fmt --all -- --check`, `cargo check --locked --all-targets` and `git diff --check` — PASS, run from the prototype crate directory. Cargo retained the existing unused `h2` warning. Compilation/tests used one Cargo build job.
- Forwarding future shutdown ordering is preserved. Runtime task termination, SUPERVISOR-01/03 and the broader SUPERVISOR-05 shutdown matrix were NOT RUN in this task. Full regression was NOT RUN; the earlier 128-pass checkpoint remains historical evidence.

## Phase 4.2A.1.6b.3 — SUPERVISOR-01/03 authenticated autonomous reconnect

**SUPERVISOR-01 and SUPERVISOR-03: PASS / CLOSED for the real loopback scenario below.** SUPERVISOR-04 remains accepted. Overall supervisor acceptance remains OPEN for SUPERVISOR-02, the remaining SUPERVISOR-05 cases and SUPERVISOR-06.

Test: `supervisor_01_and_03_authenticated_autonomous_reconnect` in `prototype/tests/reconnect_supervisor.rs`. The test starts one supervisor, a fixed loopback TCP upstream, a mandatory-mTLS Gateway and a capacity-one `ActiveTunnelRegistry`. The existing abortable TCP proxy now supports an `Arc<TcpListener>` through `start_on`, allowing sequential physical connections to the same configured address. Its existing `start` interface remains available and delegates to the same mechanism.

- SUPERVISOR-01: the Gateway completes `register_gateway_connection`, verifies the authenticated certificate fingerprint and installation UUID, creates an authorized Yamux session, and successfully calls `registry.publish`. The publication channel is sent only after publication succeeds; registry lookup independently confirms presence. A registry handle opens a logical stream that reaches the fixed TCP upstream through Agent forwarding. Exact request bytes `initial\0\xff\x80` and response bytes `initial-reply\0\xfe` are checked in both directions. The forwarder observer confirms one active stream task.
- SUPERVISOR-03: `first_proxy.abort_and_wait()` abruptly drops both physical TCP sockets without protocol shutdown. The original Gateway Yamux observer reports termination; Agent observers report Yamux termination, WebSocket pump termination and forwarding stopped with zero active stream tasks. Registry lookup observes automatic removal without any explicit `registry.remove`. The old upstream socket reaches EOF.
- The Gateway uses a one-shot gate before accepting its second connection so cleanup can be observed deterministically before replacement publication. The test releases the Gateway and starts the next proxy on the same listener; it never calls the Agent registration helper or establishes a replacement Agent TCP connection. The already-running supervisor retries with its unchanged default policy.
- The second accepted TCP connection independently completes the mandatory-mTLS authenticated registration helper. Both executions assert the enrolled fingerprint and installation UUID. Existing TLS configuration disables session resumption/tickets and early data, requiring fresh certificate authentication on the replacement connection. Successful second publication in the capacity-one registry and lookup are verified separately from registration ACK. The stale original handle cannot open a new stream. The replacement exchanges exact request bytes `replacement\0\x81\xff` and response bytes `reply\0\xfe\x82` through the same fixed upstream.
- In this exercised sequence, original runtime termination is observed before replacement establishment/publication. At the source level, the supervisor awaits forwarding completion, its Yamux observer and its WebSocket pump observer before retrying, so previous owned runtime work cannot overlap the next connection attempt. Lifecycle observations are non-owning watch receivers delivered by the bounded, best-effort `run_observed` interface; they do not represent Gateway readiness.

### Active-session shutdown evidence (partial SUPERVISOR-05 only)

The replacement logical stream and upstream TCP connection remain open, with one observed active forwarding task, when the test sends supervisor shutdown. The supervisor task's actual `JoinHandle` completes successfully within the existing 3-second test bound. Agent observers independently report Yamux termination, both WebSocket pumps terminated, and forwarding stopped with zero active stream tasks. The Gateway observer terminates, automatic registry cleanup completes, and the upstream socket reaches EOF. The observations channel closes without a third session event, and an immediate poll of the retained proxy listener finds no queued connection. Both proxy task handles and the Gateway test task are awaited. No shutdown-during-backoff, pending-connect or handshake scenario is claimed by this test.

### Demonstrated failure and focused correction

The first sandbox run was blocked at loopback bind (`Operation not permitted`); subsequent runtime runs used explicit loopback permission. The first permitted run failed with `forwarder observer closed` during old-session cleanup: dropping the serving future aborted its `JoinSet` but did not await child termination or publish the stopped lifecycle state.

`TcpForwarder::serve_until` adds cooperative owner cancellation to the existing forwarding implementation. It stops admission, aborts and joins every remaining stream task, then publishes the stopped state and releases the session. The original `serve` delegates with a never-completing stop future. Stream accounting guards are captured before spawn, covering cancellation before the first task poll. The supervisor passes its existing shutdown/Yamux termination selection as the stop future, records active duration before teardown, then awaits Yamux and WebSocket pump termination. This preserves the accepted stable-session policy and the ordering that releases forwarding ownership before waiting for Yamux. No deadlines, resource limits, authentication semantics, retry defaults or dependencies changed.

### Actual validation

- Commands ran from the prototype crate directory, sequentially with one Cargo build job. Preflight showed 72 GiB free disk and approximately 19 GiB available memory.
- `cargo fmt --all`, `cargo fmt --all -- --check`, `cargo check --locked --all-targets` — PASS. The existing unused `h2` dependency warning remains; `h2` is unchanged. An initial test-setup compile error from using an unavailable listener method was corrected before runtime acceptance.
- `cargo test --locked --lib reconnect_supervisor::tests` — PASS: 7 test cases, 0 failed, 0 ignored; 24 unrelated tests filtered out.
- `cargo test --locked --test reconnect_supervisor -- --nocapture` — final PASS: 1/1, followed by five additional PASS runs, 1/1 each. Final acceptance totals: 6 executions, 6 passed, 0 failed/ignored; each execution includes initial connection, physical loss, autonomous reconnect and active-session shutdown. An earlier exploratory pass preceded the final ownership-accounting adjustment and is not included in those six executions.
- Targeted compatibility checks after the shared forwarding/helper changes: `cargo test --locked --test forwarding -- --nocapture` — PASS, 3/3; `cargo test --locked --test active_tunnel_registry reconnect_01_to_03_physical_loss_cleanup_capacity_and_republication -- --nocapture` — PASS, 1/1, 12 filtered out. These runs use loopback permission.
- `git diff --check` — PASS. Full regression, HTTP forwarding suite, the remaining registry tests and unrelated suites were NOT RUN; the historical 128-pass checkpoint is not presented as validation of changed code. The narrow forwarding and reconnect checks cover the shared code touched here without requiring a full transport regression.

Evidence covers abrupt physical loss detected by the transport. Silent network blackholes, heartbeat, deployment/WAN behavior and automatic HTTP replay remain outside this acceptance. No production deployment resources, unrelated working-tree files, commit or push were touched.

## Phase 4.2A.1.6b.4 — SUPERVISOR-02 Gateway initially unavailable

**SUPERVISOR-02: PASS / CLOSED for the real loopback scenario.** This evidence adds to the accepted SUPERVISOR-01/03 and deterministic SUPERVISOR-04 evidence above. Overall supervisor acceptance remains open for remaining SUPERVISOR-05 cases and SUPERVISOR-06.

Test: `supervisor_02_gateway_initially_unavailable` in `prototype/tests/reconnect_supervisor.rs`. The test binds the configured loopback address as a reservation listener before starting the Agent supervisor. It accepts and closes the Agent's first connection while no Gateway TLS acceptor exists, proving an actual connection attempt and failed handshake. It then releases the address and binds the Gateway listener to that exact address. No supervisor or Agent restart occurs, and the test does not establish an Agent connection manually.

- The registered Gateway connection independently completes mandatory mTLS and registration, verifies the enrolled certificate fingerprint, converts to the authorized Gateway Yamux session, and publishes it to the capacity-one ActiveTunnelRegistry. Registry lookup confirms actual publication after the authenticated wrapper is published.
- The published handle opens a stream to the configured fixed upstream. Request bytes `available\0\xff\x91` and response bytes `gateway-ready\0\x80` are checked byte-for-byte.
- The test sends supervisor shutdown and awaits its task within the bounded three-second assertion. Agent Yamux, WebSocket pump and forwarding observers terminate; forwarding reports zero active tasks. The Gateway driver terminates, the upstream socket reaches EOF, and automatic registry cleanup removes the entry.
- The observed retry evidence is event-based: the reservation listener receives the connection attempt and closes it; the Gateway listener subsequently accepts a new connection and publication event arrives within the test's bounded eight-second timeout. No arbitrary sleep is used as acceptance evidence. Exact retry delay values are covered separately by SUPERVISOR-04 policy unit tests.

`cargo test --locked --test reconnect_supervisor` — PASS, 2/2 (SUPERVISOR-02 and SUPERVISOR-01/03). SUPERVISOR-02 repeated five additional times — PASS, 1/1 each (5/5). `cargo fmt --all`, `cargo fmt --all -- --check`, `cargo check --locked --all-targets` and `git diff --check` — PASS from the prototype crate directory. The existing unused `h2` warning remains; `h2` was unchanged. All runtime networking was loopback-only with permission. Full regression was not run.

## Phase 4.2A.1.6b.5a — SUPERVISOR-05 shutdown during retry backoff

**Partial SUPERVISOR-05 evidence: PASS for backoff cancellation only.** Internal unit test `shutdown_during_backoff_returns_before_retry_and_starts_no_second_attempt` triggers a real failed TCP connect against a just-released loopback port, then waits for the `#[cfg(test)]` backoff event. The event carries the actual selected delay (10 seconds with deterministic zero jitter). After shutdown, the supervisor task JoinHandle completes within one second, before the reported delay. The test confirms no further backoff/connection cycle by checking that no subsequent event is emitted and the task has terminated. This instrumentation and runner are crate-test-only; they are absent from the production API.

The test passed once, then passed five additional repetitions (6/6 total). `cargo check --locked --all-targets`, `cargo fmt --all`, `cargo fmt --all -- --check` and `git diff --check` passed from the prototype crate directory. TLS, WebSocket and registration cancellation remain untested; this partial evidence does not close all of SUPERVISOR-05.

## Phase 4.2A.1.6b.5b — SUPERVISOR-05 handshake cancellation acceptance

**Handshake cancellation: PASS for TLS, WebSocket upgrade and registration wait.** Added three real loopback scenarios in `prototype/tests/reconnect_supervisor.rs`, sharing an ephemeral test CA and authenticated Agent/Gateway certificates. The TLS scenario accepts TCP, reads the TLS handshake record/ClientHello bytes and withholds a TLS response. The WebSocket scenario completes mandatory authenticated TLS, records the upgrade request, and withholds the HTTP upgrade response. The registration scenario completes authenticated TLS and the WebSocket upgrade, receives the binary registration frame and withholds ACK.

Each test signals shutdown only after reaching its protocol checkpoint. The supervisor JoinHandle completes within one second. Tests observe transport closure (draining the TLS alert to TCP EOF where applicable), no Agent session observer, an empty `ActiveTunnelRegistry`, and no further accepted connection during a 650 ms post-shutdown window. No public test hooks were added. The tests do not claim runtime cancellation of a TCP connect that remains pending.

Configuration fixes: retry `initial` values below the existing 1 ms floor are rejected; the complete WebSocket request URI is parsed and checked for `wss`, authority/host and a valid port before the retry loop. Defaults and certificate authentication behavior are unchanged. Added unit coverage rejects a 999 μs delay and malformed/insecure WebSocket URIs.

**Current verification:**

- `cargo test --locked --lib reconnect_supervisor::tests` — PASS, 9 cases, 0 failed/ignored; 24 unrelated unit cases filtered out.
- `cargo test --locked --test reconnect_supervisor` — PASS, 5 cases, 0 failed/ignored.
- New tests `shutdown_cancels_tls_handshake`, `shutdown_cancels_websocket_upgrade` and `shutdown_cancels_registration_waiting_for_ack` repeated five times — PASS, 15/15 executions (5 per test).
- `cargo fmt --all -- --check`, `cargo check --locked --all-targets` and `git diff --check` — PASS. Cargo reports the pre-existing unused `h2` dependency warning; no dependency changes were made.
- One earlier unit attempt failed because the sandbox denied its loopback operation and exposed the malformed-port URI acceptance; after tightening validation, the complete unit target passed. An initial EOF assertion also observed a final TLS alert before EOF; it was corrected to drain the transport, and the final integration run passed. These corrected attempts are not counted as passing runs.

**NOT RUN:** runtime cancellation of a pending TCP connect, full repository regression, and any production/deployment networking. The SUPERVISOR-05 backoff and active-session shutdown evidence above remains from its prior accepted runs and was not repeated here.

## Phase 4.2A.1.6b.6 — SUPERVISOR-06 authentication and session ownership

**SUPERVISOR-06: PASS / CLOSED for unauthorized admission and duplicate active installation.** The tests use the existing mTLS acceptor, installation authorization registry, authenticated registration wrapper, active-session registry, and lifecycle observers. No authentication model, resource limit, dependency or production hook changed.

`supervisor_06_unauthorized_agent_is_rejected_before_publication` presents a valid CA-signed Agent certificate whose fingerprint is absent from the installation registry. The Gateway rejects three consecutive connections with the authorization error before WebSocket registration. The registry remains empty and the Agent session-observation channel remains empty on every attempt. Inter-attempt windows are measured from completion of Gateway rejection and remain within the deterministic 30 ms / 60 ms backoff plus the 250 ms scheduling allowance. Shutdown then completes within one second, closes the observations channel, leaves no registry entry, and produces no new accept in the following 200 ms.

`supervisor_06_duplicate_active_installation_is_rejected` first registers and publishes an authorized session. The registry is empty after the registration helper returns (the ACK checkpoint) and before explicit publication. A second supervisor uses the same valid installation credentials. For each of three repeated connections, the test receives the second Agent's post-ACK observer while the registry still identifies the original entry; the actual publication attempt returns `DuplicateInstallation`, and the rejected session observers terminate before the next attempt. Thus the ACK and Agent-side establishment observation do not imply Gateway publication, and no overlapping or replacement entry is admitted. Exact binary request/reply payloads pass through the original session before and after all duplicate attempts. Both supervisors terminate within three seconds; the original Gateway session terminates and registry cleanup removes its entry.

**Current verification:**

- `cargo test --locked --lib reconnect_supervisor::tests` — PASS, 9 cases, 0 failed/ignored; 24 unrelated cases filtered out.
- `cargo test --locked --test reconnect_supervisor` — PASS, 7 cases, 0 failed/ignored.
- New SUPERVISOR-06 scenarios repeated five times — PASS, 10/10 executions (5 per scenario). The unauthorized scenario also passed one additional exact filtered run after its timing assertion was corrected.
- `cargo fmt --all`, `cargo fmt --all -- --check`, `cargo check --locked --all-targets` and `git diff --check` — PASS. The existing unused `h2` warning remains; `h2` and dependencies are unchanged.
- An initial test-target compilation found fixture ownership/mutability mistakes, which were corrected. The first five-repeat attempt then exposed an invalid timing measurement that included TLS authentication time; five executions of that assertion failed, while all five duplicate scenarios passed. The measurement now starts when Gateway rejection completes; the focused test, all five repeats, and the final full integration target passed. Failed exploratory runs are not included in the PASS totals.

**NOT RUN:** full repository regression and production/deployment networking. Existing SUPERVISOR-01/02/03/04 and SUPERVISOR-05 acceptance results remain in their prior sections; no unrelated tests were repeated.

## Phase 4.2A.1.6b.7 — Agent reconnect supervisor final acceptance

**Phase 4.2A.1.6b: PASS / ACCEPTED for the demonstrated isolated loopback scope.** SUPERVISOR-01/02/03/04/06 passed their documented scenarios. SUPERVISOR-05 passed for active-session shutdown, retry-backoff shutdown, TLS handshake cancellation, WebSocket upgrade cancellation and registration cancellation. Pending TCP connect cancellation is confirmed by source inspection of the shutdown `select!` only; it remains runtime-unverified and is not represented as full runtime coverage.

### Jitter and lifecycle review

The fixed process-local jitter seed was removed. Each retry now draws eight bytes from the existing `aws-lc-rs`/AWS-LC system CSPRNG and maps them to the existing normalized jitter input. Separately started Agent processes no longer share a predictable starting sequence; if the secure random source fails, the supervisor returns an error rather than falling back to deterministic shared state. No dependency was added. Retry defaults remain 500 ms initial, 30 s maximum, 30 s stable threshold and 0.2 jitter fraction. Exponential growth, 1 ms minimum, maximum cap and stable-session reset policy are unchanged. Policy unit tests continue to pass explicit deterministic samples.

Source review confirms the supervisor checks shutdown while connecting and while performing TLS/WebSocket/registration. Deadlines remain TCP connect 5 s, TLS 10 s, WebSocket upgrade 5 s and registration 5 s. After an active session ends, `TcpForwarder::serve_until` stops accepting new streams, aborts and joins owned forwarding tasks; the supervisor then awaits Yamux driver and WebSocket pump termination before retry. Gateway certificate fingerprint authorization precedes WebSocket upgrade; registration UUID is only checked against the trusted installation record. ACK does not imply Gateway publication: authorized session creation/publication is a separate Gateway operation and duplicate installation publication is rejected. The forwarding path contains no automatic retry/replay of an interrupted HTTP request.

### Final validation results

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS, with the existing unused `h2` warning; `h2` was not changed.
- `CARGO_BUILD_JOBS=1 RUST_TEST_THREADS=1 cargo test --locked` — PASS: 33 unit tests, 106 integration tests and 5 compile-fail doctests; 144 passed, 0 failed, 0 ignored. Loopback tests ran sequentially with permission.
- `git diff --check` — PASS.
- Supervisor-specific counts within the complete run: 9 unit tests and 7 `reconnect_supervisor` integration tests passed. The two SUPERVISOR-06 scenarios previously passed five repeats each; the three SUPERVISOR-05 handshake scenarios previously passed five repeats each. Those focused repeat runs are historical phase evidence, not additional executions in this final full regression.

### Remaining limits

At the Phase 4.2A.1.6b checkpoint, pending TCP connect cancellation had no runtime test and heartbeat/blackhole detection had not yet been accepted. Phase 4.2A.1.7 closed heartbeat for demonstrated loopback cases. WAN behavior and production deployment acceptance remain unverified. Interrupted HTTP requests are not replayed automatically. The accepted result is limited to the isolated loopback prototype; it is not production readiness evidence.

## Phase 4.2A.1.6c–d — End-to-end HTTP recovery

**Status: PASS / ACCEPTED for the demonstrated loopback prototype scenarios.** The integration coverage is in `prototype/tests/http_recovery.rs` and composes the real `AgentReconnectSupervisor`, mTLS registration, `ActiveTunnelRegistry`, registry-backed `HttpGateway`, existing abortable TCP proxy helper, and fixed Agent-side HTTP upstreams. No production runtime, dependency, resource limit or `h2` setting changed.

### HTTP-RECOVERY-01 — physical tunnel loss and installation isolation

`http_recovery_01_to_03_supervised_registry_routing_and_gateway_restart` starts two independently credentialed Agent supervisors and verifies their authenticated sessions appear in the registry before routing requests. GET responses identify the respective fixed upstreams; POST bodies containing NUL and non-UTF-8 bytes are echoed byte-for-byte for both installations. A gated streaming GET on A returns an initial verified prefix, then the A tunnel is physically aborted. The response body fails because the declared content length was not received, and the upstream observed exactly one streaming request. Automatic cleanup removes A; a request using A's selector returns 404, with no fallback to B. B continues to return its own GET and exact POST response while A is absent. A reconnects under the same installation selector without restarting its supervisor, then GET and POST succeed again. B remains operational after A's republication.

### HTTP-RECOVERY-02 — Gateway restart and retry

The combined scenario stops the HTTP ingress and transport listener, explicitly removes the old Gateway-owned active session handles, waits for registry cleanup, replaces the registry, and starts the transport listener again on the same configured endpoint. The HTTP ingress is **restarted** because `serve_with_registry` captures the registry `Arc` supplied at startup; it cannot observe a replacement registry. Both existing Agent supervisors autonomously reconnect using their unchanged installation selectors, and exact GET responses succeed through the new ingress.

`http_recovery_02_gateway_restart_retries_while_endpoint_is_unavailable` separately verifies two real Agent TCP attempts while the configured endpoint is held unavailable after restart. The replacement Gateway is then bound to that same endpoint and a fresh registry. Without restarting the Agent supervisor, authenticated publication occurs and an exact binary POST succeeds through the HTTP ingress.

### HTTP-RECOVERY-03 — isolation

During A's loss, registry cleanup and republication, B stays published and returns only B's fixed-upstream payload. After recovery, both selector routes return their respective upstream payloads. No route falls back to another installation. Every scenario joins the Agent supervisor and Hyper client tasks, observes HTTP ingress quiescence, stops/awaits the HTTP and Gateway listener tasks and proxy tasks, and observes registry removal for active sessions that are explicitly stopped.

### Actual validation

- `cargo fmt --all` and `cargo fmt --all -- --check` — PASS.
- `cargo check --locked --all-targets` — PASS; the existing unused `h2` dependency warning remains. `h2` and `Cargo.lock` are unchanged.
- New recovery test file — PASS, 2/2 in the combined run. Each of its two source test methods was then repeated five times: 10/10 repeat executions passed (5 per method).
- Existing `cargo test --locked --test http_forwarding -- --nocapture` — PASS, 14/14.
- Existing `cargo test --locked --test reconnect_supervisor -- --nocapture` — PASS, 7/7.
- `git diff --check` — PASS. Runtime tests used loopback only. Full repository regression was deliberately NOT RUN; the 144-pass checkpoint at `78620241616b9e2e72769cf66603fff31ce899e6` is historical, not a test result for this change.

Initial exploratory runs exposed and corrected test-harness assumptions: the experimental ingress requires origin-form request targets; HTTP body framing may coalesce the upstream's produced chunks, so the test checks byte integrity and incomplete `Content-Length`, not exact frame boundaries. A teardown probe also confirmed that Gateway shutdown must release its owned session handles when the test still retains the registry; physical tunnel loss continues to exercise automatic registry cleanup without explicit removal.

### Remaining limits

At the Phase 4.2A.1.6c–d checkpoint, HTTP recovery covered abrupt loopback transport loss and detected Gateway unavailability; heartbeat was accepted in the following phase. HTTP request replay is not implemented; the interrupted stream scenario confirms the upstream saw its request once. Production HTTPS ingress, WAN behavior, distributed registry/generation fencing and deployment acceptance remain out of scope. The final full regression was run and is recorded under Phase 4.2A.1.8; no load, stress or soak test was run.

## Phase 4.2A.1.7 — Heartbeat and silent blackhole detection

**Status: PASS for the demonstrated loopback prototype scenarios.** The existing WebSocket reader/writer pumps now own native Ping/Pong liveness handling. The writer sends a random 16-byte Ping payload on a configurable interval; only a Pong matching the currently outstanding payload satisfies it. A Pong timeout or bounded WebSocket/duplex write timeout ends the pump pair, which ends the physical Yamux transport and activates existing registry cleanup and Agent reconnect behavior. Control frames are handled by Tungstenite and never enter the Yamux byte stream. Defaults are 15 seconds interval and 10 seconds timeout; configuration rejects zero durations and a timeout greater than or equal to the interval. The existing supervisor has explicit heartbeat-config entry points for deterministic short-interval tests.

### Actual acceptance evidence

- HEARTBEAT-01: idle WebSocket transport answered multiple heartbeat cycles and remained operational — PASS.
- HEARTBEAT-02: concurrent application traffic preserved exact binary payload integrity while matching Pong responses continued — PASS.
- HEARTBEAT-03: the TCP proxy blackholed both directions without closing either physical socket. The test observed bounded heartbeat termination, automatic registry removal, and autonomous Agent authentication/publication after forwarding was restored — PASS.
- HEARTBEAT-04: each one-way silent-loss mode timed out, cleaned up the old session, and recovered with exact binary POST integrity — PASS for Agent-to-Gateway and Gateway-to-Agent blocked modes.
- HEARTBEAT-05: shutdown/drop completed owned WebSocket pumps, Yamux drivers and forwarding tasks; an active HTTP response failed as incomplete rather than succeeding — PASS.
- HEARTBEAT-06: while A was blackholed, B continued serving exact installation-scoped responses through A cleanup and recovery; no cross-installation fallback occurred — PASS.
- The combined blackhole/shutdown/isolation scenario was repeated five times — 5/5 PASS. The one-way loss scenario ran once in the full integration suite and passed both directions.
- New `ws_stream` tests — 14/14 PASS. `http_recovery` — 4/4 PASS. `http_forwarding` — 14/14 PASS. `reconnect_supervisor` — 7/7 PASS. `yamux_backpressure` — 9/9 PASS.
- Full `CARGO_BUILD_JOBS=1 RUST_TEST_THREADS=1 cargo test --locked` — PASS: 33 unit tests, 116 integration tests and 5 compile-fail doctests (154 total); no ignored or failed tests.
- `cargo fmt --all`, `cargo fmt --all -- --check`, `cargo check --locked --all-targets` and `git diff --check` — PASS. Cargo still reports the pre-existing unused `h2` dependency warning; the dependency and `h2` code remain unchanged.

### Remaining limits

Heartbeat detects a silent drop only after the configured interval plus response timeout; no bound is claimed for scheduler delay. The prototype uses the built-in 15s/10s defaults in normal composition and exposes configuration through transport/supervisor constructors for tests and explicit callers. A consumer that blocks a bounded byte-stream write beyond the configured timeout causes that affected transport to terminate. The blackhole test is deterministic loopback proxy evidence, not WAN/network-impairment evidence. There is no automatic HTTP request replay, production HTTPS ingress, distributed registry, or deployment acceptance. Full regression evidence is limited to the prototype crate and this run.

## Phase 4.2B.1.1c — Concurrent WebSocket heartbeat diagnostics

The repeated `UnexpectedEof` was initiated by the writer heartbeat deadline; its cancellation then closed the reader and surfaced EOF while the receiver was 8 KiB short of the requested 1 MiB payload in the earlier instrumented attempt. The preserved full nonce trace is `gateways/gateway-transport-core/diagnostics/phase42b11c-nonce-trace-failure.txt`. In that trace, the peer reader received the exact Ping nonce and the peer writer completed its Pong flush about 0.22 ms later; the originating reader did not report the matching Pong before its 40 ms test deadline. No bounded write timeout preceded the heartbeat timeout. Healthy Pong round trips under the same test load had reached about 33 ms, leaving little margin in the former 40 ms test deadline. This supports a test-only deadline that was too tight under concurrent binary traffic and scheduling variation; production defaults remain 15 s / 10 s.

The WebSocket reader now continues polling control frames while a bounded duplex write is pending, retaining at most one subsequent Binary message so wire order and bounded memory remain intact. The heartbeat fixture alone now uses 120 ms interval / 80 ms Pong deadline; production heartbeat parameters, buffer/message limits, assertions, blackhole behavior and `h2` were not changed. Temporary pump diagnostics were removed after capturing the failing trace.

### Actual validation

- `heartbeat_02_concurrent_binary_traffic_keeps_liveness_and_integrity`, without diagnostic instrumentation — 20/20 PASS.
- `ws_stream` — 14/14 PASS; `yamux_backpressure` — 9/9 PASS; `http_recovery` — 4/4 PASS; `reconnect_supervisor` — 7/7 PASS.
- `CARGO_BUILD_JOBS=1 RUST_TEST_THREADS=1 cargo test --locked` — PASS: 33 unit tests, 116 integration tests and 5 compile-fail doctests (154 total); 0 failures, ignored tests or measured skips.
- `cargo fmt -- --check`, `cargo check --locked --all-targets` and `git diff --check` — PASS. The pre-existing unused `h2` manifest warning remains.
- Experimental compatibility facade — PASS with `cargo check --locked` after refreshing its existing workspace lockfile offline to record the already-declared path dependency on `gateway-transport-core`. No registry dependencies were added.

This closes the focused loopback heartbeat investigation and validation only; no WAN/load claim is made. No commit or push was made.

## Phase 4.2B.1.2a — Stale Pong diagnosis and final acceptance

**Single authoritative implementation:** `gateways/gateway-transport-core` contains the extracted production implementation. `experiments/external-gateway-transport/prototype` is a compatibility facade that re-exports the production crate; it no longer carries a second implementation. The prototype facade compiles with `CARGO_BUILD_JOBS=1 cargo check --locked`.

**Heartbeat corrections:** the concurrent binary test exposed reader-side starvation while a bounded duplex write was pending. The reader now polls control frames during that write and retains at most one following binary message to preserve ordering and bounded memory. The stale-Pong trace then showed first-use `aws_lc_rs::rand::fill` blocking the single-thread Tokio runtime for approximately 841 ms. In the captured run, nonce generation began at about 122 ms and finished near 964 ms; the first Ping and its 80 ms deadline were consequently armed only after the 500 ms observation had expired. Stale Pong frames were processed but never matched. Nonce generation now runs through `spawn_blocking`, and the stale-Pong test initializes the RNG before measuring the 500 ms liveness interval.

The nonce remains a random 16-byte value generated by aws-lc-rs. RNG errors and `JoinError` both terminate the writer and therefore the transport. While RNG work is pending, aborting the async writer does not cancel a blocking task that has already started; that task performs only one bounded nonce fill and cannot queue repeatedly because the writer awaits each result before another heartbeat cycle. The Pong deadline is armed only after `ws_sink.send(Ping)` succeeds. The current outstanding nonce/deadline is replaced only after a matching Pong; stale Pongs do not change it. Production defaults remain 15 seconds interval / 10 seconds timeout. Temporary diagnostic instrumentation was removed.

**Final acceptance results:** the existing successful `CARGO_BUILD_JOBS=1 RUST_TEST_THREADS=1 cargo test --locked` output reports 33 unit tests, 116 integration tests, and 5 compile-fail doctests: **154 passed, 0 failed, 0 ignored**. The full target list includes `ws_stream` (14/14), `yamux_backpressure` (9/9), `http_recovery` (4/4), `http_forwarding` (14/14), and `reconnect_supervisor` (7/7). The separately completed heartbeat repetitions remain stale-Pong 20/20 and concurrent-binary heartbeat 20/20. No production source or test logic changed after the successful full regression; only acceptance documentation changed for this closure.

`cargo fmt --all -- --check`, `CARGO_BUILD_JOBS=1 cargo check --locked --all-targets`, experimental compatibility facade `CARGO_BUILD_JOBS=1 cargo check --locked`, and `git diff --check` passed for this source state. Cargo reports the existing unused `h2` dependency warning in the production crate and unused workspace dependency warnings in the facade workspace.

**Remaining limitations:** `spawn_blocking` work already started cannot be forcibly canceled; Tokio may allow that bounded RNG operation to finish after transport cancellation. Heartbeat timing still depends on executor scheduling and is demonstrated only on loopback, not WAN. Silent-loss detection takes the configured interval plus Pong timeout. Sustained bounded-write backpressure can terminate the affected transport. Production executable composition, public HTTPS ingress, distributed registry, deployment operations, and WAN acceptance remain outside Phase 4.2B.1.

## Phase 4.2B.5b.1b — Platform frontend HTTPS transport (manual acceptance)

The operator reported successful manual acceptance through the authenticated External Gateway tunnel using the isolated `phase425a5b` test hostname and temporary browser CA. Frontend HTML returned HTTP 200 (496 bytes, 17.795 ms); `runtime-config.js` returned HTTP 200 (190 bytes, 18.609 ms) with `Cache-Control: no-store`; JavaScript returned HTTP 200 (784,129 bytes, 85.170 ms); CSS returned HTTP 200 (22,428 bytes, 17.152 ms). All 11 tested prohibited routes returned 404. A forged `X-Experimental-Installation-Id` returned 400, and direct local frontend access returned 200. These are operator-provided actual manual results; this agent did not independently repeat the transport acceptance in this documentation update.

The 400 forged-selector response is intentional: the edge rejects any client-supplied experimental installation selector before proxying. Trusted installation selection is derived from the configured hostname mapping and written by Nginx, preventing a browser header from changing the selected tunnel. The response is a secure rejection, not a routing fallback.

The result covers frontend transport only. OIDC login, canonical issuer, API authorization, tenant boundary, protected playback and grant renewal were not included in this acceptance.

## Phase 4.2B.5c.1 — Canonical OIDC discovery (operator acceptance)

The operator reported external discovery acceptance for `https://frontend.phase425a5b.test:28444/realms/streaming/.well-known/openid-configuration`: HTTP 200, TLS verification result 0, curl exit code 0, and 24.140 ms duration. The reported issuer is `https://frontend.phase425a5b.test:28444/realms/streaming`; authorization, token and JWKS endpoints use the same canonical HTTPS origin. These discovery results were supplied by the operator and were not independently repeated as part of this entry.

## Phase 4.2B.5c.2 — Canonical issuer and isolated JWT configuration

The operator-reported discovery result from 5c.1 is recorded above. In this 5c.2 execution the streaming-vue client was updated and read back with one exact redirect URI `https://frontend.phase425a5b.test:28444/`, one exact Web Origin `https://frontend.phase425a5b.test:28444`, and `pkce.code.challenge.method=S256`; no wildcard redirect was retained. Identity, Camera, Stream, WebSocket and Camera Gateway containers were recreated in the isolated Compose project with exact issuer `https://frontend.phase425a5b.test:28444/realms/streaming` and internal JWKS URL `http://keycloak:8080/realms/streaming/protocol/openid-connect/certs`.

Runtime checks returned HTTP 200 for external discovery with TLS verification result 0, internal JWKS retrieval from Camera Service, and the mounted runtime configuration (same-origin `/api`, canonical HTTPS Keycloak origin). Discovery issuer, authorization endpoint, token endpoint and JWKS URI all use the canonical HTTPS origin. Anonymous `GET /api/v1/cameras` returned 401; `/admin/` returned 404. API routing is limited to the camera collection GET; recording, media and internal routes remain denied. No valid user token was acquired, so authorized camera-list access, invalid-signature/issuer rejection, browser PKCE completion, refresh and logout remain NOT RUN.

## Phase 4.2B.5c — Browser PKCE and Camera API acceptance (isolated runtime)

A dedicated temporary Chromium HOME/profile was created under `/tmp/phase425a5c-chrome.*`. The existing Browser CA was imported only into that profile's NSS `sql:$HOME/.pki/nssdb` as a trusted SSL CA. Playwright Chromium ran with TLS verification enabled and `--host-resolver-rules=MAP frontend.phase425a5b.test 127.0.0.1`; no system DNS/hosts or normal user/system trust store was changed.

The actual browser redirected from the SPA to Keycloak and completed authorization-code login with the configured public client and PKCE S256. The token endpoint returned one token response; decoded non-secret claims showed audience `streaming-api`, the temporary user subject, and canonical issuer `https://frontend.phase425a5b.test:28444/realms/streaming`. The Vue application initialized. Its authenticated `GET /api/cameras` returned HTTP 200 with a tenant-scoped empty camera page (`totalElements=0`). The isolated user had an ACTIVE OWNER membership in the test tenant. An unauthenticated request returned HTTP 401. A token with its signature altered returned HTTP 401. OIDC refresh returned HTTP 200 and the refreshed token retained the canonical issuer. OIDC logout returned HTTP 204; subsequent camera access without a token returned HTTP 401.

During browser execution, the observed request `/api/cameras` initially returned 404 because the prior ingress exposed only `/api/v1/cameras`; this was corrected with an exact Nginx location rewriting only that path to Gateway `/api/v1/cameras`, and Nginx configuration validation passed before reload. A later standalone browser fetch using a captured token returned 401, while the actual authenticated Vue API request returned 200; that discrepancy was not resolved and the successful application request is the positive Camera API evidence. A separately signed wrong-issuer token was not generated, so independent wrong-issuer rejection is NOT RUN; signature rejection does not establish issuer rejection. The final standalone network-host inventory also did not complete because of an acceptance harness variable error. Full browser request-host enumeration is therefore NOT RUN. No token, refresh token, password or private key was recorded.

## Phase 4.2B.5d.1 — Test camera and RTSP pipeline preparation

An isolated RTSP source was started on the `phase425a1` project network without publishing host ports. MediaMTX image `bluenviron/mediamtx:1.13.1` and FFmpeg image `linuxserver/ffmpeg:7.1.1` published a moving H.264 `testsrc2` pattern at 1280×720 and 25 fps. Camera `Phase 4.2B.5d Test Camera` (`a078466f-9a50-4dde-a644-94be1cada516`) was registered through the supported authenticated Camera API and associated with the existing test tenant. The stored RTSP URL contained no user-info credentials. The authenticated Vue camera collection returned this camera.

The supported stream-start API returned HTTP 200 and state `RUNNING`. The healthy Video Ingest Agent reported H.264 1280×720 at 25 fps; its output media time advanced from 34,714 ms to 39,916 ms over five seconds. Platform MediaMTX logs showed publication on the tenant/camera-scoped path and creation of an HLS muxer. The protected internal master playlist, media playlist and a referenced segment each returned HTTP 200; the segment was 1,656,092 bytes. Only the three services whose local images were demonstrated stale were rebuilt and deployed with isolated tags: `surveillance/stream-service:phase425a1-current`, `surveillance/camera-service:phase425a1-current` and `surveillance/video-ingest-agent:phase425a1-current`. Other platform containers and persistent data were preserved.

This acceptance establishes camera registration, pipeline operation and protected HLS data delivery inside the isolated platform. Browser video decoding, frame rendering, continuous playback through the External Gateway, and playback-grant renewal were NOT RUN and remain for the next playback acceptance. The test fixture and pipeline were left running for that work.

## Phase 4.2B.5d.2–3 — Protected External HLS and Chromium playback

Actual browser acceptance completed against the existing isolated `phase425a1` platform and the authenticated External Gateway tunnel at `https://frontend.phase425a5b.test:28444/`. Chromium used the dedicated temporary HOME/NSS trust database, the existing Browser CA, explicit loopback hostname resolution and normal TLS verification. The test camera remained the registered tenant-owned `Phase 4.2B.5d Test Camera`; its existing RTSP fixture and RUNNING pipeline were reused.

The Vue camera collection contained the expected camera. During diagnosis, its first Broadcast-create POST returned HTTP 403 because of the isolated CORS setting; the same authenticated tenant-scoped request through loopback Camera Gateway returned HTTP 201 and created the test Broadcast. After the exact-origin CORS correction, the Vue action returned HTTP 200 for that existing Broadcast and reported it already enabled. Its Vue watch link opened the real browser player. Keycloak issued a token with canonical issuer `https://frontend.phase425a5b.test:28444/realms/streaming` and audience `streaming-api`. The private viewer flow first received the expected anonymous HTTP 401, then created/renewed the authorized viewer grant with HTTP 200. Invalid grants were independently rejected for both a protected master playlist and a protected `.ts` segment with HTTP 401.

Protected master playlist, media playlist and HLS segment requests traversed the HTTPS browser origin and returned HTTP 200. Chromium reported `readyState=4`, dimensions 1280×720, and unpaused video. Over 65 seconds, `currentTime` advanced from 6.0819 to 71.0945 seconds; `getVideoPlaybackQuality().totalVideoFrames` increased from 5 to 1,631 and `requestVideoFrameCallback` observed 1,448 frames. Two grant renewals during this interval returned HTTP 200, and segment delivery continued. Navigating away terminated the viewer session with HTTP 204.

All recorded browser requests used the canonical HTTPS origin (zero off-origin requests). Response inspection found no RTSP credentials, internal addresses or media credentials. Anonymous Camera API access returned HTTP 401. External requests to `/hls/`, `/media-hls/`, `/api/v1/recordings`, `/internal/media-auth/authorize` and `/actuator/health` returned HTTP 404. Local frontend access continued to return HTTP 200. Runtime evidence was written to `/tmp/phase425a5d2-browser-evidence.json`; it contains safe status/metric summaries, not tokens or credentials.

Four demonstrated application integration defects were corrected. First, the isolated Camera Gateway CORS allow-origin was limited to the exact canonical HTTPS browser origin; previously it allowed only `http://localhost:5173`, so browser POST requests were rejected with HTTP 403 even though loopback API calls succeeded. The correction was applied only to the isolated `phase425a1` Camera Gateway using `/tmp/phase425a1-camera-gateway-cors.override.yml`; JWT and tenant checks were unchanged. Second, the player resolved a relative playlist URL against the relative string `/api/`, causing `Invalid base URL`. It now resolves the playlist against `window.location.origin` and rejects any URL outside that origin or outside `/broadcast-play/`. A private watch tab also used a dynamic UUID callback URI rejected by the exact Keycloak redirect allowlist; it now returns through the exact root callback and restores the saved watch path. Finally, session cleanup used Vue route params after navigation had already replaced them, producing `/api/playback//session` and HTTP 404; cleanup now uses the immutable Broadcast ID captured when the player mounted and returned HTTP 204.

The external HTTPS edge access log now records only client address, method, normalized URI path, status and response size; it excludes query arguments so playback grants are not written to new access-log entries. `nginx -t` passed. After this policy was applied, the temporary edge container was replaced with the same image, host network and bind mounts, clearing its earlier default-format Docker log; no old log was copied elsewhere. The new edge returned HTTP 200 for the frontend, HTTP 401 for an invalid playback grant, and its access-log lines contained only URI paths. Local frontend access also remained HTTP 200. The local ingress already logs `$uri` without arguments.

Only the isolated Camera Gateway and `broadcast-player` containers were recreated for the application fixes; the HTTPS edge was reloaded for the query-free logging change. The tunnel, Stream Service, camera/stream pipeline, databases and volumes were preserved. The frontend was built and deployed as `surveillance/broadcast-player:phase425a1-protected-hls-final`. Targeted verification: `npm run build` passed after each frontend correction; `docker compose ... config -q` passed before applying the isolated overrides; browser playback and renewal acceptance passed as measured above. `git diff --check` is recorded with the final change validation. No Java, Rust or transport-core source was changed. WebSocket playback was not needed by this HLS flow and remains outside this acceptance.

## Phase 4.2B.5e — Integrated security, recovery and local independence acceptance

This acceptance reused the isolated `phase425a1` deployment, its registered tenant-A camera and RTSP fixture, existing images, PKI, browser trust and Compose state. It did not recreate databases or volumes, regenerate PKI, rebuild application images, or repeat the accepted 65-second playback. A second test user authenticated through Keycloak and created a separate nonempty tenant, camera and private disabled Broadcast through the supported application UI. The test did not use production data.

| Gate | Result | Evidence and limits |
|---|---|---|
| A — Separate tenant camera list and ownership | **PASS** | User A's authenticated camera collection returned only camera A (HTTP 200); camera B was absent. User B's authenticated collection returned only camera B (HTTP 200); camera A was absent. Direct Camera Gateway requests with User B's valid token returned 404 for camera A, stream A start and stop, Broadcast A retrieval and Broadcast creation against camera A. User B could retrieve its own camera and Broadcast (HTTP 200). These were direct application responses, not External Edge route denials. |
| A — Forged tenant and installation selectors | **PASS** | A forged tenant-A header and fake installation UUID sent directly to Camera Gateway did not override User B's authenticated ownership: camera-A access and the forged-tenant camera collection returned 404. The separate Edge-level rejection of a client installation selector remains the prior Phase 5b HTTP 400 evidence. |
| A — Private Broadcast grant admission and session renewal | **PASS** | User B's authenticated attempt to admit a private session for Broadcast A and renew it with tenant-A context each returned HTTP 401 through direct Camera Gateway. The second user did not gain access by changing request tenant context. |
| A — Invitation join workflow | **NOT RUN** | The isolated Identity service has development invitation links disabled and returned no invitation URL. User B instead independently authenticated and created its own tenant. The ownership tests above therefore use two actual users and two actual nonempty tenants, but do not test accepting an invitation into another user's tenant. |
| A/B — Session release semantics | **PASS — bearer semantics documented** | A random credential's DELETE returned 204 but did not revoke the grant: master, media playlist and segment remained HTTP 200. Possession of the actual viewer-session credential released that session (HTTP 204); all three previously valid HLS resources then returned HTTP 401. Session release is intentionally a bearer-credential operation; this proves possession semantics, not OIDC-user ownership of release. User-authenticated admission and renewal remained denied. |
| B — Correct signature, wrong issuer | **PASS — isolated decoder test** | `OidcJwtValidatorsTest.rejectsWrongIssuerOnCorrectlySignedToken` generated a local RSA test key, verified the RS256 signature independently with its public key, then confirmed the decoder rejects the correctly signed token with the wrong issuer and expected-audience validators. No production signing key or runtime trust configuration was used. The exact filtered Gradle test executed 1 method: 1 passed, 0 failed, 0 skipped. This was a unit-level decoder test, not a live wrong-issuer request through a running service. |
| B — Invalid and expired grants | **PASS / REUSED** | Current direct Gateway checks returned 401 for an invalid private-session admission. The accepted 5d.2–3 browser evidence is reused for invalid master and segment grants (401). Expired-grant rejection is reused from Phase 3.2D, where a 75-second grant was rejected after 90 seconds; it was not repeated. Current Stream configuration defaults to a 10-minute playback TTL and bounds it to 30 minutes. |
| B — Grant effect of session termination | **PASS** | Live direct Gateway check: master playlist, media playlist and a referenced segment each returned 200 before release and 401 after release with the matching session credential. Existing successful grant renewal evidence from 5d.2–3 is reused. No immediate revocation claim is made for OIDC logout; access-token revocation after logout is not part of this implementation's demonstrated behavior. |
| B — Standalone 401 versus Vue 200 discrepancy | **PASS — current behavior consistent; historical cause unknown** | A fresh browser token had canonical issuer `https://frontend.phase425a5b.test:28444/realms/streaming`, audience `streaming-api`, 299 seconds remaining and a Bearer header plus tenant header. Vue `GET /api/v1/cameras?size=100` returned 200; an immediate same-browser replay with the exact same URL and headers also returned 200, as did the direct Camera Gateway replay. The prior 5c standalone 401 was not reproduced. Its original token/header/request-context difference was not recorded, so its historical cause remains unknown. Tokens were inspected only in memory; output contained claims and status codes only. |
| B — Logs and secret exposure | **FAIL — historical edge error-log exposure; forward logging corrected** | The query-free Edge access log excluded arguments, and selected Camera Gateway, Identity, Stream and Keycloak logs contained no JWT-like tokens, Bearer tokens, RTSP userinfo or private-key markers. The old Edge `error_log stderr notice` did log full upstream request URIs during Gateway connection-refused errors, including playback-grant query parameters (24 matching old lines; values were not printed). Those entries were over 32 minutes old, exceeding the configured 30-minute maximum grant lifetime. The isolated Edge config was changed to send only emergency error logs to `/dev/null`; `nginx -t` and reload passed. A subsequent invalid-grant request returned 401 and created no additional query-bearing error record. Existing Docker log history was not cleared. This remains an operational finding to address in packaged ingress logging/retention before release. |
| C — Gateway interruption and local pipeline | **PASS — interruption controlled** | While authenticated browser playback was active, stopping only the Gateway caused external playlist requests to return HTTP 502. Test source, RTSP fixture, Video Ingest Agent, MediaMTX, Stream Service and Camera Service remained up; local ingest continued. The outage was held about 49.6 seconds by the test procedure while diagnosing a probe, so that is not a natural recovery-time measurement. A transient process inventory sampled two FFmpeg processes once; it was not investigated and is not claimed as proof of duplicate pipelines. The stable post-recovery inventory showed one FFmpeg pipeline. |
| C — Agent reconnect and external transport recovery | **PASS** | After Gateway restart, the existing supervised Agent republished the tunnel (`tunnel_published`). The first successful browser tunnel probe occurred within 1.75 seconds of that probe starting; the individual successful request took 40 ms. No additional Agent was left running. The active external edge and Gateway are now restored. |
| C — Authenticated player recovery | **PASS — application reload workflow; automatic retry NOT RUN** | A fresh authenticated watch workflow after transport recovery loaded protected HLS successfully, decoded 1280×720 video, reached `readyState=4`, and advanced `currentTime` by 5.04 seconds. Buffered `readyState` during the outage was not accepted as recovery evidence. Automatic recovery of the already interrupted player was not demonstrated; recovery required the supported authenticated watch reload. No non-idempotent request replay was added. |
| C — No duplicate video pipeline | **NOT RUN** | Final stable process inventory showed one FFmpeg process, but one transient sample showed two and was not fully resolved. No claim of zero duplicate creation is made from this acceptance. |
| D — Independent local HTTPS operation | **PASS** | With External Edge and Gateway unavailable, an isolated local HTTPS ingress served the same canonical origin using loopback-only browser hostname resolution, existing certificate/PKI and normal TLS verification. A fresh Keycloak login completed with the unchanged canonical issuer and exact redirect origin; authenticated nonempty camera list and protected local HLS playback succeeded (200, 1280×720, `readyState=4`, +5.05 seconds). No system DNS/hosts settings changed. Internal JWKS retrieval HTTP 200 from Phase 5c.2 is reused. The existing camera pipeline remained running. |
| D — Restore External Gateway | **PASS** | The original local-ingress config was restored, the existing HTTPS edge container was started, the existing Gateway binary was restarted on its original loopback listeners, and the existing Agent supervisor republished its tunnel. No database, volume, application image or unrelated project was changed. |
| E — Direct media, recording, management and internal routes | **PASS — Edge boundary** | Final TLS-verified requests to `/hls/`, `/media-hls/`, `/api/v1/recordings`, `/recordings/`, `/internal/media-auth/authorize`, `/actuator/health`, `/actuator/`, camera detail, stream start/stop, `/api/v1/admin` and `/api/v1/management` returned 404 from External Edge. Anonymous routed `/api/v1/cameras` returned 401. The 404 results establish ingress route denial, not application tenant authorization; Group A used direct Camera Gateway responses for that distinction. |
| E — Focused test and diff validation | **PASS** | The exact Java test above passed. `git diff --check` passed after this documentation update. No broad regression, load, soak or full architecture analysis was run. |
| Deferred nonessential functionality | **NOT RUN / DEFERRED** | WebSocket remains outside the demonstrated HLS MVP. External camera registration's prior HTTP 403 remains unresolved and deferred for the investor demonstration. Invitation acceptance and automatic player retry are also not established by this acceptance. |

The temporary independent HTTPS listener was removed by restoring the original local-ingress configuration. The test deployment, HTTPS edge, Gateway, supervised Agent, registered camera and RTSP fixture remain running. Safe status-only evidence is stored under `/tmp/phase425a5e-*`; no JWT, grant, password or private key is included in the acceptance evidence output.

## Phase 4.2B.5e.1 — Final security remediation and pipeline uniqueness

No successful 5e authorization or local-independence group was repeated. This follow-up addressed the two remaining findings. Application code, authorization, Gateway transport core, images, database and volumes were not changed.

### A — Query-safe operational logging

| Gate | Result | Evidence and limitations |
|---|---|---|
| Maintained Nginx configuration | **PASS** | Updated the deployed Ansible template `deploy/nginx/streaming-edge.conf.j2`, its full reference config `deploy/nginx/streaming-edge.conf.example`, and reusable External Gateway config `deploy/nginx/external-gateway-edge.conf.example`. The active isolated External Edge and local ingress configs were updated and reloaded. All use `error_log /dev/null emerg`; HTTP access records use `$uri` (never `$request`/`$request_uri`) and record status, request time, upstream status and upstream response time. The TLS SNI stream layer records only peer, protocol, status, byte counts and session duration. |
| Native Nginx error-log handling | **PASS — bounded safe alternative** | Nginx native error records can include the original request target and do not provide a safe query-redaction formatter. Raw error records are therefore disabled for the ingress processes. Operational failure diagnosis retains path/status/upstream-status/request/upstream timing fields in access logs and service-specific logs. This omits Nginx's detailed socket/parser error cause; operators must use upstream status/timing and application/Agent logs. |
| Successful and invalid protected requests | **PASS** | A fresh authenticated session after restoring the edge returned protected playlist and segment HTTP 200, 1280×720 and `readyState=4`. Synthetic invalid-grant probes returned HTTP 401 through both External Edge and local ingress. The fresh grant and synthetic marker were absent from selected edge, ingress, Camera Gateway, Camera Service, Stream Service and Ingest Agent logs. |
| Connection failure and Gateway interruption | **PASS** | Across each of the three recovery cycles, a protected synthetic-marker request during Gateway unavailability returned HTTP 502. No marker was present in the External Edge, local ingress or application logs. |
| Upstream timeout | **PASS** | A temporary exact-match playback location on the loopback edge routed to a local slow upstream with a 1-second read timeout; the synthetic-marker request returned HTTP 504. The temporary route and listener were removed, original proxy config restored, `nginx -t` and reload passed, then a fresh authenticated HLS request returned 200. No marker was persisted. |
| Local-ingress upstream connection failure | **PASS** | A temporary exact-match playback route to a closed loopback port returned HTTP 502 with a synthetic query marker. Restored the original config, passed `nginx -t` and reload, verified local ingress root HTTP 200, and found zero marker occurrences in its persisted log. |
| Camera Gateway and Stream logging paths | **PASS** | Source review confirmed Camera Gateway's OIDC access filter records `request.getPath().value()` without the query; Stream playback controllers do not log request URLs or grant parameters. Runtime scans of selected Camera Gateway, Camera Service, Stream Service and Ingest Agent logs found zero occurrences of the synthetic markers or the exact fresh grant. The external Gateway process log also had zero matches. No application logging code change was needed. |
| Historical Docker log cleanup | **NOT RUN — retained by instruction** | The 24 historical External Edge error records identified in 5e remain in existing Docker logs; values were not printed, logs were not deleted and acceptance evidence was not destroyed. The entries predate the configured 30-minute maximum grant lifetime. Treat the old log store and any existing backups as sensitive until their authorized retention period ends; restrict access, do not copy/export the records, and expire them only through approved Docker/log-management retention after evidence-preservation requirements permit. The maintained production Compose config bounds JSON logs at 20 MiB × 5 files; this does not retroactively clean the isolated acceptance logs. |

### B — Pipeline uniqueness across three Gateway cycles

| Cycle | Gateway held down before restart | External result | Local HLS while Gateway was down | Agent recovery |
|---|---:|---|---|---|
| 1 | 1.290 s | Root and protected probe 502 | Master/media/segment 200 | `tunnel_published`; root 200, anonymous Camera API 401 |
| 2 | 3.530 s | Root and protected probe 502 | Master/media/segment 200 | `tunnel_published`; root 200, anonymous Camera API 401 |
| 3 | 1.278 s | Root and protected probe 502 | Master/media/segment 200 | `tunnel_published`; root 200, anonymous Camera API 401 |

The first failed external probe was observed within each cycle's 5-second polling bound; an exact per-cycle Agent reconnect latency was not captured. The Gateway was held down for the controlled intervals shown above. Earlier harness retries also caused short Gateway-only restarts while fixing evidence collection; the table above is the final measured three-cycle set.

The Ingest Agent API reported exactly one pipeline for camera `a078466f-9a50-4dde-a644-94be1cada516`, `RUNNING`, with unchanged command ID, namespace PID 50 and `restartCount=0` in every recorded baseline/during/after sample. Its output time advanced across each outage. Host PID 186000 (PPID 184746, `video-ingest-agent`) remained the same camera FFmpeg from 20:01:27; its input path was `/testsrc` and its MediaMTX output path was `/1a425c1e-7352-44b1-b7b7-0b5132da0937/a078466f-9a50-4dde-a644-94be1cada516`. No FFmpeg argv, RTSP user-info or media credential was printed or stored.

The separate fixture publisher was FFmpeg PID 89549 (PPID 89510) in `phase425a5d-testsrc-publisher`, started at 19:20:40 and publishing only `/testsrc` to the RTSP fixture. Across the isolated project container inventory, these were the only two FFmpeg processes: one ingest pipeline and one fixture publisher. No additional Agent FFmpeg, orphan FFmpeg, unexpected pipeline restart or same-camera-path producer was found. A baseline `ffprobe` PID was a short-lived child of the Ingest Agent's RTSP output monitor; it disappeared in the next samples, consistent with the code's bounded periodic output-health probe, and was not an ingest pipeline.

The MediaMTX management API is disabled in the maintained fixture config and was not enabled or restarted for this check. Thus an independent MediaMTX session-list query was **NOT RUN**. Publisher uniqueness was established from the Agent's single RUNNING camera entry, its one owned FFmpeg PID/output path, the separately classified fixture publisher/path, the complete isolated-project FFmpeg inventory, stable process identity across outages, and continued nonempty local HLS output. No competing MediaMTX publisher was observed.

### C — Deferred MVP items and validation

| Item | Result |
|---|---|
| Automatic retry of an already interrupted browser player | **NOT RUN / DEFERRED**; the manual authenticated watch reload recovery was demonstrated in Phase 5e and was not repeated. |
| Invitation acceptance workflow | **NOT RUN / DEFERRED**; isolated dev-link generation remains disabled. |
| WebSocket integration | **NOT RUN / DEFERRED**; not required for the HLS MVP. |
| External camera registration HTTP 403 | **NOT RUN / DEFERRED**; prior 403 remains unresolved and was not retested. |
| `nginx -t` | **PASS** for active External Edge and local ingress, plus rendered maintained streaming example, Ansible template and External Gateway edge example. |
| Targeted application tests | **NOT RUN**; no application source changed. No full regression, load or soak test ran. |
| `git diff --check` | **PASS** after documentation changes. |

The isolated platform, camera pipeline, RTSP fixture, External Edge, Gateway and Agent tunnel remain running. The complete status-only process/log evidence is in mode-0600 `/tmp/phase425b5e1-runtime-evidence.json`, `/tmp/phase425b5e1-timeout-evidence.json` and `/tmp/phase425b5e1-restore-smoke-evidence.json`.

## Phase 4.2B.5f — Final integration regression and checkpoint

- **PASS — Frontend:** `npm run build` passed with the production Vite build. A second production build with synthetic `VITE_AUTH_MODE`, API, issuer, realm, client and redirect values passed and exercised build-time fallback compilation. No dedicated unit-test script covers runtime configuration; the package exposes only the browser Broadcast E2E, which was not repeated because it would repeat the completed playback acceptance.
- **PASS — Java security:** `OidcJwtValidatorsTest` filtered class passed, including the correctly signed wrong-issuer case. This is one source test class; its JUnit report is the execution record.
- **PASS — Rust:** Gateway and Agent each passed `cargo check --locked` with `CARGO_BUILD_JOBS=1`. The complete locked `gateway-transport-core` suite passed 157 tests across unit, integration and doc-test targets; an initial sandbox attempt had 8 loopback permission failures and 26 passing unit tests, then the same command outside the sandbox passed. The existing unused `h2` warning remains.
- **PASS — Maintained and active Nginx:** active External Edge and local ingress `nginx -t` passed. Rendered maintained streaming example, Ansible template and External Gateway edge example had previously passed `nginx -t` during 5e.1; this phase did not alter those files after that validation.
- **PASS — Compose:** active `phase425a1` config passed `docker compose --env-file /tmp/phase425a1.env -f docker-compose.streaming.yml -f /tmp/phase425a1-frontend.override.yml -f /tmp/phase425a1-oidc.override.yml -f /tmp/phase425a1-stream.override.yml config -q`. Secret-bearing env and override files remain outside Git.
- **PASS — Runtime smoke:** direct TLS-verified loopback requests returned External HTTPS frontend 200, canonical OIDC discovery 200, anonymous Camera API 401 and 404 for `/hls/`, `/media-hls/`, `/api/v1/recordings` and `/internal/media-auth/authorize`. Agent API reported one `RUNNING` camera pipeline with `restartCount=0` and advancing output. Full playback was not repeated.
- **PASS — Actual runtime inventory:** Compose project `phase425a1`, Compose 2.40.3, base `docker-compose.streaming.yml` plus `/tmp/phase425a1-frontend.override.yml`, `/tmp/phase425a1-oidc.override.yml`, `/tmp/phase425a1-stream.override.yml` and private `/tmp/phase425a1.env`. Images: frontend `surveillance/broadcast-player:phase425a1-protected-hls-final` (`sha256:cddd382411d37dbe1a991c1340499ef198ccf69fda867ebe86232b35e375dd10`); Camera Service `surveillance/camera-service:phase425a1-current` (`sha256:6178e3fa82b2390fc300387d1861f2d29ea58bb9b73587514dbee75e8fbc8de5`); Stream Service `surveillance/stream-service:phase425a1-current` (`sha256:39c0679c95a072551f391cfa744f8da26c2d1bbef6b96af4421e0214c651b20f`); Video Ingest Agent `surveillance/video-ingest-agent:phase425a1-current` (`sha256:7f540caf9653e38b2a4bc79dbb68ce42d20393232e8e5106ddd5d118cd4d6070`). The RTSP fixture is `phase425a5d-rtsp-fixture` with publisher `phase425a5d-testsrc-publisher`; Agent reads `/testsrc` and publishes tenant/camera-scoped MediaMTX output on the shared isolated `phase425a1_default` network. Reproduction requires that network path, fixture RTSP reachability, MediaMTX publish reachability, and private Compose env/override values. Phase 4.2B.6 must move the temporary frontend/OIDC/stream settings, canonical issuer/JWKS routing, ingress TLS/logging policy, and fixture-independent networking into maintained deployment configuration. No secret-bearing override contents are copied here.
- **NOT RUN / DEFERRED:** historical grant-bearing Docker log cleanup/retention enforcement; direct MediaMTX session enumeration; already-interrupted player automatic retry; invitation workflow; WebSocket; external camera registration HTTP 403 investigation; WAN deployment, capacity qualification, full load and soak. These are not production-readiness claims.
- **PASS — `git diff --check`;** candidate-file secret review found no credential, key, token, grant, certificate, temporary config or sensitive runtime evidence intended for Git.
