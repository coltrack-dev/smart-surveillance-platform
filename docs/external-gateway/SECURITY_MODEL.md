# Security model

## Identity and enrollment

Installation UUID is a platform enrollment identity, separate from tenant UUID, user identity and camera identity. Enrollment should use a short-lived, single-use local token delivered by an administrator over a trusted channel; agent generates a private key locally and submits a CSR over pinned Gateway TLS. Gateway/operator approval binds certificate fingerprint and installation ID. Store private key with restrictive filesystem permissions; never place it in source control or shared Compose files. Rotate with overlap, then revoke old serial/fingerprint; emergency revocation must evict active tunnel. Decide CRL/OCSP versus bounded local revocation snapshots and outage behavior in 4.2. Do not accept self-asserted installation IDs as authentication.

Hostname maps to one installation registry record and certificate-authorized tunnel. Ownership is atomic and generation-fenced. Cross-installation requests cannot select tunnel by header or path. Unknown/revoked identity, duplicate stale generation, invalid host, registry failure, or unavailable tunnel fails closed.

## Request boundary

Use distinct logical TLS endpoints/SNI names: agent endpoint requires client-certificate authentication and accepts only tunnel protocol; browser wildcard endpoint accepts ordinary HTTPS and rejects client-certificate assumptions. Separate listener/process or strict SNI policy must prevent protocol confusion. Agent mTLS identity is validated by External Gateway against installation registry and revocation state. If an L4 load balancer passes TLS through, Gateway validates the original Agent certificate. If a load balancer terminates Agent TLS, Gateway must perform a new mTLS-authenticated hop to it for channel protection, but that does not replace original Agent identity validation: LB must validate original certificate and pass a signed/authenticated identity assertion bound to the connection, or preserve original TLS to Gateway. Never trust a plain Internet-supplied certificate identity header. Browser TLS may terminate at LB; it then observes user credentials and bearer tokens and must be included in trust boundary. Protect LB-to-Gateway hop and accept forwarded headers only from exact LB peers.

Validate SNI and Host against canonical registered hostname; reject duplicate/conflicting Host, malformed authority, absolute-form targets, invalid percent encodings, hop-by-hop headers and ambiguous Content-Length/Transfer-Encoding. Normalize once; reject smuggling ambiguity. Strip client-supplied Forwarded and X-Forwarded-* then set trusted values. Do not allow caller-selected upstream, DNS resolution, redirects to arbitrary targets, or arbitrary TCP. Agent accepts only fixed configured loopback/service address and rejects redirects outside it.

Enforce request/header/body/connection/stream limits, rate limits, idle/total timeouts and bounded queues. Fail closed on auth, registry, tunnel, policy or capacity failure. Never log authorization, cookies, credentials, HLS grants, full query strings or media secrets. Audit enrollment, certificate lifecycle, tunnel ownership, denials and operator changes with redacted fields and retention controls.

Gateway only transports requests; it cannot bypass API Gateway, Keycloak, tenant membership, Broadcast PUBLIC/PRIVATE policy, viewer quotas, short-lived grants, recording authorization or STOMP tenant checks. It does not create end-user identities. Public unauthenticated demo routes are excluded by an explicit route allowlist.

## Threats and limits

Compromised Agent can access the configured local API Gateway as a network client; host/Docker administrators remain trusted. Compromised Gateway can read all tunneled user traffic. Installation certificate theft permits that installation's tunnel until revoked. Denial of service is bounded, not eliminated. No caching or recording storage exists at Gateway. Auditing and secret handling must not accidentally persist traffic bodies.
