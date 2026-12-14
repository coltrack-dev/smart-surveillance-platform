# Phase 4.2B.6c.2a — External Gateway installer and PKI provisioning

**Gateway installation: PASS. Packaged Agent mTLS/WSS tunnel: PASS after the TLS correction below.** The accepted release was not rebuilt or pulled. This phase installed only the isolated External Gateway/Edge project on VMware and ran the dedicated Agent smoke on iMac; it did not install the customer streaming platform or create/migrate any database.

## Release provenance and hosts

- Release: `v4.2.6-demo.1`; source checkpoint `3d307707b4165a5862102e20f9b8ae35e503f990`.
- Durable metadata: `release-artifacts/v4.2.6-demo.1/`; accepted manifest SHA-256 `4843cb4598290d4ec1cfdff891c55771ffbe1c952565446b15f303beaf8f312b`.
- Distribution bundle: `release-artifacts/distribution/v4.2.6-demo.1-unified/`, 1,698,932,404 bytes. Transfer time from 6c.1: 105.63 seconds, reported separately.
- VMware resources: x86_64, 6 CPUs, 25 GiB RAM, `/var/lib/docker` on a 246 GiB filesystem. Docker Engine 29.1.3, Compose 2.40.3, root `/var/lib/docker`. Preflight reported 65 GiB available before bundle export.
- iMac resources: x86_64, 4 CPUs, 15 GiB RAM, `/var/lib/docker` on a 3.6 TiB filesystem. Docker Engine 29.10.1, Compose 5.8.1, root `/var/lib/docker`. Preflight reported 3.4 TiB available before release transfer/import.
- Existing `phase425a1`, `phase38c-imac18-2` and `phase38f2-source-publisher` containers remain stopped and preserved. No old network, volume, image, database, or container was removed or modified.

## Maintained automation and commands

- VMware installer: `deploy/ansible/install-external-gateway.yml`.
- Staging inventory inputs: `deploy/ansible/inventory/phase426b-staging.example.yml`, with the tenant UUID supplied from a protected extra-vars file outside Git.
- Gateway base and Edge templates: `deploy/ansible/templates/external-gateway-base.conf.j2` and `external-gateway-edge.conf.j2`.
- Agent CSR/certificate and isolated tunnel smoke workflow: `deploy/ansible/provision-external-gateway-smoke-agent.yml`.
- Isolated test upstream template: `deploy/ansible/templates/external-gateway-smoke-upstream.conf.j2`.
- Installation command (the protected extra-vars file is intentionally not stored in the repository):

  ```sh
  ANSIBLE_LOCAL_TEMP=/tmp/phase426b-ansible-local \
  ANSIBLE_REMOTE_TEMP=/tmp/phase426b-ansible-remote \
  ANSIBLE_SSH_CONTROL_PATH_DIR=/tmp/phase426b-ansible-cp \
  ansible-playbook -i deploy/ansible/inventory/phase426b-staging.example.yml \
    deploy/ansible/install-external-gateway.yml --limit vmware-staging \
    -e @/protected/path/phase426b-gateway-extra-vars.yml
  ```

- Customer platform installation remains the next phase; it was not run here.

## Installed configuration and runtime evidence

- Dedicated Compose project: `phase426b-vmware-gateway`; network `phase426b-vmware-gateway_default`. Install root: `/home/tatarino/.local/share/smart-surveillance/external-gateway/v4.2.6-demo.1`.
- The only published port is `192.168.50.39:443 -> Edge container 8443/tcp`. Edge and Gateway run in the shared container network namespace. Gateway listeners are `127.0.0.1:9443` (Agent mTLS) and `127.0.0.1:8080` (private HTTP); Gateway has no published host ports.
- iMac TCP connection to `192.168.50.39:443` succeeded. Nginx served the default-deny browser route as HTTP 404 over TLS. The system trust store correctly rejected the self-signed staging browser certificate (verification code 18); a second probe using that explicit certificate as the staging trust input returned `ssl_verify_result=0`, HTTP 404. No DNS/hosts/firewall change was made. Explicit `curl --resolve` was used for the browser hostname.
- Host port 8080 is owned by an existing Java process and returns its own 404. Docker inspection confirms phase426b does not publish 8080; that host process was not changed. Gateway HTTP remains configured on loopback within its container namespace.
- Both installed services run with Docker `Config.User=10001:10001`; host-observed `docker top` showed the Nginx and Gateway processes at UID/GID `10001:10001`. The smoke Agent process also ran at UID/GID `10001:10001` before the tunnel check was stopped. Gateway and browser private keys are `10001:10001`, mode `0400`; the Agent private key is `10001:10001`, mode `0400`. Runtime config is `1000:10001`, mode `0640`; certificate/config mounts are read-only. No world-readable private key was found.
- The Gateway process started with one registered installation after its Agent certificate was issued. `gateway-admin` maintains the registration/fingerprint authorization; the CA private key remains under the protected operator directory and is not mounted into runtime containers.
- Nginx `-t` passed using the accepted digest-pinned Nginx image. Access formats use `$uri` rather than query-bearing `$request_uri`; Nginx and Gateway use Docker `local` logging with `max-size=10m`, `max-file=5`.
- Accepted runtime image IDs: Edge `sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284`; Gateway `sha256:61ac1578b1f3c037f715c99ee479e407675eb5f015f4905684b5c201fdd13428`; Gateway Admin `sha256:e3277f539211fb7570c9fb6fbd196fc827ae1cc386eb9d4892ce081427757e72`; Agent `sha256:70c22f9e5e98e2c9947d603b2792bc9ced12b266470ced24f4f4724b72ff1a58`. Ansible compared used first-party image IDs against the accepted manifest. First-party image revision label is the accepted checkpoint.
- The installer was executed twice successfully. The repeat took 59.73 seconds (`WALL_SECONDS`); before/after comparison found identical Edge/Gateway container IDs, image IDs and running states, and identical installation/tenant ID and CA/Gateway/browser key metadata. The repeat did not rotate credentials or replace containers.

## PKI and tunnel result

The maintained workflow created a dedicated Agent CA, persisted installation/tenant registration once, rendered Gateway registry configuration through `gateway-admin`, and generated separate staging Gateway and browser TLS credentials once. It refuses partial TLS state rather than silently replacing keys. A separate provisioning playbook generated the Agent private key and CSR on iMac, transferred only the public CSR to VMware, signed it with `gateway-admin`, added the fingerprint to the registry, and returned only public certificates to iMac. The client key stayed on iMac with owner `10001:10001`, mode `0400`.

The operator-controlled TLS rotation procedure is recorded in [`STAGING_TLS_ROTATION.md`](external-gateway/STAGING_TLS_ROTATION.md); it is separate from normal idempotent provisioning and was not invoked.

### Initial failure and demonstrated cause

The first packaged Agent attempt failed TLS while OpenSSL mTLS succeeded. Gateway logged `received fatal alert: CertificateUnknown`, which identifies the Agent as the peer rejecting the Gateway server certificate. This was a received TLS alert, not a local Gateway certificate-verification error.

The active Gateway certificate was self-signed and marked `Basic Constraints: CA:TRUE`, while it was sent as the TLS server end-entity certificate. OpenSSL accepted this certificate in the original probe, but the packaged Rustls Agent rejects a CA certificate used as an end entity (`CaUsedAsEndEntity`). The certificate SAN and requested hostname were otherwise `agent.phase426b.test`; SNI and Edge routing reached the intended Gateway.

An initial correction run also exposed an installer permissions defect: `gateway-server-cert.ext` was rendered as `1000:1000`, mode `0640`, so the UID/GID `10001:10001` signing process could not read it. The maintained template now sets owner `1000`, group `10001`, mode `0640`. The smoke verifier was also corrected to inspect both stdout and stderr because Docker writes `docker logs` output to stderr.

### Correction and current runtime acceptance

The fix preserved the existing Gateway private key, Agent CA, Agent certificate/key, and registry fingerprint authorization. The prior public Gateway certificate is retained at the operator state path `operator/gateway-tls-ca/previous-gateway.crt`. The installer provisioned one dedicated Gateway TLS root CA in the protected operator directory, signed a new Gateway leaf from a CSR made with the existing server key, and installed only the public CA and corrected leaf. The Agent now trusts that specific Gateway TLS root; the Agent mTLS CA trust and authorized client fingerprint did not change. No release image or manifest was changed.

The corrected server leaf verifies against the dedicated TLS CA with hostname verification, has SAN `DNS:agent.phase426b.test`, `CA:FALSE`, and EKU `serverAuth`. The Agent certificate verifies against the existing Agent CA and has EKU `clientAuth`. Its fingerprint remained present in the active Gateway registry configuration; the Gateway accepted this mTLS identity and published its tunnel. SHA-256 digests of the public keys derived from each certificate and its corresponding private key match. Certificate validity periods are Dec 14, 2026–Dec 9, 2027. No private-key contents were displayed.

An equivalent fail-closed OpenSSL probe from iMac succeeded against `192.168.50.39:443` using `-servername agent.phase426b.test`, `-verify_hostname agent.phase426b.test`, `-verify_return_error`, the dedicated Gateway CA, and the Agent client certificate/key: TLS 1.3, `Verification: OK`, `Verified peername: agent.phase426b.test`. `-ignore_unexpected_eof` was used only to accept closure after the standalone TLS probe; certificate verification remained mandatory.

The accepted packaged Agent is running on iMac as UID/GID `10001:10001`; its root filesystem is read-only and both `/run/certs` and `/run/config/agent.conf` are read-only mounts. The Agent private key is owned by `10001:10001`, mode `0400`; public certificates are `1000:10001`, mode `0644`. Gateway is running on VMware as UID/GID `10001:10001` with read-only runtime mounts; its server private key is `10001:10001`, mode `0400`, and the separate TLS CA key is `10001:10001`, mode `0600`, outside the runtime mounts. `docker top` confirmed both service processes run as `10001:10001`.

Gateway logged `event=tunnel_published` for the iMac Agent. The smoke playbook then sent `GET /health` through the private Gateway HTTP listener and authenticated tunnel to the isolated loopback upstream; assertions passed for HTTP `200 OK` and response body `phase426b-agent-tunnel-ok`. The Agent and isolated upstream remain running. The Agent container uses the accepted image ID `sha256:70c22f9e5e98e2c9947d603b2792bc9ced12b266470ced24f4f4724b72ff1a58`.

Network verification found the only host-published project port is `192.168.50.39:443` to Edge `8443/tcp`; Edge and Gateway share the project network namespace. Gateway listeners remain `127.0.0.1:9443` and `127.0.0.1:8080`, and iMac cannot connect directly to VMware host port `9443`. The project does not publish Gateway HTTP. VMware host port `8080` is occupied by the previously observed unrelated Java process; it was not changed. Browser application routes remain default-deny.

The Gateway installer was rerun after correction and finished with `changed=0`, `failed=0`; CA, CSR, leaf, and installation credentials were not regenerated, the Gateway container was not replaced or restarted, and the running Agent tunnel stayed intact. A second smoke playbook run also finished with `changed=0`, `failed=0`. The earlier failed smoke attempt and initial TLS alerts above are retained as historical evidence; later successful `tunnel_published` and HTTP assertions are the current acceptance result.

## Timings

| Operation | Result |
|---|---:|
| Successful initial Ansible Gateway provisioning and readiness | 55.60 s |
| Repeat installer and idempotency verification | 59.73 s; final validation rerun 56.53 s |
| Initial separate Agent certificate/tunnel smoke workflow | 92.24 s, bounded check failed before the corrected certificate was installed |
| Corrected Agent tunnel smoke workflow | PASS; Gateway published tunnel and tunneled HTTP assertions returned 200/body match |
| Corrected Gateway installer idempotency rerun | PASS; `changed=0`, `failed=0`, no credential rotation or Gateway restart |
| Release distribution from Phase 6c.1 | 105.63 s, reported separately |
| Customer infrastructure, database migrations, application startup | NOT RUN |

The 15-minute target was met for the Gateway-only installer execution. It is not a two-host platform installation SLA.

## Validation and remaining work

- PASS: Ansible Gateway installer syntax and runtime execution; exact local image ID checks; Compose render; Nginx `-t`; UID/GID and private-key permission checks; private Edge TCP reachability from iMac; container logging configuration; idempotent second Gateway installer run; `git diff --check`.
- PASS: Agent/Registry PKI issuance and Gateway registry export; fail-closed OpenSSL hostname-verified mTLS; packaged Agent WSS tunnel publication; actual tunneled HTTP 200/body; key/certificate correspondence; UID/GID and restrictive permissions; private port boundary; repeat provisioning idempotency.
- PASS: Updated Ansible syntax checks, installer Compose validation, accepted-image Nginx `-t`, and `git diff --check` (final validation recorded with this correction).
- No standalone unit test suite for these Ansible playbooks was present. The targeted runtime acceptance exercised provisioning idempotency, real cross-host TLS/WSS, and the tunneled HTTP path.
- NOT RUN: customer platform or ingress installation, database migrations, OIDC/API/HLS browser acceptance, login, protected playback, installer idempotency for the customer platform.
- Next task: implement the customer platform installer and protected ingress rendering. Keep browser routes default-deny until the accepted protected allowlist is installed.
