# Provisional roadmap

Sequence is provisional pending transport prototype and route/OIDC audit.

| Phase | Scope | Exit evidence |
|---|---|---|
| 4.2A | Isolated comparison prototype: WebSocket+Yamux vs HTTP/2 reverse tunnel | Flow control, cancellation, ownership, slow consumer, limits, negotiation and repeatable resource measurements; see [transport plan](TRANSPORT_EVALUATION.md). Current workspace is scaffold only; decision is open. |
| 4.2B | Rust workspace; selected mTLS authenticated tunnel foundation; version negotiation, ownership, generation fencing, bounded multiplexing, health/reconnect | Architecture decision record from 4.2A, isolation and cancellation tests |
| 4.3 | HTTP, WebSocket and HLS byte forwarding | Route policy, Range/streaming, WS lifecycle and protected grant preservation |
| 4.4 | Installation enrollment and certificate renewal/revocation | Secure bootstrap, rotation, revoke/eviction and recovery evidence |
| 4.5 | Platform public origin and OIDC compatibility | Local/public issuer, redirect, cookie and tenant acceptance |
| 4.6 | Independent Compose deployment automation and rollback | Static validation, isolated rollout/rollback rehearsal |
| 4.7 | Security, recovery and capacity acceptance | Threat mitigations, failure recovery and qualified 10-camera/20-viewer target |
| 4.8 | Optional media delivery optimization | Separate proposal and authorization; caching is not assumed |

WebRTC, HLS caching, arbitrary TCP forwarding and production QUIC remain outside MVP.
