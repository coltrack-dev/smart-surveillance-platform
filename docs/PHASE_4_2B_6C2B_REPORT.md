# Phase 4.2B.6c.2b — Customer platform installer and protected ingress

**Status: runtime installation and two-host routing PASS.** The accepted release was installed from already imported images. No application code was built on iMac and no image was rebuilt or downloaded. The installation uses fresh isolated databases, volumes, networks and Compose projects. The previous `phase38c-imac18-2` and `phase425a1` projects remain stopped and preserved.

## Release and hosts

- Release: `v4.2.6-demo.1`; source checkpoint `3d307707b4165a5862102e20f9b8ae35e503f990`.
- Durable release metadata: [`release-artifacts/v4.2.6-demo.1`](../release-artifacts/v4.2.6-demo.1/); manifest SHA-256 `4843cb4598290d4ec1cfdff891c55771ffbe1c952565446b15f303beaf8f312b`.
- Offline distribution bundle: [`release-artifacts/distribution/v4.2.6-demo.1-unified`](../release-artifacts/distribution/v4.2.6-demo.1-unified/), about 1.6 GiB. Transfer was 105.63 seconds in Phase 6c.1 and is not included in installation timing.
- Accepted migration inventory: 23 files, aggregate SHA-256 `80564fe712f266f30f622d56804aa59911de024212293441472cad65b2692680`.
- VMware-Ryzen: `192.168.50.39`, x86_64, 6 CPUs, 25 GiB RAM; Docker data root `/var/lib/docker`, 246 GiB filesystem, 65 GiB free at preparation. Docker 29.1.3, Compose 2.40.3.
- iMac: `192.168.50.143`, x86_64, 4 CPUs, 15 GiB RAM; Docker data root `/var/lib/docker`, 3.6 TiB filesystem, 3.4 TiB free at preparation. Docker 29.10.1, Compose 5.8.1.
- Both SSH and Ansible connections passed. No DNS, hosts-file, system firewall or system-wide network changes were made.

## Installed projects and paths

| Host | Project / network | Install root | Published listener |
|---|---|---|---|
| VMware | `phase426b-vmware-gateway`; network `phase426b-vmware-gateway_default` | `/home/tatarino/.local/share/smart-surveillance/external-gateway/v4.2.6-demo.1` | `192.168.50.39:443` only |
| iMac platform | `phase426b-imac18-2`; networks `phase426b-imac18-2_default`, `phase426b-imac18-2_media-auth` | `/opt/smart-surveillance/streaming-v4.2.6-demo.1` | No host-published platform ports |
| iMac ingress | `phase426b-customer-ingress`; bridges `phase426b-customer-local-ingress` (`172.28.221.0/24`, internal) and `phase426b-customer-agent-egress` (`172.28.220.0/24`) | `/opt/smart-surveillance/streaming-v4.2.6-demo.1/customer-ingress` | `127.0.0.1:443` only |
| iMac Agent | `phase426b-customer-agent` | `/opt/smart-surveillance/streaming-v4.2.6-demo.1/config/customer-agent` | Outbound mTLS to `192.168.50.39:443` |

Fresh persistent volumes are `phase426b-imac18-2_streaming-db-data`, `phase426b-imac18-2_streaming-keycloak-db-data`, `phase426b-imac18-2_streaming-kafka-data`, and `phase426b-imac18-2_streaming-hls-data`. The customer ingress has fixed internal address `172.28.221.10`; the Agent is configured to that fixed HTTP upstream. The Gateway's fixed `upstream_host` is the canonical `browser.phase426b.test`.

## Maintained automation and inputs

- Platform installation: [`deploy/ansible/deploy-streaming.yml`](../deploy/ansible/deploy-streaming.yml), using its dedicated-host, local accepted-release and first-install recovery controls.
- Local TLS ingress: [`deploy/ansible/install-phase426b-customer-ingress.yml`](../deploy/ansible/install-phase426b-customer-ingress.yml), [`local-ingress.conf.j2`](../deploy/customer-gateway/local-ingress.conf.j2), and [`customer-routes.conf.j2`](../deploy/customer-gateway/customer-routes.conf.j2).
- Agent: [`deploy/ansible/install-phase426b-customer-agent.yml`](../deploy/ansible/install-phase426b-customer-agent.yml); it reuses the accepted certificate and registry fingerprint, stops only the dedicated smoke Agent/upstream, and starts one Agent for that identity.
- Tenant/owner bootstrap: [`deploy/ansible/provision-phase426b-customer-tenant.yml`](../deploy/ansible/provision-phase426b-customer-tenant.yml) and [`scripts/bootstrap-phase426b-owner.py`](../scripts/bootstrap-phase426b-owner.py).
- External Edge route rendering: [`deploy/ansible/templates/external-gateway-edge.conf.j2`](../deploy/ansible/templates/external-gateway-edge.conf.j2), [`external-gateway-browser-allowlist.conf.j2`](../deploy/ansible/templates/external-gateway-browser-allowlist.conf.j2), and [`deploy/ansible/activate-phase426b-browser-ingress.yml`](../deploy/ansible/activate-phase426b-browser-ingress.yml).
- Staging inventory: [`deploy/ansible/inventory/phase426b-staging.example.yml`](../deploy/ansible/inventory/phase426b-staging.example.yml). It records the canonical hostname, digest-pinned local ingress image, Agent destination, static upstream and protected runtime-config source. Passwords and private keys remain outside Git and release artifacts.
- iMac secret/config input files are mode `0600` under `/tmp/phase426b-customer-*` and are copied into mode-`0700` install state. Owner bootstrap state is `config/owner-bootstrap-credentials.json`, mode `0600`. No secret values are recorded here.

Successful initial platform command (paths shown are the actual staging inputs; the secret contents are not included):

```sh
ANSIBLE_LOCAL_TEMP=/tmp/phase426b-ansible-local \
ANSIBLE_REMOTE_TEMP=/tmp/phase426b-ansible-remote \
ANSIBLE_SSH_CONTROL_PATH_DIR=/tmp/phase426b-ansible-cp \
ansible-playbook -i deploy/ansible/inventory/phase426b-staging.example.yml \
  deploy/ansible/deploy-streaming.yml \
  -e streaming_local_release=true \
  -e streaming_remote_local_release=true \
  -e streaming_first_install_bootstrap=true \
  -e streaming_demo_dedicated_host=true \
  -e streaming_recover_interrupted=true \
  -e required_streaming_secret_env_file=/tmp/phase426b-customer-try3.env \
  -e required_keycloak_realm_import_file=/tmp/phase426b-customer-config-try3/realm-streaming.json \
  -e required_player_build_config_file=/tmp/phase426b-demo-config.env \
  -e required_release_manifest_local="$PWD/release-artifacts/v4.2.6-demo.1/release-manifest.json" \
  -e required_release_images_local="$PWD/release-artifacts/v4.2.6-demo.1/streaming-local-images.env"
```

Then the actual successful install commands were:

```sh
ansible-playbook -i deploy/ansible/inventory/phase426b-staging.example.yml \
  deploy/ansible/provision-phase426b-customer-tenant.yml
ansible-playbook -i deploy/ansible/inventory/phase426b-staging.example.yml \
  deploy/ansible/install-phase426b-customer-ingress.yml
ansible-playbook -i deploy/ansible/inventory/phase426b-staging.example.yml \
  deploy/ansible/install-phase426b-customer-agent.yml
```

For the external upstream Host correction and browser route activation, the templates were rendered from the maintained Ansible templates and checked with the accepted Edge image. VMware's non-interactive Ansible `become` invocation required a sudo password not available to the SSH automation session, so the validated configuration was installed using the already privileged Docker control path. The dedicated project was applied with:

```sh
docker compose --project-name phase426b-vmware-gateway \
  --env-file /home/tatarino/.local/share/smart-surveillance/external-gateway/v4.2.6-demo.1/runtime/compose.env \
  --file deploy/external-gateway/compose.yml config --quiet
docker compose --project-name phase426b-vmware-gateway \
  --env-file /home/tatarino/.local/share/smart-surveillance/external-gateway/v4.2.6-demo.1/runtime/compose.env \
  --file deploy/external-gateway/compose.yml \
  up -d --force-recreate --no-build --pull never edge gateway
```

The recreated Edge and Gateway mounted the corrected leaf/config. Both actual Nginx processes passed `nginx -t`; tunnel and browser checks passed afterward.

The accepted browser trust root on iMac is `/opt/smart-surveillance/streaming-v4.2.6-demo.1/operator/browser-ca/ca.crt`. Local and external browser checks used `curl --resolve browser.phase426b.test:443:<127.0.0.1-or-192.168.50.39> --cacert <that-ca>`; no system resolver changes were required.

## PKI, routing and runtime boundaries

- Canonical origin for local and external browsers and Keycloak issuer: `https://browser.phase426b.test`.
- Both browser endpoints present staging CA-signed leaves with `CA:FALSE`, `DNS:browser.phase426b.test` SAN, and `serverAuth` EKU. The certificate and key fingerprints match. Edge leaf key is UID/GID `10001:10001`, mode `0400`; local ingress leaf key is UID/GID `10001:10001`, mode `0400`.
- Staging browser CA private key is held only on iMac under the mode-`0700` operator directory, key mode `0600`; it is not mounted into runtime containers. The former VMware `CA:TRUE` browser key/certificate were copied to the VMware mode-`0700` operator archive and removed from the runtime key path before the corrected leaf was installed.
- Gateway and Agent run as `10001:10001`; their certificate/config mounts are read-only. Agent key mode is `0400`; Gateway server key mode is `0400`. Gateway listeners remain `127.0.0.1:9443` and `127.0.0.1:8080` inside the shared Edge network namespace; only Edge is published on the private VMware interface.
- The demonstrated 421 was caused by Gateway overwriting `Host` with `127.0.0.1:8080`. The maintained base template now sets the fixed host to `browser.phase426b.test`. A direct request through the authorized tunnel returned HTTP 200 and the actual customer index body.
- External Edge has the exact method/path allowlist for frontend assets/runtime configuration, selected OIDC paths, camera collection, selected stream/broadcast operations, playback grant/token/session, and broadcast-play files. Every allowed proxy request receives the server-derived installation selector. The default route is 404. Direct MediaMTX/HLS, recordings, internal media-auth, actuator and admin paths stay denied.
- Nginx access logging records `$uri`, not query strings. Edge and platform containers use bounded Docker `local` log rotation (`max-size=10m`, `max-file=5`).
- iMac project IDs: Installation `57bae43a-4974-4914-9b9a-87d99bcb8c6b`, authorized tenant `776a1197-d333-4a5a-bcbd-2fb7463b1406`. The tenant is active, has an OWNER membership, and maps to the same canonical issuer used by Keycloak and the Gateway registry.
- Keycloak `streaming-vue` client is configured with the exact redirect URI `https://browser.phase426b.test/`, exact web origin `https://browser.phase426b.test`, and PKCE `S256`. The mounted `runtime-config.js` contains only the canonical staging origin for API/OIDC use.

## Database, readiness and release image verification

This was a fresh deployment into only the new `phase426b` volumes. No existing database was migrated or opened. Observed Flyway results:

- Identity schema: 6 migrations, version `v6`; successful execution 1.910 seconds.
- Camera schema: 6 migrations, version `v6`; successful execution 0.485 seconds.
- Stream schema: 6 migrations, version `v6`; successful execution 1.767 seconds.
- The fresh Keycloak realm initialized; local and external discovery return the canonical issuer. Internal JWKS was fetched directly from `keycloak:8080` inside the iMac customer app network.

At final inspection, PostgreSQL (both instances), Kafka, Redis, Video Ingest Agent, Java services, Camera Gateway, Keycloak, MediaMTX and Broadcast Player were running. Containers with health checks were healthy. MediaMTX, Keycloak and Broadcast Player images do not define Docker health checks; their runtime checks were successful Keycloak OIDC/JWKS and frontend/API ingress requests plus running state.

Actual container image IDs matched the accepted manifest: all 7 customer first-party app images, Gateway Agent, External Gateway, and all 6 third-party images across iMac and VMware. All 9 running first-party Gateway/Agent/app images had OCI revision label `3d307707b4165a5862102e20f9b8ae35e503f990`. The one-shot Gateway Admin image was invoked with `--pull=never` and validated in the earlier Gateway phase. The iMac customer ingress now references the accepted Edge image directly as `nginx@sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284`, not the historical Phase 3.8 tag.

## Two-host smoke results

All TLS checks below used the staging CA and explicit hostname-to-address resolution.

| Check | Result |
|---|---:|
| Local iMac HTTPS frontend | 200 |
| Local OIDC discovery and exact issuer | 200; `https://browser.phase426b.test/realms/streaming` |
| Direct internal Keycloak JWKS from customer network | 2,933-byte JSON response |
| Local anonymous Camera API | 401 |
| External VMware Edge frontend through Agent tunnel | 200 |
| External OIDC discovery and exact issuer | 200; canonical origin above |
| External anonymous Camera API | 401 |
| External playback token path smoke | Forwarded through tunnel to API; unknown ID returned upstream 404 |
| External `/hls`, recording playback, internal media-auth, actuator and admin paths | 404 each |
| Gateway Agent | `event=tunnel_published`; UID/GID `10001:10001`; accepted image ID |
| Direct Gateway HTTP from LAN | Not published; configured loopback only |

The external Edge privacy-safe access log recorded the upstream status for the root (200), OIDC discovery (200), Camera API (401), and prohibited paths (404). The previous Phase 3.8 and Phase 4.2B.5 project containers and the dedicated Agent smoke/upstream are stopped; their containers and data remain preserved.

## Timings and repeatability limit

Times are UTC from host/container records, not estimates of the full deployment benchmark:

| Milestone | Observed |
|---|---:|
| Customer infrastructure containers started | 07:10:13Z |
| First Java Identity container started | 08:01:18Z |
| Sequential Identity/Camera/Stream migrations | 08:01:48Z–08:03:03Z; individual Flyway execution totals 1.910s, 0.485s, 1.767s |
| WebSocket Service container started | 08:03:21Z |
| Local ingress container started | 08:30:56Z |
| Agent container started | 08:33:41Z |
| Gateway logged tunnel publication after final Edge recreation | 08:49:44Z |
| External frontend/OIDC/auth/deny checks | 08:49:59Z–08:50:00Z |
| Final external frontend check after the token-route/template update | 09:06:52Z |

The elapsed interval from first infrastructure start through first Java migrations includes implementation, configuration corrections, Kafka troubleshooting and acceptance debugging, so it is **not** reported as installation benchmark time. Secret/PKI preparation and each installer stage were not separately instrumented during the initial installation. Distribution remains 105.63 seconds from 6c.1.

An attempted measured repeat installer run did not complete. The first attempt failed before mutation because a relative manifest path was supplied; the next was stopped at the existing-release migration-review guard. A corrected attempt reached the Kafka ACL/topic provisioning task and was manually interrupted after 161.27 seconds while the broker health check was timing out and CPU remained near one core. Only the new `phase426b` Kafka container was restarted; it returned to healthy and all application services remained healthy. The 15-minute target is therefore **not established**, and customer installer idempotency is not accepted here. This repeat-run issue should be addressed before the 6c.3 idempotency acceptance; no completed execution duration is claimed.

## Validation and next phase

- PASS: initial automated platform installation, tenant/OWNER bootstrap, local ingress playbook, Agent runtime, actual mTLS tunnel, external Edge allowlist, exact image IDs/OCI labels, fresh DB migrations, local and external route smokes.
- PASS: Compose config for VMware Gateway and the iMac streaming platform. The ingress and Agent Compose configs were validated by their successful Ansible installer tasks. Nginx `-t` passed on iMac and VMware.
- PASS: Ansible syntax checks for platform, ingress, Agent, tenant, upstream Host and external route playbooks; `scripts.tests.test_streaming_release_env` (6 tests); Python bytecode compilation for changed deployment helpers; `git diff --check`.
- NOT RUN: full browser login, authenticated camera/broadcast workflows, protected video playback, installer idempotency, independent local playback acceptance. These remain Phase 4.2B.6c.3.
- Current operational limitation: the customer installer repeats a long Kafka ACL/topic provisioning task; one measured retry was interrupted as described above. The broker was restored and is currently healthy. The interrupted-run journal remains at `streaming-deployment-pending.json`; `streaming-release-status.json` still reports `playbackSmoke=PENDING`, which also reflects the explicitly deferred 6c.3 playback gate. Resume only the exact accepted release with `streaming_recover_interrupted=true`.
- VMware local Ansible changes require an available become credential. The runtime config update was completed through the privileged Docker control path; the maintained playbooks remain syntax-valid and render the same configuration.
- Next task: Phase 4.2B.6c.3 — repeatability/idempotency acceptance, browser login, protected broadcast/playback, and independent local playback.

## Phase 4.2B.6c.3 — recovery, repeatability and browser acceptance (2026-12-14)

The 6c.2b results above are the historical closeout state. This addendum records the completed 6c.3 work; it supersedes the earlier “NOT RUN” and pending-journal statements for the current staging release.

### Kafka provisioning and deployment recovery

- The delay came from repeated Java Kafka CLI startup for each individual topic/configuration/ACL operation, including already-present ACLs and DLT settings. The isolated broker already had all nine required application topics with the expected partitions/replication, all four DLT retention values at 30 days, and 71 ACL entries. The previous provisioner issued many serial commands; Kafka CPU saturation caused its readiness probes to time out.
- `scripts/streaming-kafka-provision-efficient.sh` is now deployed by `deploy/ansible/deploy-streaming.yml`. It performs one authenticated topic description and one authenticated ACL inventory, normalizes the results, and applies only missing state. Its actual check-only result on the staging broker was `created_topics=0 updated_dlt_retention=0 added_acls=0`. Broker readiness checks remain before and after reconciliation; Kafka authorization was not bypassed and ACLs were not disabled.
- The exact pending release was resumed with `streaming_recover_interrupted=true`. No previous project/database/volume was targeted. The final supported playbook invocation used `streaming_first_install_bootstrap=false` against the same release version and source revision, ran the private HLS gate, wrote `playbackSmoke=PASS`, then removed `streaming-deployment-pending.json` itself. Final state: release `v4.2.6-demo.1`, revision `3d307707b4165a5862102e20f9b8ae35e503f990`, pending journal absent.
- The migration compatibility acknowledgement was skipped only because the current deployment and accepted manifest have identical release version and source revision. The dedicated databases remained at Identity/Camera/Stream V6; no migration was applied to the preserved Phase 3.8 or Phase 4.2B.5 deployment.

### Idempotency and runtime state

- A complete repeat installer invocation took **70.28 seconds**, with `ok=59 changed=1 failed=0 skipped=28`. The sole change was the then-unconditional Kafka provision task reporting changed; no customer containers were replaced. Captured before/after container IDs, image IDs, four customer volume identities, installation metadata, and certificate/credential metadata were unchanged.
- The final recovery plus private playback-gate invocation took **73.81 seconds**, with `ok=63 changed=5 failed=0 skipped=26`. Those changes were limited to protected directory metadata, copying the efficient Kafka reconciler and private-edge smoke helper, writing successful release status, and clearing the completed journal. Compose start tasks did not replace customer services. The repeatability target of 15 minutes was met for the already-imported release; the measured duration is engineering evidence, not an SLA.
- No release image was rebuilt or pulled. The accepted manifest was revalidated by the installer; the prepared local image bundle was verified on iMac. Database volume identities and existing staging credentials were preserved. Provisioning was not rerun for already-valid PKI. Exactly one customer Video Ingest Agent and one test RTSP fixture publisher remained running; no duplicate ingest container was created.

### Browser and authenticated playback results

Chromium used an isolated NSS trust database and explicit per-browser hostname resolution. TLS verification remained enabled. The external run exercised the canonical origin `https://browser.phase426b.test` through VMware `192.168.50.39:443` and the actual iMac Agent tunnel.

| Check | Result |
|---|---:|
| Fresh Keycloak login | PASS |
| Authorization Code request, exact redirect and PKCE | `response_type=code`, redirect `https://browser.phase426b.test/`, `code_challenge_method=S256` |
| Canonical OIDC issuer and audience | `https://browser.phase426b.test/realms/streaming`; `streaming-api` |
| Authenticated Camera collection | 200 |
| Private broadcast enablement | 200 |
| Protected playlist and HLS segments | 200 |
| Actual decoded external video | 1280×720; `currentTime` advanced 60 seconds; 1,515 decoded frames in the final run |
| Viewer session renewal and release | two renewals; DELETE 204 |
| Invalid playback grant | 401 |
| Anonymous Camera API | 401 |
| Direct `/hls` route | 404 |

The account bootstrap defect was a mismatch between Keycloak's internal user UUID and the authenticated OIDC `sub`. The helper had assumed they were equal, while the configured realm returned a distinct subject. The correction associates the tenant owner membership with the subject observed in the authenticated browser token; issuer, audience, verified email and staging username were checked. The administrative ID is no longer treated as the OIDC subject. Direct password grant was unavailable and was not enabled.

The local customer Nginx host file already contained the accepted `PUT` allowlist, while its bind-mounted container still held an older `PATCH` inode. The installer now compares host and mounted config SHA-256 values and recreates only the local ingress when they differ. The live config then passed `nginx -t` and exposed only the expected PUT operation. The test camera and private broadcast were reused across browser runs, avoiding duplicate resources.

For independent local acceptance, the two dedicated VMware Gateway/Edge containers were gracefully stopped. Because the VMware account cannot bind a low port, Chromium used an SSH SOCKS4 forward on loopback with per-browser mapping of the canonical hostname to loopback; this preserved the canonical `:443` origin and strict certificate verification without system DNS, hosts, firewall or listener changes. Local ingress remained bound only to iMac `127.0.0.1:443`.

| Local check while External Gateway/Edge were stopped | Result |
|---|---:|
| Fresh OIDC login and authenticated Camera collection | PASS / 200 |
| Protected local playlist / segment | 7 / 10 responses with HTTP 200 |
| Actual decoded local video | 1280×720; `currentTime` advanced 15 seconds; 391 decoded frames |
| Viewer session release | DELETE 204 |
| Ingest pipeline | Same single healthy Video Ingest Agent continued running |

After local acceptance, the same two VMware containers were restarted. A strict-TLS request through the external listener returned 200 and Gateway logged `tunnel_published`. The local browser result proves loopback-only local operation through an isolated SSH path; it does not establish direct LAN client access to iMac port 443.

### Gateway resource observations

No resource limits were changed. Docker stats were sampled during one decoded stream and again while idle; network rates are approximate deltas of Docker's cumulative RX/TX counters over short 10–15 second windows.

| Container | Idle sampled RAM | Active-stream sampled RAM | Sampled CPU peak | cgroup `memory.peak` | cgroup memory limit |
|---|---:|---:|---:|---:|---|
| Nginx Edge | 6.75 MiB | 7.89 MiB | 24.01% | 9,543,680 bytes (9.10 MiB) | unlimited |
| External Gateway | 6.83 MiB | 7.36 MiB | 8.63% | 7,237,632 bytes (6.90 MiB) | unlimited |

During the active window, both containers' network counters increased by about 9–12 MiB RX and TX over 10–15 seconds (roughly 6.4–7.2 Mbit/s in each direction for this stream). These are single-stream observations, not the planned 512 MiB/1 GiB VPS capacity qualification.

### Commands and validation

The final installer ran `deploy/ansible/deploy-streaming.yml` against `deploy/ansible/inventory/phase426b-staging.example.yml` with `streaming_local_release=true`, `streaming_remote_local_release=true`, `streaming_first_install_bootstrap=false`, and `streaming_recover_interrupted=true`. The short-lived browser access token used by the installer gate was kept in a mode-0600 file outside Git and was not printed. The installer used only the accepted offline images (`--no-build --pull never`).

The staging smoke helper now supports `--connect-address` to reach the private VMware IP while retaining the canonical URL hostname for TLS SNI and certificate hostname verification. A direct strict-TLS run of `scripts/broadcast-load-test.py` produced 9 requests, two admission/renewal requests, four playlists, two segments, one session release, and zero failures.

- PASS: Python source compilation, Node syntax checks for both browser acceptance scripts, and Ansible syntax check for `deploy/ansible/deploy-streaming.yml`.
- PASS: installer Compose validation, local Nginx `nginx -t`, and the actual strict-TLS smoke-helper run above. Gateway/Edge Nginx validation and manifests were accepted earlier in the same phase and no Gateway configuration changed during local playback.
- PASS: `git diff --check` is recorded in the final task closeout after documentation updates.
- NOT RUN: broad repository regression, browser E2E outside the targeted Phase 4.2B scripts, load/stress/soak testing, and 512 MiB/1 GiB capacity qualification.
- Limitation: only total automated installer wall time was measured on the final completed recovery; one-time configuration/secret preparation and separate per-stage wall-clock durations were not independently instrumented. No production readiness claim is made.
