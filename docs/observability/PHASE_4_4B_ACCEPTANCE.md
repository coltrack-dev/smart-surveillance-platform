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
- Added `scripts/phase44b-monitoring-acceptance.py`, hard-bound to the existing isolated project name and exactly four services. With `--reconcile`, it invokes only those four services with `--no-deps --no-build --pull missing`, preserving project volumes while allowing a missing digest-pinned image to be fetched. It quiet-validates Compose first, waits for health before API diagnostics, and records sanitized results. Functional diagnostics and the optional >=600-second resource window are separate modes.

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

On the VMware host, from the repository root, run `python3 scripts/phase44b-monitoring-acceptance.py --reconcile --mode diagnostics` for functional acceptance. The helper saves sanitized results to `/tmp/phase44b-monitoring-smoke/fix06-acceptance-evidence.json`; it does not stop the project or remove volumes. Only after diagnostics pass, run the same helper with `--measure-resources --duration-seconds 600` for the ten-minute resource/TSDB window.

## FIX-06 runtime defect follow-up

The existing `/tmp/phase44b-monitoring-smoke/fix06-acceptance-evidence.json` includes a completed 602.2-second resource measurement with 36 samples. It is valid historical evidence for the previous runtime configuration; functional checks failed, so no new 10-minute measurement has been started.

Read-only diagnostics of the existing isolated project found:

- Grafana is healthy with restart count 0. `/api/health`, the Prometheus datasource health endpoint, all three dashboard APIs, and the home dashboard endpoint returned HTTP 200; home UID is `streaming-platform-overview`. The prior provisioning error was a folder UID collision: the Containers folder and dashboard both used `streaming-containers`. The provisioned folder UID is now `folder-streaming-containers`. The current test password files are mode 0640/group 1000 and are unreadable by Grafana UID/GID 472 with supplemental GID 65534. Datasource API health is not proof that this file remains readable; reconciliation is gated on the temporary file metadata correction below.
- Node Exporter's `/host/proc/net` view contained container interfaces `eth0` and `lo`; `/host/proc/1/net/dev` from the host root mount showed VMware interfaces `ens33` and `ens37`. The overlay now uses host networking and binds only to the private application bridge gateway on port 9100. Prometheus reaches it using `node-exporter-host`. It has no published port; deployment preflight checks the host listener for conflicts. Counter comparison after reconciliation remains pending.
- cAdvisor logs showed Docker factory registration failure because no Docker socket is mounted. Raw Prometheus queries had CPU, memory, RX/TX and filesystem families, but only root cgroup `id="/"`; per-container metrics were genuinely absent rather than hidden only by the `name` filter. The prior `--docker_only=true` and private cgroup namespace prevented socket-free host-cgroup discovery. The overlay now uses host cgroup namespace and `--docker_only=false`, retaining dropped capabilities, no privileged mode, read-only mounts and no Docker socket. It selects official cAdvisor v0.61.1 pinned to the verified linux/amd64 digest. Per-container series and ID labels need runtime confirmation; names are not promised without a separately reviewed metadata source.
- TSDB checks could not find Prometheus internal time-series/sample metrics because the smoke scrape config lacked an authenticated self-scrape. The maintained Prometheus config now has a self-scrape. The helper now separates readiness and diagnostics, distinguishes connection/authentication/HTTP/empty-series errors, checks raw metrics separately from label-filtered series, rechecks service status after diagnostics, and measures resources only when explicitly requested.

Changing group metadata on `/tmp/phase44b-monitoring-smoke/secrets/grafana-admin-password` failed with exact error `Operation not permitted`; the attempt changed no secret contents or permissions. On the VMware host, after verifying these are the isolated synthetic credentials, apply the metadata changes and run the project-scoped reconcile/diagnostics command:

```sh
sudo chgrp 472 /tmp/phase44b-monitoring-smoke/secrets/grafana-admin-password && sudo chmod 0440 /tmp/phase44b-monitoring-smoke/secrets/grafana-admin-password && sudo chgrp 65534 /tmp/phase44b-monitoring-smoke/secrets/prometheus-operator-password /tmp/phase44b-monitoring-smoke/prometheus.yml /tmp/phase44b-monitoring-smoke/prometheus-web.yml && sudo chmod 0440 /tmp/phase44b-monitoring-smoke/secrets/prometheus-operator-password /tmp/phase44b-monitoring-smoke/prometheus.yml /tmp/phase44b-monitoring-smoke/prometheus-web.yml && python3 scripts/phase44b-monitoring-acceptance.py --reconcile --mode diagnostics
```

The isolated `monitoring.env` must define `STREAMING_PRODUCTION_APP_GATEWAY_IP=10.254.60.1`. After functional checks pass, repeat resource measurement with `--measure-resources --duration-seconds 600`; the previous 602.2-second measurement does not qualify the updated runtime.

| Defect / acceptance | Result | Evidence / remaining gate |
|---|---|---|
| Grafana provisioning UID collision | FIXED IN CONFIG | Current instance healthy; provisioning UID corrected for next reconciliation. |
| Grafana synthetic secret readable by UID 472 | BLOCKED | Metadata update denied; exact host commands above. |
| Host `ens33`/`ens37` network counters | CONFIG UPDATED; RUNTIME NOT RUN | Prior `eth0`/`lo` confirmed container namespace; compare counters against host `/proc/net/dev` after reconciliation. |
| cAdvisor per-container CPU/RAM/RX/TX | CONFIG UPDATED; RUNTIME NOT RUN | Prior raw series only had root `id="/"`; v0.61.1 host-cgroup configuration requires runtime proof. |
| Dashboards and default home | PASS ON CURRENT INSTANCE | APIs returned 200 and home UID was `streaming-platform-overview`; new folder config is not reconciled. |
| TSDB storage/ingest diagnostics | CONFIG UPDATED; RUNTIME NOT RUN | Authenticated self-scrape is added. |
| New 600-second resource window | NOT RUN | Run only after diagnostics pass. |
| Full Streaming integration acceptance | NOT PASSED | Isolated monitoring evidence does not establish application integration. |

## iMac18-2 operational deployment audit (2026-12-17)

**Deployment status: BLOCKED before change.** SSH and Docker read access succeeded. No monitoring image was pulled, no credential was created, no Compose service was started, stopped or recreated, and no application config, container, network, volume or credential was changed.

### Host and deployment facts

| Item | Observed value |
|---|---|
| Host / address | `iMac18-2`; physical Wi-Fi `wlp2s0` at `192.168.50.143/24`; other `hostname -I` addresses are Docker bridge gateways, not physical NICs. SSH alias `imac-staging` resolves to `192.168.50.143`. |
| OS / kernel | Ubuntu 26.04.1 LTS; `7.0.0-44-generic` |
| Architecture / CPU | x86_64 (`linux/amd64` target), Intel Core i5-7400, 4 CPUs |
| RAM / swap | 15 GiB RAM, 10 GiB available at audit; 4 GiB swap, 0 used |
| Disk | `/` and `/var/lib/docker` on 3.6 TiB filesystem, 3.4 TiB available |
| Docker | Engine 29.10.1, Compose 5.8.1, `overlayfs`, cgroup v2 (`cgroup2fs`) |
| Physical NICs | `wlp2s0` up; `enp3s0f0` down. At the audit snapshot, Wi-Fi RX was 4,481,490,229 bytes and TX was 199,583,024 bytes; Ethernet counters were zero. |
| Existing Streaming networks | `phase426b-imac18-2_default`: `172.29.64.0/20`, gateway `172.29.64.1`; `phase426b-imac18-2_media-auth`: `172.30.250.0/29`, gateway `172.30.250.1`. Reuse this project/network; do not apply VMware subnets. |
| Candidate ports | 9090, 9093, 3000 and 9100 were free; 19999 is already used by loopback Netdata. The prospective Node Exporter bind `172.29.64.1:9100` was also free at inspection. |

The following immutable registry references were checked from iMac with read-only `docker buildx imagetools inspect`; no image layers were pulled. All listed indexes expose linux/amd64. For cAdvisor, official GHCR v0.61.1 index `sha256:4929b70e82079d001d0028b85d6a4dd25ad4666b719455c9542b983489963916` exposes the selected linux/amd64 child digest `sha256:9def5b7a01cbf75bad93197bacc08f8e9139223c02083c940dbbd4811a48fb1b`.

| Component | Registry | Verified digest |
|---|---|---|
| Prometheus | Docker Hub | `sha256:1f0f50f06acaceb0f5670d2c8a658a599affe7b0d8e78b898c1035653849a702` |
| Alertmanager | Quay.io | `sha256:e9733bafb1bdef9b00e25a21f8f99dc26a22224bf16641ad754d1649f4c3357a` |
| Kafka Exporter | Docker Hub | `sha256:346a53c2489a3530790d01f7b96632496d0d58926662f4c35bb65f569db2ab42` |
| PostgreSQL Exporter | Quay.io | `sha256:a88794758ad461c75f3825b51cde4bde730bdff04b3b24d00efe14217e41f615` |
| Redis Exporter | GHCR | `sha256:93831cd4d5d67687de67c9d5221b14312fea580af8d157583ed9d4459bf2dd70` |
| Blackbox Exporter | Quay.io | `sha256:ea1c7aa3ef3f307cd03e85f34abb604478ccb90b567fc690da0cd9776da76b13` |
| Node Exporter | Quay.io | `sha256:337ff1d356b68d39cef853e8c6345de11ce7556bb34cda8bd205bcf2ed30b565` |
| Grafana 11.5.2 | Docker Hub | `sha256:8b37a2f028f164ce7b9889e1765b9d6ee23fec80f871d156fbf436d6198d32b7` |
| cAdvisor v0.61.1 | GHCR | `sha256:9def5b7a01cbf75bad93197bacc08f8e9139223c02083c940dbbd4811a48fb1b` (linux/amd64 child) |

The current `phase426b-imac18-2` project has 13 running containers. All configured health checks were healthy; Keycloak, Broadcast Player and MediaMTX have no Docker healthcheck. Video Ingest Agent is healthy with restart count 4. Container IDs below are the pre-change snapshot; no subsequent deployment operation was run:

| Compose service | Container ID | State / health / restarts |
|---|---|---|
| camera-gateway | `494d59b1155403fc797ca131c98e6f7f64e5a0a3310492c95eb7ef8048a11f40` | running / healthy / 0 |
| stream-service | `d5122f3b3a0748d1c88d4190b412613e10e08b2bfced48026ffb2ad50123e2ab` | running / healthy / 0 |
| websocket-service | `384325d1c1d9b1710aee61e98899d8d8bb1236743719012894ed341bb763e778` | running / healthy / 0 |
| keycloak | `1854ad7947fc518a693fa3af1b2ec52832dbbfe2b327f7b174b8fd6af604ab89` | running / no healthcheck / 0 |
| playback-rate-limiter | `ab48551ce58bc26101ca8dd7a2bd65b6864a1d51d5e5739602e24053d7d7a755` | running / healthy / 0 |
| camera-service | `dfa1b01d6e38eb904684a2eb99bb5ba925ccb0c0ad50bab932862e0ed702dbca` | running / healthy / 0 |
| identity-service | `c2c9dbca70735c9fa1a90a0fd6323814fe35bb39565634a08679e066b4dd69d1` | running / healthy / 0 |
| video-ingest-agent | `b15d163826e966d7e3e748af14f6be2baceb5abd54356d2723e76ece452c8305` | running / healthy / 4 |
| broadcast-player | `771069698d763a534df66fe148aa70643f1da5cb6878aa2b9bf4aac9ecbc6580` | running / no healthcheck / 0 |
| mediamtx | `d9a9757b06e3bbd763e312fd01bbea61d31ffe19f9f5f9cbd1b9e5751241613d` | running / no healthcheck / 0 |
| keycloak-postgres | `fa9eb22153a8eb6b9d55d7dd1bcc5445a34aed6a11baa8e843a922fad38a42db` | running / healthy / 0 |
| streaming-postgres | `dd6736894ec84d4bc2164102489b6fa0a3d0e86bbfb4b3a59a9de0b78357f932` | running / healthy / 0 |
| kafka | `64fc758e77d9024f3d839a9aeff52c3da85361965e01753dfc01fef78d524b66` | running / healthy / 0 |

The separately scoped customer Agent and local ingress are also running outside the Streaming project; neither was changed. An unrelated `i287-test` network has a separate `i287-mediamtx` plus `i287-publisher`; those containers and their existing port publication were not used as the Streaming monitoring target and were not modified.

Streaming MediaMTX `/metrics` was queried privately at `172.29.64.14:9998`. It returned 77 metric series, one ready path and one RTSP session; path counters reported 785,976,438 bytes received and 945,628,182 bytes sent. This is evidence that a video path was active before the monitoring audit. Path labels and credentials were not recorded. The iMac application compose configuration, with monitoring disabled, passed quiet Compose validation using the installed release files and protected merged env file.

### Exact deployment blockers

The active Compose source and files are:

- Project: `phase426b-imac18-2`.
- Working directory: `/opt/smart-surveillance/streaming-v4.2.6-demo.1/releases/3d307707b4165a5862102e20f9b8ae35e503f990`.
- Manifest/source revision: `3d307707b4165a5862102e20f9b8ae35e503f990`.
- Current config files: that release's `docker-compose.streaming.yml`, `docker-compose.streaming.production.yml`, `docker-compose.streaming.local.yml`, plus `/var/tmp/phase426b-v4.2.6-demo.1-bundle/docker-compose.streaming.offline.yml`.
- The pinned source directory does **not** contain `docker-compose.streaming.monitoring.yml`. The repo overlay and FIX-06A assets are in the controller worktree, which is not the immutable source revision used by the live project. The overlay was not copied into or substituted for the installed release source.
- Running `scripts/validate-streaming-production-secrets.py` against the actual merged iMac env with `--monitoring` failed closed with: `missing required variables: STREAMING_GRAFANA_ADMIN_PASSWORD_FILE, STREAMING_PRODUCTION_APP_GATEWAY_IP, STREAMING_PRODUCTION_CADVISOR_IMAGE, STREAMING_PRODUCTION_GRAFANA_IMAGE`.
- The current env also points monitoring files at missing paths below `/tmp/phase426b-customer-config-try3`: Agent metrics token, Alertmanager config, Kafka/PostgreSQL/Keycloak-PostgreSQL/Redis monitor password files, Prometheus health password, Prometheus web config and monitoring OIDC client secret. Values of production credentials were not read, printed or changed. Grafana/cAdvisor/Prometheus/Alertmanager/exporter image references were not present in the local Docker image cache.
- The maintained full-release playbook contains application dependency, identity, camera, stream and edge service `up` tasks before its monitoring task. It is not a monitoring-only command; invoking it here would not satisfy the hard requirement that application containers must not be restarted/recreated merely to enable monitoring. No separate Compose project or ad hoc monitoring deployment was created.

The deployment must remain BLOCKED until the operational source and protected monitoring inputs are admitted through the maintained Ansible workflow, with an execution path that targets monitoring services only. Do not reuse VMware synthetic credentials, regenerate current app/Keycloak/Agent credentials, change the deployed release source behind its manifest, or call the full application deployment playbook as a monitoring toggle.

### iMac deployment acceptance status

| Gate | Status | Result |
|---|---|---|
| SSH and Docker audit access | PASS | Read-only SSH and Docker queries succeeded. |
| iMac identity, resources, NICs, existing projects and ports | PASS | Values above. |
| Active Streaming video before changes | PASS | MediaMTX reported one ready path and one RTSP session. |
| Existing monitoring services | PASS | None running in the existing Streaming project. |
| Monitoring-disabled actual Compose config | PASS | `docker compose ... config --quiet`; no effective config was printed. |
| Monitoring-enabled production secret validation | FAIL (EXPECTED FAIL-CLOSED) | Four mandatory env variables are absent; additional protected paths do not exist. |
| Current immutable release contains FIX monitoring overlay | BLOCKED | Overlay absent at the manifest-pinned source revision. |
| Registry digest/platform verification | PASS | Read-only manifest inspection resolved the pinned refs above and confirmed linux/amd64; no image layers were pulled. |
| Monitoring image availability in local Docker cache | BLOCKED | No selected monitoring image was cached; no pull attempted before secret/source admission. |
| Monitoring-only Ansible execution with app preservation | BLOCKED | Current full-release playbook invokes app service groups; no monitoring-only route used. |
| Prometheus/Grafana/cAdvisor runtime, scrape accuracy, dashboards | NOT RUN | Nothing was started. |
| Monitoring resource measurement >=600 seconds | NOT RUN | Nothing was started. |
| Stop monitoring independently | NOT RUN | No monitoring services were deployed. |
| Existing application containers unchanged during this task | PASS | No deployment action occurred; pre-change IDs/status remain as recorded. |
| Full Streaming integration acceptance | NOT PASSED | This audit is not a deployment acceptance. |

If the operational release and secrets are prepared, access Grafana through `ssh -N -L 3000:127.0.0.1:3000 imac-staging` and open `http://127.0.0.1:3000`. This access path is documented for the future deployment only; there is currently no Grafana listener on iMac.

### FIX-06B — independent operational iMac monitoring deployment (2026-12-17)

This section supersedes the deployment-blocked status above for the **independent monitoring project only**. The installed Streaming release `3d307707b4165a5862102e20f9b8ae35e503f990`, application Compose project `phase426b-imac18-2`, its credentials and its volumes were not modified. Monitoring runs as separate Compose project `streaming-monitoring` with dedicated project network and persistent monitoring volumes. Prometheus and Grafana are bound to `127.0.0.1:9090` and `127.0.0.1:3000`; exporters have no host-published ports.

#### Runtime acceptance

| Check | Status | Runtime evidence |
|---|---|---|
| Monitoring services available and healthy after measurement | PASS | Prometheus, Grafana, Node Exporter, cAdvisor, restricted Docker API proxy and container stats collector were present and ready. |
| Prometheus authentication and TSDB self-scrape | PASS | Unauthenticated request rejected; Basic Auth API and self-scrape queries succeeded. |
| Prometheus ingestion and storage | PASS | Final diagnostics: 15,666 active series, `rate(prometheus_tsdb_head_samples_appended_total[5m])` = 420.59 samples/s, TSDB directory 25,645,599 bytes. |
| Grafana health, datasource and dashboards | PASS | Health API HTTP 200; datasource HTTP 200 / `OK`; three provisioned dashboards available; home UID `streaming-platform-overview`; server UID 472. |
| Host identity and physical network | PASS | Host CPU, memory, swap, disk and `wlp2s2` RX/TX series available; interface byte counters were compared to host `/proc/net/dev`. |
| Docker container metrics and identification | PASS | CPU, working-set memory, RX and TX queries each returned HTTP 200 and 23 series; all 13 Streaming app containers had container-name labels. |
| Docker API boundary | PASS | API proxy is internal to the monitoring project, mutating API methods disabled, no published listener; neither cAdvisor nor the collector receives a direct Docker socket. No privileged mode. |
| Application preservation and active stream | PASS | All 13 application container IDs, restart counts and health states unchanged. MediaMTX had one ready path and one RTSP session before and after; session delta 0. |
| Loopback-only monitoring access | PASS | Prometheus and Grafana host binds use loopback; exporters are not published. Operator access is through SSH forwarding. |
| Full application exporter coverage | NOT PASSED | MediaMTX is scraped. Kafka, PostgreSQL, Redis, Agent and OIDC exporters remain disabled until their real authorized monitor credentials/configuration are provided. This isolated infrastructure acceptance is not full Streaming integration acceptance. |

The official pinned cAdvisor v0.61.1 container starts under the host's restrictions and reports host/cgroup metrics. Its Docker factory does not register on Docker Engine 29.10.1 using the containerd image store unless `/run/containerd/containerd.sock` is provided. That socket was intentionally not mounted. The project instead obtains per-container statistics using a restricted internal API proxy and a small project-scoped collector. No Docker daemon security setting was changed.

#### Resource measurement

The completed window was **602.1 seconds with 37 complete samples** (about 16.7 seconds between samples). CPU is percent of one logical CPU; memory is MiB. Network and block-I/O columns are total counter deltas in bytes for the window. `Block R/W` means read/write.

| Service | CPU avg / max % | RAM avg / max MiB | PIDs avg / max | Network RX / TX delta B | Block read / write delta B |
|---|---:|---:|---:|---:|---:|
| Prometheus | 0.33 / 4.44 | 57.46 / 59.25 | 8.00 / 8 | 4,250,000 / 114,000 | 0 / 2,030,000 |
| Grafana | 1.91 / 9.69 | 72.73 / 73.33 | 17.00 / 17 | 1,000 / 700 | 0 / 12,000 |
| Node Exporter | 1.37 / 19.38 | 10.26 / 10.98 | 6.00 / 6 | 0 / 0 | 0 / 0 |
| Docker API proxy | 1.03 / 10.10 | 19.10 / 22.80 | 5.41 / 11 | 291,000 / 2,460,000 | 0 / 0 |
| Docker container exporter | 5.74 / 27.34 | 17.18 / 26.93 | 3.14 / 11 | 2,470,000 / 1,666,300 | 0 / 0 |
| cAdvisor | 1.99 / 20.75 | 25.63 / 28.82 | 13.00 / 13 | 38,000 / 1,800,000 | 0 / 0 |
| **Aggregate** | **12.37 / 41.00** | **202.37 / 216.13** | — | — | — |

These are measured values for this idle/normal-operation window, not resource limits or a representative peak-stream load test. Node Exporter host-network traffic is not attributed in Docker's per-container network counters; its host interface counters are verified separately from Prometheus and `/proc/net/dev`.

#### Operator workflow and evidence

Run the independent playbook from the controller. The `deploy` action preflights and starts only monitoring, checks functionality, then samples for ten minutes; `upgrade` reconciles only monitoring. `status`, `acceptance`, `measure`, `stop` and `rollback` are project-scoped. `summarize` reprocesses a completed protected measurement without starting another resource window. Stopping preserves named volumes and leaves Streaming application services running.

```sh
ANSIBLE_LOCAL_TEMP=/tmp/ansible-imac-monitoring-playbook \
ansible-playbook -i 'imac-staging,' deploy/ansible/deploy-streaming-monitoring.yml \
  -e monitoring_action=status
```

For Grafana, run `ssh -N -L 3000:127.0.0.1:3000 imac-staging`, browse to `http://127.0.0.1:3000`, authenticate with the dedicated protected Grafana password file on iMac and view Platform Overview. The operator does not import dashboards or enter PromQL. Do not print the password or effective Compose configuration.

The initial measurement calculation exposed a helper bug after all 602.1 seconds had already been captured: aggregation selected the sample object instead of its service row (`KeyError: 'cpu_percent'`). The raw protected measurement was intact. The row selection was corrected, a `summarize` action was added, and the saved measurement was reprocessed without repeating the ten-minute window. The final automated acceptance ran after reprocessing and returned PASS. The initial failed summarization is retained here as a test result; it did not cause a container restart or application change.

#### Verification status

- **PASS** — 15 focused Python tests, including resource-summary and Prometheus ingestion-rate regression tests; Python compilation; monitoring-only Ansible syntax check; quiet Compose validation with isolated synthetic inputs; `git diff --check`.
- **PASS** — iMac monitoring functional acceptance and 602.1-second/37-sample resource window; sanitized runtime evidence stored under `/opt/streaming-monitoring/state/` with restricted permissions.
- **FAIL, corrected** — first summary attempt failed with `KeyError: 'cpu_percent'`; saved samples were preserved and successfully summarized by the new action.
- **NOT RUN** — 600-second measurement after the helper-only change. The already completed valid measurement was reused because the runtime configuration did not change.
- **NOT PASSED** — full Streaming integration monitoring and peak-load resource acceptance. Application-specific exporters are still gated on authorized existing inputs.

### FIX-06B focused Docker API proxy and collector security review

#### Finding and implementation

The pinned Tecnativa socket proxy's `CONTAINERS=1` category permits a wider set of GET routes than the collector requires. Its `POST=0` setting is not a route allowlist: container inspect can expose `Config.Env`, while logs, archive/export and process-list endpoints can return sensitive application data. Upstream tracks the broad container route behavior in [issue #182](https://github.com/Tecnativa/docker-socket-proxy/issues/182) and proposed route hardening in [PR #183](https://github.com/Tecnativa/docker-socket-proxy/pull/183).

The monitoring-only Compose definition now inserts a low-privilege API filter. It accepts only GET of the running-container list with `all=0` and GET of one-shot stats (`stream=false`) for a full container ID obtained from a recent filtered list. The list is restricted to `phase426b-imac18-2` and `streaming-monitoring`; its response contains only ID, generated name and the two Compose labels. It drops arbitrary labels, environment, mounts, image/config fields and raw container names. Stats IDs outside the latest 60-second allowlist are denied. Every other method, path, version and query receives HTTP 403 before reaching the upstream proxy.

The socket proxy is connected only to the private `streaming-monitoring-docker-api` network with the filter. The filter and collector share a second internal `streaming-monitoring-docker-collector` network; Prometheus/Grafana are not members. Neither API service has a host-published port. Proxy settings keep `POST=0`, disable unrelated API families, drop capabilities, use a read-only root filesystem and no-new-privileges. The filter and collector run as UID/GID 65534 with dropped capabilities, read-only filesystems, no-new-privileges and bounded CPU/RAM. cAdvisor receives no Docker socket.

The collector emits only whitelisted project/service labels, a generated name and container IDs needed for identification. It does not return Docker inspect payloads or arbitrary labels. Secret values, environment entries, mounts, logs and filesystem contents are not included in Prometheus metrics.

#### Security verification

- **PASS — route/method policy tests:** deny container create, exec, update, delete; deny inspect, logs, archive, export and process listing; reject broad list queries, streaming stats, wrong API version, invalid or unlisted IDs, and request bodies.
- **PASS — metadata minimization tests:** filter removes unrelated project records, arbitrary labels, `Config.Env`, mounts and raw name values. Collector tests confirm only the two authorized project IDs and selected Compose identity fields can appear in metrics.
- **PASS — Compose static boundary:** proxy/filter and filter/collector memberships are separate internal networks; no API host port; non-root UID for filter/collector; capability drop, read-only root filesystems, no-new-privileges, CPU/memory limits and pinned image references.
- **PASS — focused regression:** 50 selected tests passed across `test_imac_docker_api_filter`, `test_imac_docker_container_exporter`, `test_streaming_monitoring_dashboard`, `test_streaming_monitoring_resource_summary`, `test_phase44b_monitoring_acceptance`, `test_streaming_monitoring_lifecycle` and `test_streaming_monitoring_secret_validation`. The 25 direct filter/collector/dashboard/resource tests include the negative endpoint, method and metadata cases. Compose quiet validation, Ansible syntax validation, Python compilation and `git diff --check` passed.
- **SUPERSEDED — live rollout validation:** the initial security review did not reconcile the project; the focused rollout and runtime results are recorded below. The earlier 602-second measurement predates the filter topology and does not validate it.

### iMac Docker API filter rollout (2026-12-17)

The reviewed filter and collector changes were reconciled on iMac18-2 through the dedicated Ansible `security-rollout` action. The action copied only the monitoring Compose file, runtime helper, API filter and collector. It ran quiet Compose validation, then selected only `docker-api-proxy`, `docker-api-filter` and `docker-container-exporter`; it did not run the full deployment or start a new resource measurement.

The first attempt stopped before acceptance because Compose detected that the existing shared `streaming-monitoring-net` had `internal=false`, while the repository default specifies `internal=true`. Recreating that shared network would have affected Prometheus, Grafana and cAdvisor outside the selected service set. The retry detected and preserved the existing network property for validation/reconciliation. The two dedicated Docker API networks remain internal. This rollout does not claim that the existing shared monitoring network was converted to internal.

| Check | Result | Runtime evidence |
|---|---|---|
| Compose validation | **PASS** | `docker compose config --quiet` passed using the actual monitoring env and observed shared-network mode. |
| Proxy/filter/collector health | **PASS** | All three were running and healthy after reconciliation. The proxy container ID was preserved. |
| Network separation | **PASS** | `streaming-monitoring-docker-api` is internal with exactly proxy + filter; `streaming-monitoring-docker-collector` is internal with exactly filter + collector. Exporter is not on the raw API network. No API host ports are published. |
| Permitted container list | **PASS** | HTTP 200; 20 current containers were listed, including the 13 allowed Streaming containers. Responses exposed only ID, generated name and Compose project/service labels. No arbitrary labels or sensitive fields were exposed. |
| Permitted stats | **PASS** | One-shot stats (`stream=false`) returned HTTP 200 for all 13 Streaming containers; CPU, memory and network objects were present. |
| Forbidden API requests | **PASS** | All 15 runtime negative cases returned HTTP 403, covering inspect/logs/wide-list/streaming-stats/secret-volume-image metadata, create, exec/exec-start, start, modification, archive write, delete and an unknown container ID. |
| Prometheus container metrics | **PASS** | CPU, working-set memory, RX and TX queries returned HTTP 200 and each matched all 13 application container IDs with generated container-name labels. Each family had 20 current series across the allowed app and monitoring projects. |
| Scrapes and Grafana | **PASS** | `cadvisor`, `docker-containers`, `host`, `mediamtx` and `prometheus` targets were UP. Grafana health and datasource APIs returned HTTP 200/OK; all three dashboard UIDs were available, Containers included CPU/RAM/RX/TX queries, and Platform Overview remained the home dashboard. |
| Application and data preservation | **PASS** | All 13 application IDs, restart counts and health values matched before/after. MediaMTX had one ready path and one active RTSP session both before and after. Prometheus and Grafana volume names were unchanged. Prometheus and Grafana container IDs were unchanged. |
| Host/TSDB check | **PASS** | Host CPU, memory, swap, root filesystem and `wlp2s0` RX/TX queries returned series. `/proc/net/dev` counters were within 2% of Prometheus counters. Prometheus reported 17,014 active series, about 398.75 samples/s and 38,767,769 bytes on disk. |
| cAdvisor Docker discovery | **LIMITATION** | cAdvisor remains healthy for host/cgroup scraping but does not discover Docker containers on this Engine/containerd configuration without containerd socket access. No socket was added and no privilege was relaxed; container metrics above come from the constrained API-filter collector. |

Sanitized detailed evidence is stored at `/opt/streaming-monitoring/state/docker-api-security-rollout.json` on iMac. No credential values or API response bodies are in the evidence. The rollout did not repeat the ten-minute measurement. The previous 602-second measurement remains historical for its earlier topology; measure again after the final configuration is stable if updated resource evidence is needed.

Focused verification for this rollout: **PASS** — 28 tests across the API filter, collector, monitoring lifecycle and dashboards; Python compilation; Ansible syntax check; quiet Compose validation with both default and preserved shared-network modes; `git diff --check`. The initial runtime attempt was **BLOCKED** by the shared-network mode mismatch, then resolved without recreating that network. Full application exporter/alerting acceptance remains **NOT PASSED**; Alertmanager and application-specific exporters are still pending.

## Phase 4.4C.1 — MediaMTX camera telemetry (2026-12-18)

### Observed metrics and path ownership

The existing authenticated Prometheus `mediamtx` target is UP on iMac18-2. Read-only queries confirmed one ready path and non-zero per-path counters `paths_bytes_received` and `paths_bytes_sent`, each with a `name` label and a `state` label. `paths` reports path readiness. `hls_muxers_bytes_sent` is also present, but measures HLS muxer output and is not used as delivered-to-client or billable traffic. The active path label had the canonical two-UUID shape; its components were checked in memory against the existing `cameras(id, tenant_id)` table using a read-only PostgreSQL query. One active path matched one camera owner record. Raw path values and IDs were omitted from acceptance evidence.

The Stream Service `MediaPath` implementation defines canonical paths as `<persisted tenant UUID>/<camera UUID>` and supports a legacy `<camera UUID>` alias. The dashboard selector extracts and shows only the camera UUID; PromQL aggregates by that derived label and does not display the tenant UUID or raw MediaMTX path. MediaMTX itself does not expose a separate tenant label, so ownership resolution comes from the existing persisted camera record, not an inferred tenant label.

The live MediaMTX exporter does **not** provide `paths_readers`. `rtsp_sessions` was present but had no `path` label, so sessions cannot be attributed to a camera. Per-camera active readers are therefore explicitly unavailable; global session totals are not used as a substitute.

### Dashboard and deployment

Added the provisioned **Camera Telemetry** dashboard under the existing Infrastructure dashboard provider. The selector exposes camera UUID only. Panels show ready/unavailable path state, incoming and outgoing MediaMTX bitrate, bytes received/sent over the dashboard range, rolling 24-hour RX/TX, and historical traffic. Byte counters use Prometheus `rate()`/`increase()` so resets are handled; missing samples remain No data instead of being converted to zero. RX and TX are separate.

All panels describe the MediaMTX path boundary. Incoming bytes are received by MediaMTX; outgoing bytes aggregate MediaMTX readers and may include internal probes, recording or analytics. They are distinct from physical interface counters and do not establish customer-billable usage or client receipt. No RTSP URL, credentials, tenant UUID, raw path or remote address is shown by the dashboard. No MediaMTX, Agent or Streaming application configuration/container was modified.

Ansible action `camera-telemetry` installed only the monitoring helper and dashboard JSON. It recorded an application/stream baseline, waited for Grafana provisioning, and ran read-only Prometheus/Grafana/database checks. No container was restarted or recreated.

| Acceptance check | Status | Result |
|---|---|---|
| Prometheus authentication and MediaMTX target | **PASS** | Unauthenticated API HTTP 401; authenticated API HTTP 200; `mediamtx` target UP. |
| Path/camera/tenant relationship | **PASS** | One active canonical path; UUID components matched one persisted camera row and its tenant owner. Evidence contains only counts. |
| Ingress/egress counters | **PASS** | `paths_bytes_received` and `paths_bytes_sent` each returned HTTP 200 and matched the active ready path. |
| Dashboard rate/range/daily queries | **PASS** | Exact camera-filtered `rate` (5m), `increase` (15m) and `increase` (1d) queries for both directions returned HTTP 200 and one series each. Availability query also returned one series. |
| Grafana provisioning and datasource | **PASS** | Dashboard API HTTP 200, `provisioned=true`; Prometheus datasource health HTTP 200/OK. |
| Application and active stream preservation | **PASS** | Application IDs, restart counts, states and health matched the pre-copy snapshot; one ready path and two RTSP sessions remained before/after. |
| Per-camera readers | **UNSUPPORTED** | `paths_readers` returned zero series; `rtsp_sessions` had no path label. Dashboard clearly states this gap. |
| Billable usage | **NOT IN SCOPE / NOT SUPPORTED** | MediaMTX path counters do not distinguish end customers or reader classes and are not billing evidence. |

Sanitized runtime evidence: `/opt/streaming-monitoring/state/camera-telemetry-acceptance.json`. Focused checks: **PASS** — 16 Python tests (5 Camera Telemetry dashboard tests plus 11 existing filter/collector tests), Python compilation, JSON parsing, Ansible syntax, quiet Compose config and `git diff --check`. The first exact-query acceptance attempt exposed and corrected a helper-only Python formatting bug; the final file-only acceptance passed. No resource measurement was repeated.

### Phase 4.4C.2 recommendations

- Add a low-cardinality, explicitly documented per-camera reader metric only if MediaMTX or an authorized collector can associate readers with a path without exposing remote addresses or credentials.
- For customer usage, record an authorized usage event at the correct delivery boundary (for example, successful edge response bytes or authenticated viewer session accounting) and define retries, caching, partial responses and internal consumers. Do not derive invoices from MediaMTX path egress.
- Keep tenant ownership in an access-controlled application join or controlled aggregation; do not add tenant IDs or raw RTSP paths to high-rate metrics by default.
- **NOT PASSED — full Streaming integration:** Alertmanager and application-specific Kafka, PostgreSQL, Redis, Agent and OIDC exporters remain pending authorized configuration.

## Phase 4.4C.2B — Stream Service playback session observability

Implemented source-level observability using existing `viewer_sessions`, signed grants and tenant viewer quota. `streaming_playback_authorized_sessions` is a periodic read-only aggregation of unrevoked/unexpired logical leases. `streaming_playback_active_delivery_sessions` is a shared Redis TTL view keyed internally by the verified grant session ID and updated only after a non-empty HLS segment has been successfully fetched and processed; playlist polling does not activate it. Retries count every successful application response's bytes but update the same logical Redis member. Session IDs, user IDs, tokens, IPs and URLs are never Prometheus labels.

`streaming_playback_application_served_bytes_total` counts the final body length prepared by Stream Service, including rewritten playlists. It does **not** claim that the public edge sent those bytes or that the browser received/decoded them. Public Nginx accounting remains unchanged. The Camera Telemetry dashboard separates authorized leases from recent segment sessions and labels byte series as application-side; playback requests/errors remain separate from MediaMTX ingress/egress.

Per-entity series are capped at 128 tenant/camera pairs per Stream Service process (41 entity series per pair). Inactive entity meters are cleaned after the configured idle retention; Broadcast deletion removes entity meters and shared activity. Shared gauges may appear on every scrape target, so dashboard queries use `max by (tenant_id,camera_id)`; process-local counters are summed. Redis writes use the existing Redis service, a namespace-scoped ACL and a bounded asynchronous queue. Telemetry failures and limits do not reject authorized playback.

### Phase 4.4C.2B verification

- **PASS — Java compile:** `:services:stream-service:compileJava`.
- **PASS — focused Java tests:** the initial 52 cases across 10 selected metrics, session, tenant ownership/quota, controller and HTTP isolation classes passed. After the Prometheus label-schema correction, the updated `PlaybackTelemetryEntityTest` (4 tests) and `BroadcastPlaybackDeliveryTelemetryTest` (2 tests) were rerun and passed. Coverage includes multiple viewers/tenant-camera pairs, playlist-only polling, segment retries, renewals, invalid/cross-tenant grants, shared session state observed by two tracker instances, cardinality/cleanup and telemetry failure without failing the playback response.
- **PASS — isolated Redis integration:** 1 JUnit case against a temporary local Redis 8.12 container using a generated synthetic ACL. Two independent tracker instances atomically deduplicated one logical session and independently observed one shared gauge value; inactivity refresh then expired the entry. The test container had no volume and was removed after the test. No existing monitoring or application project was touched.
- **PASS — focused Python regressions:** 26 tests across the synthetic Redis ACL generator, production secret validation and monitoring dashboard validation. No production credential was read or changed.
- **PASS — isolated VMware application integration (2026-12-17):** the modified Stream Service image ran as two replicas in temporary Compose project `phase44c2b-playback-runtime-926932`, with synthetic PostgreSQL, Redis ACL, and HLS origin inputs. Both Stream Service Prometheus targets were UP. Existing quota behavior accepted three sessions across two tenants and rejected the over-quota request with HTTP 429. Authorized HLS segment and playlist requests succeeded; playlist-only polling left active delivery at zero. Peak authorized/active sessions were 2 for tenant A/camera A and 1 for tenant B/camera B. Two replicas exposed the same shared-gauge snapshots; queries used `max`, not `sum`. Three 65,536-byte segment responses for A and one for B matched 196,608 and 65,536 application-served bytes; the rewritten playlist measured 364 bytes. Invalid and cross-tenant grants were rejected without untrusted entity attribution. The 10-second synthetic delivery TTL expired activity without ending the persisted authorized session; explicit release removed a refreshed active member. Denying only the Redis telemetry keyspace left HLS playback successful and incremented the telemetry failure counter. Expired leases and inactive entity meters were cleaned, within the configured cardinality budget. Prometheus OAuth scrape, Grafana health/datasource/home and Camera Telemetry dashboard queries passed. Sanitized evidence: `acceptance-evidence/phase44c2b-runtime-20261218/runtime-evidence.json`.
- **PASS — Grafana Prometheus metric-family compatibility correction:** runtime acceptance exposed that global and entity-labelled counters with the same metric name had different label-key sets. Prometheus silently omitted the entity counters while fail-open telemetry preserved playback. Global/untrusted samples now use fixed `unattributed` values for tenant and camera labels; a focused Prometheus registry test and the runtime byte-attribution queries pass.
- **PASS — Redis ACL deployment compatibility:** the customer environment helper now emits the same scoped additive telemetry permissions as the maintained generator while preserving rate-limit permissions, existing password hashes, and monitoring-user access. Upgrade and rollback ordering is documented in `MONITORING_DEPLOYMENT.md`; no existing Redis data or application credential was changed.
- **PASS — isolation and cleanup:** Compose validation and all services ran in a unique loopback-only project/network with synthetic credentials, no volumes, no connection to existing application networks, and no deployed VMware monitoring project or iMac changed. The temporary project was stopped and removed without volume deletion.
- **NOT RUN — public edge delivery accounting:** intentionally unchanged and out of scope; application-served bytes are not public edge delivery or billing evidence.
- **NOT RUN — full Streaming integration acceptance:** this source/test change alone does not establish full application or customer-facing monitoring acceptance.

## Phase 4.4C.2C — public HTTP edge delivery traffic telemetry

This release integrates only the single-host Streaming TLS edge. Customer-ingress TLS accounting and public External Gateway activation remain pending and are not included. All bullets below the feature description and before “Final integrated release candidate” record earlier dirty-tree work, including code not present in this release; they are historical only and do not establish candidate acceptance.

Stream Service adds trusted tenant/camera **response** headers only after grant and Broadcast resolution; final Nginx uses `$upstream_http_*`, hides those headers from clients, and ignores request-supplied values. Events omit URLs, query strings, client addresses, user agents, tokens and credentials. Media-route error logs are suppressed so upstream diagnostics cannot persist raw grant queries. A bounded local collector emits edge body bytes separately from application-served bytes. It counts response bodies for HTTP 200/206 (including actual partial range bodies); retries count per response; Nginx-reported bytes on disconnect are counted as observed; HEAD has zero body bytes; invalid grants remain unattributed and 4xx/5xx are error-only. No TCP/TLS framing, confirmed browser playback or billable usage is claimed.

- **PASS — focused source regressions:** 22 Python tests across `test_streaming_edge_delivery_collector` and `test_streaming_monitoring_dashboard`; coverage includes bounded labels, malformed event handling, retry and partial-body semantics, HEAD, trusted response attribution, client-header hiding, direct customer-ingress final-port selection and application/edge dashboard separation.
- **PASS — focused Stream Service Java regression:** 2 tests in `BroadcastPlaybackDeliveryTelemetryTest`; a spoofed request header pair did not override the authorized persisted Broadcast identity, and successful media responses carried the trusted response pair.
- **PASS — static validation:** Compose `config --quiet` passed in the isolated edge project; Ansible syntax checks passed for `deploy-streaming.yml`, `install-phase426b-customer-ingress.yml`, `install-external-gateway.yml` and `update-phase43-public-browser-route.yml`; `git diff --check` passed. The localhost-only syntax-check inventory emitted expected unmatched remote-host warnings.
- **PASS — modified Stream Service build:** only the Stream Service artifact was built for acceptance, image ID `sha256:f07ffd59c864597f8760d5879b7f8982815cf7932f1c88f2a7fbe79e56248e6b`.
- **PASS — isolated Stream Service runtime:** two replicas started with synthetic PostgreSQL, Redis ACL, grants and HLS media. Existing quota admission, playlist-only behavior, invalid/cross-tenant rejection, replica shared-gauge semantics, Redis telemetry fail-open, session expiry/revocation, exact 65,536-byte application-body counters and Grafana/Prometheus checks passed. Successful real Stream Service playback requests carried the persisted synthetic tenant/camera response headers despite spoofed request attribution headers. Evidence: `acceptance-evidence/phase44c2c-runtime-20261218/runtime-evidence.json`.
- **PASS — isolated final-edge runtime:** a loopback-only Nginx edge, bounded collector, Prometheus and Grafana ran in a separate temporary project with synthetic authorization responses. Three 8,192-byte responses for one tenant/camera and one response for a second pair produced exactly 24,576 and 8,192 edge bytes. A 1,024-byte 206 response added exactly 1,024 bytes. Internal-path traffic added no edge bytes; invalid credentials remained unattributed; spoofed request headers had no effect; internal response headers were absent at the client; Prometheus scrape, Grafana datasource/home/dashboard query and delivery with the collector stopped passed. Compose cleanup passed without volume deletion.
- **NOT RUN — combined real Stream Service → final Nginx acceptance:** the Stream Service and edge integration legs were validated in separate isolated projects; the synthetic edge origin is not evidence for a composed production routing chain.
- **NOT RUN — client disconnect runtime case:** Nginx’s `$body_bytes_sent` is used and disconnect policy is documented, but a client-abort measurement was not captured in this run.
- **NOT RUN — customer-ingress collector runtime:** the direct TLS template is instrumented, but its deployment workflow does not install the local collector.
- **NOT RUN — External Gateway collector/runtime:** edge template changes do not install a collector on or configure scrape from the Gateway host. No Gateway deployment was attempted.
- **BLOCKED — combined real Stream Service → Camera Gateway → final Nginx acceptance (2026-12-18):** prepared an isolated harness using the previously built Stream Service image, the existing Camera Gateway image, synthetic tenants/cameras, and project-scoped edge/collector/Prometheus/Grafana services. Runtime could not start because Docker access is denied: `permission denied while trying to connect to the Docker API at unix:///var/run/docker.sock`. A request for elevated execution was interrupted. No Docker daemon operation was retried after the denial. Therefore the full-chain body comparison, spoofed-attribution hop, internal-hop non-duplication, client-disconnect accounting, collector-stop playback test and Grafana runtime checks are **NOT RUN** in this attempt; previous separate-leg results remain historical evidence only. Customer-ingress and External Gateway runtime collection remain **NOT RUN**.
- **PASS — focused Python regressions after harness preparation:** 22 tests in `test_streaming_edge_delivery_collector` and `test_streaming_monitoring_dashboard`.
- **PASS — harness syntax:** Python bytecode compilation passed. No sanitized runtime evidence was produced because the harness did not run.
- **NOT RUN — iMac/public Gateway production rollout:** explicitly excluded. Application-served, edge-body, MediaMTX and host-interface counters remain distinct; none is billing evidence.
- **NOT PASSED — full Streaming integration acceptance:** application exporters, Alertmanager and customer delivery accounting remain outside this runtime scope.

#### Final integrated release candidate — 2026-12-18

- **PASS — Stream Service regression:** 171 test executions, 7 skipped, 0 failures/errors. The opt-in `MediaMtxRuntimeCredentialFixtureTest` passed in this run against isolated PostgreSQL 16.13 and the real Camera Service ownership endpoint with synthetic camera/tenant identities. The fixture was executed inside the dedicated Compose application network; no existing Surveillance database or container was used.
- **PASS — corrected playback identity fixtures:** after replacing legacy all-zero UUID values with valid UUID v4 tenant/camera identities, `MediaMtxAuthHttpSecurityTest` was rerun separately: 3 executions, 0 skipped, 0 failures/errors. Missing persisted attribution, trusted persisted attribution despite spoofed request headers, and successful playback without attribution headers are covered by `BroadcastPlaybackDeliveryTelemetryTest` in the full Stream Service suite.
- **PASS — Python deployment/release regression:** `python3 -m unittest discover -s scripts/tests`, 107 tests, 0 failures/errors. This includes the edge collector, dashboard separation and deployment/release checks.
- **PASS — static validation:** `deploy/ansible/deploy-streaming.yml` syntax check, `docker compose -f docker-compose.demo.yml config -q`, full-chain harness Compose validation, collector/harness bytecode compilation and `git diff --check`.
- **PASS — version-controlled full-chain harness on the integrated worktree candidate:** isolated project `phase44c2c-full-chain-1623386`, Stream Service image `sha256:ae05fab88c36e0a727282a379e7d78f0d3135ca48d360265c2d81135fb9231b7`; all 40 reported checks passed. It exercised two Stream Service replicas, trusted response attribution through Camera Gateway despite spoofed caller headers, invalid/cross-tenant denial, no internal-hop double counting, exact application/edge body counters, partial client disconnect accounting, playback during collector outage, collector recovery, authenticated Prometheus targets and Grafana dashboard queries. Project-scoped containers/network were cleaned; no volume was deleted.
- **NOT RUN — customer-ingress and public External Gateway activation:** these remain pending separate implementation and acceptance. No iMac or public VPS was deployed or changed.
- **Evidence handling:** the harness wrote sanitized runtime evidence under `/tmp`; it is not committed as local data. This run used the release worktree based on `895b538`, not the earlier dirty working-tree runtime artifacts.
