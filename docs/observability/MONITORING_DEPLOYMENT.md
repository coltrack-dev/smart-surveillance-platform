# Monitoring Deployment Guide

The monitoring stack uses the maintained `docker-compose.streaming.yml`, `docker-compose.streaming.production.yml` and optional `docker-compose.streaming.monitoring.yml` overlay with the `monitoring` profile. It remains disabled unless explicitly selected. The production overlay includes Prometheus, Alertmanager, Node Exporter, PostgreSQL/Kafka/Redis exporters and Blackbox Exporter; the optional monitoring overlay adds cAdvisor and Grafana to the same Compose project.

## Deployment environments

Keep three environments distinct:

| Environment | Purpose | Boundary |
|---|---|---|
| VMware Ubuntu | Development and isolated Phase 4.4B smoke acceptance (`phase44b-monitoring-smoke`) | Synthetic credentials, test-only scrape configuration, dedicated project resources; never use these inputs on iMac. |
| iMac18-2 | Operational Streaming host (`phase426b-imac18-2`) | Application release remains immutable. Independent monitoring project `streaming-monitoring` uses dedicated configuration, network and persistent volumes; it does not recreate application services. |
| Public Gateway VPS | External Gateway/Edge only | Do not deploy Prometheus, Grafana, cAdvisor, Node Exporter or application exporters there. |

The iMac was observed as Ubuntu 26.04.1, kernel `7.0.0-44-generic`, x86_64, Docker Engine 29.10.1 and Compose 5.8.1, with 4 CPUs, 15 GiB RAM and 3.4 TiB free on `/`. Wi-Fi `wlp2s0` (`192.168.50.143/24`) is up; Ethernet `enp3s0f0` is down. Do not carry over VMware interface names or its subnets. If monitoring is enabled on iMac, host network metrics should include `wlp2s0`; `enp3s0f0` is expected to remain at zero while down. The exact audit and blocker are recorded in `PHASE_4_4B_ACCEPTANCE.md`.

The deployed Streaming release is pinned to source revision `3d307707b4165a5862102e20f9b8ae35e503f990` and remains untouched. Its former monitoring blockers are superseded by the independent monitoring-only deployment procedure below; the production release, its credentials, volumes and application Compose project are not changed.

## Independent iMac monitoring deployment

The maintained standalone playbook is `deploy/ansible/deploy-streaming-monitoring.yml`; it does not invoke `deploy-streaming.yml`. It installs the isolated `docker-compose.imac-monitoring.yml` and monitoring-only configuration at `/opt/streaming-monitoring`, then operates only project `streaming-monitoring`. Actions are `preflight`, `deploy`, `upgrade`, `status`, `acceptance`, `measure`, `reconcile-network`, `stop` and `rollback`. Deployment and upgrade run quiet Compose validation and functional acceptance before the 600-second resource measurement. `reconcile-network` is a scoped repair for a monitoring bridge whose `internal` mode differs from the saved iMac setting: it first verifies that every bridge consumer belongs to the monitoring project, preserves both named data volumes and the application container snapshot, then recreates only that bridge. Stop and rollback stop only project services and retain Prometheus/Grafana volumes. No action runs `down -v`.

Run from the repository controller with the configured `imac-staging` inventory alias:

```sh
ANSIBLE_LOCAL_TEMP=/tmp/ansible-imac-monitoring-playbook \
ansible-playbook -i 'imac-staging,' deploy/ansible/deploy-streaming-monitoring.yml \
  -e monitoring_action=preflight
```

Use `-e monitoring_action=deploy` to create monitoring-only secrets if absent, pull pinned images, deploy, accept and measure. Use `upgrade` for idempotent reconciliation; generated synthetic monitoring credentials are preserved on subsequent runs. Application-specific exporters are opt-in and require real authorized inputs; the infrastructure deployment does not manufacture Kafka, PostgreSQL, Redis, Agent or OIDC credentials. Alertmanager is omitted until a valid monitoring-only receiver configuration is supplied. MediaMTX is scraped directly from the existing application network without reconfiguring the application containers.

The Compose default creates a non-overlapping internal `10.253.240.0/24` monitoring network and persistent Prometheus/Grafana volumes. Prometheus and Grafana bind to iMac loopback ports 9090 and 3000; exporters are not published. Node Exporter reads host metrics in host network mode but binds its listener only on the private monitoring bridge gateway. Grafana's admin and Prometheus datasource credentials are dedicated monitoring secrets with service-specific group-readable permissions. Never copy VMware smoke credentials to iMac.

Application scraping is an explicit opt-in. Set `monitoring_application_scraping_enabled=true`, `monitoring_stream_service_client_secret_source` and `monitoring_agent_metrics_token_source` for the `deploy` or `upgrade` playbook invocation. The two source paths must point to the existing root-owned, non-empty mode-0400/0600 OIDC client secret and Agent bearer-token files. Ansible copies those values without reading or regenerating them, protects the copies for Prometheus, and rejects missing, linked, empty or permissive source files. Do not pass secret contents as extra-vars. Stream Service and Camera Gateway use the existing `streaming-prometheus` OAuth client; Rust Agent uses the existing Bearer token. The default remains disabled and keeps the baseline scrape file.

The endpoints already enforce authentication. Stream Service protects `/actuator/prometheus` through its JWT resource-server chain; the `streaming-prometheus` client uses OAuth2 client credentials at the internal Keycloak token endpoint. The Rust Agent places `/metrics` behind its API bearer-token middleware; missing or invalid `Authorization: Bearer` is rejected, with constant-time token comparison. Do not change either endpoint to anonymous access for scraping.

Provision the monitoring OAuth client only after the target Keycloak realm is confirmed. The supported procedure requires both the exact Compose project label and Keycloak container name, then verifies the container's actual project label before making Admin API requests. It creates the client only when absent; an existing incompatible client or secret mismatch is rejected without overwrite. Example for a project whose Keycloak container is `<project>-keycloak-1`:

```bash
python3 scripts/provision-streaming-prometheus-client.py \
  --project-name '<project>' \
  --keycloak-container '<project>-keycloak-1' \
  --secret-file /protected/path/streaming-monitoring-oidc-client-secret
```

The secret file must be the dedicated secret selected for that realm. Never pass the secret as an argument or use synthetic VMware credentials in production.

When enabled, the playbook selects `prometheus-applications.yml`, which retains host, cAdvisor, container, MediaMTX and Prometheus jobs and adds Stream Service `/actuator/prometheus` OAuth2 client-credentials scraping and Rust Agent `/metrics` Bearer scraping. Prometheus alone joins `streaming-monitoring-application-observe`, an internal bridge. The lifecycle discovers exactly one running Stream Service, Agent, MediaMTX and Keycloak container by the configured Compose project/service labels, then attaches only those four containers with stable service aliases. Keycloak is included only as the OIDC token endpoint. Grafana, exporters and unrelated application services are not attached. No metrics port is published. Prometheus validates the loaded config before restart. Scraping is asynchronous: neither application startup nor playback depends on Prometheus, Keycloak token issuance for viewer sessions, or monitoring availability.

To undo application scraping while leaving the independent monitoring project and its data intact, run `-e monitoring_action=application-rollback`. This restores the baseline Prometheus config, detaches only discovered target services from the private scrape network, and restarts only Prometheus. Existing application credentials and application containers are not changed.

Open a secure operator session with `ssh -N -L 3000:127.0.0.1:3000 imac-staging`, then browse to `http://127.0.0.1:3000` and log in with the provisioned secret. Platform Overview opens by default. To stop monitoring independently, run the playbook with `-e monitoring_action=stop`; persistent metrics remain in place.

Docker Engine 29.10.1 with the containerd image store prevents cAdvisor v0.61.1 from registering its Docker factory without containerd socket access. The deployment does not mount that socket into cAdvisor, enable privileged mode or weaken daemon API security. Per-container statistics use a small collector behind two internal networks: the pinned socket proxy network contains only the proxy and API filter; the collector network contains only the filter and collector. The filter accepts only `GET /v1.44/containers/json?all=0` and `GET /v1.44/containers/{recent-allowlisted-id}/stats?stream=false`. It returns only a validated Docker ID, generated name, Compose project and service, dropping arbitrary labels, environment, mounts and other inspect fields. Only `phase426b-imac18-2` and `streaming-monitoring` are eligible. The API proxy has no host-published port, disables POST, and disables unrelated API sections. cAdvisor remains available for host/cgroup metrics. This is an explicit collector split, not a claim that cAdvisor supplies Docker container metrics on this host.

#### Docker API access boundary and rollout state

The upstream socket proxy's `CONTAINERS=1` switch is a coarse path-prefix allowlist. `POST=0` blocks writes but does not by itself restrict sensitive GET endpoints such as container inspect, logs and archives; see the [upstream security issue](https://github.com/Tecnativa/docker-socket-proxy/issues/182) and [upstream hardening discussion](https://github.com/Tecnativa/docker-socket-proxy/pull/183). The monitoring consumers do not join the raw proxy network. The versioned filter denies all methods except GET, exact-matches the two required routes, scopes IDs to the most recent filtered project list, and sanitizes that list before returning it. Regression tests cover container creation, exec, modification, deletion, inspect, logs, archive/export, process listings, wide queries and unrelated-project metadata.

The route filter is now active on iMac. The focused `security-rollout` action quietly validates the effective Compose config while preserving the existing shared-network mode, then reconciles only the proxy, filter and collector. Runtime evidence verified that the raw API network contains only proxy and filter, while the second internal network contains only filter and collector. The exporter is no longer connected to the raw API network. The existing monitoring shared network was left in its observed `internal=false` mode; changing that property requires a separate maintenance plan for its other three consumers.

Runtime route, metadata, metrics, dashboard and application-preservation results are recorded in `PHASE_4_4B_ACCEPTANCE.md` under “iMac Docker API filter rollout”.

#### MediaMTX Camera Telemetry

The independent iMac Grafana project provisions **Camera Telemetry** from the existing Infrastructure dashboard directory. Deploy it without restarting application services with:

The dashboard's Agent and FFmpeg sections use only metrics exported by `video-ingest-agent/src/metrics.rs`. Agent selection comes from the Prometheus `camera_id` label, so it remains selectable while MediaMTX has no path sample. The production scrape stays internal at `video-ingest-agent:8098/metrics` and authenticates with the Bearer token mounted through `/run/secrets/streaming-agent-metrics-token`; do not publish this endpoint or put the token in scrape YAML, dashboard JSON, or Grafana variables.

Metric interpretation: process running means the child process exists; progress is an FFmpeg `-progress` timestamp; published output readiness is the existing RTSP output probe result. These are distinct signals and none proves physical camera packet reception. Restart and failure counters use `rate()`/`increase()` for reset-aware queries. Recovery duration is a histogram observed from failure detection to the next confirmed published-output readiness. Missing process/recovery samples render as No data, not zero.

Phase 4.4C.3 VMware runtime status (2026-12-18): the corrected isolated acceptance **PASS** for authenticated Agent scrape, two-camera attribution, `/proc` resource comparison, controlled outage/recovery, Prometheus target health, all new Grafana panel queries, output-loss camera selection and metric cleanup after explicit stop. See the Phase 4.4C.3E remaining runtime acceptance entry in `docs/TEST_INVENTORY.md` and sanitized evidence under `acceptance-evidence/phase44c3-runtime-59875aa25d-20261218/`. Incremental telemetry overhead was not measured because no equivalent baseline was available. No operational iMac services were modified.

```bash
ANSIBLE_LOCAL_TEMP=/tmp/ansible-imac-camera-telemetry \
ansible-playbook -i 'imac-staging,' deploy/ansible/deploy-streaming-monitoring.yml \
  -e monitoring_action=camera-telemetry
```

The dashboard uses the collected `paths`, `paths_bytes_received` and `paths_bytes_sent` MediaMTX families. Its selector displays a camera UUID derived from the canonical tenant/camera path, not the raw path; the existing Stream Service ownership model is `<persisted tenant UUID>/<camera UUID>` with a legacy camera-only alias. The dashboard does not show tenant UUIDs, RTSP URLs, credentials or client addresses. Rate and increase queries handle counter resets; absent samples remain No data.

#### Stream Service playback observability

Phase 4.4C.2B adds Stream Service metrics for authorized `viewer_sessions`, recent successful HLS segment sessions, playback request rates/errors, lifecycle events and application-served response-body bytes. Per-entity series use only the persisted tenant and camera UUIDs plus fixed enums. A process exports at most 128 tenant/camera pairs; inactive entity meters are removed after the configured idle TTL, and Broadcast deletion removes them immediately. The Redis active-delivery state has a hard 10,000-session cap and expires stale activity. If the cap or telemetry backend is unavailable, playback continues and attribution may be missing.

Focused Java and synthetic ACL tests pass. Isolated VMware runtime acceptance on 2026-12-17 exercised PostgreSQL quota/session state, the generated Redis ACL, two Stream Service replicas, authenticated Prometheus scraping and Grafana dashboard queries. Sanitized evidence is in `acceptance-evidence/phase44c2b-runtime-20261218/runtime-evidence.json`. The temporary project and network were removed after the run; no volumes were deleted and no existing VMware project or iMac deployment was changed.

The session and active-delivery gauges represent shared snapshots and must be queried with `max by (tenant_id,camera_id)`, never summed across Stream Service replicas. Request, event and application-byte counters are process-local and may be summed across replicas. Global/untrusted counter samples use `tenant_id="unattributed",camera_id="unattributed"`; this keeps the Prometheus label schema consistent while withholding untrusted entity attribution.

#### Final-edge delivery telemetry (Phase 4.4C.2C)

The optional edge collector is enabled only with the existing monitoring profile. On the single-host Streaming deployment, the maintained Ansible workflow installs a hardened systemd collector on that same host and Prometheus scrapes its port 9127 at the private application-bridge address. The collector reads `/var/log/nginx/streaming-delivery.jsonl`; the log is root:adm mode 0640, and the DynamicUser receives only supplemental `adm` read access. The endpoint is not published publicly. It exports `streaming_playback_delivery_bytes_total`, `streaming_playback_edge_requests_total`, `streaming_playback_edge_errors_total` and low-cardinality collector health/drop counters.

Select exactly one outer HTTP TLS terminator for a request path. This release integrates the single-host Streaming edge through `streaming-edge.conf`. Customer-ingress TLS port 8443 and the External Gateway browser-facing HTTP server on 127.0.0.1:9444 remain pending separate implementation and acceptance; internal port 8080 and the TCP tunnel are not accounting boundaries. Do not turn on logging at two boundaries for the same client route.

Events use Nginx `$body_bytes_sent`, not application response lengths, TCP/TLS wire bytes, confirmed browser playback or billing. 200/206 bodies are counted; 206 is the actual partial body, retries count each response, a client disconnect contributes only the bytes Nginx says were sent, HEAD adds no bytes, and 4xx/5xx are unattributed errors. Invalid grants receive no trusted tenant/camera labels. Stream Service response attribution headers are generated only after grant authorization and are hidden from the browser by the final edge. Request-supplied attribution headers are never used.

The collector has a bounded queue (4,096), event size (4 KiB) and entity pair budget (512). It never writes malformed payloads to logs. Log rotation checks daily and when the file exceeds 128 MiB, keeping 14 compressed generations. Media-route Nginx error logs are suppressed so proxy diagnostics cannot persist raw grant query values. After a collector restart it seeks to the current end, avoiding replay but losing records not yet consumed; queue overflow, process downtime and scrape gaps can lose data, and there is no durable idempotency ledger. Collector counters reset on restart. A non-ready collector or dropped-event counters are operational signals; video delivery is independent of collection. Keep the edge and application byte panels separate. Tenant/camera labels are restricted to the administrative monitoring plane; do not expose these dashboards directly to customers.

#### Safe Redis ACL upgrade and rollback

The Redis ACL upgrade helper consumes the existing mode-0600 deployment environment and verifies that the `default` principal's existing hash matches `PLAYBACK_RATE_LIMIT_REDIS_PASSWORD`. It preserves that hash and every other principal. It adds only `~streaming:playback:telemetry:v1:*` and `+hexists +hlen +hgetall +hdel +del` to the existing rate-limit key/command grants. It rejects an unexpected namespace or command set before modifying the file. The helper first creates a mode-0600 ACL backup, then updates the existing file inode in place because Redis receives the ACL through a single-file read-only bind mount.

The release playbook runs this idempotent upgrade before dependency startup, probes the telemetry `HGETALL` permission without creating a key, and restarts only Redis if the running ACL still returns `NOPERM`. It waits for Redis health and repeats the read-only permission probe before continuing. Redis starts with `--aclfile /run/secrets/streaming-redis-acl-file`, backed by the persistent host ACL file, so the added rules remain in effect after restart. No application service, password, unrelated Redis principal, key namespace, or volume is changed by the ACL update.

This Redis image is configured with RDB and AOF disabled. Restarting Redis clears ephemeral in-memory keys, including rate-limit state, and can briefly interrupt Stream Service requests while clients reconnect. This is not a `FLUSH*` operation and does not remove a volume, but it is still a data-state reset and needs an approved maintenance window. Do not run the update/restart if that transient reset is unacceptable. Never flush Redis or replace its data volume for this upgrade.

For rollback, restore the protected pre-upgrade ACL backup and restart only Redis. This removes the tracker permissions while keeping the existing password values, but telemetry will again fail open and delivery sessions will be unavailable until the ACL update is reapplied. Do not remove Redis volumes or run key deletion commands. The isolated acceptance verified the updated ACL using only synthetic credentials and Redis state.

`streaming_playback_application_served_bytes_total` counts the body prepared by Stream Service after HLS processing. It is **not** the body sent by the public Nginx edge, confirmed browser receipt, physical interface traffic, or billable traffic. The single-host edge body counter is separately `streaming_playback_delivery_bytes_total`; customer-ingress and External Gateway activation remain pending. MediaMTX path counters remain separate, and no counter here is billing evidence. See [Phase 4.4C.2A design](PHASE_4_4C_2A_DESIGN.md).

MediaMTX egress is aggregate path-reader traffic and is not physical NIC traffic or customer-billable usage. This iMac MediaMTX build has no `paths_readers` series, and its collected `rtsp_sessions` lacks a path label; the dashboard explicitly reports per-camera readers as unsupported. See the Phase 4.4C.1 acceptance section for live verification and Phase 4.4C.2 recommendations.

## Isolated deployment

Use a dedicated VMware Streaming test host and a unique Compose project, for example `phase44b-vmware`. Do not use the Phase 4.3 public Gateway inventory or the iMac deployment. Use the deployment's protected env file and secret files; set `STREAMING_PROMETHEUS_RETENTION_TIME=7d`, `STREAMING_PROMETHEUS_RETENTION_SIZE=1GB`, and a non-conflicting `STREAMING_GRAFANA_PORT` (for example 3300). The image variables for Grafana and cAdvisor must be immutable image digests approved for the test environment.

Before starting monitoring, validate the protected environment and credentials. The environment must contain immutable Grafana and cAdvisor references plus `STREAMING_GRAFANA_ADMIN_PASSWORD_FILE`. Prometheus runs as UID/GID 65534 (`nobody`): the Prometheus web-auth config and health-password file should be owned by root/the deployment user, group GID 65534, mode 0440. Grafana runs as UID/GID 472 and receives GID 65534 as one supplemental group so it can read only the Prometheus operator password; its admin password should be owner UID 472 mode 0400/0600 or group GID 472 mode 0440. These accepted modes grant no group/other access beyond the named service group. The validator enforces these identities and permissions before Ansible starts monitoring and never prints credential values. Do not use world-readable credentials or hashes. Run it first, from the isolated Streaming release directory:

For the temporary smoke harness, the test-specific `prometheus.yml` must also be readable by UID/GID 65534; use owner/deployment plus group 65534 with mode 0440. Apply group and mode only to those explicitly selected files, without changing their contents:

```sh
sudo chgrp 65534 "$PROM_CONFIG_FILE" "$PROM_WEB_CONFIG_FILE" "$PROM_OPERATOR_PASSWORD_FILE"
sudo chmod 0440 "$PROM_CONFIG_FILE" "$PROM_WEB_CONFIG_FILE" "$PROM_OPERATOR_PASSWORD_FILE"
sudo chgrp 472 "$GRAFANA_ADMIN_PASSWORD_FILE"
sudo chmod 0440 "$GRAFANA_ADMIN_PASSWORD_FILE"
```

The production validator checks the web-auth config and credentials; the one-off scrape config is a harness file, not a production secret input. Ansible validates before startup and does not regenerate credentials or change file ownership automatically.

```sh
python3 scripts/validate-streaming-production-secrets.py /secure/phase44b.env --monitoring
```

Representative startup command, using the same environment and project:

```sh
docker compose --project-name phase44b-vmware --env-file /secure/phase44b.env \
  -f docker-compose.streaming.yml -f docker-compose.streaming.production.yml \
  -f docker-compose.streaming.monitoring.yml \
  --profile monitoring up -d prometheus alertmanager node-exporter cadvisor grafana \
  kafka-exporter streaming-postgres-exporter keycloak-postgres-exporter redis-exporter blackbox-exporter
```

This command also requires the monitoring credentials/receiver files and all base Streaming production variables. Do not run it against another project's env file or project name. Keep the same `--project-name` for the base and monitoring services; the overlay does not create a separate deployment. The Prometheus port defaults to loopback 9090 and Grafana to loopback 3000; choose unused local bindings. Exporters and cAdvisor have no host-published ports.

## Access

Access Grafana through `http://127.0.0.1:${STREAMING_GRAFANA_PORT:-3000}` and Prometheus through `http://127.0.0.1:${STREAMING_PROMETHEUS_PORT:-9090}`. Both remain bound to localhost. Grafana admin password is supplied through `STREAMING_GRAFANA_ADMIN_PASSWORD_FILE`; no default credential is provided. Use an SSH local forward for remote administration; never open these ports on public interfaces.

Grafana provisions the authenticated default Prometheus datasource and three dashboards from `deploy/monitoring/grafana`: Platform Overview, Infrastructure and Containers. Platform Overview is the default home dashboard; dashboards open at the last 15 minutes and refresh every 30 seconds. Infrastructure exposes a host network interface selector. Node Exporter uses the host network namespace, reports the target's physical interfaces, and binds only to the private bridge gateway. On VMware those interfaces are `ens33`/`ens37`; on iMac the active interface is `wlp2s0`. Host panels are separate from container panels, memory/disk use readable units, network uses bits/sec with RX/TX series, and legends expose current/mean/maximum. In the independent iMac project, Containers reads named `streaming_container_*` families from the restricted Docker stats collector. The standard production overlay and VMware four-service smoke harness do not deploy this collector, so their Container dashboard is not covered by the iMac container-metrics acceptance and may have no matching series. Restart counts remain unsupported.

Grafana's automatic default plugin preinstall, plugin administration, version/plugin update checks and usage reporting are disabled. No `GF_INSTALL_PLUGINS` or plugin catalog installation list is configured; the dashboard uses bundled Grafana panels and the built-in Prometheus datasource. This keeps startup tied to the pinned Grafana image without surprise plugin downloads.

## Operator workflow

For the supported Ansible release, enable `streaming_monitoring_enabled` and run the existing `deploy-streaming.yml` workflow; it validates monitoring credentials and immutable images before Compose starts services. For the isolated VMware smoke project, run the project-scoped acceptance helper from the repository root on the VMware host:

```sh
python3 scripts/phase44b-monitoring-acceptance.py --reconcile --mode diagnostics
```

The helper quiet-validates the four-file harness, reconciles only Prometheus, Grafana, Node Exporter and cAdvisor in project `phase44b-monitoring-smoke`, then checks readiness, authenticated APIs, metric families and dashboards. It saves sanitized evidence with mode 0600 and never prints credentials or effective Compose configuration. Only after diagnostics pass, repeat it with `--measure-resources --duration-seconds 600`. It preserves named volumes; do not use `down -v` or project-wide cleanup. The operator workflow is:

1. Start monitoring with the supported Ansible release workflow, or run the project-scoped smoke helper above.
2. Open `http://127.0.0.1:23000` (or the configured loopback port).
3. Log in with the existing Grafana admin secret.
4. View **Platform Overview**.

For Grafana on iMac, use `ssh -N -L 3000:127.0.0.1:3000 imac-staging` and open `http://127.0.0.1:3000`; log in with the dedicated protected admin secret and view Platform Overview. For the isolated VMware test, run the project-scoped helper on its VMware host. Do not add a LAN/public bind.

## Shutdown and persistence

To stop only monitoring services, use the same project/env/files and run `docker compose ... stop prometheus alertmanager node-exporter cadvisor grafana kafka-exporter streaming-postgres-exporter keycloak-postgres-exporter redis-exporter blackbox-exporter`. Do not use `down` with a project that also owns application services. Prometheus and Grafana data persist in project-scoped named volumes; retain them across restarts. Do not remove volumes as routine cleanup.

## Troubleshooting

- Check `docker compose ... ps` and health status; confirm required secret files are readable and protected.
- Prometheus targets: open `/targets`; OAuth2 scraping requires the configured monitoring OIDC client, and Agent scraping requires the Agent metrics bearer token.
- cAdvisor: the production overlay pins official cAdvisor v0.61.1 to the verified linux/amd64 digest and remains unprivileged with restricted read-only host mounts. On iMac's Docker 29.10.1/containerd snapshotter, cAdvisor cannot register its Docker factory without the containerd socket. The independent iMac project deliberately does not mount that socket; it uses a separate internal Docker API proxy with mutating methods disabled and a small exporter for Docker-name CPU, memory, network and related stats. Confirm the `docker-containers` target and named `streaming_container_*` series. Do not lower daemon API security, expose a Docker socket to cAdvisor, or enable privileged mode.
- Grafana: inspect provisioning logs and confirm datasource URL `http://prometheus:9090`; dashboard panels remain empty when exporters are down.
- Disk: Prometheus retention time and size are configurable with `STREAMING_PROMETHEUS_RETENTION_TIME` and `STREAMING_PROMETHEUS_RETENTION_SIZE`; production defaults remain 30d/4GB. Use 7d/1GB in isolated acceptance.

Resource consumption must be measured on the VMware target under idle and representative stream load before acceptance. No result is inferred from configured resource limits.
