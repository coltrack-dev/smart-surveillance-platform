# Phase 4.4B Acceptance

Status: **INCOMPLETE**. Static changes are not evidence of a successful VMware deployment. No monitoring containers were started during this work.

| Check | Result | Evidence / blocker |
|---|---|---|
| MON-01 default disabled | PASS | `deploy/ansible/deploy-streaming.yml` retains `streaming_monitoring_enabled: false`. |
| MON-02 components start | BLOCKED | No dedicated VMware Streaming inventory/environment is identified. Existing `phase426b-staging.example.yml` maps `vmware-staging` to `ansible_connection: local` for Gateway, so using it risks affecting Gateway deployment. |
| MON-03 Prometheus targets reachable | NOT RUN | Requires MON-02 isolated deployment. |
| MON-04 host metrics available | NOT RUN | Requires target deployment and runtime scrape. |
| MON-05 Docker resource metrics available | NOT RUN | cAdvisor configured; runtime/cgroup compatibility not measured. |
| MON-06 Grafana datasource/dashboards work | NOT RUN | Provisioning files added; Grafana runtime not started. |
| MON-07 persistence after restart | NOT RUN | Named volumes configured; restart test not run. |
| MON-08 retention/storage limits | PARTIAL | Existing defaults retained and configurable; acceptance 7d/1GB must be applied and verified at runtime. |
| MON-09 endpoints not public | PARTIAL | Prometheus/Grafana bind localhost; exporters/cAdvisor are expose-only. No live listener/firewall check. |
| MON-10 monitoring failure does not block app | NOT RUN | Requires isolated application + monitoring runtime test. |
| MON-11 stopping monitoring leaves app running | NOT RUN | No runtime stop test. |
| MON-12 app health/streaming unaffected | NOT RUN | No application runtime acceptance. |
| MON-13 idle/representative resource measurement | BLOCKED | No isolated VMware Streaming runtime established; CPU/RAM/disk usage must be measured there. |
| MON-14 reproducible installation/config | PARTIAL | Compose profile, Ansible toggle and provisioning are checked in; end-to-end reproducibility not demonstrated. |

Historical note from the prior report revision: Grafana dashboard JSON parsed successfully and `git diff --check` passed after correcting Phase 4.4A EOF whitespace. That revision recorded Compose and Ansible syntax checks as pending; this FIX-04 run only validated its isolated Compose configuration.

## FIX-04 isolated monitoring runtime smoke

Status: **BLOCKED before startup**. The acceptance harness was prepared in `/tmp/phase44b-monitoring-smoke`, but no container operation was attempted after the Docker daemon permission check failed. The exact blocker was:

```text
permission denied while trying to connect to the Docker API at unix:///var/run/docker.sock
```

A single quiet static Compose validation of the harness succeeded (exit code 0, no stdout/stderr). The attempted host listener check could not run because this execution environment denied netlink access: `Cannot open netlink socket: Operation not permitted`. Therefore ports 29090 and 23000, daemon/project collision state, image availability, and all runtime behavior still require operator verification. No production services, networks, credentials or volumes were changed; no monitoring container was started.

Host preflight observed 25 GiB RAM total, 22 GiB available, and 67 GiB free on the filesystem containing the workspace (246 GiB total, 72% used). These are host readings at harness preparation, not monitoring consumption measurements.

The harness uses the existing production Compose service definitions and overlay, the checked-in Grafana datasource/dashboard provisioning, the existing security/resource settings, a unique project `phase44b-monitoring-smoke`, and a test-only Prometheus config scraping only Node Exporter and cAdvisor. Synthetic test credentials are isolated under `/tmp/phase44b-monitoring-smoke/secrets`; the harness does not use production credential files. Selected pinned images are Prometheus `prom/prometheus@sha256:1f0f50f06acaceb0f5670d2c8a658a599affe7b0d8e78b898c1035653849a702`, Grafana `grafana/grafana:11.5.2@sha256:8b37a2f028f164ce7b9889e1765b9d6ee23fec80f871d156fbf436d6198d32b7`, Node Exporter `quay.io/prometheus/node-exporter@sha256:337ff1d356b68d39cef853e8c6345de11ce7556bb34cda8bd205bcf2ed30b565`, and cAdvisor `gcr.io/cadvisor/cadvisor:v0.49.1@sha256:3cde6faf0791ebf7b41d6f8ae7145466fed712ea6f252c935294d2608b1af388`.

### Operator startup and smoke commands

Run these commands from the repository root on the VMware Ubuntu host after confirming Docker access, that project `phase44b-monitoring-smoke` is not already in use, and that loopback ports 29090 and 23000 are free. Stop if the project already exists; do not remove or reuse its resources without inspecting them. The test files and synthetic secrets must remain available at the paths below.

```bash
cd /home/tatarino/projects3/smart-surveillance-platform
PROJECT=phase44b-monitoring-smoke
ENV=/tmp/phase44b-monitoring-smoke/monitoring.env
HARNESS=/tmp/phase44b-monitoring-smoke/compose.smoke.yml
COMPOSE=(docker compose --project-name "$PROJECT" --env-file "$ENV" \
  --file docker-compose.streaming.yml \
  --file docker-compose.streaming.production.yml \
  --file docker-compose.streaming.monitoring.yml \
  --file "$HARNESS" --profile monitoring)

docker ps -a --filter "label=com.docker.compose.project=$PROJECT"
ss -ltn | grep -E ':(29090|23000)\b' && { echo "A smoke port is occupied; stop."; exit 1; } || true
"${COMPOSE[@]}" config --quiet
"${COMPOSE[@]}" pull prometheus grafana node-exporter cadvisor
"${COMPOSE[@]}" up -d --pull never prometheus grafana node-exporter cadvisor
"${COMPOSE[@]}" ps
```

The `up` command names only the four requested services; it does not request the application stack. Do not add `--remove-orphans`, `down -v`, privileged mode, extra capabilities, or an unrestricted Docker socket mount.

After startup, inspect status and effective users without printing container environment or Compose configuration:

```bash
"${COMPOSE[@]}" ps
for service in prometheus grafana node-exporter cadvisor; do
  id=$("${COMPOSE[@]}" ps -q "$service")
  docker inspect --format '{{.Name}} state={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} configured_user={{.Config.User}}' "$id"
done
docker exec "$("${COMPOSE[@]}" ps -q grafana)" id -u
```

RUN-02/03, scrape targets, and metric availability can be checked without displaying credentials by using Python's standard library to read the protected synthetic password file and send authenticated HTTP requests. Prometheus is loopback-only at `http://127.0.0.1:29090`; Grafana is loopback-only at `http://127.0.0.1:23000`. For each Prometheus request, first request `/api/v1/targets` without Authorization (expected HTTP 401), then with HTTP Basic Auth for user `operator` and the contents of `/tmp/phase44b-monitoring-smoke/secrets/prometheus-operator-password` (expected HTTP 200). Query `up{job=~"node-exporter|cadvisor"}`, `node_cpu_seconds_total`, `node_memory_MemAvailable_bytes`, `node_filesystem_size_bytes`, `node_disk_read_bytes_total`, `node_network_receive_bytes_total`, `container_cpu_usage_seconds_total{name!=""}`, `container_memory_working_set_bytes{name!=""}`, `container_network_receive_bytes_total{name!=""}`, and `container_blkio_device_usage_total{name!=""}`. Record returned label sets, especially cAdvisor `id` and `name`, and verify the node metrics identify this VMware host. In Grafana, authenticate using the synthetic admin password file and verify datasource UID `prometheus` health plus the provisioned infrastructure dashboard's panels return data. Do not print passwords or secret-bearing environment/configuration output.

For RUN-13, verify host listeners bind only to loopback and confirm from another machine that neither port is reachable. Exporter and cAdvisor services have no published host ports. For RUN-14, compare application container IDs and health before and after the smoke run; this isolated Compose project must not alter them.

### Ten-minute resource observation

After startup is healthy, capture at least 40 samples at 15-second intervals (10 minutes) for the four service containers using `docker stats --no-stream`. Record each container's CPU %, memory usage/limit, block I/O and network I/O. At the start and end, record Prometheus `/api/v1/status/tsdb` head series and `/api/v1/query?query=rate(prometheus_tsdb_head_samples_appended_total[5m])` results, plus the Prometheus data volume's used bytes. Keep the collected output as acceptance evidence; these measurements were **not collected** in this run because startup was blocked.

### FIX-04 run matrix

| Check | FIX-04 result | Evidence |
|---|---|---|
| RUN-01 Four containers start | BLOCKED | Docker socket permission denied before startup. |
| RUN-02 Unauthenticated Prometheus API rejected | BLOCKED | Requires the running Prometheus endpoint. |
| RUN-03 Authenticated Prometheus API succeeds | BLOCKED | Requires the running Prometheus endpoint. |
| RUN-04 Node Exporter and cAdvisor targets UP | BLOCKED | Requires live target scrape results. |
| RUN-05 Grafana starts and runs as UID 472 | BLOCKED | UID 472 is configured; runtime process was not inspectable. |
| RUN-06 Grafana datasource queries authenticated Prometheus | BLOCKED | Requires Grafana and Prometheus runtime. |
| RUN-07 VMware host CPU/memory/filesystem/disk/network metrics | BLOCKED | Host metrics were not scraped. |
| RUN-08 cAdvisor detects containers under restricted security | BLOCKED | cAdvisor was not started; compatibility remains unverified. |
| RUN-09 Container CPU and memory metrics | BLOCKED | Requires live cAdvisor data. |
| RUN-10 Container network and Block I/O metrics | BLOCKED | Requires live cAdvisor data. |
| RUN-11 Container identifier labels suit queries | BLOCKED | Requires live cAdvisor series and label inspection. |
| RUN-12 Provisioned infrastructure dashboard has data | BLOCKED | Provisioning is mounted by the harness; dashboard data was not checked. |
| RUN-13 No public monitoring endpoint | BLOCKED | Static Compose binds are loopback-only, but host listeners and remote reachability could not be checked. |
| RUN-14 Existing application containers unaffected | BLOCKED | No before/after daemon inspection was possible. |
| Ten-minute resource measurements | NOT RUN | Monitoring containers did not start. |

### Safe shutdown after operator inspection

To stop and remove only this harness's containers and dedicated project network while preserving its Prometheus and Grafana named volumes:

```bash
"${COMPOSE[@]}" down
```

Do not add `-v`; successful smoke deployments are otherwise left running for operator inspection. This isolated smoke result does not establish full Streaming integration acceptance.
