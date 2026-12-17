# Camera and Viewer Traffic Accounting

## Accounting model

Measure bytes at each boundary and name the direction explicitly. A frame payload crosses several boundaries, so adding camera ingress + Agent publish + MediaMTX input + viewer egress counts the same content multiple times. Keep per-interface physical host counters separate from application payload counters. Report both when useful, with their scope clearly named.

| Flow | Best candidate source | Unit / labels | Status and limitations |
|---|---|---|---|
| Camera → Ingest Agent | Agent host/container network RX; optional FFmpeg input byte instrumentation | bytes, host/interface/container; eventual camera UUID | DEVELOPMENT REQUIRED. Linux host RX includes unrelated traffic and protocol overhead; Agent counters currently global and no per-camera byte counter exists. |
| Agent → MediaMTX | MediaMTX publish-side path/session counters, paired with Agent TX | bytes, path/session | CONFIGURATION REQUIRED then DEVELOPMENT REQUIRED for stable per-camera exporter semantics; MediaMTX metrics disabled. RTSP retransmission and transport overhead differ from encoded payload size. |
| MediaMTX outbound RTSP consumers | MediaMTX path/session output counters | bytes, path, protocol/client class | CONFIGURATION REQUIRED; potentially includes Agent ffprobe readiness/health probes, recording and analytics RTSP readers. Classify consumers before attributing viewer traffic. |
| Reverse tunnel | Gateway transport outer socket TX/RX and logical stream payload counters | bytes, tunnel/gateway identity, direction | DEVELOPMENT REQUIRED. Physical outer bytes include framing, heartbeat, TLS and retransmission; logical bytes need instrumentation at forwarding copy boundaries. |
| Public Gateway ingress/egress | VPS interface counters plus external Gateway connection counters | bytes, interface, direction | Host level via Node Exporter when installed; per-service/per-tunnel absent. Nginx HTTP transfer metrics do not cover raw tunnel unless proxied as HTTP. |
| HLS delivered to viewers | Edge Nginx `$body_bytes_sent`/access log or a controlled metrics module; possibly MediaMTX HLS counters if direct serving | bytes, route/path, status | DEVELOPMENT REQUIRED. Current edge forbids direct MediaMTX; HLS is proxied. Retries, playlist polling, cache behavior and partial responses affect accounting. |
| Recording consumption | Recording FFmpeg process/cgroup network RX and disk writes; application session map | bytes, service/process, optionally camera UUID | DEVELOPMENT REQUIRED. File writes are not equal network bytes; copy/transcode and segment overhead differ. |
| Analytics consumption | Analytics worker input bytes/frames plus process/cgroup network RX | bytes/frames, job/service, optional camera UUID | DEVELOPMENT REQUIRED. Kafka event payload and video payload are distinct flows. |
| No viewers connected | Ingest and MediaMTX publish counters; RTSP health probes; recording/analytics consumers; HLS remux/segment generation | bytes/s, active consumers, path | No-viewer traffic is not zero: ingestion continues, Agent probes run periodically, recording/analytics may read the stream, and `hlsAlwaysRemux: yes` can generate HLS output. Distinguish baseline source cost from viewer egress. |

## Camera- and tenant-level aggregation

Existing Stream and Agent APIs use camera UUIDs; camera ownership maps camera records to tenant membership in the application data model. Stream metrics already use `camera` UUID for some gauges, but Agent metrics are global, MediaMTX path IDs can encode UUIDs, and public Gateway/tunnel metrics do not consistently carry that association. Tenant ID must be resolved from authenticated/domain ownership data, never accepted from an instrumentation request or user-controlled header.

Recommended design: internal, bounded-label service metrics aggregate by service, direction and transport; only add `camera_id` to a deliberately selected low-volume operational metric if series retention/cardinality and access are justified. Do not put `tenant_id`, camera UUID, stream path, viewer, client IP or raw URL on high-rate byte counters by default. Provide tenant usage reports through an authorized query over usage records or controlled aggregation, not unrestricted Prometheus labels. Camera-level investigations can correlate UUID through access-controlled operational state and sanitized logs.

## Double counting and measurement error

- A single encoded frame can be counted at camera NIC RX, Agent RX, Agent TX, MediaMTX RX, MediaMTX TX and viewer HTTP egress. These are separate boundary totals, not additive usage.
- TCP retransmits, TLS/HTTP/RTSP headers, tunnel framing, HLS playlists, segment polling and request retries create differences between payload bytes and wire bytes.
- A proxy may count bytes sent to a viewer while MediaMTX counts the same bytes sent to the proxy. Select one as customer-delivered usage; preserve the other for capacity diagnostics.
- Recording and analytics readers may be separate MediaMTX consumers. A single upstream camera stream can be replicated to multiple consumers; MediaMTX output bytes then exceed source bytes.
- Interface counters include unrelated services, host traffic and container bridge traffic. Docker bridge and host NIC counters can count the same packets at different interfaces.
- Process/cgroup network counters may reset when a container is replaced; interface counters reset on host reboot or device reset. Prometheus counter reset handling does not restore observations during downtime.
- Kafka consumer lag measures offsets, not network bytes, CPU cost or exact unprocessed event volume under compaction and transaction semantics.
- `Content-Length`/`$body_bytes_sent` omits TCP/IP/TLS overhead and does not prove client receipt. Partial requests and disconnects need a documented accounting policy.

## Recommended definitions

Keep distinct series/report fields: `camera_ingest_wire_rx_bytes_total`, `ingest_media_publish_wire_tx_bytes_total`, `mediamtx_consumer_payload_tx_bytes_total`, `gateway_tunnel_wire_tx_bytes_total`, `gateway_tunnel_payload_tx_bytes_total`, `hls_viewer_response_body_bytes_total`, `recording_source_bytes_total`, `analytics_source_bytes_total`. These are proposed names, not implemented metrics. Direction must be relative to the named component. Service and protocol labels should remain bounded; camera/tenant attribution should be a separate controlled aggregation layer.

Do not implement these counters by routing periodic infrastructure metrics through Kafka. Kafka's existing event topics are business/control flows; scrape/host exporters should collect directly into Prometheus.
