# Phase 3.8F.2 — Physical Host Reliability, Upgrade and Rollback

**Functional acceptance: PASS; measurement items are deferred.** The iMac is left on `v3.8.0-local.3` in Compose project `phase38c-imac18-2`. The operator confirmed browser access through SSH port forwarding, interactive authentication, and working video playback. This is operator-confirmed evidence; no functional check was repeated for this update.

## Results

| Gate | Result | Evidence |
|---|---|---|
| F.2A source/evidence review and persistent Ansible control environment | PASS | Reused the pinned Ansible 2.18.6 environment and Phase 3.8F.1 evidence. The sanitized Camera startup wrapper and explicit Kafka readiness sequencing remain in place. Two complete reconciliations passed: 566 s (`ok=58 changed=4 failed=0`) and 573 s (`ok=58 changed=3 failed=0`). Container IDs, image IDs, start times, restart counts and four volume names matched before/after. |
| F.2A controlled RTSP source and TTL | PASS | Existing private synthetic publisher remained available; the protected staging playback TTL is `PT90S`. No public media listener was added. |
| Focused static/regression checks | PASS | Ansible syntax and inventory validation passed; Compose/build-helper configuration checks passed; sanitized diagnostic unit tests passed 2/2; `git diff --check` passed. No full suite or image build was run. |
| F.2B `.3` baseline and backup | PASS | `.3` image IDs matched the accepted manifest. The protected encrypted archive `acceptance-evidence/phase38f2-20261205/pre-upgrade-streaming-backup.tar.gz.gpg` is mode `0600`; decryption and tar listing passed (35 archive entries). The deployment helper also validated each automated encrypted backup before reporting success. |
| Upgrade `.3` → `.7` | PASS | Locked Ansible playbook completed in **850 s** (`ok=58 changed=14 failed=0`). All seven `.7` IDs matched the coordinated manifest; all 13 services reached running/readiness state; Flyway remained at Identity/Camera/Stream V6; PRIVATE playback smoke passed; journal cleared. No build or image pull occurred. |
| `.7` idempotent reconciliation | PASS | Complete locked playbook completed in **564 s** (`ok=59 changed=4 failed=0`). An exact container snapshot comparison showed no container recreation, image change or restart. PRIVATE playback smoke passed; journal cleared. |
| Rollback `.7` → `.3` | PASS | Maintained locked playbook completed in **766 s** (`ok=59 changed=10 failed=0`). The original seven `.3` image IDs are active; all 13 services are running/readiness healthy; PRIVATE playback smoke passed; journal is absent. No database restore or migration reversal was performed. |
| Data and volume continuity | PASS | The same four Compose volumes remain attached. Baseline and final counts match: 1 tenant, 2 Cameras, 1 Broadcast, 2 media credentials and 1 stream consumer lease. All three Flyway histories remain at V6. |
| Authorization and isolation after upgrade | PASS | The `.7` PRIVATE smoke passed. A no-token PRIVATE session request returned 401, unauthenticated metrics returned 401, and the player returned 200. Only Gateway, player and Keycloak are host-bound, on loopback; internal services remain private. Phase 3.8F.1 endpoint checks are reused, not repeated. |
| Final staging browser access, interactive authentication and video playback | **PASS — operator confirmed** | Operator accessed the physical iMac application through SSH port forwarding, authenticated interactively, and confirmed video playback. No checks were repeated. |
| Continuous playback interruption measurement | NOT RUN to completion | A one-viewer authorized probe ran for 42m10s across the upgrade, idempotency pass and rollback. It was stopped after rollback to avoid leaving a background workload. The helper emits aggregates only on natural completion, so the protected output is empty. Exact request failures and contiguous playback interruption are **not measured**; zero downtime is not claimed. |

## Confirmed corrections

- A backup portability issue was corrected: archive validation now invokes `pg_restore` in the existing PostgreSQL container rather than requiring a host `postgresql-client` package. The helper accepts an explicit source tree for configuration/validator inputs.
- Local remote backup execution now uses the already authorized Docker user, matching ownership of the protected staging GPG key and backup destination. Production privilege behavior is unchanged.
- The synthetic Keycloak `streaming-vue` client has direct password grants disabled. The expired smoke token was renewed through Authorization Code + PKCE; no Keycloak policy was weakened. Future staging smoke should refresh through a browser/PKCE-capable flow, not enable password grants.
- The Camera startup failure was not hidden with retries or ignored errors. Earlier evidence attributes it to Compose dependency ordering while Kafka ACLs were being provisioned; the maintained playbook now waits for Kafka after ACL provisioning and reports bounded sanitized Camera diagnostics.

## Runtime observations and limitations

The maintained ACL provisioning step repeatedly saturates Kafka's configured CPU share and causes temporary healthcheck timeouts. Kafka did not restart; the post-provision readiness gate recovered after two retries on each observed run. It materially lengthened full reconciliations (9m24s–14m10s in the measured upgrade/reconcile/rollback runs). This is a deployment availability and operator-time risk for the small staging host; it is not a data-loss event. No optimization was attempted after the user requested a scope freeze.

The continuous playback probe did not produce aggregate results. Exact request failures and playback interruption duration remain unmeasured; no zero-downtime claim is made. Kafka ACL optimization, backup restoration and capacity qualification are deferred. Functional smoke and the operator-confirmed browser session establish playback at checkpoints, not uninterrupted availability. The staging Keycloak client also has no direct-grant renewal path; use the existing browser OIDC flow when its refresh token expires.

## Evidence

- Baseline, post-upgrade, idempotent and final rollback snapshots and protected logs are in [`acceptance-evidence/phase38f2-20261205/`](../acceptance-evidence/phase38f2-20261205/).
- Upgrade duration: 850 s; idempotent reconciliation: 564 s; rollback: 766 s. Logs and encrypted archives are mode `0600`.
- Final active release: `.3`, source `d734284638a9325241068939ba9fbe9081acb997`; pending journal absent. The `.7` images and manifests remain available for a future controlled qualification.

## Disposition

The investor demonstration checkpoint is operational and left on the previously accepted `.3` release. Phase 3.8F.2 **functional upgrade and rollback acceptance is accepted**. Continuous playback interruption measurement, Kafka ACL optimization, backup restoration and capacity qualification remain explicitly deferred, not passed. No additional functional checks, reconciliation, image build, infrastructure change, data cleanup or push was performed.
