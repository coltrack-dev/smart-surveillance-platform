# Phase 4.3 — First Public External Gateway Deployment

**Execution status as of 2026-12-15: public Gateway startup and the smoke tunnel's HTTP forwarding are verified; customer browser integration is pending.** Later execution records below supersede the earlier readiness notes. The public Gateway and Edge are running with public TLS/SNI and native Agent mTLS; the smoke Agent forwarded an actual HTTP request through its authenticated tunnel with HTTP 200. No customer Agent identity has been provisioned and the surveillance platform has not yet been redirected. Current read-only inspection found the existing customer ingress in a restart loop because its Nginx configuration cannot resolve `keycloak:8080`; the existing Keycloak container is stopped. The dedicated configuration-only path below is explicitly pinned to the existing `.1` release/revision, preserves prior configuration and credentials, and never invokes the normal application release transition or backup classifier.

## Risk acceptance

Ubuntu 25.04 is unsupported. The operator explicitly accepts it as a temporary risk for restricted technical validation while deferring the OS upgrade. This acceptance does not establish production security readiness. No production-readiness or 10-camera/10–20-viewer capacity claim is made.

## Read-only preflight and DNS

- **PASS — DNS:** all four delegated Beget nameservers (`ns1.beget.com`, `ns2.beget.com`, `ns1.beget.pro`, `ns2.beget.pro`) and public resolvers Google `8.8.8.8` and Cloudflare `1.1.1.1` returned `159.223.220.151` for both `video.tatarinovlabs.com` and `gateway.tatarinovlabs.com`. Authoritative TTL was 300 seconds.
- **PASS — SSH and non-privileged host inventory:** SSH as `tatarino` succeeded. The VPS reports Ubuntu 25.04, kernel `6.14.0-37-generic`, x86_64, Docker Engine `27.5.1`, Compose `2.37.1`, 457 MiB visible RAM with 249 MiB available initially, 1 GiB swap, and 2.6 GiB free disk initially. Local Docker Engine was rechecked at `29.1.3`.
- **PASS — baseline LetCode site:** from the VPS, `https://letcode.ru/` returned HTTP 200 with TLS verification result 0; `http://letcode.ru/` returned 301. Nginx currently owns public ports 80 and 443.
- **PASS — Docker state preservation:** no containers were present. The single pre-existing Docker volume `3754b41e7acfbf15d876b9a0be884a2d1240d53d6ea3c854953b80005fd212c6` remains present. No volume was read, removed or changed.
- **NOT VERIFIED — privileged host state:** the SSH user cannot read the LetCode certificate private-key path or Certbot lock, and cannot inspect UFW. Its unprivileged `nginx -t` failed because `/etc/letsencrypt/live/letcode.ru/fullchain.pem` is root-only. This is not an Nginx configuration failure result. `deploy/ansible/preflight-phase43-public-gateway.yml` is syntax-valid and gathers Nginx/module, Certbot, firewall, socket, memory, disk, Docker/Compose and container state in one root-only invocation. It remains unexecuted because the agent environment cannot securely enter the interactive become password; no password was requested in chat or stored.

## Release artifact and image transfer

- **PASS — candidate artifact checksums:** `v4.2.6-demo.1` manifest release version, source `3d307707b4165a5862102e20f9b8ae35e503f990`, and `linux/amd64` platform were checked. Both entries in the release's original `SHA256SUMS` passed locally and on the VPS.
- **PASS — source image availability:** local Docker 29.1.3 inspected the exact manifest IDs for External Gateway (`61ac1578…`), Gateway Admin (`e3277f53…`) and pinned Nginx (`30f1c0d7…`), all `linux/amd64`.
- **PASS — transfer integrity:** the 54 MiB three-image Docker bundle was transferred to `/tmp/phase43-v426-demo1/` and its archive checksum verified remotely: `66375118005c0491299b6d2ee6df015b359efb5ff4f74e20387acc110b000412`. The archive was readable and contained only External Gateway, Gateway Admin and Nginx images. No platform service images were transferred or loaded.
- **PASS — image import:** the three images loaded without starting containers. Available VPS disk afterward was 2.5 GiB; available RAM was 241 MiB. The imported image root filesystem layer IDs exactly match the source images.
- **PASS — root cause of image-ID mismatch:** local Docker 29.1.3 uses the containerd/OCI image store and reports the outer OCI index digest as `.Id`: `61ac1578…`, `e3277f53…`, `30f1c0d7…`. VPS Docker 27.5.1 uses `overlay2` and reports the selected `linux/amd64` config blob digest: `1d4e365e…`, `ce8a0202…`, `c318e336…`. These are two different digest types connected by the OCI descriptor chain; this is not archive conversion corruption or image substitution. The OCI archive’s descriptor and blob hashes, selected platform manifest, config digest, compressed layer digests, uncompressed RootFS DiffIDs, OS/architecture, complete runtime config, image labels and release revision are verified. The original archive SHA-256 and release `SHA256SUMS` remain enforced.
- **PASS — portable image identity verifier:** `scripts/verify-portable-image-identity.py` passed against the original local archive and local Docker 29 images, and against the transferred archive and loaded VPS Docker 27 images. The verifier accepts only the release-bound OCI index digest or its cryptographically referenced config digest, then compares OS/architecture, all RootFS DiffIDs and each runtime config field. It does not trust tags or filesystem layers by themselves and does not change release metadata.
- **PASS — focused verifier regressions:** `python3 scripts/tests/test_portable_image_identity.py` passed 10/10, covering OCI-index versus config IDs, configuration mismatch, unexpected image ID/substitution, wrong architecture, altered layer, altered config blob, RootFS mismatch, checksum mismatch, archive reference substitution and legacy Docker archive verification.

## Deployment compatibility findings

- `deploy/ansible/inventory/phase43-public-gateway.yml` selects `127.0.0.1:8443`, public DNS names and a separate Compose project; the established VMware inventory retains its previous private values.
- `deploy/external-gateway/compose.yml` accepts a configurable host port and bounded per-container CPU/memory limits. The public profile retains existing local log rotation.
- Public browser TLS is planned to terminate at External Edge using a protected copy of Certbot `fullchain.pem`/`privkey.pem`; Gateway Agent TLS remains SNI-passthrough to the Rustls mTLS listener. Host Nginx must route SNI for `video.tatarinovlabs.com` and `gateway.tatarinovlabs.com` to `127.0.0.1:8443`, while preserving LetCode HTTPS through an independent loopback listener. This requires confirming the installed Nginx stream module and current host config before any host edit.
- `deploy/ansible/install-phase426b-customer-agent.yml` now accepts profile-specific names, address and project values and omits VMware-only `extra_hosts` for public DNS. The public Agent still requires a fresh CSR/key on the local platform and a certificate issued by the VPS Gateway's Agent CA; the existing VMware Agent certificate cannot authenticate to a new Gateway CA.
- Local customer ingress currently allowlists only its private staging hostname, and the OIDC issuer/runtime origin is still private. Changing this live customer configuration is blocked by the already-recorded Phase 4.2B.6d backup admission (`uncertain`, `backupRequired: true`; no encrypted off-host destination or existing GPG recipient). This gate was not bypassed.

These are blockers in the checked-in deployment automation and host topology. No public service was started, no TLS or firewall changes were made, and no Agent certificate or Gateway private CA material was exposed.

## Results and remaining work

- **PASS:** DNS verification; LetCode HTTPS baseline; local and remote release checksums; bounded image transfer/import; portable full image identity verification; 10 focused negative/positive tests; Compose static config; Ansible syntax checks for public Gateway, VMware Gateway, customer Agent and privileged preflight playbooks.
- **BLOCKED:** root-only host preflight and Nginx stream configuration/certificate provisioning require interactive operator become authentication. Public browser/OIDC and video ingress additionally require the local customer backup gate and public-host allowlist/OIDC update.
- **NOT RUN:** Nginx changes/reload; public certificate issuance; Gateway lifecycle installer or container startup; public Agent certificate issuance/reconnection; invalid Agent credential rejection; browser login/API/playback; one-camera/one-viewer acceptance; resource consumption after startup; capacity qualification; broad regression.
- No test suite was run. No Rust application was compiled on the VPS. No database, Kafka, Keycloak, MediaMTX or full surveillance platform was deployed.

**Historical disposition (superseded by Phase 4.3C–E below):** the release identity mismatch was resolved without a new release candidate or weakened provenance. At that point public deployment had not run and local integration was held at the then-current backup gate. The operator later authorized a narrowly scoped `.1` configuration-only demonstration path; this does not waive backup admission for upgrades or data-changing operations.

## Phase 4.3E — configuration-only customer integration path (2026-12-15)

- **PASS — smoke HTTP forwarding:** a read-only request routed through the authenticated public smoke tunnel returned HTTP 200 and the expected controlled upstream body. Smoke provisioning, certificate issuance, and Gateway restart were not repeated for this check.
- **PASS — config-only safety evidence:** iMac release status reports `v4.2.6-demo.1`, source revision `3d307707b4165a5862102e20f9b8ae35e503f990`; prior read-only verification recorded successful Flyway histories for Camera 0–6, Identity 1–6, and Stream 0–6. The proposed playbooks do not deploy app images, run migrations, or modify database/volume data. The regular backup admission classifier remains unchanged and is not invoked or falsified.
- **IMPLEMENTED, NOT RUN — public customer profile:** provision a separate Agent identity into `gateway-agent-public/v4.2.6-demo.1`, preserve private key on iMac, set public OIDC origin and exact Keycloak client redirect/origin, repair the local ingress by reconciling only its existing container, route the Edge browser hostname to installation `57bae43a-4974-4914-9b9a-87d99bcb8c6b`, then start the customer Agent. Existing VMware Agent credentials and smoke credentials remain in separate paths.
- **Current blocker from read-only inspection:** the pre-existing customer-ingress container is restarting with `host not found in upstream "keycloak:8080"`; the existing Keycloak container is exited with status 127. No action in this checkpoint caused that state. Starting the same installed Keycloak image and reconciling only existing OIDC-dependent services is included in the scoped playbook; no image build/pull is enabled.
- **PASS — static validation:** Ansible syntax checks passed for the ingress, Agent, OIDC, Edge-route, and orchestration playbooks; `git diff --check` passed. No local configuration, credentials, containers, databases, volumes, or public VPS runtime were changed by this checkpoint.
- **NOT RUN:** new customer certificate issuance, customer tunnel, public frontend/login/API, actual camera HLS playback, or final end-to-end release acceptance. The smoke checkpoint is closed only for its verified HTTP forwarding and resource measurement evidence.

Run the single configuration-only orchestration after the operator reviews this exact scope. It prompts interactively for become credentials and contains no password:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local \
ANSIBLE_SSH_CONTROL_PATH_DIR=/tmp/phase43-ansible-cp \
ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --become --ask-become-pass \
  deploy/ansible/deploy-phase43-public-customer-demo.yml
```

After it succeeds, run browser PKCE login, authenticated `GET /api/v1/cameras`, and one real camera playback check through `https://video.tatarinovlabs.com`. Do not mark full acceptance until all three succeed.

The browser check requires an existing protected mode-0600 owner credential file. Read-only checks found no file at the standard controller or iMac paths. Provide only its path to the test runner; do not copy its contents into chat or logs.

```bash
PHASE426B_BROWSER_ORIGIN=https://video.tatarinovlabs.com \
PHASE426B_REQUIRE_EXISTING_FIXTURE=true \
PHASE426B_OWNER_CREDENTIAL_FILE=/path/to/existing-mode-0600-owner-credentials.json \
node frontend/tests/phase426b-two-host-browser-acceptance.mjs
```

Operator preflight command (interactive password prompt only; never put the password in a file or chat):

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --become --ask-become-pass \
  deploy/ansible/preflight-phase43-public-gateway.yml
```

Once the operator has reviewed preflight output, preserved the Nginx configuration, installed/validated SNI routing and obtained the browser certificate, initial Gateway startup can be run as an explicitly incomplete stage:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --become --ask-become-pass \
  -e required_gateway_defer_end_to_end_acceptance=true \
  deploy/ansible/install-external-gateway.yml
```

This stage retains archive/image/configuration checks and verifies that both containers run with the required UID and the listener is present. It skips only the end-to-end HTTP acceptance and release commit/adoption. Re-run the same playbook without the defer variable after the authenticated Agent tunnel and public upstream path are verified; that final run must pass its strict-TLS HTTP 200 gate before the release can be accepted.

The existing local-platform backup admission requires these non-secret inputs before any ingress/OIDC change: an already mounted encrypted destination path whose directory mode is `0700`; an existing GPG public recipient key available to the iMac Ansible execution user's keyring plus its exact fingerprint; and `streaming_backup_extra_environment` mapping the protected local backup file inputs. The playbook passes them through `streaming_backup_destination`, `streaming_backup_gpg_recipient` and `streaming_backup_extra_environment`. The `BACKUP_LOCAL_MODE=true` backup helper validates the env file and local images, writes PostgreSQL dumps plus Kafka metadata, and encrypts before deployment changes. It does not capture Kafka records/offsets or database/HLS volume contents; those require a separate quiesced encrypted cold snapshot if those recovery scopes are required.

The existing Agent provisioning workflow is parameterized for the public Gateway. After the Gateway startup stage, issue the Agent identity without starting the separate smoke Agent:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  -e required_customer_agent_inventory_host=imac-staging \
  -e required_gateway_inventory_host=public-gateway \
  -e required_gateway_smoke_verify_inventory_host=phase43-no-smoke-fixture \
  -e required_gateway_provision_only=true \
  deploy/ansible/provision-external-gateway-smoke-agent.yml
```

This preserves the key on iMac, transfers only the CSR to the VPS, signs and authorizes it using the public Gateway's Agent CA, then returns public certificate material and the Gateway TLS CA to the dedicated Agent credential directory. The existing production Agent is switched only by `install-phase426b-customer-agent.yml` after its platform backup and ingress gates are ready.

## Phase 4.3C execution update

The stage commands above and the public Agent identity workflow pass Ansible syntax checks alongside the existing VMware paths. Public ingress templates also render the explicit internal/public hostname allowlist and public same-origin OIDC config. These checks validate configuration preparation only; the customer Agent, ingress, Keycloak, and media services have not been changed.

The backup prerequisite was rechecked read-only over Ansible SSH to `imac-staging`: the only persistent filesystem in the relevant local/network filesystem set was `/dev/sdb2` mounted at `/`, and the operator user's GPG keyring contains no public recipient key. Therefore the encrypted backup was not attempted. To proceed, provide an already mounted protected off-host backup destination path (mode `0700`), an already available GPG recipient public key import/keyring and its fingerprint, and protected file paths for `streaming_backup_extra_environment` (`*_FILE` values). Do not send password values or private keys.

The operator reports the privileged preflight completed with `ok=20 changed=0 unreachable=0 failed=0 skipped=0` and all assertions passed. At that checkpoint, host Nginx routing, Certbot issuance, Gateway startup, Agent certificate issuance, backup, local OIDC transition, login, and playback remained **NOT RUN**. No deployment acceptance was claimed. The full saved observations and the resulting startup stage are recorded in Phase 4.3C.1 below.

## Phase 4.3C.1 — Public Gateway startup stage (2026-12-15)

The complete operator preflight is now available at `artifacts/phase43/public-gateway-preflight.log`; it supersedes the prior note above that the output was unavailable. Its recorded results are `ok=20 changed=0 unreachable=0 failed=0 skipped=0`, with all assertions passed. The VPS has Docker 27.5.1/Compose 2.37.1, Nginx 1.26.3 with dynamic stream and `ssl_preread` build support, 2,629,251,072 bytes free disk, 260,603,904 bytes available RAM, 161,587,200 bytes swap in use, and no running containers. Public listeners are SSH 22, Nginx 80/443 and SMTP 25; UFW allows inbound 22/80/443 and has default deny. The only installed certificate lineage is `letcode.ru`/`www.letcode.ru`, valid through 2027-02-14. The active Nginx configuration includes `/etc/nginx/modules-enabled/*.conf` but contains no active `load_module` directive. Existing LetCode certificate paths and its single `listen 443 ssl;` directive were confirmed.

`deploy/ansible/deploy-phase43-public-gateway.yml` now performs the ordered startup operation: verify both DNS names against `159.223.220.151`; back up Nginx configuration; add an isolated HTTP-01 challenge host; load the existing dynamic stream module; reuse the Certbot account to issue the browser certificate; run the existing Gateway installer with `required_gateway_defer_end_to_end_acceptance=true`; then route public TLS by SNI. The `video` route reaches External Edge for browser TLS termination, the `gateway` route passes TLS through to native Rustls mTLS, and LetCode retains its existing certificate and HTTP server while its TLS listener moves to loopback `127.0.0.1:9445`. UFW permits inbound 22/80/443; the preflight also observed an SMTP listener on port 25 without an allow rule. The Gateway Edge bind stays loopback on 8443. The playbook verifies LetCode HTTPS/redirect behavior, browser certificate trust, rejection of a tunnel handshake without an Agent certificate, running container state and resource counters. It does not claim end-to-end release acceptance.

The existing installer now transfers the reviewed Compose definition to the VPS runtime directory before invoking remote Compose. This corrects its prior use of a controller-only `playbook_dir` path. No release artifact, image, existing Docker volume, or local surveillance service was changed by this phase. The saved preflight log remains untracked and must not be committed.

**Execution status:** both Ansible playbooks pass `--syntax-check`, and `git diff --check` passes. The deployment playbook has not yet been run because its privileged tasks require the operator's interactive become password, which must not be sent in chat. No Nginx file has been changed, no certificate issued, and no Gateway container started by this execution. Run this one command from the repository root; it prompts locally for the become password and limits execution to the public VPS:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --limit public-gateway \
  --become --ask-become-pass \
  -e required_gateway_defer_end_to_end_acceptance=true \
  deploy/ansible/deploy-phase43-public-gateway.yml
```

## Phase 4.3C.6 — TLS 1.3 mTLS probe correction (2026-12-15)

The newest deployment log `artifacts/phase43/public-gateway-deployment-20261215-165727.log` reached and applied the SNI cutover before failing at `Require native Gateway mTLS to reject a connection with no Agent certificate`. The play recap was `ok=151 changed=11 unreachable=0 failed=1 skipped=50`. The deployment log's prior SNI tasks passed: `nginx -t`, Nginx reload, original LetCode HTTPS and redirect checks, public browser certificate check, and tunnel SNI verification against the Gateway TLS CA.

The probe used host OpenSSL 3.4.1 and `s_client -brief` with stdin already at EOF; it did not send application data after the TLS 1.3 handshake. Reproduction with that exact handshake-only form returned exit 0, stdout reported `Protocol version: TLSv1.3`, the Gateway certificate/hostname verified, and stderr was empty. That result is not evidence that a client without a certificate was accepted by the Gateway application or evidence of mTLS rejection: TLS 1.3 had not been prompted to deliver the delayed alert before the client closed.

The same probe with a harmless HTTP request after the handshake returned exit 1 only after successful Gateway certificate/hostname verification, and stderr contained `tlsv13 alert certificate required` (TLS alert 116). The explicit native Gateway listener is configured through `WebPkiClientVerifier::build()`, which requires a client certificate. A self-signed `clientAuth` certificate was rejected with `tlsv1 alert unknown ca` (alert 48). A temporary `clientAuth` certificate signed by the Gateway Agent CA verified for `sslclient` and completed a TLS 1.3 handshake with the verified Gateway server. That temporary key/certificate existed only in a bounded tmpfs container; its fingerprint was not added to the registry, and Gateway correctly rejected the subsequent application authorization as `AgentNotAuthorized`.

The existing authorized smoke Agent certificate and key are present on `imac-staging`, but the smoke container is stopped and a read-only TCP probe from that host to public Gateway port 443 timed out. The existing private key was not read, copied or exposed. The live registered Agent tunnel and end-to-end customer path therefore remain unverified.

The Ansible probe now sends an HTTP request after TLS setup and pins this negative control to TLS 1.3. It passes the captured stdout/stderr/return code to `scripts/phase43/verify_mtls_probe.py`. The validator requires a nonzero result, successful Gateway server verification, and an explicit `certificate_required` TLS alert (recognized as OpenSSL's alert text, alert 116, or TLS message-callback description). It explicitly rejects timeout, refused, EOF/reset, unrelated TLS alerts and server certificate/hostname failures. It never treats arbitrary nonzero exit status as an mTLS pass. `scripts/tests/test_phase43_mtls_probe.py` covers these positive and negative cases; all 11 tests passed. The public playbook syntax check and `git diff --check` passed.

Current read-only public checks: `letcode.ru` returns HTTPS 200 with the original valid certificate; `video.tatarinovlabs.com` presents its valid Let's Encrypt certificate and returns HTTP 404; `gateway.tatarinovlabs.com` presents its private-CA Gateway TLS certificate. Gateway and Edge containers are running with zero restarts; Docker Compose does not define a container healthcheck. The only host-published Gateway port is loopback `127.0.0.1:8443`; internal shared-network listeners are Edge 8443, Gateway mTLS 9443, browser HTTPS 9444, and Gateway HTTP 8080. Latest resource snapshot: Gateway 1.574 MiB / 192 MiB, Edge 1.629 MiB / 64 MiB, each 0% CPU; host 240 MiB available RAM, 173 MiB of 1 GiB swap used, and 2.5 GiB free disk.

No rollback is indicated: the SNI cutover is active, LetCode remains healthy, and missing/untrusted client certificates are rejected by the native Gateway TLS listener. Rolling back would remove the verified public SNI routing without correcting the test probe. Deployment remains incomplete because an authorized Agent has not connected, and browser/API/playback acceptance has not run. No full deployment was automatically rerun.

Startup and end-to-end acceptance remain separate. Until this invocation succeeds, startup, public TLS, mTLS rejection, post-start resource use and LetCode post-cutover behavior are **NOT RUN**. Agent connectivity, browser login, API authorization, camera playback and backup admission remain out of scope for this startup stage.

## Phase 4.3C.7 — startup checkpoint verification (2026-12-15)

The newest execution log is `artifacts/phase43/public-gateway-deployment-20261215-173541.log`. It ended `ok=32 changed=0 unreachable=0 failed=1 skipped=7` at `Verify the exact LetCode certificate and HTTPS listener remain present`. The SNI cutover had already moved the LetCode TLS listener to `127.0.0.1:9445`; the guard still required the original `listen 443 ssl;`. The run made no VPS changes and did not reach its mTLS acceptance task. The guard now accepts exactly one of the reviewed original or managed loopback listener forms while retaining the LetCode certificate/key path checks. A focused regression test covers original, cutover, missing, unexpected and duplicate listeners.

Read-only live checks independently verified the running startup state:

- Gateway and Edge are both running, each has zero restarts and `OOMKilled=false`; Compose defines no Docker healthcheck. Logs include explicit rejection of an untrusted client (`UnknownCA`).
- SNI on public port 443 selects the original Let's Encrypt `letcode.ru` certificate, the Let's Encrypt `video.tatarinovlabs.com` certificate, or the private Gateway CA leaf for `gateway.tatarinovlabs.com`, as designed. Direct HTTPS returned 200 for LetCode and 404 for `video`; both public browser certificates verified successfully. The 404 is expected until the authorized local Agent supplies the customer upstream.
- A TLS 1.3 probe through the public `gateway` SNI route verified the Gateway certificate chain and hostname, then received `tlsv13 alert certificate required` (alert 116) without a client certificate. A separate ephemeral self-signed `clientAuth` certificate was rejected with `tlsv1 alert certificate unknown` (alert 46). These are explicit mTLS alerts, not inferred from a generic nonzero result. Rustls certificate validation remains enabled.
- Host listeners are public 22, 80, 443 and 25; the VPS preflight recorded UFW default-deny with inbound 22/80/443 allowed and no allow for 25. External checks from `imac-staging` found 22/80/443 open, 25 timed out, and 8443/9443/9444 timed out. Edge's Docker publication is loopback-only at `127.0.0.1:8443`; LetCode terminates TLS on `127.0.0.1:9445`. No Gateway management/API listener is publicly published.
- Current VPS snapshot: Gateway 2.949 MiB of 192 MiB, Edge 5.297 MiB of 64 MiB, both 0% CPU; 206 MiB RAM available, 135 MiB of 1 GiB swap used, 2.5 GiB disk free. These values remain within the configured limits; continue monitoring on the next stage.

The earlier `imac-staging` TCP timeout to `gateway.tatarinovlabs.com:443` is not reproducible. From `imac-staging` (`192.168.50.143`), DNS resolves the hostname to `159.223.220.151`, the route uses `192.168.50.1`, no proxy variables are configured, and direct TCP/443 plus direct LetCode/video HTTPS both succeed. The Agent-specific SNI intentionally requires a client certificate. Ports 8443, 9443 and 9444 are not reachable externally. Thus the earlier timeout was transient or path-specific; current evidence does not identify a DNS, route, local firewall, proxy or VPS-listener fault. The existing local Agent is running with zero restarts, but its logs identify the old private VMware endpoint `192.168.50.39:443`; this is not an authenticated public tunnel. No Agent or surveillance-platform configuration was changed.

The focused Python tests pass (11 mTLS-validator tests and 3 listener-guard tests), `ansible-playbook --syntax-check` passes, and `git diff --check` passes. The full deployment log did not complete because it stopped at the stale listener guard; the corrected negative probes were verified directly against the running public route. This closes the **Gateway startup checkpoint only**. Authorized Agent registration/tunnel, public frontend login, authenticated API, camera playback, and final release acceptance remain **PENDING / NOT RUN**.

Next, provision a new Agent identity signed and authorized by the public Gateway CA, using the existing provision-only flow. After the required encrypted off-host platform backup admission and customer-ingress/OIDC preparation pass, run `install-phase426b-customer-agent.yml` with the public inventory values so it configures `wss://gateway.tatarinovlabs.com:443/tunnel`, installs the matching CA/certificate files, and starts the existing local Agent. Do not reuse the VMware Agent identity: it is issued by a different CA.

## Phase 4.3D — public smoke Agent tunnel (2026-12-15)

The latest public deployment execution remains the `173541` run above: it stopped before changes at the old LetCode listener guard. The guard is corrected in the current workspace, but no corrected privileged deployment run has been provided. The exact operator command is:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --limit public-gateway --become --ask-become-pass \
  -e required_gateway_defer_end_to_end_acceptance=true \
  deploy/ansible/deploy-phase43-public-gateway.yml
```

The smoke workflow now accepts profile-specific certificate filename, transfer directory, Agent/upstream container names, Gateway project/install root and verification host. Public inventory points those values to a new smoke-only root at `/home/tatarino/.local/share/smart-surveillance/gateway-agent-public-smoke/v4.2.6-demo.1`, new `phase43-public-smoke-*` containers and the public Gateway. Existing VMware defaults remain. The final verifier now checks tunnel publication and an HTTP 200 body from the controlled loopback-only upstream, restarts only the selected smoke Agent, waits for an additional tunnel publication, and repeats the tunneled HTTP check.

Read-only checks found the dedicated public smoke root absent. The old, stopped smoke containers still mount `/home/tatarino/.local/share/smart-surveillance/gateway-agent-smoke/v4.2.6-demo.1`; the public workflow uses different container names, so it will not start those old containers. The existing customer Agent remains running against `192.168.50.39:443`; no local customer credentials or platform configuration were changed. A non-become read-only check confirmed that the unique `agent-smoke-public.crt` path on the VPS is absent.

Immediately before this smoke stage, VPS inspection showed Gateway/Edge running with zero CPU, 2.27 MiB/192 MiB and 5.316 MiB/64 MiB respectively; host available RAM was 197 MiB, swap use 143 MiB/1 GiB, and free disk 2.5 GiB. The new Agent/upstream container names were absent on iMac and loopback port 19090 was free. A fresh public check returned LetCode HTTP 200 and video HTTP 404; both had `tls_verify=0`.

The isolated public smoke command, which creates a fresh key/CSR, signs and authorizes the new identity on the public Gateway, installs only the public Agent CA/certificate into the new smoke root, starts the controlled `127.0.0.1:19090` upstream and smoke Agent, verifies an authenticated request, then tests reconnection, is:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --become --ask-become-pass \
  -e required_customer_agent_inventory_host=imac-staging \
  -e required_gateway_inventory_host=public-gateway \
  -e required_gateway_smoke_verify_inventory_host=public-gateway \
  -e required_gateway_provision_only=false \
  -e required_gateway_smoke_root=/home/tatarino/.local/share/smart-surveillance/gateway-agent-public-smoke/v4.2.6-demo.1 \
  -e required_gateway_smoke_transfer_dir=/tmp/phase43-public-agent-smoke-controller \
  -e required_gateway_smoke_identity_name=agent-smoke-public \
  -e required_gateway_smoke_agent_container_name=phase43-public-smoke-agent \
  -e required_gateway_smoke_upstream_container_name=phase43-public-smoke-upstream \
  deploy/ansible/provision-external-gateway-smoke-agent.yml
```

This command requires interactive become authentication for the public Gateway. It was not executed in this session because no interactive sudo credential channel is available; no password was requested or stored. Ansible syntax checks pass for both the public deployment and the adapted smoke workflow, and `git diff --check` passes. Consequently Agent registration, authenticated tunnel publication, forwarded HTTP response, reconnection, and post-Agent resource measurements are **NOT RUN**. Public Gateway/Edge startup remains independently verified. Full surveillance login, API and camera playback remain pending.

## Phase 4.3E.1 — latest startup and smoke execution results (2026-12-15)

The latest public deployment log is `artifacts/phase43/public-gateway-deployment-20261215-181015.log`. It completed with `ok=162 changed=8 unreachable=0 failed=0 skipped=47`. The corrected native mTLS probe passed with a verified Gateway server chain and the explicit TLS 1.3 `certificate_required` alert (116). Gateway and Edge started; the playbook intentionally skipped lifecycle acceptance because it ran in the explicit incomplete startup stage.

The latest smoke log is `artifacts/phase43/public-agent-smoke-20261215-185809.log`. It failed in play 1 at `Collect only the public CSR for administrator approval`, recap `ok=11 changed=3 unreachable=0 failed=1`. The failure was controller-side permissions: the preceding delegated directory task inherited `--become` and created `/tmp/phase43-public-agent-smoke` as `nobody:nogroup`, mode `0700`; the `tatarino` controller could not write the fetched CSR. The smoke key and CSR were already created in the dedicated public smoke root. No CSR reached the controller, no public Gateway certificate was issued or registered, and no smoke container started. Existing customer Agent credentials/configuration were untouched.

The workflow now creates its controller transfer directory without become and performs the public-CSR fetch without become. The inventory uses the fresh user-writable `/tmp/phase43-public-agent-smoke-controller` path; the old inaccessible directory is left untouched. A read-only check confirmed the existing smoke key/CSR permissions; the CSR was successfully fetched into the new mode-`0700` controller directory, while the private key was never transferred. Re-running the same smoke command reuses the existing key and CSR and therefore does not rotate the identity. Syntax check and `git diff --check` pass after this correction.

No existing explicit configuration-only demo authorization was found in the customer deployment workflow. The maintained `deploy-streaming.yml` classifier treats incomplete state evidence as `uncertain` / `backupRequired=true`; the current Phase 6d.1 evidence still lacks a protected off-host destination and existing GPG recipient. The focused ingress and Agent installers write live configuration but do not implement a separate configuration-only authorization, so invoking them directly would avoid the documented admission gate. No local ingress, OIDC, Agent or platform configuration was changed. Once smoke acceptance passes, integration remains blocked until the existing backup admission passes or a supported, explicitly authorized configuration-only route is identified. No backup or rollback code was developed.

Read-only VPS state after the smoke failure still shows Gateway and Edge running, no `agent-smoke-public.crt`, and no public smoke container. Current stats are Gateway 3.984 MiB/192 MiB and Edge 4.758 MiB/64 MiB, both 0% CPU; host has 239 MiB available RAM, 168 MiB swap in use and 2.5 GiB free disk. Public checks still return LetCode HTTP 200 and video HTTP 404 with valid TLS. Smoke tunnel/forwarding and all platform authentication/playback checks remain **NOT RUN**.

Retry the isolated workflow with the already-created public smoke key/CSR:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --become --ask-become-pass \
  -e required_customer_agent_inventory_host=imac-staging \
  -e required_gateway_inventory_host=public-gateway \
  -e required_gateway_smoke_verify_inventory_host=public-gateway \
  -e required_gateway_provision_only=false \
  -e required_gateway_smoke_root=/home/tatarino/.local/share/smart-surveillance/gateway-agent-public-smoke/v4.2.6-demo.1 \
  -e required_gateway_smoke_transfer_dir=/tmp/phase43-public-agent-smoke-controller \
  -e required_gateway_smoke_identity_name=agent-smoke-public \
  -e required_gateway_smoke_agent_container_name=phase43-public-smoke-agent \
  -e required_gateway_smoke_upstream_container_name=phase43-public-smoke-upstream \
  deploy/ansible/provision-external-gateway-smoke-agent.yml
```

## Phase 4.3C.2 — Deployment attempt failure and verification (2026-12-15)

The operator execution log `artifacts/phase43/public-gateway-deployment.log` records failure at the stream-module binary assertion. The play ended with `ok=5 changed=0 unreachable=0 failed=1`; it stopped before any Nginx edit, certificate request, or Gateway installation.

Read-only SSH inspection confirmed `libnginx-mod-stream` was absent and `/usr/lib/nginx/modules` did not exist. Installed `nginx` and `nginx-common` are both `1.26.3-2ubuntu1.2`; the matching module candidate is exactly `1.26.3-2ubuntu1.2`. An `apt-get -s --no-install-recommends install libnginx-mod-stream=1.26.3-2ubuntu1.2` simulation reported one new package, zero upgrades, and zero removals. The module has not been installed.

Direct public checks confirmed the expected consequence: `https://video.tatarinovlabs.com/` fails certificate hostname validation, and SNI handshakes for both `video.tatarinovlabs.com` and `gateway.tatarinovlabs.com` currently receive the `letcode.ru` certificate. Direct `https://letcode.ru/` still returns HTTP 200 with certificate verification result 0. Read-only VPS state showed no Docker containers, no listener on 8443, about 260,456,448 bytes available RAM, 162,734,080 bytes swap used, and 2,628,952,064 bytes free disk. Gateway startup, browser TLS, native Agent mTLS and post-start resource use therefore remain **NOT RUN**.

The startup playbook now checks the exact package candidate against the installed Nginx version, simulates the transaction and requires it to add only `libnginx-mod-stream`, installs that exact version without recommendations or package-index refresh, verifies the Nginx version did not change, and detects whether the package already enabled the module before adding a loader. The stream router is stored separately from module loading. Ansible syntax checks and `git diff --check` pass after this correction; no application image was rebuilt and no local platform service was changed.

**Current status:** this playbook correction is prepared but not yet executed on the VPS because package installation and Nginx changes require interactive become authentication. Re-run the Phase 4.3C.1 operator command from the repository root; it still prompts locally and limits the operation to `public-gateway`:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --limit public-gateway \
  --become --ask-become-pass \
  -e required_gateway_defer_end_to_end_acceptance=true \
  deploy/ansible/deploy-phase43-public-gateway.yml
```

## Phase 4.3C.3 — Release image reference correction (2026-12-15)

The deployment log currently present at `artifacts/phase43/public-gateway-deployment.log` is the earlier run ending `ok=5 changed=0 failed=1` at the missing stream-module assertion. It does not contain the operator-reported later run (`ok=44 changed=8`) or its Edge `No such image` failure. The exact names of those eight changed Ansible tasks therefore cannot be attributed from this file. Read-only current-state checks show the stream module package and `/usr/lib/nginx/modules/ngx_stream_module.so` are installed, `/etc/nginx/modules-enabled/50-mod-stream.conf` is enabled, and `/etc/nginx/conf.d/phase43-gateway-acme.conf` exists. `/etc/nginx/stream-enabled` and the Gateway installation root do not exist; no Gateway containers or 8443 listener are present. The public 443 SNI path has not been cut over.

The Docker daemon contains all three release images. The Edge tag `nginx:1.28.0-alpine` resolves to local image/config ID `sha256:c318e336065b17ff460aeac6d14bce5d0b13e35f25d5cb1843b635359fc00c9a`; its `RepoDigests` list is empty. Inspecting the registry reference `nginx@sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284` therefore fails in Docker Engine 27 even though the image is present. This is a registry index digest versus local config-ID lookup mismatch, not a missing pull/load or an incorrect release digest. The official Docker Hub record identifies that exact index digest as multi-platform and includes `linux/amd64`; its selected amd64 manifest is the source of the local config digest.

The transferred image archive is 56,615,936 bytes and matches SHA-256 `66375118005c0491299b6d2ee6df015b359efb5ff4f74e20387acc110b000412`. The remote portable verifier passed against the archive and all three loaded Docker images. It matched the Edge archive/index digest `sha256:30f1…` to config/Image ID `sha256:c318…`, and verified `linux/amd64`, complete runtime configuration and all RootFS DiffIDs. It also verified External Gateway config ID `sha256:1d4e…` from index digest `sha256:61ac…`, and Gateway Admin config ID `sha256:ce8a…` from index digest `sha256:e327…`. No image was pulled, loaded, rebuilt or removed during these checks.

Direct public checks show `letcode.ru` still returns HTTP 200 with valid TLS. `video.tatarinovlabs.com` fails hostname validation because SNI still presents the LetCode certificate. The Gateway SNI likewise reaches the LetCode TLS endpoint. Available VPS disk is 2,628,247,552 bytes; the three already-loaded images report sizes 82.4 MB, 84.6 MB and 48.3 MB. Their portable identities were verified without loading a duplicate archive.

The installer now consumes the verifier's cryptographically checked local config/Image IDs as immutable runtime image references while retaining the registry/index digest in the release manifest and validating its archive descriptor mapping. The public deployment playbook runs image verification before host Nginx/certificate changes. If a required image tag is absent, it verifies manifest and archive checksums, checks at least 512 MiB free on the Docker filesystem, and loads only the existing release archive; otherwise it skips loading. It never pulls a floating tag. The install play also verifies images before writing Gateway runtime configuration.

After these changes, Ansible syntax checks for the public deployment and Gateway installer pass; `git diff --check` and static `docker compose ... config -q` with the verified image-ID references pass. No Gateway startup, public browser TLS, SNI route, or native mTLS rejection has passed. The direct LetCode check is PASS; the exact eight changed-task breakdown and privileged Certbot lineage metadata remain unverified because the supplied workspace log is stale and the SSH read-only account cannot inspect root-only certificate state. Re-run the operator command above and preserve the complete new output at the deployment-log path before reviewing those gates.

## Phase 4.3C.4 — Latest deployment attempt and TLS directory permission fix (2026-12-15)

The newest timestamped execution log is `artifacts/phase43/public-gateway-deployment-20261215-162852.log`. It reports `ok=101 changed=16 unreachable=0 failed=1 skipped=23`. Release checksum and portable image identity checks passed for all three pinned `linux/amd64` images; no pull or archive reload was needed. The stream module and package version assertions passed. Nginx configuration validation, the LetCode vhost/certificate preservation assertion, Certbot account and browser certificate checks, and browser certificate staging passed. The deployment created private installation identifiers, the dedicated Agent CA and registration state. It then failed at `Generate separate Gateway server and browser TLS credentials once`, before the installer could reach configuration generation, Compose startup, or the later SNI cutover play.

The failure is explained by a confirmed ownership mismatch in the installer: it creates `runtime/gateway-certs` and `runtime/browser-certs` as root with mode `0711`, then invokes OpenSSL in the pinned Gateway Admin image as UID/GID `10001:10001`. Those directories grant write permission only to their owner, so that container identity cannot create the server key/certificate. The task uses `no_log`; the precise stderr is intentionally absent from the saved log. Remote non-root inspection also cannot stat the protected path. The new installer task assigns only the two certificate directories to the already configured runtime UID/GID before TLS initialization, retaining mode `0711` and the existing paired-certificate refusal gate. It does not replace keys, relax file permissions, change image pins, or alter release artifacts. The browser certificate file copy remains a privileged operation, and later tasks retain their existing private-key modes.

Read-only checks after the failed run found no Docker containers and no listener on 8443. Nginx still listens on 80/443. `https://letcode.ru/` returned HTTP 200; its certificate is valid for `letcode.ru` and `www.letcode.ru` through 2027-02-14. SNI handshakes for both new hostnames still returned that LetCode certificate, and normal HTTPS hostname validation failed for each new hostname. Thus the ACME certificate material was staged by Ansible, but public SNI/TLS routing is **NOT PASS**. The SNI cutover play had not run. Native Agent mTLS, container health, and unauthorized-Agent rejection are **NOT RUN** because the Gateway never started.

Current host resource readings were 457 MiB total RAM, 228 MiB available RAM, 155 MiB swap used, and 2.5 GiB free disk. The VPS had no Gateway process/container resource consumption to report. These are live point-in-time host readings, not post-start measurements. The run changed no local surveillance services, containers, databases, volumes, or ingress.

Focused Ansible syntax checks for the installer and public deployment playbook passed after the ownership correction, and `git diff --check` passed. The correction has **not yet been applied to the VPS**. Re-run the existing public deployment stage with interactive become authentication:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --limit public-gateway \
  --become --ask-become-pass \
  -e required_gateway_defer_end_to_end_acceptance=true \
  deploy/ansible/deploy-phase43-public-gateway.yml
```

This resumes the same pinned release and persistent installation state. It must still pass the existing certificate-pair and lifecycle gates; do not classify this partial installation as accepted. Startup, public SNI certificate validation, native mTLS, and post-start resource checks remain pending until that invocation succeeds.

## Phase 4.3C.5 — Gateway started; SNI backup gate correction (2026-12-15)

The latest operator log `artifacts/phase43/public-gateway-deployment-20261215-164025.log` ended with `ok=147 changed=19 unreachable=0 failed=1 skipped=40`. The prior TLS directory ownership issue is resolved: TLS generation, CA creation/signing, certificate-chain and hostname checks, Compose rendering, and runtime permission assertions all passed. The log verifies the server and browser private keys as UID/GID `10001:10001`, mode `0400`; public certificate files were checked as non-world-writable. Live read-only inspection found:

- Gateway and Edge containers are running with zero restarts. The Compose file defines no Docker healthcheck, so Docker reports `no-healthcheck`; Ansible's listener and runtime identity checks passed.
- Host Edge publication is `127.0.0.1:8443` only. Inside the shared container network namespace, listeners are present on 8443 (Edge), 9443 (native Gateway Agent TLS), 9444 (browser HTTPS), and 8080 (Gateway HTTP); the Gateway process log reports `agent_listener=127.0.0.1:9443` and `http_listener=127.0.0.1:8080`.
- Gateway TLS leaf is `CN=gateway.tatarinovlabs.com`, issued by `Phase426b Gateway TLS Root`, valid 2026-12-15 through 2027-12-10. The separate Agent CA is CA:TRUE. Browser TLS is a Let's Encrypt leaf for `video.tatarinovlabs.com`, valid through 2027-03-15. Keys are mode `0400`; public certificates are mode `0444`; all are owned by UID/GID 10001.
- The loopback Edge browser endpoint completed TLS verification (`ssl_verify_result=0`) and returned HTTP 404. A no-client-certificate tunnel handshake was rejected; the Gateway log recorded `event=agent_rejected` during the TLS client handshake. This verifies native mTLS rejection inside the Gateway path, not a publicly routed Agent tunnel.
- External `https://letcode.ru/` still returns HTTP 200 with its valid original certificate. Public requests for both new hostnames still receive the LetCode certificate and fail hostname verification because SNI cutover was not reached.
- Live resource sample: Gateway 920 KiB / 192 MiB, Edge 2.559 MiB / 64 MiB, both 0% CPU; host RAM 457 MiB total / 230 MiB available, swap 183.9 MiB used of 1 GiB, disk 2.5 GiB free.

The exact failing task was `Preserve a second exact pre-cutover backup`. It attempted to copy `/etc/nginx/nginx.conf` and the LetCode vhost under `/etc/nginx/phase43-backups/20261215T094307`, but that per-run directory did not exist. The earlier Nginx preparation play creates its own timestamped directory; this later SNI play computed/reused a separate timestamp and never created its target directory. The failure occurred before changing LetCode's listener, adding the stream include, or writing the SNI map.

The public deployment playbook now creates the SNI play's exact backup directory as root mode `0700` immediately before copying the pre-cutover files. The required backups still must succeed before cutover; no rollback or release integrity gate was bypassed. Both public deployment and installer Ansible syntax checks and `git diff --check` pass after the change. The backup-directory fix is local only and remains unapplied to the VPS.

Gateway startup is **PASS** as a separate incomplete stage. Public browser TLS/SNI routing and browser application access remain **NOT PASS**; public Agent connectivity and end-to-end release acceptance remain **NOT RUN**. Retry the same command with interactive become authentication:

```bash
ANSIBLE_LOCAL_TEMP=/tmp/phase43-ansible-local ansible-playbook \
  -i deploy/ansible/inventory/phase43-public-gateway.yml \
  --limit public-gateway \
  --become --ask-become-pass \
  -e required_gateway_defer_end_to_end_acceptance=true \
  deploy/ansible/deploy-phase43-public-gateway.yml
```
