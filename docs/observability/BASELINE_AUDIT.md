# Phase 4.4A — Observability Baseline Audit

Audit date: 2026-12-17. Scope: repository configuration and source only. No services were started and no runtime targets were queried. Statuses describe checked-in capability and deployment wiring, not live availability.

## Executive findings

The repository has a substantial optional Streaming monitoring profile: Prometheus, Alertmanager, Node Exporter, Kafka Exporter, two PostgreSQL Exporters, Redis Exporter and Blackbox Exporter are pinned and provisioned by the Streaming Ansible deployment when `streaming_monitoring_enabled` is true. Prometheus is private-bound, authenticated and configured with retention limits. This is **CONFIGURATION REQUIRED** at deployment time, not an always-on baseline. See `docker-compose.streaming.production.yml`, `deploy/monitoring/streaming-production.yml` and `deploy/ansible/deploy-streaming.yml`.

Application coverage is uneven. Gateway and Stream Service expose Prometheus-formatted Actuator metrics. The Rust Ingest Agent exposes protected `/metrics`. The scrape configuration expects MediaMTX `/metrics`, but `docker/mediamtx.streaming.yml` sets `metrics: no`. Camera, Identity, WebSocket, Recording and Analytics expose some level of health endpoints, but only some include Prometheus registry dependencies/configuration; the scrape list does not cover them. Several Stream metrics use camera UUID labels; Agent counters are global and cannot be attributed to a camera.

There is no dependable end-to-end byte accounting across camera ingest, Agent publish, MediaMTX, reverse tunnel, edge Gateway and HLS viewers. Host/interface counters and future MediaMTX or proxy counters can measure transport volume at boundaries, but summing boundary values double-counts the same payload. Recording and analytics consumers need separate process/cgroup or application instrumentation. Usage with zero viewers includes ingest, probes, recording, analytics and HLS remux/segment production; viewer bytes are only one component.

The external Gateway Rust projects have no Prometheus instrumentation. Their `/health` and tunnel protocol heartbeats support liveness, not throughput or resource attribution. Public Gateway Nginx configuration has no `stub_status`/metrics endpoint. The public VPS is resource-constrained; avoid colocating a full Prometheus/Grafana stack there.

## Status summary

| Capability | Status | Evidence / gap |
|---|---|---|
| Private Prometheus and alert rules for Streaming | CONFIGURATION REQUIRED | Opt-in `monitoring` Compose profile; Ansible toggle defaults false. |
| Gateway / Stream Service Prometheus | IMPLEMENTED | Actuator and Micrometer registry plus private OAuth2 scrape. |
| Rust Ingest Agent counters | IMPLEMENTED | Bearer-protected `/metrics`; global counters and gauges only. |
| MediaMTX Prometheus metrics | CONFIGURATION REQUIRED | Scrape job exists; MediaMTX config disables metrics and service has no published 9998 port. |
| Host CPU, RAM, filesystem | IMPLEMENTED | Node Exporter in profile; alerts for CPU, memory, root filesystem. |
| Host disk IO, network | PARTIALLY IMPLEMENTED | Node Exporter has diskstats/network collectors, but Compose does not explicitly use host networking; physical interface visibility must be verified. Dashboards/alerts and device/interface policy are absent. |
| Docker per-container metrics | DEVELOPMENT REQUIRED | Restart textfile metric exists; no cAdvisor or container resource exporter. |
| PostgreSQL / Kafka exporters | CONFIGURATION REQUIRED | Read-only monitoring roles and exporters wired in opt-in profile; verify exporter collector/ACL coverage on deployment. |
| Keycloak service health | PARTIALLY IMPLEMENTED | Blackbox probes readiness; no Keycloak service metrics scrape. |
| PostgreSQL WAL metrics | DEFERRED | Exporter explicitly disables WAL collector. |
| Camera/tenant byte attribution | DEVELOPMENT REQUIRED | Existing UUID/membership identifiers are not propagated as safe bounded byte metric labels across all boundaries. |
| External reverse tunnel metrics | DEVELOPMENT REQUIRED | No Prometheus instrumentation or byte counters in Gateway transport projects. |
| Nginx request/byte metrics | DEVELOPMENT REQUIRED | Access logs/configuration exist; no stub status/exporter; edge paths include media proxying. |
| FFmpeg per-process CPU/RAM/IO | DEVELOPMENT REQUIRED | FFmpeg progress and failures observed, but not OS resource statistics. |
| Loki / OpenTelemetry | DEFERRED | No deployment wiring; retain as later extension. |
| Grafana dashboards / access policy | DEVELOPMENT REQUIRED | No Grafana service or provisioned dashboards/roles. |

## Existing endpoints and security

- Spring Actuator endpoint exposure is service-specific. Gateway and Stream expose `health`, `info`, `metrics`, `prometheus`; Streaming production Prometheus obtains OAuth2 tokens using a dedicated Keycloak client. Camera explicitly permits health probes and protects metrics paths via its security chain, but has no Prometheus registry configured in its production application dependencies. Identity exposes health only. WebSocket and Recording expose health/info (Recording also metrics/prometheus in config). Analytics has no Actuator configuration shown in its application resource.
- Rust Agent uses the same Bearer authorization middleware for `/metrics` as operational API routes in required-auth mode. The monitoring scrape supplies a secret file. Health and readiness intentionally return status-only bodies.
- Prometheus binds `127.0.0.1`; its web configuration is mounted as a secret-backed file. Alertmanager and exporters are internal-only (`expose`, no host ports). Prometheus scraping of Gateway/Stream uses OAuth2. Edge Nginx templates reject public paths matching `actuator`, `metrics`, `prometheus`, `internal` and `acceptance`.
- MediaMTX API and metrics are both disabled in the streaming config; only RTSP/HLS ports are exposed internally. Turning metrics on requires explicit private-network exposure and an access review.
- Stream Service `stream_info` and `stream_last_frame_age_seconds` use camera UUID labels. UUIDs are pseudonymous identifiers, but stable high-cardinality labels disclose activity and can create unbounded time-series churn. Tenant ID is absent from these metrics. Do not add raw tenant, user, token, URL, RTSP path, IP address or credential labels.
- Scrape targets, dashboard routes and export endpoints must remain private. The public VPS must not expose Prometheus, exporters, Actuator or MediaMTX API ports. Future dashboard access should use authenticated operator access, least privilege and private binding/tunnel; tenant dashboards must be query-scoped, not backed by raw unrestricted PromQL.

## Important limitations

Prometheus counters reset on process restart; use `rate()`/`increase()` and tolerate gaps. Agent global counters reset with Agent restart and cannot identify which camera failed. Stream per-camera gauge registration is retained in a set and appears not to deregister old label series, so camera churn can accumulate meters. `stream_active_count` and another `streams_active` gauge are separate; the latter is initialized from a constant zero and does not appear connected to session state. Scrape success only proves endpoint reachability, not camera video freshness or usable HLS playback.

For full metric definitions and boundary semantics see [METRICS_INVENTORY.md](METRICS_INVENTORY.md) and [TRAFFIC_ACCOUNTING.md](TRAFFIC_ACCOUNTING.md). Alert coverage and blind spots are in [INCIDENT_CATALOG.md](INCIDENT_CATALOG.md). Recommended deployment sequence is in [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md).

## Repository references

- `docker-compose.streaming.production.yml` (monitoring profile, exporters, secrets, limits, private ports)
- `docker-compose.streaming.yml` (maintained Streaming services and health checks)
- `deploy/monitoring/streaming-production.yml`, `deploy/monitoring/streaming-alerts.yml`, `deploy/monitoring/blackbox.yml`
- `docker/mediamtx.streaming.yml`
- `agents/video-ingest-agent/src/metrics.rs`, `src/api.rs`, `src/manager.rs`, `src/supervisor.rs`
- `services/stream-service/src/main/resources/application.yml`, `metrics/StreamMetricsService.java`, `metrics/PlaybackTelemetry.java`
- `gateway/camera-gateway/src/main/resources/application.yaml`, `security/DistributedPlaybackRateLimitFilter.java`
- `deploy/nginx/streaming-edge.conf.j2`, `deploy/nginx/external-gateway-edge.conf.j2`
- `deploy/ansible/deploy-streaming.yml`, `scripts/streaming-container-restart-metrics.sh`
