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
| RTSP over TLS (RTSPS) directly to central MediaMTX | Potential reuse of current FFmpeg RTSP publisher and MediaMTX path model; low overhead, remux-friendly. | Interoperability and TLS/auth support across exact MediaMTX, FFmpeg and customer firewall versions must be proven. Long-lived TCP session and central listener exposure need dedicated ingress controls. | **First experiment** because it maximizes reuse; no design approval until tested. Require publish-only path credentials and TLS. |
| SRT caller mode to a dedicated media ingress | UDP-based encrypted transport, caller can initiate outbound session, good for variable networks and media forwarding. | Egress networks often block UDP; central listener/gateway and SRT-to-RTSP adapter add component/ops work; per-camera auth/path mapping needed. | **Fallback/parallel spike** for RTP loss and WAN performance. Must fall back to TLS/TCP where blocked. |
| Existing External Gateway WebSocket/Yamux HTTP tunnel | Existing outbound mTLS, identity registry and reconnect patterns. | Designed for HTTP streams to a fixed local Agent upstream, not sustained video bitrate/media protocol. Adds HTTP overhead/backpressure coupling and lacks accepted media throughput qualification. | Reuse selected control security patterns only; do not carry primary media without a separate benchmark and design. |
| WebRTC/WHIP or managed media edge | NAT traversal and low-latency options; possible standard ingest interface. | More signaling/session complexity and codec/profile assumptions; not current platform path; managed service/data residency implications. | Later option if latency or NAT behavior requires it. |
| Plain RTSP/TCP over public network | Minimal changes. | No transport confidentiality and exposes reusable camera/media credentials. | Reject. |

### Recommended topology

1. Edge initiates encrypted publish to a dedicated Media Ingress Gateway.
2. Ingress authenticates a short-lived per-agent/per-camera publish capability and maps it to a canonical `{tenant}/{camera}` MediaMTX path.
3. Ingress normalizes/forwards the stream privately to MediaMTX. The Agent has no MediaMTX API or read permission.
4. MediaMTX and current Stream Service protected HLS flow remain private and unchanged for viewers.

The first prototype should compare RTSPS direct publish against SRT caller mode. Select based on exact supported codecs, protocol compatibility, encryption, NAT/firewall success, 30–60 minute stability, bounded reconnect, CPU/memory, bitrate overhead and failure behavior. Use synthetic test streams only.

## Command delivery and Kafka boundary

Recommended: server-side transactional outbox/command store emits an authenticated command to the Agent control session; Agent acknowledges acceptance and completion. Kafka may distribute internal platform events to the control service, but the Agent does not install or connect to Kafka. Commands carry expiry and generation, are idempotent and are persisted until terminal result/expiry.

Alternative: Kafka command topics consumed by a hosted relay. This can fit existing conventions but needs explicit per-tenant/per-agent ACL and routing, exactly defined ordering, replay/duplicate handling, durable command retention, no secrets in payloads, and acknowledgement correlation. Do not make transient Kafka consumer delivery the only desired-state store.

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
