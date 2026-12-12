# Architecture

## Decision

Add two separately built Rust programs: a public `external-gateway` and an optional per-installation `gateway-agent`. The Agent initiates mutually authenticated TLS to the Gateway over TCP 443. Gateway terminates the agent tunnel, accepts browser HTTPS at an installation hostname, and forwards only HTTP requests over logical tunnel streams to one fixed local HTTP ingress. Source audit disproved Java API Gateway as a complete upstream: production has separate player, API and Keycloak hostnames, while the player serves static SPA and Keycloak publishes an issuer origin. The local ingress is a separately deployed Nginx/reverse-proxy component; it routes to existing frontend, broadcast player, Keycloak and Java Gateway without duplicating authorization. The Agent remains application-independent and knows only its fixed ingress origin.

WebSocket plus Yamux over WebSocket/TLS is the MVP candidate because it fits outbound TCP 443 and offers multiplexed bidirectional streams in the Rust ecosystem. This is provisional: HTTP/2 CONNECT/extended CONNECT has standardized framing and flow control but proxy/intermediary support and Rust integration need a prototype; QUIC offers multiplexing and cancellation but UDP reachability violates the compatibility baseline. Compare all three in Phase 4.2 before freezing the wire protocol. Avoid custom cryptography.

```mermaid
flowchart LR
 Browser -->|HTTPS installation.example| Edge[External Gateway: TLS and host router]
 Edge -->|owned logical stream| Tunnel[Agent mTLS tunnel]
 Tunnel --> Agent[Gateway Agent]
 Agent -->|HTTP only, fixed address| Local[Existing API Gateway]
 Local --> FE[Frontend / Broadcast player]
 Local --> App[Existing application services]
 App --> KC[Keycloak]
```

The public hostname routes the complete browser origin through the installation tunnel. Keep the API Gateway's routes and policy authoritative; never publish internal service ports. Agent failure removes remote availability while cameras, local clients, ingest, storage, and existing local OIDC continue operating.

TLS terminates at the External Gateway for browser HTTPS and at the Gateway/Agent boundary for agent mTLS. The Gateway can observe browser credentials, cookies, bearer tokens, and decrypted HTTP/HLS bodies. The Agent and local API Gateway see forwarded HTTP and user credentials. Video bytes are not stored or transformed, but are readable to these components. End-to-end browser TLS to the local installation would require a different SNI/certificate model and is not the MVP.

## Phase 4.2A.1.4 — TLS/mTLS implementation architecture

The existing Rust workspace locks the compatible Rustls stack: `rustls 0.23.48`, `tokio-rustls 0.26.6`, `tokio-tungstenite 0.28.0`, `rustls-pemfile 2.2.0`, and test certificate generator `rcgen 0.14.12`. `tokio-tungstenite` is enabled with `rustls-tls-native-roots`; its resolved TLS backend is Rustls and it resolves to the same locked `tokio-rustls`. Keep this stack; do not add another TLS implementation. Phase 4.2A.1.4c adds separate mandatory-mTLS Agent server and client builders using the same explicit AWS-LC provider, TLS 1.2/1.3 policy and existing PEM loaders. No dependency versions changed.

```mermaid
flowchart LR
  Browser[Browser] -->|HTTPS, no client certificate| B_TLS[Gateway browser TLS endpoint]
  B_TLS --> HTTP[Public HTTP routing]
  Agent[Gateway Agent] -->|outbound TCP 443, TLS + client certificate| A_TLS[Gateway agent TLS endpoint]
  A_TLS -->|WebSocket upgrade after TLS succeeds| WS[WebSocket]
  WS --> Byte[WsByteStream]
  Byte --> Yamux[Yamux]
  Yamux --> Forward[HTTP forwarding]
  Forward -->|fixed local ingress| Local[Installation local ingress]
```

TLS policy is selected by separate SNI names and logical endpoints (for example `agent.gateway.example` and `tenant.access.gateway.example`). Both may share public TCP 443 only when a TLS-passthrough SNI router or an explicit ClientHello dispatch selects separate TLS listeners/configurations; do not assume one Rustls server configuration can safely apply different client-auth policies by hostname. The agent endpoint requires a validated client certificate and accepts only the tunnel WebSocket protocol; the browser endpoint uses standard server-authenticated HTTPS and does not request or require an Agent certificate. SNI selection must not permit fallback from a failed mTLS agent handshake to the browser policy. Unknown SNI, wrong ALPN/HTTP protocol, invalid WebSocket upgrade, or a plaintext connection is rejected; there is no plaintext fallback.

The Agent first validates the Gateway's server certificate chain to configured trusted roots and verifies the configured agent endpoint hostname against SAN. It then presents its installation client certificate during the same TLS handshake. The Gateway validates the client certificate chain to the configured Agent CA, certificate validity period, client-auth EKU/key usage, and configured revocation data before accepting the WebSocket upgrade. Do not assume a successful Rustls chain check provides online OCSP or an operational revocation service. The production design must select CRL or bounded local revocation snapshots, define refresh/outage behavior, and evict active sessions on revocation. Mutual TLS authenticates a certificate key holder only. The selected design resolves the verified leaf DER SHA-256 fingerprint to exactly one enabled registry installation before WebSocket upgrade, then checks the registration claim before creating Yamux or publishing tunnel/hostname ownership. Neither a certificate nor an installation ID in protocol metadata grants tenant access; tenant authorization stays in existing platform services.

Use Rustls with TLS 1.3 preferred and TLS 1.2 as the minimum compatibility version; reject older protocol versions and obsolete cipher configuration. Configure trust roots explicitly: Agent trusts the Gateway issuing/public CA set, and Gateway's mTLS verifier trusts only the dedicated Agent issuing CA set. Do not disable chain, validity, hostname, or signature checks. Browser server certificates follow normal public HTTPS validation. Test certificates are generated from isolated ephemeral CAs and are never reused as deployment credentials.

The preferred load-balancer arrangement for the Agent SNI is TLS passthrough, so External Gateway's Rustls verifier sees and validates the original Agent certificate. If a load balancer terminates Agent TLS, a second mTLS connection from the load balancer to Gateway protects only that backend hop; it does not authenticate the original Agent. That arrangement is outside the initial design unless the trusted load balancer validates the original certificate and conveys an integrity-protected, connection-bound identity assertion over a separately authenticated backend channel. A caller-supplied certificate header or an unbound identity value is never trusted. Browser TLS may terminate at a load balancer only when that load balancer and its protected backend hop are included in the browser-credential trust boundary.

The prototype uses `tokio_rustls::TlsAcceptor` for TLS accept, `TlsConnector` for verified Agent server authentication, and the existing Tungstenite handshake over the established TLS stream. `server_only_config` remains client-certificate-free for browser policy and isolated tests. The separate `agent_mtls_server_config` requires a Rustls `WebPkiClientVerifier` configured with explicit Agent CA roots; there is no anonymous-client allowance or fallback. `agent_client_config` verifies the Gateway CA and endpoint hostname and presents the configured client chain. After handshake, `verified_peer_certificates` exposes the chain Rustls authenticated. This proves certificate peer authentication only, not installation or tenant authorization. The TLS handshake timeout remains 10 seconds. This does not implement the public browser endpoint or production listener routing.

Private keys must be loaded from operator-provisioned files or secret mounts with restrictive owner and mode, never committed, copied into Compose configuration, logged, or placed in command-line arguments. The prototype loader accepts regular non-symlink PEM files up to 1 MiB, checks that the opened path still names the inspected file, and on Unix requires the private key to be owned by the current process user with mode 0400 or 0600; it rejects private-key loading on non-Unix platforms pending equivalent permission checks. Certificate/key mismatch, malformed chain, unreadable credential, trust-store failure, and expired/not-yet-valid certificate are startup/handshake failures; fail closed and emit a redacted reason category. TLS handshakes have a 10-second bound. Do not log private material, bearer tokens, cookies, full request bodies, or HLS grants. Initial enrollment, installation-to-certificate issuance, automated renewal, and production revocation distribution are not designed/implemented here; the near-term acceptance uses ephemeral test CA and certificates. Production operation must define renewal overlap, emergency revocation, active-session eviction, and behavior during revocation-service outage before exposure.

The physical stack remains `TCP -> TLS -> WebSocket -> WsByteStream -> Yamux -> HTTP forwarding`. TLS protects and authenticates the Agent transport; it does not alter the forwarding ownership model, provide end-user identity, or bypass Keycloak, tenant authorization, playback grants, or local ingress policy.

## Integration boundary

## Phase 4.2B.2 executable composition

The executable packages are `gateways/external-gateway` and `gateways/gateway-agent`; both use `gateway-transport-core` as their sole transport implementation through a local Cargo path dependency. The Gateway loads a bounded local authorization registry, performs mandatory Agent mTLS before fingerprint-to-installation authorization and registration, and publishes only registered authorized Yamux sessions. Its Agent listener has a bounded handshake task count. Its HTTP/1.1 demonstration ingress remains loopback-only and uses the existing experimental installation selector; that selector is not public Internet authorization. The Agent uses the existing reconnect supervisor, verifies the configured Gateway CA/hostname, and forwards only to its fixed configured local upstream.

Both executables accept a maximum 64 KiB `key=value` configuration file and reject unknown and duplicate singleton keys. Gateway installation records may be repeated as `installation=INSTALLATION_UUID|TENANT_UUID|FINGERPRINT[,FINGERPRINT...]`; the existing `InstallationRegistry` enforces canonical identity and fingerprint validation/uniqueness. Gateway shutdown stops accepts, cancels and joins registration tasks, removes published session handles, and asks the HTTP task to stop. The HTTP task drains connections for two seconds then aborts and joins remaining bounded tasks; the process has a five-second HTTP task deadline with a logged forced-abort fallback. Agent shutdown signals the supervisor and waits at most five seconds.

Process acceptance is loopback-only. It has verified two-installation routing, GET/POST byte integrity, concurrent isolation, Gateway restart recovery, unauthorized and duplicate Agent rejection, invalid config startup failure and handshake admission recovery. Public HTTPS/browser authorization and WAN qualification remain deferred; see the phase 4.2B.2 records in [ACCEPTANCE_PLAN.md](ACCEPTANCE_PLAN.md).

Phase 4.2B.3 ingress foundation uses Nginx stream SNI preread on one TCP socket. The `agent.example.invalid` route is passed unchanged to the Gateway TCP listener, preserving mandatory mTLS verification in Rustls. Browser SNI is passed to a separate loopback Nginx HTTPS listener/certificate, which validates SNI against Host and resolves an exact configured hostname-to-installation map. The sample overwrites or removes untrusted routing/identity headers and rejects ambiguous framing, absolute-form targets, CONNECT and Upgrade. Its browser default returns 404; its named loopback proxy is inaccessible until reviewed authorization-aware routes are explicitly connected. A pinned Nginx 1.28.0 Alpine image with built-in `stream` and `ssl_preread` passed raw HTTP and loopback process acceptance; exact evidence and remaining parser/auth cases are in [ACCEPTANCE_PLAN.md](ACCEPTANCE_PLAN.md). The example binds all front listeners to loopback. Local application services remain responsible for end-user authentication and tenant authorization; hostname mapping and Agent mTLS convey no browser user identity.

Initial upstream is one configured local HTTP origin at the dedicated ingress, not caller-selected destinations. Preserve validated paths and query strings; no arbitrary TCP. Public HTTPS and OIDC issuer strategy is detailed in [OIDC_ORIGIN_DESIGN.md](OIDC_ORIGIN_DESIGN.md). Local and remote clients use one canonical HTTPS issuer; local DNS resolves it to local Keycloak/ingress, preserving operation offline.

The local ingress has separate logical vhosts/routes for SPA, API, playback and canonical identity host. Public path/method policy is in [INTEGRATION_ROUTES.md](INTEGRATION_ROUTES.md); it is deliberately narrow. No blanket exposure of the Java Gateway route table.

No WebRTC, HLS cache, QUIC production transport, direct MediaMTX access, or demonstration-only unauthenticated route exposure in MVP.

## Phase 4.2A.1.5 — Agent certificate to installation binding (design)

### Identity decision

Use the SHA-256 fingerprint of the complete DER leaf client certificate as the prototype's authenticated Agent identity. After the successful mTLS handshake, Gateway hashes the leaf returned by `verified_peer_certificates`; it does not read identity from Common Name, HTTP headers, WebSocket metadata, or a claimed installation ID. The local trusted registry maps that exact fingerprint to one installation record. A certificate fingerprint identifies one issued certificate, not a tenant, user, or installation by itself.

| Scheme | Security and operational properties | Decision |
| --- | --- | --- |
| Leaf certificate SHA-256 fingerprint | Exact certificate pin; rotation changes identity and requires an explicit registry update/overlap; straightforward to compute from the verified peer chain | **Selected for prototype** |
| SPKI/public-key fingerprint | Survives certificate renewal with the same key, but encourages key reuse and does not distinguish certificate validity periods or EKU changes | Rejected for initial prototype |
| SAN URI installation claim | Human-readable stable identifier only when issuance correctly constrains it; requires CA issuance policy and robust URI parsing, and rotation is still a lifecycle concern | Deferred until issuance infrastructure exists |
| Subject Common Name | Ambiguous legacy field, unsuitable as a unique authorization key | Prohibited |

Use a fixed lowercase hex encoding of the SHA-256 digest in registry configuration. Reject malformed fingerprints, duplicate mappings and unknown certificate fingerprints. Do not accept arbitrary digest algorithms or normalize identity based on certificate subject text.

### Minimal trusted installation registry

Use a bounded, locally configured read-only registry for the experimental Gateway; no new database or service. Each record contains `installation_id` (UUID), `tenant_ids` (a non-empty set of platform tenant UUIDs associated with the installation), one or more explicitly authorized certificate fingerprints during a planned rotation overlap, and `enabled`. Tenant membership is derived only from this trusted configuration. Duplicate installation IDs, a fingerprint assigned to more than one record, duplicate tenant entries, malformed identifiers, empty identity sets, or invalid configuration prevent Gateway startup. Unknown fingerprint, disabled installation, ambiguous lookup, or registry read/validation failure rejects the connection and fails closed.

The registry authorizes the installation's right to register a tunnel. It does not authenticate an end user, grant a user tenant membership, or authorize a request to a tenant. An installation can be associated with multiple tenants; each browser request still passes through local ingress and existing Keycloak/application authorization. The Gateway may use registry tenant ownership only for later host-to-installation route selection, never to bypass platform authorization.

### Authorization and registration sequence

```mermaid
sequenceDiagram
  participant A as Gateway Agent
  participant G as External Gateway
  participant R as Local installation registry
  participant W as WebSocket/Yamux
  participant H as HTTP forwarding
  A->>G: TCP + TLS ClientHello
  G-->>A: Server certificate
  A->>G: Client certificate + TLS Finished
  G->>G: Rustls validates chain, validity, EKU; compute verified leaf SHA-256
  G->>R: Resolve exact certificate fingerprint
  R-->>G: One enabled installation + trusted tenant set
  G->>A: Continue only if certificate maps uniquely to enabled installation
  A->>G: WebSocket upgrade
  G->>A: WSS established
  A->>G: Registration preface: protocol version + claimed installation UUID
  G->>G: Compare claim with registry-derived installation UUID
  G-->>A: Registration accepted or connection closed
  G->>W: Create/drive Yamux only after registration accepted
  W->>H: Publish authorized session ownership
```

The registry lookup happens after TLS authentication and before WebSocket upgrade. The registration preface is an application-level consistency check, not an identity credential: the certificate lookup remains authoritative, and a missing, malformed, unsupported, or mismatching claim closes WSS. No Yamux driver, tunnel ownership entry, hostname route, or HTTP forwarder is created before the registration check succeeds. The registration preface must be framed and bounded in a later protocol implementation; do not add a custom cryptographic handshake.

Future session ownership stores the immutable registry-derived installation ID, tenant set reference, certificate fingerprint, and physical connection generation. Host routing resolves to a registered installation and then to its current authorized session; request-supplied installation/tenant headers cannot select or replace this context. Generation fencing and atomic session replacement remain later work and are not implied by this design.

### Active tunnel registry ownership

The experimental active tunnel registry is separate from the immutable installation authorization registry. The latter authorizes certificate identity; the former owns published `AuthorizedGatewayYamuxSession` values. Its bounded in-memory map is keyed only by the installation ID carried inside the authorized session. Publication transfers session ownership, and duplicate or capacity rejection drops the candidate session without replacing an existing entry. The default per-process ceiling is 1,024 entries and may be lowered at construction.

Published sessions are represented by read-only weak handles. A handle exposes the immutable installation context and certificate fingerprint copied from the authorized session, plus one bounded stream-opening operation; it does not own the session. The shared stream-opening budget is five seconds across waiting for the per-entry mutex and the Yamux open request. Registry lookup supports route selection only and never grants end-user authorization.

The Tokio global map mutex protects only short in-memory map transitions. Publication has no await after acquiring it. Conditional removal requires the installation identity and the exact private `Arc` entry state from a live handle; the stored numeric entry token is currently reserved and is not used for generation fencing. Under the map mutex, removal invalidates that state and removes its entry synchronously. This is the linearization point relative to lookup and later publication. Stream admission linearizes at the validity check while holding the per-entry mutex: opens admitted before removal may finish, while later opens fail. The global map mutex is never held while awaiting stream operations, network I/O, or transport cleanup. The removed map owner is dropped after unlocking; cloned weak handles cannot keep the session alive. Cancellation while publication or removal waits for the global mutex leaves the map unchanged. After removal acquires the mutex, invalidation and map removal contain no asynchronous suspension point.

The registry starts one detached cleanup task for each published session. That task waits for the Yamux driver's termination observer and retains only `Weak` references to the registry map and entry state, plus the termination observer; it does not keep the registry or session entry alive. Once the driver terminates, cleanup upgrades the references, acquires the global map mutex, and removes the entry only when both the installation ID and `Arc::ptr_eq` entry identity still match. The removed owner is dropped after unlocking. This is process-local entry-identity fencing, not a distributed generation number or cross-process fence.

Runtime acceptance covers duplicate and capacity rejection, concurrent publication, stale handles, stream/removal concurrency, cancellation, automatic removal after physical disconnect, capacity recovery, republication and installation isolation. RECONNECT-04 deterministically suspended the real cleanup task after driver termination and before its `Weak` upgrades. It directly observed both `EntryWeakUnavailable` after old-entry removal and `EntryIdentityMismatch` when a test retained the old `Arc` while a replacement occupied the map; in both cases the actual cleanup task `JoinHandle` completed and the replacement remained operational. Yamux driver termination was directly observed in registry tests; later heartbeat lifecycle tests directly observed WebSocket pump termination.

The runtime HTTP routing tests observed a sanitized 502 when a selected but disconnected session could no longer open a stream, and a 404 after automatic cleanup removed the installation from lookup. A healthy second installation remained routable. Those routing tests covered abrupt disconnects; Phase 4.2A.1.7 later established loopback silent-network detection and recovery.

The experimental HTTP Gateway can route through this registry using the `x-experimental-installation-id` selector on its loopback-only registry listener. It validates one canonical installation UUID, calls registry lookup, and opens only that handle's stream. The selector is an untrusted route hint, not end-user authentication or authorization; it is removed before forwarding. Unknown or unavailable installations fail closed with no alternate-installation fallback. Registry mode parses the selector before acquiring one of 32 global `MAX_PENDING_HTTP_STREAMS` permits. A permit covers registry lookup and `handle.open_stream()` through local Yamux stream creation, then releases on return, error, timeout, or cancellation; it does not cover the upstream HTTP handshake, request-body forwarding, or response streaming. Excess callers wait asynchronously.

The listener accepts at most 64 HTTP connection tasks. HTTP/1.1 dispatches one service request at a time per connection, bounding application-level admission operations to 64: up to 32 holding permits and 32 waiting. A private test observer directly verified that saturation, the waiting 33rd valid request, and the full 32+32 bound. The same 64-task bound applies to the single-session mode, where a bounded 32-item channel queues stream requests and additional sends wait; its Gateway task opens streams sequentially. Each Yamux session independently retains its 64 stream limit. The global semaphore can cause cross-install head-of-line delay: runtime acceptance confirmed B waiting behind A's opens, then succeeding after cancellation released a permit while A remained locked. Per-installation fairness was not introduced. Runtime acceptance also verified malformed selector 400 during saturation, cancellation permit recovery, per-session stream exhaustion/recovery, streamed request and response integrity, and abrupt physical tunnel loss isolation. Both Yamux drivers and, in later heartbeat lifecycle tests, WebSocket pumps were directly observed terminating. This prototype does not implement production browser HTTPS termination or application authorization. Phase 4.2A.1.6b accepted Agent reconnect supervision and Phase 4.2A.1.7 accepted heartbeat for the demonstrated loopback scope; distributed generation fencing, WAN behavior and production deployment remain unimplemented or unverified.

Phase 4.2A.1.5 remains **PASS / CLOSED** for its isolated loopback scope. Phase 4.2A.1.6a subsequently verified automatic disconnected-entry cleanup and process-local delayed-cleanup identity fencing. Phase 4.2A.1.6b added Agent reconnect, authentication and shutdown acceptance; Phase 4.2A.1.7 added heartbeat and silent-blackhole detection for the demonstrated loopback scope. Remaining work includes distributed generation fencing, production HTTPS/browser ingress and user authorization, certificate lifecycle and active-session eviction, bounded configuration input before deserialization, production admission controls, strict public HTTP framing policy, WAN/deployment acceptance, and separate recording authorization review. The latest full regression is recorded in the Phase 4.2A.1.8 closure below.

Certificate rotation requires an explicit trusted-registry update. For overlap, two fingerprints may temporarily map to the same installation; each fingerprint must still be globally unique. Remove the old fingerprint after the new session is verified and the old certificate is retired. This phase does not define certificate issuance, automated overlap, revocation distribution, or live-session eviction.

The security audit added ceilings of 64 tenant IDs and 64 authorized certificate fingerprints per installation, in addition to the 1,024-installation limit. These constrain retained registry state and per-entry validation work. They do not bound a caller's already-allocated input vectors; any future file reader/deserializer must impose a byte limit before constructing registry entries. These are trusted local configuration bounds, not remote admission controls.

## Phase 4.2A.1.6b — Agent reconnect supervisor lifecycle

The supervisor owns a sequential state progression: bounded TCP connect; verified TLS/mTLS; WebSocket upgrade; bounded installation registration; then an Agent-side Yamux session and forwarding loop. Gateway authenticates the presented certificate against the configured CA, resolves its verified leaf fingerprint to an enabled installation before upgrade, and checks the registration UUID against that trusted record. An ACK confirms registration only. The Gateway's active registry publishes separately after creating the authorized session; duplicate publication is rejected and cannot replace the current live session.

Retry defaults remain 500 ms initial, 30 s maximum, 30 s stable-session threshold and 0.2 jitter. The exponential backoff retains the existing 1 ms floor and maximum cap. A session resets the exponent only after active time reaches the stable threshold; setup and teardown time do not count. Each backoff obtains independent random bytes from the existing AWS-LC system CSPRNG, eliminating the shared fixed seed used by independently started processes. Entropy failure returns an error and does not fall back to deterministic shared state. Policy unit tests remain deterministic by passing explicit jitter samples to the delay calculation.

The current deadlines are TCP connect 5 s, client TLS handshake 10 s, WebSocket upgrade 5 s and registration 5 s. Shutdown is selected against the TCP connect and complete authentication/registration future. Pending TCP connect cancellation is covered by source inspection, not a runtime scenario. On active shutdown or observed session termination, the forwarder stops accepting streams, aborts and joins owned forwarding tasks, then the supervisor awaits Yamux and WebSocket pump termination before retrying. Best-effort Agent lifecycle observers do not indicate Gateway readiness or publication.

The supervisor does not automatically replay interrupted HTTP requests. Phase 4.2A.1.7 adds native WebSocket Ping/Pong heartbeat and loopback-tested silent-blackhole detection; see the final acceptance section below. SUPERVISOR-01/02/03/04/06 passed and SUPERVISOR-05 passed for active session, backoff, TLS, WebSocket upgrade and registration cancellation. Pending TCP connect cancellation remains verified by source inspection only, without a dedicated runtime test. Acceptance is limited to loopback. WAN and production deployment remain unverified.

## Phase 4.2A final prototype status

**PASS / CLOSED for the demonstrated isolated loopback prototype scope.** The prototype combines WebSocket byte transport, Yamux multiplexing, bounded resources/backpressure, fixed-upstream TCP/HTTP forwarding, mandatory Agent mTLS, installation authorization and registration, registry routing, automatic cleanup with process-local stale-cleanup fencing, Agent reconnect, end-to-end HTTP recovery, native Ping/Pong blackhole detection, and owned shutdown. Final locked regression: 33 unit tests, 116 integration tests and 5 compile-fail doctests; 154 passed, 0 failed, 0 ignored. This is not a production-readiness claim.

### Phase 4.2B implementation roadmap

1. **Working demonstration deployment:** build the Gateway and Agent executables; load explicit demo configuration and credentials; wire the Agent to the existing local ingress; provide separate public HTTPS and Agent mTLS endpoints; route by authenticated installation and preserve existing end-user authorization. Demonstrate the real UI/API/Keycloak/HLS path before expanding infrastructure.
2. **Platform and operational integration:** integrate with local ingress, Keycloak, UI, API and HLS; define certificate provisioning, overlap rotation, revocation and active-session eviction; add bounded production configuration loading, connection admission, health/readiness, logs, metrics and deployment/rollback configuration.
3. **Acceptance and capacity:** verify a controlled public HTTPS/mTLS deployment and real network/WAN failure modes, then measure the demonstration target of 10 cameras and 10–20 viewers. Keep production-scale capacity work dependent on measured demonstration needs.

Production requirements still open include production executables/configuration, public HTTPS ingress and a separate Agent mTLS endpoint, secure installation routing plus end-user authorization, certificate lifecycle and session eviction, platform integration, deployment operations, and real-network acceptance. The prototype's selector is not authorization, heartbeat timing is loopback evidence, and sufficiently prolonged bounded-write backpressure can terminate an otherwise connected transport.

## Phase 4.2B.4 — Certificate operations

The standalone `gateway-admin` CLI is the administrative boundary for the initial Agent certificate lifecycle. It stores bounded installation/tenant/fingerprint records in a local mode-0700 directory, serializes writers with a local create-new lock, and writes new state/config atomically. It reuses `InstallationRegistry` validation and the production DER SHA-256 fingerprint type; Gateway exports remain compatible with the executable parser. An explicit empty-registry mode supports fail-closed removal of the final certificate authorization without invoking legacy single-installation fallback.

Agent keypairs and CSRs are created at the installation side. The administrator signs an approved CSR with an offline Agent CA and returns the certificate; the private key does not cross the boundary. Rotation allows old and new fingerprints in exported Gateway config, applies that config with a controlled Gateway restart, switches the single active Agent, verifies it, then removes the old fingerprint and restarts again. Authorization removal is a registry operation, not CRL/OCSP revocation; it takes effect on restart and terminates all current sessions. Other installations reconnect through their existing supervisor. The CA signing key is unencrypted PEM with mode 0600 under a mode-0700 directory and must remain outside runtime deployments; before signing, the CLI verifies the CA self-signature, constraints/key usage and key/certificate match. Encrypted backups/HSM custody remain operator responsibilities. Browser TLS issuance is separate. See [`GATEWAY_ADMIN.md`](GATEWAY_ADMIN.md) for operation and rollback steps.
