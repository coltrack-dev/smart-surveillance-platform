# Phase 4.4C.2A — playback session observability design

## Scope and current flow

The browser requests `POST /api/playback/{publicId}/session` through Camera Gateway. Stream Service resolves the persisted Broadcast, checks tenant ownership and playback policy, reserves the existing tenant viewer quota, and issues a signed grant containing the Broadcast, tenant, user and logical session identifiers. The browser then requests the master/media playlists and segments through `/broadcast-play/{publicId}/{fileName}`. Camera Gateway routes each request to Stream Service. Stream Service validates the grant and active lease, fetches the corresponding HLS object from MediaMTX with scoped read credentials, rewrites playlist references, and returns the resulting response body.

The customer and public Nginx proxies are outside the Stream Service response boundary. Their `$body_bytes_sent` can measure HTTP response-body bytes passed to the next client socket at the selected public terminator; it does not confirm that a browser decoded the data and excludes transport/TLS overhead. The External Gateway `stream` listener sees encrypted tunnel bytes and is not an HTTP media-payload boundary.

MediaMTX `paths_bytes_received`, `paths_bytes_sent` and `hls_muxers_bytes_sent` describe MediaMTX-side path/muxer traffic. They do not distinguish browser viewers from Stream Service HLS fetches or other readers. The checked operational build has no per-path `paths_readers`, and its `rtsp_sessions` family has no path label. These metrics remain useful for MediaMTX operations but cannot be substituted for viewer delivery.

## Measurement boundaries

| Measurement | Authoritative source | Meaning and limitations |
|---|---|---|
| Authorized logical sessions | `viewer_sessions` plus tenant quota logic | Persisted leases which are unrevoked and unexpired. Useful for admission/quota; not proof of recent segment traffic. |
| Recent active media delivery | Successful non-empty HLS segment response in Stream Service, indexed by the signed grant's session ID in shared Redis state with inactivity TTL | Unique logical sessions with recent segment activity. A session ID is only an ephemeral Redis field and is never a metric label. This remains application-side evidence, before the public edge. |
| Application-served bytes | Final processed body length in `BroadcastPlaybackController` | Bytes Stream Service prepared for its HTTP response, including rewritten playlist bytes and segment response bodies. It is not public edge delivery, client receipt, NIC traffic or billable usage. |
| Public HTTP response body | Exactly one public-facing HTTP TLS terminator, e.g. External Gateway Nginx for that topology | `$body_bytes_sent` at that edge. Per-camera/tenant attribution needs an authenticated server-side Broadcast mapping. No edge accounting is implemented in this phase. |
| MediaMTX path bytes | MediaMTX exporter | Media server ingress/egress, potentially including internal readers and proxy fetches; not viewer-only traffic. |

Do not add Stream Service application bytes, MediaMTX egress, intermediate proxy bytes, public edge body bytes, and host-interface bytes into one total. They are distinct measurements at different boundaries.

## Metric contract

Metric IDs below are Micrometer base names; the Prometheus registry exposes counters with the `_total` suffix.

| Prometheus family | Type | Labels | Semantics |
|---|---|---|---|
| `streaming_playback_authorized_sessions` | Gauge | `tenant_id`, `camera_id` | Periodic read-only aggregation of active `viewer_sessions`; shared DB snapshot. |
| `streaming_playback_active_delivery_sessions` | Gauge | `tenant_id`, `camera_id` | Unique logical session IDs with successful non-empty media segment processing in the configured inactivity window. Shared Redis state deduplicates activity across Stream Service replicas. |
| `streaming_playback_session_events_total` | Counter | `tenant_id`, `camera_id`, `event`, `reason` | `event` is `started`, `renewed` or `terminated`; `reason` comes from the fixed `PlaybackTelemetry.Reason` enum. Renewals are not new starts. Untrusted events use `tenant_id="unattributed",camera_id="unattributed"`. |
| `streaming_playback_delivery_requests_total` | Counter | `tenant_id`, `camera_id`, `media_kind`, `outcome` | Every HTTP attempt at the Stream Service route, including retries. Fixed values: `playlist|segment|other` and `success|denied|not_found|upstream_error|throttled|internal_error`. |
| `streaming_playback_application_served_bytes_total` | Counter | `tenant_id`, `camera_id`, `media_kind` | Successful response body bytes prepared by Stream Service after playlist rewriting. Not final public-edge bytes. |
| `streaming_playback_delivery_errors_total` | Counter | `tenant_id`, `camera_id`, `media_kind`, `reason` | Request failures attributed only after grant/Broadcast authorization. Fixed reasons: `denied|not_found|upstream|throttled|internal`. Invalid and cross-tenant grants use the `unattributed` sentinel for both entity labels. |

Never use session IDs, user IDs, IP addresses, tokens, RTSP URLs, raw request URLs, HLS filenames, or arbitrary exception strings as labels. Tenant/camera labels are sourced from the persisted authorized Broadcast, never from caller-controlled metadata. Global/untrusted counter samples use the fixed `unattributed` sentinel, keeping identical label-key schemas within each Prometheus metric family without attaching caller-supplied entity values.

### Cardinality budget and replica handling

The Stream Service enforces a maximum of **128 tenant/camera pairs per process** for entity-labelled playback series. Per pair, the current fixed dimensions allow at most 2 gauges, 3 session-event counters, 18 request counters, 3 byte counters and 15 error counters: **41 entity series**, or **5,248 per process** at the configured maximum. Global fixed-label counters add at most 87 series per process, plus two low-cardinality budget/failure counters. Deployment-wide upper bound is this per-process budget multiplied by the configured Stream Service replica count; replica count must therefore be part of the deployment series budget.

When a process reaches the entity cap, global counters continue and `streaming_playback_metric_entity_limit_total` records skipped entity attribution. Playback is unaffected. Entity meters are removed after the configured idle retention, default 24 hours, and immediately when a Broadcast is deleted. Removal can reset that entity's in-process counters; these operational counters are not a durable ledger.

Authorized and active-delivery gauges are shared snapshots, so each scrape target may report the same value. Queries and dashboards must use `max by (tenant_id,camera_id)` for these gauges, never `sum`. Per-request counters and application byte counters are process-local increments; aggregate them with `sum` across Stream Service replicas.

The shared active-delivery hash has a hard entry cap of 10,000 logical sessions by default and a short Redis TTL. HSET is atomic through a scoped Lua script, so multiple replicas update one field per session rather than incrementing a duplicate count. A bounded asynchronous queue prevents Redis availability/latency from becoming a playback dependency; dropped or failed telemetry increments a low-cardinality failure counter where possible. Redis key permissions are scoped to the telemetry namespace in addition to the existing rate-limit namespace.

## Request and session rules

- Playlist polling, including master and media playlists, increments the request and application-byte counters but does not activate a delivery session.
- A non-empty successfully processed `.ts`, `.m4s`, `.mp4`, `.m4v`, `.aac` or `.mp3` segment records recent delivery. Retries count each successful response's bytes; Redis session identity deduplicates the active-session gauge.
- Same-tab reload renewal reuses the existing viewer credential/session. Separate tabs normally create separate credentials and therefore separate logical sessions. These are logical sessions, not human viewers.
- Explicit release removes that session from recent-delivery state. Broadcast disable, visibility change and deletion revoke grants through existing lifecycle logic; the recent-activity gauge otherwise expires by inactivity TTL.
- Expired, invalid and cross-tenant grants do not establish trusted tenant/camera attribution and cannot increase successful bytes or active delivery.
- An empty/failed response cannot activate delivery. Counter resets after process/meter cleanup are handled in PromQL with `rate()`/`increase()` where applicable; they do not restore data missed during downtime.

## Operational telemetry versus billing

Prometheus samples are lossy operational aggregates. Scrape gaps, restarts, in-memory counter cleanup and TTL approximations mean they cannot serve as an invoice ledger. Billing would need a separately designed append-only record path with a declared egress boundary, idempotency/reconciliation, partial-response policy, durable retention, privacy controls and tenant-authorized reporting. This phase does not implement billing.

Customer dashboards must not query the administrative Prometheus or Grafana directly. Any future customer usage interface must enforce tenant authorization in an application API.

## Acceptance matrix

| Scenario | Expected result |
|---|---|
| One camera, two viewer credentials | Two starts/authorized leases; active delivery counts two only after each session receives a segment. |
| Multiple cameras and tenants | All per-entity labels match the authorized persisted Broadcast owner; tenant rollups sum camera counters within that tenant. |
| Playlist-only polling | Requests and playlist body bytes increase; active delivery remains zero. |
| Segment retry | Each successful body contributes bytes and request count; the session gauge remains one. |
| Session renewal | Same session remains one lease; `renewed` increments, `started` does not. |
| Expired lease/grant | Request denied; no bytes or active delivery increase; untrusted request receives only global error attribution. |
| Explicit release/revoke | Lease gauge drops on next DB refresh; explicit release removes recent-delivery member. |
| Invalid or cross-tenant grant | Denied; only the fixed `unattributed` entity labels are emitted, with no caller-supplied tenant/camera attribution or upstream MediaMTX request. |
| Two Stream Service replicas | Shared hash has one member per logical session; gauge queries use `max`, request/byte counters use `sum`. |
| Redis unavailable or queue saturated | Playback succeeds/fails only according to normal authorization/upstream path; telemetry is dropped and failure counter is attempted. |
| Metric entity cap reached | Global counters remain; entity series are capped; no playback rejection. |
| Camera/Broadcast deletion | Entity meters and shared activity are removed; idle entities are subsequently cleaned after retention. |
| Counter/process reset | Prometheus `rate()`/`increase()` handles observed resets; gaps are not interpreted as durable zero usage. |

## Phase 4.4C.2C — public HTTP edge delivery accounting

Each supported topology selects one final HTTP response boundary:

| Topology | Sole accounting boundary | Intermediate boundary excluded | Collection status |
|---|---|---|---|
| Single-host Streaming | `deploy/nginx/streaming-edge.conf.j2` TLS server | Camera Gateway and Stream Service | Collector is installed on the Streaming host and scraped over the private application bridge when monitoring is enabled. |
| Customer ingress direct TLS | Planned: `deploy/customer-gateway/local-ingress.conf.j2` port 8443 | port 8080 and upstream Camera Gateway/Stream Service | **Pending.** Collector installation and TLS edge instrumentation are not included in this release. |
| External Gateway browser topology | Planned: browser-facing TLS server on the External Gateway | encrypted TCP tunnel and internal application hops | **Pending.** Collector installation, edge instrumentation and private scrape transport are not included in this release. |

The Nginx event uses `$body_bytes_sent`, which counts HTTP response body bytes sent by the selected edge. It excludes HTTP headers and TCP/TLS framing, and it does not prove browser receipt, media decoding, or billable use. Only status 200 and 206 contribute to `streaming_playback_delivery_bytes_total`; 206 range responses count the actual partial body, retries count each response, and client disconnects count whatever body bytes Nginx reports as sent. HEAD contributes a request but zero bytes. 4xx/5xx contribute to an unattributed error counter and never to attributed bytes. Other 2xx/3xx are request observations but not media-byte samples. Playlist, recognized segment extensions, and other `/broadcast-play/` objects have fixed `media_kind` values.

Stream Service adds tenant/camera response headers only after a valid grant has resolved to a persisted Broadcast. Nginx reads only the upstream **response** headers; caller-supplied request headers are ignored, and the final edge hides both internal headers from the browser. Invalid or unauthorized requests have no trusted pair and remain `unattributed`. The JSONL event contains only trusted UUIDs, fixed media/method/status values, byte count, and request-completion state. It omits URI, query string, token, client address, user-agent, and credentials. The collector accepts only canonical UUIDs and a fixed label vocabulary.

The collector uses a 4,096-entry queue, a 4 KiB event limit, and at most 512 tenant/camera pairs per process; excess or malformed events are dropped with fixed-reason counters while video delivery continues. It follows Nginx rename rotation, starts at end-of-file after its own restart (so it does not replay old events), and skips old data after copy-truncate. Logrotate checks daily and when the file exceeds 128 MiB, keeping 14 compressed generations. A collector restart or queue overflow can lose observations; an Nginx log record does not carry a durable idempotency key, so there is no cross-restart deduplication ledger. Counters reset on collector restart. These metrics are operational estimates, not durable billing records.

The Prometheus families are `streaming_playback_delivery_bytes_total{tenant_id,camera_id,media_kind}`, `streaming_playback_edge_requests_total{tenant_id,camera_id,media_kind,method,status_class}`, `streaming_playback_edge_errors_total{tenant_id,camera_id,media_kind,status_class}`, plus `streaming_edge_delivery_collector_up`, `streaming_edge_delivery_collector_dropped_events_total{reason}`, and `streaming_edge_delivery_collector_entities`. Edge bytes remain separate from `streaming_playback_application_served_bytes_total` and MediaMTX counters. Customer access to administrative Grafana remains prohibited.

### C.2C acceptance matrix

| Scenario | Expected edge result |
|---|---|
| Known-size authorized media response | Edge bytes equal the response body bytes observed at the final Nginx boundary. |
| Multiple viewers/cameras/tenants | Each response uses the trusted persisted Broadcast UUID pair; per-tenant and per-camera Prometheus rollups remain separate. |
| Retry | Each final response contributes its own body and request count; this is delivery traffic, not unique content bytes. |
| 206 range response | Count only the partial response body reported by the final edge. |
| Client disconnect | Count only the body bytes reported sent; no claim of full browser receipt. |
| HEAD | Count the request, zero body bytes. |
| Invalid/cross-tenant grant or spoofed request headers | No attributed bytes; any error is `unattributed`; internal headers never reach the browser. |
| Intermediate proxy chain | Exactly the outermost HTTP TLS terminator emits events; internal port 8080, Camera Gateway, Stream Service and MediaMTX do not emit edge-byte events. |
| Collector unavailable/queue full/restart | Playback continues; drop/health signals report observable failures where available; events during the outage may be lost. |

## Implementation and acceptance status

FIX-04C.2B implements Stream Service session/request/application-byte metrics, bounded entity meters, shared Redis recent-delivery state, and Camera Telemetry dashboard panels. FIX-04C.2C adds final-edge event accounting for the single-host Streaming Nginx boundary, a bounded local collector, and separate Camera Telemetry panels. Customer-ingress and External Gateway activation remain pending. Runtime status and topology limitations are recorded in `PHASE_4_4B_ACCEPTANCE.md`; source-level tests alone do not establish edge runtime acceptance.
