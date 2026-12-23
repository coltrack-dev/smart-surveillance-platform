# Customer Camera Connectivity: Transport Evaluation

## Control transport

| Option | Strengths | Limits | Assessment |
| --- | --- | --- | --- |
| Outbound mTLS WebSocket control session | Reuses Gateway Agent identity/registration/reconnect patterns; bidirectional command and acknowledgement; simple firewall story. | Current Yamux implementation and production lifecycle are prototype-scoped; bounded framing, ordering, backpressure, distributed fencing and fleet operations need completion. | **Recommended control-plane prototype**, after protocol and production hardening. |
| HTTP/2 or gRPC bidirectional streaming | Typed messages, flow control, mature observability and natural long-lived outbound stream. | Requires production service and TLS client-auth support; proxy/load-balancer idle timeout and reconnect semantics need qualification. | Strong alternative; compare against WebSocket in isolated Compose/VMware spike. |
| Polling HTTPS | Simple outbound-only firewall behavior and easy HTTP infrastructure. | Adds latency, load, lease expiry complexity and poor command acknowledgement semantics. | Fallback for restricted networks, not primary control. |
| Direct Kafka from Agent | Existing platform event technology. | Violates customer-device constraint, exposes broker and ACL complexity, couples fleet uptime to broker topology. | Reject. Keep Kafka server-side. |

Use separate control and media identities/endpoints. For control transport, use one authenticated long-lived connection per Agent, bounded message sizes and explicit heartbeat/ack. A control tunnel may carry bounded HTTP control calls only; it must never expose an arbitrary local upstream or generic network forwarding.

## Media transport

| Option | Strengths | Limits | Assessment |
| --- | --- | --- | --- |
| RTSPS/TCP directly to central MediaMTX | Native FFmpeg 8.0.1/GnuTLS passed test CA/IP-SAN validation and rejected wrong CA/hostname. MediaMTX 1.13.1 path auth, H.264 stream-copy and targeted kick worked. TCP is broadly allowed on outbound networks. | FFmpeg 7.1.1 accepted invalid server identity. Customer binary must pin a verified build. Actual media path was same L2, so NAT/reconnect stability remain open. CLI credentials leak in argv. | **Primary candidate for Phase A.2**, using a verified FFmpeg 8.0.1+ build and protected credential interface. |
| SRT caller directly to central MediaMTX | Both tested FFmpeg builds published encrypted SRT; MediaMTX enforced distinct per-camera user/pass, path passphrase and cross-tenant denial. Private API targeted kick closed active sessions. | UDP through NAT, UDP-blocked fallback, packet loss and reconnect were not tested. CLI credentials and passphrase leak in argv; native FFmpeg SRT auth failure diagnostics leaked synthetic credentials. | **Alternative candidate** where outbound UDP is available; no dedicated media gateway needed for the tested path/auth behavior. |
| Existing External Gateway WebSocket/Yamux HTTP tunnel | Existing outbound mTLS, identity registry and reconnect patterns. | Designed for HTTP streams to a fixed local Agent upstream, not sustained video bitrate/media protocol. Adds HTTP overhead/backpressure coupling and lacks accepted media throughput qualification. | Reuse selected control security patterns only; do not carry primary media without a separate benchmark and design. |
| WebRTC/WHIP or managed media edge | NAT traversal and low-latency options; possible standard ingest interface. | More signaling/session complexity and codec/profile assumptions; not current platform path; managed service/data residency implications. | Later option if latency or NAT behavior requires it. |
| Plain RTSP/TCP over public network | Minimal changes. | No transport confidentiality and exposes reusable camera/media credentials. | Reject. |

### Recommended topology

1. Edge initiates encrypted publish directly to private central MediaMTX.
2. A platform-backed MediaMTX HTTP auth callback validates a short-lived per-agent/per-camera capability and binds it to a canonical tenant/camera path.
3. Keep MediaMTX Control API private; an authorized platform service uses exact connection kick endpoints to revoke active sessions.
4. Add an ingress adapter only if MediaMTX callback, isolation or protocol limitations block a specific requirement.
5. MediaMTX and current protected HLS flow remain private and unchanged for viewers.

### Phase A.1.1 secure publisher qualification

An isolated publisher built against Ubuntu 26.04 FFmpeg 8.0.1/libavformat 62.3.100 was exercised from the Customer Edge VM to isolated MediaMTX 1.13.1. It received credentials through stdin and constructed credential-bearing URLs in process memory. The test scan found zero exact synthetic credential matches in argv, environment, application or MediaMTX/callback logs, diagnostics, metrics and checked acceptance evidence. The prototype copied H.264 without transcoding, and protected HLS returned HTTP 200. Credential-bearing malformed URLs and wrong credentials failed with generic results. Existing FFmpeg CLI remains unsuitable for production credential passing.

No FFmpeg CLI credential-input mechanism was verified that keeps RTSP username/password out of argv and environment; CLI URL userinfo/RTSP credentials were already observed in argv in Phase A.1. An isolated libavformat caller is the qualified prototype. A restricted local relay was not built because direct MediaMTX plus callback authorization and private API session kick met the tested path and revocation needs; expiry enforcement still belongs in Agent leases and session reconciliation.

The synthetic authorization callback enforced principal-to-agent, tenant, camera assignment, path, action and credential state. It rejected cross-tenant credentials, same-tenant unassigned agents, mismatched agent/tenant bindings, unauthorized paths and read/publish scope confusion; a second concurrent publisher to the same path was rejected. This validates the proposed callback shape, not production integration: the current `MediaMtxAuthController` / `MediaCredentialService` have tenant/camera/action scope but no Agent ID or assignment binding.

Rotation admitted the new generation after the old MediaMTX session was kicked and observed gone. Explicit revocation alone left the active session running; private API kick returned 200 and the publisher exited in 0.313 s. Callback expiry was denied on reconnect, but the pinned release did not end an already active session after an 18-second `expireAt`. Therefore the production service must make new authorization fail closed, enforce bounded Agent leases and separately kick/fence active sessions. This is not a reason by itself to add an ingress gateway: the private MediaMTX API supports exact session termination.

Evidence and reproducible synthetic harness: `acceptance-evidence/customer-connectivity-phase-a1-1/`. The current platform callback source is linked from [MediaMtxAuthController.java](../../services/stream-service/src/main/java/com/coltrack/streamservice/controller/MediaMtxAuthController.java) and [MediaCredentialService.java](../../services/stream-service/src/main/java/com/coltrack/streamservice/service/MediaCredentialService.java).

Phase A.1 outcome: native FFmpeg 8.0.1/GnuTLS RTSPS passed certificate-chain and hostname tests; pinned 7.1.1 failed both negative identity tests. SRT passed per-path auth and active-session kick with both builds. Recommend RTSPS/TCP as primary candidate and SRT as UDP alternative pending Phase A.2 NAT, UDP-blocked and reconnect evidence. The tested media path was same-L2, not NAT traversal. Credentials in FFmpeg CLI argv and native SRT failure stderr are a blocker. See [spike](MEDIA_TRANSPORT_SPIKE.md) and [test matrix](MEDIA_TRANSPORT_TEST_MATRIX.md).

## Command delivery and Kafka boundary

Recommended: server-side transactional outbox/command store emits an authenticated command to the Agent control session; Agent acknowledges acceptance and completion. Kafka may distribute internal platform events to the control service, but the Agent does not install or connect to Kafka. Commands carry expiry and generation, are idempotent and are persisted until terminal result/expiry.

Alternative: Kafka command topics consumed by a hosted relay. This can fit existing conventions but needs explicit per-tenant/per-agent ACL and routing, exactly defined ordering, replay/duplicate handling, durable command retention, no secrets in payloads, and acknowledgement correlation. Do not make transient Kafka consumer delivery the only desired-state store.

## Phase A test outcome

The Phase A.1 test matrix and runtime artifacts are documented in [MEDIA_TRANSPORT_SPIKE.md](MEDIA_TRANSPORT_SPIKE.md) and [MEDIA_TRANSPORT_TEST_MATRIX.md](MEDIA_TRANSPORT_TEST_MATRIX.md). RTSPS identity validation passed on native FFmpeg 8.0.1/GnuTLS and failed on the pinned FFmpeg 7.1.1 container build. SRT caller mode passed configured per-path publisher identity, cross-tenant denial and active-session kick checks on MediaMTX 1.13.1. Both transports forwarded H.264 by stream copy. Credentials appeared in FFmpeg command arguments, and native SRT failure diagnostics exposed them. UDP through NAT, UDP-blocked fallback, packet loss and reconnection remain untested. Carry RTSPS/TCP as the primary candidate and SRT caller as the UDP alternative into Phase A.2; this is not a production transport selection.

## Transport decision gates

- mTLS identity and tenant/agent authorization before command delivery.
- No inbound customer port and operation through representative NAT/CGNAT and outbound-only firewalls.
- TLS certificate validation, rotation/revocation and active-session close behavior.
- No credentials in logs, traces, command history or metrics.
- Bounded CPU, memory, sockets, queues, packet buffers and concurrent sessions.
- Per-camera authorization, cross-tenant negative tests and stale-generation rejection.
- Observed reconnect and reconciliation after control outage, media outage, Agent restart and platform restart.
- Stream-copy path for compatible codecs; only transcode under explicit policy and resource limits.
- Compose and VMware VM acceptance with synthetic input and central MediaMTX/ingress isolated from maintained deployments.

## Phase A.2 performance and stability qualification

Phase A.2 is closed as a completed performance investigation. All four declared profiles completed on VMware-Ryzen with direct Docker invocation; the full performance qualification did not pass. See the measured rows, preserved FAIL/BLOCKED/NOT RUN outcomes and runtime links in [PERFORMANCE_QUALIFICATION.md](PERFORMANCE_QUALIFICATION.md). Limitations are accepted as inputs to MVP development, not as a production performance approval. RTSPS remains the primary candidate, not a production-qualified transport selection.

Deferred performance debt includes media-segment HTTP 404s under reconnect workload, timestamp gaps above the 2-second limit, VM CPU p95 of 100% against the 85% limit, and unavailable publisher FD sampling. Capacity estimate remains NOT RUN. Secure SRT comparison remains BLOCKED because the A.1.1 publisher has no qualified SRT passphrase channel. NAT/CGNAT, UDP-block, routed-network and packet-loss qualification remain Phase A.3 work.

Production release remains blocked by production Agent identity/enrollment and tenant-camera assignment, secure publisher credential integration, customer-side encrypted credential-store integration, active-session revocation/fencing/reconciliation, bounded lease enforcement, and security review. See [SECURITY_MODEL.md](SECURITY_MODEL.md); these requirements and the FFmpeg CLI credential prohibition are unchanged by the A.2 MVP disposition.

## Phase A.3 network qualification — final result

Phase A.3 **PASS / CLOSED** on 2026-12-23 for controlled laboratory NAT and mandatory security checks. Customer VM `.135/24` routed to iMac media endpoint `.161/24` via VMware NAT gateway `.2`. Receiver-side header capture on iMac observed translated source `192.168.50.238`; `.135` was absent. The existing same-L2 `.135` to `.128` path and historical HTTPS NAT were not used as media NAT evidence.

The A.1.1 secure libavformat publisher passed outbound RTSPS/TCP, trusted CA/server identity checks, wrong-CA and wrong-identity rejection, invalid-credential rejection, cross-tenant path isolation, revoked-credential reconnect denial and authenticated HLS decoding through the NAT path. A controlled service interruption recovered with a fresh publisher and HLS decode. No customer-side listener or port forwarding was used; stream-copy preserved H.264 640×360 at 15 fps. Exact synthetic secret scans across process arguments, logs, captured command output and evidence had zero matches; publisher credentials were delivered over stdin with an empty process environment.

Recommend RTSPS/TCP as the primary transport and proceeding to MVP implementation. The result is laboratory NAT qualification, not ISP CGNAT qualification, and adds no capacity or performance claim. Phase A.2's separately recorded performance FAIL/debt and production security blockers remain accurately documented; no SRT or additional transport was evaluated.
