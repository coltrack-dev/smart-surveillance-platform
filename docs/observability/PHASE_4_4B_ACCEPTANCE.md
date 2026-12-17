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

### FIX-04 subnet collision correction

The operator reported that the original isolated project pools collided with existing Docker networks: `172.30.0.0/24` was inside `broadcast-it_default` (`172.30.0.0/16`), and `172.31.0.0/24` was inside `coltrack-gps-db_default` (`172.31.0.0/16`). Updated only `/tmp/phase44b-monitoring-smoke/monitoring.env`; its mode remains `0600`, and all credential and unrelated environment values were preserved. In addition to the five requested variables, the two `STREAMING_MEDIA_AUTH_*_IP` aliases were corrected to match their corresponding production address variables. No old subnet references remain in the temporary harness.

Quiet Compose validation with the four-file harness passed. The effective project networks are `phase44b-monitoring-smoke_default` on `10.254.60.0/24` and `phase44b-monitoring-smoke_media-auth` on `10.254.61.0/24`. Prometheus, Grafana, Node Exporter and cAdvisor attach only to `default`; the Compose model's Stream Service and MediaMTX addresses on the isolated `media-auth` network resolve to `10.254.61.10` and `10.254.61.20`. These are static configuration results only; Docker daemon operations remain blocked and were not retried.

Exact operator image preparation and startup commands after the usual port/project preflight:

```bash
docker compose --project-name phase44b-monitoring-smoke \
  --env-file /tmp/phase44b-monitoring-smoke/monitoring.env \
  --file docker-compose.streaming.yml \
  --file docker-compose.streaming.production.yml \
  --file docker-compose.streaming.monitoring.yml \
  --file /tmp/phase44b-monitoring-smoke/compose.smoke.yml \
  --profile monitoring pull \
  prometheus grafana node-exporter cadvisor
docker compose --project-name phase44b-monitoring-smoke \
  --env-file /tmp/phase44b-monitoring-smoke/monitoring.env \
  --file docker-compose.streaming.yml \
  --file docker-compose.streaming.production.yml \
  --file docker-compose.streaming.monitoring.yml \
  --file /tmp/phase44b-monitoring-smoke/compose.smoke.yml \
  --profile monitoring up -d --pull never \
  prometheus grafana node-exporter cadvisor
```

### FIX-04 Prometheus retention correction

The operator reported Prometheus exiting with code 2 because the generated value `synthetic-671f8252aaa3fc8def87b058` was placed in a duration setting; Prometheus rejected it as an invalid duration. Corrected only the smoke env file's typed retention values to `STREAMING_PROMETHEUS_RETENTION_TIME=7d` and `STREAMING_PROMETHEUS_RETENTION_SIZE=1GB`. The env file remains mode `0600`; pinned images, corrected network values, synthetic credentials and all other environment values were preserved.

The four-service effective Compose model was inspected without displaying full configuration or secret values. Prometheus now receives `--storage.tsdb.retention.time=7d` and `--storage.tsdb.retention.size=1GB`; its internal listener port is 9090 and host mapping is `127.0.0.1:29090`. Grafana's internal port is 3000 and host mapping is `127.0.0.1:23000`; signup and anonymous access are both `false`, and its configured user is `472:472`. Node Exporter exposes only internal port 9100 and cAdvisor only internal port 8080; cAdvisor's housekeeping interval is `30s`, Docker-only mode is enabled, and Docker labels are disabled. Healthcheck timing values are 30s interval, 5s timeout and 3 retries for Prometheus, Grafana and cAdvisor; Node Exporter has no Compose healthcheck. CPU/memory limits remain Prometheus 1 CPU/1 GiB, Grafana 0.5 CPU/384 MiB, Node Exporter 0.25 CPU/96 MiB and cAdvisor 0.25 CPU/192 MiB. No other invalid duration, size, port, numeric limit or boolean value was found in the effective configuration of these four services. No container was started.

The requested quiet Compose validation passed with no output. These checks confirm static configuration only; they do not replace the blocked runtime smoke test.

### FIX-04 credential and config file access: BLOCKED

The operator's runtime evidence reports Prometheus running with `Config.User=nobody` and unable to read `/etc/prometheus/streaming-production.yml`; Grafana runs as UID 472. The expected numeric Prometheus UID is 65534, but selected-image metadata could not be queried in this environment because Docker daemon access was previously denied, and that restricted operation was not retried.

`setfacl` and `getfacl` are installed. Attempts to grant the requested narrowly scoped ACLs failed with the exact error `setfacl: /tmp/phase44b-monitoring-smoke/prometheus.yml: Invalid argument` (also reproduced for the one-file ACL attempt). `findmnt` reports `/tmp` on `/dev/sda2`, ext4, mounted `rw,nosuid,nodev,relatime`; `getfacl` shows only base ACL entries, with no extended ACL. The execution filesystem therefore rejects ACL updates despite the ext4 type. No ACL or permission changes were applied.

Current observed permissions remain: `prometheus.yml` and `prometheus-web.yml` are owner UID/GID 1000 mode `0600`; both synthetic password files are owner UID/GID 1000 mode `0444`; `monitoring.env` remains `0600`. Thus Prometheus still cannot read its configuration, and the password files still grant broad group/other read access. The only required next operator action is to perform these ACL changes on the VMware host on a filesystem/mount where POSIX ACL updates succeed, verifying each with `getfacl -e`; do not make the files world-readable:

```bash
setfacl -m u:65534:r-- /tmp/phase44b-monitoring-smoke/prometheus.yml
setfacl -m u:65534:r-- /tmp/phase44b-monitoring-smoke/prometheus-web.yml
setfacl -m u:65534:r--,u:472:r--,g::---,o::---,m::r-- /tmp/phase44b-monitoring-smoke/secrets/prometheus-operator-password
setfacl -m u:472:r--,g::---,o::---,m::r-- /tmp/phase44b-monitoring-smoke/secrets/grafana-admin-password
getfacl -e /tmp/phase44b-monitoring-smoke/prometheus.yml /tmp/phase44b-monitoring-smoke/prometheus-web.yml /tmp/phase44b-monitoring-smoke/secrets/prometheus-operator-password /tmp/phase44b-monitoring-smoke/secrets/grafana-admin-password
stat -c '%n %a %u:%g' /tmp/phase44b-monitoring-smoke/monitoring.env
```

After ACL setup, expected effective readers are owner plus UID 65534 for both Prometheus config files; owner plus UIDs 65534 and 472 for the Prometheus operator password; and owner plus UID 472 for the Grafana admin password. In every case `group::` and `other::` must have no read access. The permission correction is not runtime-verified, and no containers were started.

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

## FIX-05 runtime evidence and monitoring accuracy

### Operator-reported runtime evidence

The operator reports the isolated project `phase44b-monitoring-smoke` is running: Prometheus, Grafana and cAdvisor are healthy; Node Exporter is running; Prometheus Basic Auth succeeds; targets `cadvisor` and `node-exporter` are UP; the provisioned Streaming Infrastructure dashboard displays historical metrics. Startup file-read failures were resolved on the host with UNIX ownership/group permissions. These are recorded as **operator-reported**, not re-observed in this execution environment. A read-only Prometheus API probe from this environment failed before connecting with `PermissionError: [Errno 1] Operation not permitted`; no Docker daemon call or container operation was attempted. Container series and cAdvisor log details therefore remain unverified here.

### Resource measurements from `resource-stats.tsv`

Parsed `/tmp/phase44b-monitoring-smoke/resource-stats.tsv` without modifying it or displaying credentials. It contains 31 complete samples (124 service rows) at 17–18 second spacing, covering 512 seconds (8 minutes 32 seconds) from 2026-12-17 16:32:10 to 16:40:42 +07:00. There are 30 complete inter-sample intervals. The final timestamp at 16:40:59 has no service rows and was excluded. This does **not** satisfy the requested ten-minute steady-state duration. CPU is Docker's reported container CPU percent; RAM is reported usage; aggregate CPU/RAM/PIDs are sums across the four containers. Memory percentage is relative to the configured per-container memory limit.

| Service | CPU avg / max | RAM avg / max | Max RAM / limit | PIDs avg / max |
|---|---:|---:|---:|---:|
| Prometheus | 0.144% / 1.97% | 30.05 / 39.04 MiB | 3.81% | 9 / 9 |
| Grafana | 0.993% / 2.38% | 80.32 / 92.92 MiB | 24.20% | 17 / 17 |
| Node Exporter | 0.772% / 4.18% | 29.55 / 30.25 MiB | 31.51% | 5 / 5 |
| cAdvisor | 0.225% / 1.69% | 25.95 / 28.43 MiB | 14.81% | 14 / 14 |
| Aggregate | 2.133% / 6.73% | 165.87 / 190.30 MiB | 11.22% of summed limits | 45 / 45 |

I/O fields below are cumulative Docker stats counter deltas from the first to last complete sample. Parentheses show mean / maximum delta over the 30 approximately 17-second intervals. Values use decimal MB/kB.

| Service | Network RX | Network TX | Block read | Block write |
|---|---:|---:|---:|---:|
| Prometheus | 2.730 MB (91.0 / 110.0 kB) | 0.143 MB (4.77 / 6.0 kB) | 0 (0 / 0) | 1.510 MB (50.33 / 100.0 kB) |
| Grafana | 0 (0 / 0) | 0 (0 / 0) | 0 (0 / 0) | 0.300 MB (10.0 / 100.0 kB) |
| Node Exporter | 0.080 MB (2.67 / 10.0 kB) | 1.800 MB (60.0 / 100.0 kB) | 0 (0 / 0) | 0 (0 / 0) |
| cAdvisor | 0.067 MB (2.23 / 10.0 kB) | 0.900 MB (30.0 / 100.0 kB) | 0 (0 / 0) | 0 (0 / 0) |
| Aggregate | 2.877 MB (95.9 / 122.0 kB) | 2.843 MB (94.77 / 206.0 kB) | 0 (0 / 0) | 1.810 MB (60.33 / 190.0 kB) |

These Docker stats do not provide Prometheus active series, ingest rate or TSDB storage growth. No such values were inferred from container resource data.

### Host network namespace and dashboard changes

The prior Node Exporter was attached to the Compose bridge and used `/host/proc/net`; its network counters displayed `eth0` while the VMware host has `ens33` and `ens37`. That evidence indicates the network counters were from Node Exporter's container network namespace, not those host interfaces. CPU, memory and filesystem collectors continue to use the read-only host root/proc/sys mounts. The maintained service now additionally bind-mounts `/proc/1/net` read-only at `/host/proc/net`, keeping Node Exporter on its private Compose bridge with no host networking or published port. This is a static correction; the expected `ens33`/`ens37` series must be confirmed after the operator next reconciles Node Exporter.

The provisioned dashboard now separates `Host:` Node Exporter panels from `Containers:` cAdvisor panels, uses Grafana byte and byte/sec units for memory, filesystem and disk I/O, bits/sec for network with explicit RX/TX series, shows container `name` and `id`, and displays last/mean/max legend calculations. JSON and focused dashboard regression checks are documented below. These changes have not yet been observed in the running Grafana process.

### cAdvisor discovery and Docker 29.1.3 compatibility

The pinned cAdvisor remains `v0.49.1` with the existing restricted settings: read-only root/sys/Docker filesystem mounts, no privileged mode, all capabilities dropped, no-new-privileges, and no Docker socket. It is configured with `--docker_only=true`; without the Docker socket, successful service health and an UP scrape target still do not establish Docker container discovery or per-container CPU, memory and network series. No socket mount was added.

Docker Engine 29 raised its minimum supported API to 1.44. The cAdvisor v0.49.1 Docker client has a reported API 1.41 mismatch with Docker 29, which can prevent the Docker container factory from registering. The official Docker Engine 29 release describes the API floor; the cAdvisor issue reports the v0.49.1 failure. No Docker daemon compatibility override, socket mount, privileged setting or image change was made. Verify logs and series before claiming support. References: [Docker Engine v29 release](https://www.docker.com/blog/docker-engine-version-29/), [cAdvisor issue #3749](https://github.com/google/cadvisor/issues/3749).

Exact operator-only runtime checks, after ensuring Prometheus remains reachable on loopback, without exposing the password or container names/IDs:

```bash
docker compose --project-name phase44b-monitoring-smoke \
  --env-file /tmp/phase44b-monitoring-smoke/monitoring.env \
  --file docker-compose.streaming.yml \
  --file docker-compose.streaming.production.yml \
  --file docker-compose.streaming.monitoring.yml \
  --file /tmp/phase44b-monitoring-smoke/compose.smoke.yml \
  --profile monitoring logs --no-color --since 30m cadvisor \
  | grep -Ei 'docker.*factory|container factory|client version|minimum supported API|failed to detect Docker info|error'

python3 - <<'PY'
import base64, json, urllib.parse, urllib.request
from pathlib import Path
password = Path('/tmp/phase44b-monitoring-smoke/secrets/prometheus-operator-password').read_text().strip()
token = base64.b64encode(('operator:' + password).encode()).decode()
base = 'http://127.0.0.1:29090'
queries = {
    'cadvisor_up': 'up{job="cadvisor"}',
    'container_cpu': 'container_cpu_usage_seconds_total{name!=""}',
    'container_memory': 'container_memory_working_set_bytes{name!=""}',
    'container_network_rx': 'container_network_receive_bytes_total{name!=""}',
    'container_network_tx': 'container_network_transmit_bytes_total{name!=""}',
    'host_network_rx': 'node_network_receive_bytes_total',
}
for label, query in queries.items():
    req = urllib.request.Request(base + '/api/v1/query?' + urllib.parse.urlencode({'query': query}),
        headers={'Authorization': 'Basic ' + token})
    with urllib.request.urlopen(req, timeout=10) as response:
        series = json.load(response)['data']['result']
    if label == 'host_network_rx':
        print(label, 'series=', len(series), 'devices=', sorted({s['metric'].get('device', '') for s in series}))
    elif label.startswith('container_'):
        labels = [s.get('metric', {}) for s in series]
        print(label, 'series=', len(series), 'has_name=', any('name' in m for m in labels),
              'has_id=', any('id' in m for m in labels))
    else:
        print(label, 'series=', len(series), 'values=', [s.get('value', [None, None])[1] for s in series])
PY
```

The cAdvisor query results must include nonzero container series with both `name` and `id` labels; the node network series should include VMware host devices `ens33` and `ens37`. If not, retain this gate as BLOCKED. Because Docker API access from this execution environment is restricted, the checks above were not run here.

### Grafana network/update and credential policy

The Grafana overlay had no explicit plugin list but Grafana 11.5.2 defaults include suggested plugin preinstallation and periodic version/plugin checks; reporting is also enabled by default. Compose now disables plugin preinstall, plugin administration, reporting and version/plugin update checks. No plugin is downloaded or installed by this dashboard. These settings are static and do not change the currently running container until an operator-approved reconciliation. Reference: [Grafana v11.5.2 defaults](https://raw.githubusercontent.com/grafana/grafana/v11.5.2/conf/defaults.ini).

The Grafana service adds only supplemental GID 65534 to its configured UID/GID 472 so it can read the Prometheus health password using group-only mode 0440. The production secret validator now requires the Prometheus health password and Prometheus web config to use mode 0440/GID 65534 when monitoring is enabled; it requires Grafana's admin password to use mode 0440/GID 472 or owner-only mode 0400/0600 owned by UID 472. It rejects other/group access and no longer accepts mode 0444 for these monitoring credentials. Ansible already invokes this validator with `--monitoring` and `no_log: true` before container startup; it does not rewrite credentials or print effective Compose configuration. No production credential contents or ownerships were changed during this task.

### FIX-05 test and acceptance status

| Check | Result | Evidence / remaining gate |
|---|---|---|
| Operator-reported Prometheus/Grafana/cAdvisor health, Node Exporter running | OPERATOR-REPORTED PASS | Not independently queried from this environment. |
| Operator-reported Basic Auth and `cadvisor`/`node-exporter` targets UP | OPERATOR-REPORTED PASS | API probe from this environment blocked with `Operation not permitted`. |
| Grafana historical dashboard data | OPERATOR-REPORTED PASS | Updated dashboard not yet applied to the running container. |
| Resource measurement coverage | INCOMPLETE | 31 complete samples / 8m32s; requested 10 minutes not met. |
| Host network interface accuracy | STATIC CORRECTION; RUNTIME NOT RUN | Host PID 1 network proc mount added; verify `ens33`/`ens37` on next approved reconciliation. |
| cAdvisor per-container CPU/memory/network discovery | BLOCKED | Target UP is insufficient; query results and logs unavailable here. |
| cAdvisor with Docker Engine 29.1.3 | BLOCKED / KNOWN RISK | Pinned v0.49.1 API 1.41 vs daemon minimum API 1.44; no daemon or socket workaround applied. |
| Dashboard units, directions, labels, current/mean/max | STATIC PASS | Focused JSON/dashboard tests and syntax checks are listed in the task result. |
| Grafana plugin/update/reporting suppression | STATIC PASS | Environment settings added; current running instance not reconciled. |
| Prometheus/Grafana protected group permissions | IMPLEMENTED / STATIC VALIDATION | Validator checks narrow 0440 service groups; live mounted permissions not rechecked. |
| Full Streaming integration acceptance | NOT PASSED | Four-service smoke evidence does not verify application integration, 10-minute steady state, or Docker 29 cAdvisor discovery. |

Focused verification results for this FIX-05 change: 24 Python tests passed (12 secret validation including VAL-01–VAL-10 and two group-permission regressions, 6 lifecycle regressions, and 6 dashboard checks); `ansible-playbook --syntax-check deploy/ansible/deploy-streaming.yml` passed with implicit-host/empty-inventory warnings; the four-file monitoring `docker compose ... config --quiet` passed; dashboard JSON parsing passed; and `git diff --check` passed. No container was started, stopped or recreated.

## FIX-06 — provisioned Grafana and automated monitoring acceptance

### Implemented configuration

- Grafana now provisions a default Prometheus datasource (UID `prometheus`, Basic Auth sourced from the existing protected secret) and three file-provisioned dashboards with stable UIDs/folders: Platform Overview (`streaming-platform-overview`), Infrastructure (`streaming-infra`) and Containers (`streaming-containers`). Platform Overview is configured as Grafana's default home dashboard. Dashboards default to a 15-minute range and 30-second refresh; anonymous access remains disabled and Grafana data stays in the existing persistent project volume.
- Platform Overview summarizes monitoring targets, host CPU/RAM/free disk/network, discovered containers and firing Prometheus alerts, with links to detail dashboards. Infrastructure contains host-only CPU, memory, swap, disk capacity/use/I/O, interface-selectable host network, uptime/load and scrape health panels. Containers contains cAdvisor-attributed CPU, RAM/limit, network, filesystem I/O, process and top-consumer panels, with name/ID labels; restart counts are explicitly marked unavailable. The Infrastructure dashboard's accidentally mislabeled duplicate container panels were removed and host/container metrics are separated.
- Grafana plugin preinstallation/admin and update/reporting checks remain disabled. No external plugin is needed. The version-controlled JSON/YAML is mounted read-only; the Grafana named volume remains the data store.
- Added `scripts/phase44b-monitoring-acceptance.py`, hard-bound to the existing isolated project name and exactly four services. With `--reconcile`, it invokes only those four services with `--no-deps --no-build --pull never`, preserving project volumes. It quiet-validates Compose first, then checks service state/health, loopback-only published bindings, Grafana runtime UID, Prometheus anonymous rejection and Basic Auth, authenticated target status, host metric families/interfaces, cAdvisor per-container metric families and labels, Grafana health/datasource/home/dashboard API, and resource samples for at least 600 seconds. It captures TSDB series/sample rate/storage snapshots and Docker per-service CPU/RAM/PID/network/block I/O values. Credentials and secret-bearing configuration are never printed or written to evidence. The result file is mode 0600.

### Runtime evidence and cAdvisor assessment

FIX-06 runtime diagnostics were **BLOCKED in this execution environment**. A read-only request to the existing loopback Prometheus and Grafana endpoints failed with `Operation not permitted`; Docker daemon access is unavailable here. No daemon operation, reconciliation, container change, volume access, or credential read was performed. Therefore no FIX-06 metric family, interface, Grafana API, runtime user, active-series, samples/sec or storage-growth result is newly asserted. Existing operator-reported health/Basic Auth/target/dashboard evidence and the FIX-05 `resource-stats.tsv` result (31 complete samples over 512 seconds) remain historical; they do not satisfy FIX-06's ten-minute window.

Upstream reports cAdvisor v0.49.1 uses Docker API 1.41, while Docker Engine 29 requires API 1.44. cAdvisor v0.53.0 was identified in the compatibility discussion as fixing the API mismatch, but reports also describe a separate incompatibility with Docker 29's containerd snapshotter image store. No candidate digest/platform was selected and no image/runtime change was made because the existing locked image must not be silently changed and local registry/daemon inspection is blocked. The current restricted service has read-only host filesystem mounts, dropped capabilities, no privileged mode and no Docker socket. If discovery remains unavailable, a separately reviewed, allowlisted read-only Docker API proxy feeding a narrow Prometheus collector is the proposed alternative; do not expose the unrestricted socket or weaken daemon API security. References: [Docker Engine 29 API floor](https://docs.docker.com/engine/release-notes/29/), [cAdvisor Docker 29 compatibility reports](https://github.com/google/cadvisor/issues/3749), [current cAdvisor releases](https://github.com/google/cadvisor/releases).

### FIX-06 verification status

| Check | Result | Evidence / limitation |
|---|---|---|
| Grafana provisioning, stable UIDs/folders, default home, 15m/30s | Static PASS | Checked-in config and focused tests; runtime API not reachable here. |
| Dashboard metric accuracy and host/container separation | Static PASS | JSON panel expressions reviewed; focused regression tests cover selectors, titles and families. |
| Secret-based datasource and anonymous access disabled | Static PASS | Provisioning/Compose configuration retained; datasource runtime health BLOCKED. |
| Prometheus auth, scrape targets, ens33/ens37, host metrics | BLOCKED | Loopback API denied by sandbox; no new values claimed. |
| cAdvisor CPU/RAM/network and labels | BLOCKED | No daemon/API query; v0.49.1 Docker 29 API risk remains. |
| Grafana health, datasource, home dashboard and UID 472 | BLOCKED | Requires access to existing smoke containers. |
| Resource and TSDB observation >=600s | NOT RUN | Existing evidence is 512 seconds; helper is prepared for the VMware host. |
| Full Streaming integration | NOT PASSED | Isolated four-service smoke checks cannot establish application integration. |

On the VMware host, from the repository root, perform one project-scoped reconciliation and acceptance run with `python3 scripts/phase44b-monitoring-acceptance.py --reconcile --duration-seconds 600`. It saves sanitized results to `/tmp/phase44b-monitoring-smoke/fix06-acceptance-evidence.json`; inspect the status fields and preserve this evidence. The helper does not stop the project or remove volumes. The operator's routine path is start monitoring, open Grafana, log in, and view Platform Overview.
