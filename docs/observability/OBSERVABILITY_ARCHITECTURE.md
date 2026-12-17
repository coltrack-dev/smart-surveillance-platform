# Observability Architecture

## Recommended deployment

Use the existing single-host Streaming monitoring profile as the first deployment target. It already supplies Prometheus, Alertmanager, Node Exporter, PostgreSQL Exporters, Kafka Exporter, Redis Exporter and Blackbox Exporter with image digests, resource limits, read-only filesystems, private Compose networking and secret files. Enable through `streaming_monitoring_enabled` only after host capacity and secrets are provisioned. No Kubernetes or telemetry microservice is required.

| Layer | Recommendation | Status |
|---|---|---|
| Metrics store/scraper | Prometheus in private `monitoring` profile, 30s default scrape, 15s application/Agent scrape, 30d/4GB retention | CONFIGURATION REQUIRED |
| Alert evaluation/routing | Existing Alertmanager with operator-supplied private receiver configuration | CONFIGURATION REQUIRED; delivery routes are deployment supplied |
| Host | Node Exporter on Streaming media/application host only; restrict host filesystem mounts and bind/network access; explicitly verify host network namespace/interface visibility | CONFIGURATION REQUIRED |
| Containers | cAdvisor is included in the opt-in profile with read-only host mounts, no added capabilities and bounded resources; validate cgroup compatibility on target | CONFIGURATION REQUIRED |
| Databases | Existing PostgreSQL Exporters with dedicated read-only roles; WAL explicitly deferred | CONFIGURATION REQUIRED |
| Kafka | Existing filtered Kafka Exporter using read-only SASL monitor principal and topic/group filters | CONFIGURATION REQUIRED |
| MediaMTX | Enable built-in metrics only on private network, verify exact version metrics, then add scrape target and alerts | CONFIGURATION REQUIRED |
| JVM services | Expand Micrometer registry and scrape coverage where justified; health checks remain separate from metrics | PARTIALLY IMPLEMENTED |
| Public Gateway VPS | Keep monitoring agent footprint minimal; initially scrape gateway health externally or forward only bounded metrics over an authenticated private tunnel to the media host | DEVELOPMENT REQUIRED; avoid Prometheus/Grafana on 512 MB host |
| Visualization | Grafana is included in the opt-in profile, localhost-bound, password-file configured and provisioned with Prometheus plus an infrastructure dashboard | CONFIGURATION REQUIRED; runtime access validation pending |
| Logs/traces | Loki and OpenTelemetry deferred. Preserve existing redaction and do not add RTSP URLs, grant values, tokens or query credentials to logs/attributes | DEFERRED |

## Topology considerations

- **iMac media/application server:** preferred home for Prometheus and dashboards because it owns camera ingest, MediaMTX and most services. Resource limits and retention already exist but must be checked against actual RAM/disk and video workload before enablement.
- **VMware Ubuntu development environment:** use an isolated Compose project and separate TSDB volume/config for development; do not point local exporters at production or Surveillance databases. Local test/demo profile is not equivalent to production.
- **Public Gateway VPS (512 MB RAM):** current Gateway and Nginx are tightly memory-limited; recent Phase 4.3 evidence records low available RAM and swap use. Do not colocate Prometheus, Grafana, cAdvisor or Loki. A remote scrape path must be authenticated, encrypted, narrowly allowed and resilient to WAN outages. Host Node Exporter itself should only be considered after measured footprint and explicit firewall/bind restrictions.
- **Network boundaries:** metrics targets remain inside Compose networks or private host interfaces. Public Nginx templates explicitly reject metrics/Actuator/internal paths. Never add exporter ports to public `ports` mappings.

## Collection and access flow

```mermaid
flowchart LR
  subgraph MediaHost[Media and application host]
    Apps[Gateway / Stream / Agent]
    MTX[MediaMTX]
    DB[PostgreSQL / Kafka / Redis]
    Exp[Node + DB + Kafka + Redis exporters]
    Prom[Private Prometheus]
    AM[Alertmanager]
    Apps -->|OAuth2 / Bearer scrape| Prom
    MTX -->|private scrape when enabled| Prom
    DB --> Exp --> Prom
    Exp --> Prom
    Prom --> AM
  end
  VPS[Public Gateway VPS]
  VPS -. bounded authenticated host/tunnel telemetry, future .-> Prom
  Operator[Operator access] -->|private authenticated access| Prom
```

The diagram shows the recommended/checked-in target, not an assertion that the optional profile currently runs. Prometheus web auth is configured separately from scrape authentication. The Alertmanager receiver is supplied through a protected config file.

## Capacity and retention

Prometheus limits are 1 CPU and 1 GiB RAM. Existing production retention defaults remain 30 days and 4 GiB and can be overridden with `STREAMING_PROMETHEUS_RETENTION_TIME` and `STREAMING_PROMETHEUS_RETENTION_SIZE`; use 7 days and 1 GiB in isolated acceptance. Grafana is limited to 0.5 CPU/384 MiB and cAdvisor to 0.25 CPU/192 MiB. These are guardrails, not measured consumption. Do not deploy monitoring on the public VPS. Estimate active series before adding camera, tenant, PID, path or client dimensions; protect disk headroom used by video and database data.

## Security and isolation

1. Keep metrics endpoints off public ingress; retain Nginx deny rules for Actuator, metrics, Prometheus, internal and acceptance routes.
2. Preserve OAuth2 scrape access for Spring endpoints and Bearer-file auth for Agent; use separate least-privilege monitoring identities and rotate credentials.
3. Keep exporter credentials in mode-restricted secret files, not Compose command output, labels or committed configs. Existing PostgreSQL/Kafka/Redis monitoring roles should be read-only and scoped.
4. Do not expose raw PromQL to tenant users. Future dashboard access uses operator identity and role-limited folders/data sources; tenant dashboards require server-side tenant authorization and query controls.
5. Avoid sensitive labels. Scrub RTSP URLs, query tokens, viewer grants, client IPs, usernames and tenant identifiers from metrics/logs/traces. Camera UUID labels are still stable and high-cardinality.
6. Restrict Blackbox targets to fixed internal probes; do not let an untrusted caller choose arbitrary targets (SSRF).

## Compatibility

Maintain Surveillance mode and `docker-compose.demo.yml` behavior. Monitoring is an opt-in profile and must not alter media routes, authentication, database schema, Kafka business topics or public gateway behavior. Root `docker-compose.yml` is legacy and is not the deployment baseline. Do not add a telemetry microservice or send periodic infrastructure samples through Kafka.
