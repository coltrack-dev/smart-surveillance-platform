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
