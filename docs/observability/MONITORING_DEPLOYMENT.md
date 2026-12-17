# Monitoring Deployment Guide

The monitoring stack uses the maintained `docker-compose.streaming.yml`, `docker-compose.streaming.production.yml` and optional `docker-compose.streaming.monitoring.yml` overlay with the `monitoring` profile. It remains disabled unless explicitly selected. The production overlay includes Prometheus, Alertmanager, Node Exporter, PostgreSQL/Kafka/Redis exporters and Blackbox Exporter; the optional monitoring overlay adds cAdvisor and Grafana to the same Compose project.

## Isolated deployment

Use a dedicated VMware Streaming test host and a unique Compose project, for example `phase44b-vmware`. Do not use the Phase 4.3 public Gateway inventory or the iMac deployment. Use the deployment's protected env file and secret files; set `STREAMING_PROMETHEUS_RETENTION_TIME=7d`, `STREAMING_PROMETHEUS_RETENTION_SIZE=1GB`, and a non-conflicting `STREAMING_GRAFANA_PORT` (for example 3300). The image variables for Grafana and cAdvisor must be immutable image digests approved for the test environment.

Before starting monitoring, validate the protected environment and credentials. The environment must contain immutable Grafana and cAdvisor references plus `STREAMING_GRAFANA_ADMIN_PASSWORD_FILE`. The admin password and Prometheus health password files must be readable by Grafana UID 472 while remaining private: use owner UID 472 with mode 0600, group GID 472 with mode 0440, or mode 0444 inside the deployment's mode-0700 secret directory. The validator never prints credential values. Run it first, from the isolated Streaming release directory:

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

Grafana provisions the Prometheus datasource and the Infrastructure dashboard from `deploy/monitoring/grafana`. Dashboard panels include host CPU, available memory, filesystem, network, container CPU/memory and scrape availability. cAdvisor collection requires review of the read-only host mounts and runtime version.

## Shutdown and persistence

To stop only monitoring services, use the same project/env/files and run `docker compose ... stop prometheus alertmanager node-exporter cadvisor grafana kafka-exporter streaming-postgres-exporter keycloak-postgres-exporter redis-exporter blackbox-exporter`. Do not use `down` with a project that also owns application services. Prometheus and Grafana data persist in project-scoped named volumes; retain them across restarts. Do not remove volumes as routine cleanup.

## Troubleshooting

- Check `docker compose ... ps` and health status; confirm required secret files are readable and protected.
- Prometheus targets: open `/targets`; OAuth2 scraping requires the configured monitoring OIDC client, and Agent scraping requires the Agent metrics bearer token.
- cAdvisor: verify compatible cgroup version, Docker root path and read-only mounts; it is not privileged and may not expose every host statistic on every runtime.
- Grafana: inspect provisioning logs and confirm datasource URL `http://prometheus:9090`; dashboard panels remain empty when exporters are down.
- Disk: Prometheus retention time and size are configurable with `STREAMING_PROMETHEUS_RETENTION_TIME` and `STREAMING_PROMETHEUS_RETENTION_SIZE`; production defaults remain 30d/4GB. Use 7d/1GB in isolated acceptance.

Resource consumption must be measured on the VMware target under idle and representative stream load before acceptance. No result is inferred from configured resource limits.
