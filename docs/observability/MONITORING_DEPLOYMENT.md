# Monitoring Deployment Guide

The monitoring stack uses the maintained `docker-compose.streaming.yml`, `docker-compose.streaming.production.yml` and optional `docker-compose.streaming.monitoring.yml` overlay with the `monitoring` profile. It remains disabled unless explicitly selected. The production overlay includes Prometheus, Alertmanager, Node Exporter, PostgreSQL/Kafka/Redis exporters and Blackbox Exporter; the optional monitoring overlay adds cAdvisor and Grafana to the same Compose project.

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

Grafana provisions the authenticated default Prometheus datasource and three dashboards from `deploy/monitoring/grafana`: Platform Overview, Infrastructure and Containers. Platform Overview is the default home dashboard; all dashboards open at the last 15 minutes and refresh every 30 seconds. Infrastructure exposes a host network interface selector. Node Exporter remains on the private Compose bridge with no published host port; its read-only `/proc/1/net` mount makes host network counters visible without switching to host networking. Host panels are separate from cAdvisor-attributed container panels, memory/disk use readable byte units, network uses bits/sec with RX/TX series, and history legends show current/mean/maximum. Container legends identify the name and ID. The Containers dashboard explicitly describes restart counts as unsupported by this metric set.

Grafana's automatic default plugin preinstall, plugin administration, version/plugin update checks and usage reporting are disabled. No `GF_INSTALL_PLUGINS` or plugin catalog installation list is configured; the dashboard uses bundled Grafana panels and the built-in Prometheus datasource. This keeps startup tied to the pinned Grafana image without surprise plugin downloads.

## Operator workflow

For the supported Ansible release, enable `streaming_monitoring_enabled` and run the existing `deploy-streaming.yml` workflow; it validates monitoring credentials and immutable images before Compose starts services. For the isolated VMware smoke project, run the project-scoped acceptance helper from the repository root on the VMware host:

```sh
python3 scripts/phase44b-monitoring-acceptance.py --reconcile --duration-seconds 600
```

The helper quiet-validates the four-file harness, reconciles only Prometheus, Grafana, Node Exporter and cAdvisor in project `phase44b-monitoring-smoke`, then checks health, authenticated APIs, metric families, dashboards and at least ten minutes of resource/TSDB measurements. It saves sanitized evidence in the harness directory with mode 0600 and never prints credentials or effective Compose configuration. It preserves named volumes; do not use `down -v` or project-wide cleanup. The operator workflow is:

1. Start monitoring with the supported Ansible release workflow, or run the project-scoped smoke helper above.
2. Open `http://127.0.0.1:23000` (or the configured loopback port).
3. Log in with the existing Grafana admin secret.
4. View **Platform Overview**.

If host API/network or Docker access is blocked, the helper records BLOCKED and gives a non-secret status; run the single command on the VMware host where the existing project is available.

## Shutdown and persistence

To stop only monitoring services, use the same project/env/files and run `docker compose ... stop prometheus alertmanager node-exporter cadvisor grafana kafka-exporter streaming-postgres-exporter keycloak-postgres-exporter redis-exporter blackbox-exporter`. Do not use `down` with a project that also owns application services. Prometheus and Grafana data persist in project-scoped named volumes; retain them across restarts. Do not remove volumes as routine cleanup.

## Troubleshooting

- Check `docker compose ... ps` and health status; confirm required secret files are readable and protected.
- Prometheus targets: open `/targets`; OAuth2 scraping requires the configured monitoring OIDC client, and Agent scraping requires the Agent metrics bearer token.
- cAdvisor: verify compatible cgroup version, Docker root path and read-only mounts; it is not privileged and has no Docker socket. Its HTTP health endpoint and Prometheus target being UP do not prove container discovery. The currently pinned `v0.49.1` has a known Docker Engine 29 API compatibility risk: Docker 29 raised the minimum API to 1.44, while cAdvisor v0.49.1's Docker client uses API 1.41. Confirm `container_cpu_usage_seconds_total`, `container_memory_working_set_bytes`, and `container_network_receive_bytes_total` series and inspect cAdvisor startup logs. Do not work around this by lowering the daemon API minimum or granting Docker socket access without a separately reviewed change.
- Grafana: inspect provisioning logs and confirm datasource URL `http://prometheus:9090`; dashboard panels remain empty when exporters are down.
- Disk: Prometheus retention time and size are configurable with `STREAMING_PROMETHEUS_RETENTION_TIME` and `STREAMING_PROMETHEUS_RETENTION_SIZE`; production defaults remain 30d/4GB. Use 7d/1GB in isolated acceptance.

Resource consumption must be measured on the VMware target under idle and representative stream load before acceptance. No result is inferred from configured resource limits.
