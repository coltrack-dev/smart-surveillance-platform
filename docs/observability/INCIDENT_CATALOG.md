# Incident Catalog

Technical infrastructure incidents belong in monitoring/operations. Video detections such as person/vehicle counts, line crossings or other analytics outputs are domain events and must not be confused with service alerts.

| Incident | Existing signal | Detection today | Gap / status |
|---|---|---|---|
| Camera disconnected / input unavailable | Agent FFmpeg failures, reconnects, progress; Stream last-frame age; Camera status events | Agent global counters and Stream camera gauge; no camera-specific alert rule | PARTIALLY IMPLEMENTED. Add threshold on per-camera freshness only with cardinality/access design; dashboard/alert correlation needed. |
| Stream interruption / stale frames | `stream_last_frame_age_seconds`; Agent progress timestamp and output health checks | Metrics and service health/status endpoints | PARTIALLY IMPLEMENTED. Agent timestamp is global; scrape up is not stream health. |
| FFmpeg spawn failure, exit, restart loop | Agent process starts/failures/reconnects/output stalls; logs sanitized | Alert rules for repeated Agent failures and output health failures | PARTIALLY IMPLEMENTED. No per-camera counter labels or restart-rate alert specific to one source. |
| MediaMTX failure / path loss | Process healthcheck; planned `/metrics`; Agent output ffprobe checks | `metrics: no`, no MediaMTX scrape target can succeed until enabled | CONFIGURATION REQUIRED. Blackbox for API is unavailable because API is disabled; probe RTSP/HLS path with bounded authenticated synthetic check. |
| Reverse tunnel disconnect | Gateway protocol heartbeat, connection lifecycle and health endpoints | Ansible/deployment health checks and logs | PARTIALLY IMPLEMENTED. No Prometheus heartbeat age, active tunnel count or reconnect metric. |
| Recording failure | Recording process lifecycle, session state and logs; service Actuator health | Not in Streaming Prometheus scrape config; no explicit recording alert rule | PARTIALLY IMPLEMENTED. Add service metrics, process exit/failure counts and output disk/write monitoring. |
| Analytics failure | Worker heartbeat topic/online timeout and job/control state | Application logic can mark worker online/offline; no Prometheus scrape/alert | PARTIALLY IMPLEMENTED. Worker heartbeat is an application event, not a metric endpoint; add bounded service health and job latency/failure metrics. |
| Authentication / authorization failures | Gateway status/route metrics; application security logs; playback denial counters | Playback admission and rate limit outcomes; no general auth failure alert | PARTIALLY IMPLEMENTED. Never label by username, tenant, token, IP or credential. Ensure logs redact grants and query strings. |
| Resource exhaustion | Node Exporter CPU/memory/root FS alerts; Redis memory/rejections; PostgreSQL connections | Rules exist for host CPU, memory, disk, Redis and PG connections | PARTIALLY IMPLEMENTED. No container per-service limits/usage alert, swap alert, disk IO latency/throughput alert, JVM GC/heap alert, GPU alert. |
| Kafka lag / DLT | Kafka Exporter lag and DLT topic offsets | Alert rules for selected groups and DLT activity | CONFIGURATION REQUIRED. Exporter profile off by default; verify filters, ACLs and exact group/topic names in target environment. |
| HLS playback failures | Gateway latency/5xx; Stream upstream timeout/reject/saturation; rate-limit rejections | Existing alert rules for these metrics | PARTIALLY IMPLEMENTED. Does not prove a viewer can fetch a complete playlist and segment. Add synthetic private/public route probes without exposing grants. |
| Service unavailability | Docker healthchecks, Actuator health/readiness; Prometheus `up`; Blackbox Keycloak readiness | Compose checks; Prometheus alert on scrape-down when monitoring enabled | CONFIGURATION REQUIRED for central alerts. Local healthcheck success is not user-path availability. |
| Nginx public edge failure | Nginx process/systemd status, TLS/browser probes in deployment acceptance | No Nginx exporter/stub status or regular external probe configured | DEVELOPMENT REQUIRED. Probe only fixed owned hostnames; keep probes independent of application metrics. |

## Existing alert rules

`deploy/monitoring/streaming-alerts.yml` defines scrape unavailability, container restart metric stale/missing/restarted, Kafka lag/DLT activity, Redis rejected operations/memory pressure, PostgreSQL connection pressure/query failure, host disk/memory/CPU pressure, playback Gateway latency/5xx/upstream timeout/saturation/rate-limit/admission/renewal/revocation, Agent output health failures and process failures.

Rule gaps: no delivery receiver is checked into repository (external secret config is required); no Alertmanager inhibition/grouping policy can be confirmed here; no media path synthetic success rule; no Gateway tunnel heartbeat alert; no Recording/Analytics service targets; no JVM heap/GC or container resource alerts; root mount-only disk alert may miss dedicated video/data volumes; several rule expressions depend on metric names that only become available after optional profile and app scrape authentication are operational.

## Triage separation

1. Establish service and host health (probe/scrape, container state, CPU/memory/disk/network).
2. Determine media freshness and FFmpeg/MediaMTX state, using camera UUID only in authorized operational tooling.
3. Check downstream recording/analytics consumers and Kafka lag separately from viewer delivery.
4. Verify HLS playlist and segment through the same authenticated edge path a viewer uses.
5. Treat analytics detections as business/video events; they do not by themselves establish an infrastructure incident.
