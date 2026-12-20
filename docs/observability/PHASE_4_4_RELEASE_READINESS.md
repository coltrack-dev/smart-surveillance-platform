# Phase 4.4 observability release readiness

Date: 2026-12-18
Disposition: **BLOCKED — no deployable release artifact was produced**

## Historical status update

This report preserves the candidate readiness assessment recorded on 2026-12-18. Its blocked candidate gates were followed by the accepted `v4.4.0-demo.1` production rollout and monitoring acceptance recorded in [Phase 4.4 production acceptance](../PHASE_4_4C_4D_RELEASE_ACCEPTANCE.md) and [`production-final-acceptance.json`](../../acceptance-evidence/production-imac18-2-20261220/production-final-acceptance.json). The later result supersedes the candidate release and monitoring blockers that it explicitly closed. Alertmanager and public edge accounting remain deferred as stated in the production acceptance evidence. The historical test results below remain unchanged.

## Source and installed release

- Candidate source revision inspected: `895b5382c5f4cc37a0d31567765b0a3f836e5487` (`feat(observability): complete per-camera ingest telemetry acceptance`). The original worktree is not clean and contains unrelated/in-progress deployment, edge collector, and Stream Service edits. Those edits were excluded from this review and must not be silently included in a release.
- Installed rollback baseline: `v4.2.6-demo.1`, source revision `3d307707b4165a5862102e20f9b8ae35e503f990`.
- The retained v4.2.6 manifest checksum inventory passed and all ten recorded local application image IDs matched the Docker daemon (10/10). Full manifest validation did not pass because the original player API/issuer/redirect build inputs are not retained; the candidate loopback configuration does not match the manifest fingerprint. The prior images remain available locally.
- VMware filesystem and Docker storage each had 66 GiB free at inspection; memory available was 20 GiB. The existing local release publisher requires at least 28 GiB free. No Docker images, containers, caches, or volumes were removed.
- `scripts/publish-streaming-release.sh` builds ten first-party images sequentially. It has no supported selective image reuse option. No new images were built because the regression and monitoring-scrape gates below are not closed. Consequently there are no new release image references, manifest, or release checksums.

## Acceptance results

| Gate | Status | Result |
|---|---|---|
| Rust Agent tests | **PASS** | `cargo test --locked`: 37 executed, 37 passed, 0 failed. |
| Rust Agent linter | **PASS** | `cargo clippy --locked` completed successfully. |
| Camera Gateway Java suite | **PASS after test configuration** | Initial run: 17 tests, one failed because OIDC test configuration omitted `STREAMING_INTERNAL_JWT_SECRET`. Rerun with a synthetic 32-byte test key: 17 tests, 16 passed, one skipped, 0 failed. |
| Stream Service Java suite | **FAIL** | 170 tests executed: 158 passed, 5 failed, 7 skipped. Three `MediaMtxAuthHttpSecurityTest` cases could not load their MVC slice because `StreamingKafkaErrorHandlerConfig` requires `KafkaProperties`; the runtime credential fixture failed because no isolated `PHASE34E2_*` fixture was provided; `MediaCredentialPropertiesTest` expects scoped mode to validate without matching `mediaMtxAuthMethod=http`. Other playback authorization, tenant ownership/isolation and quota classes passed in this run. |
| Python deployment/release suite | **FAIL** | `python3 -m unittest discover -s scripts/tests`: 97 tests executed, 96 passed, one failed. `test_all_seven_dockerfiles_resolve_inside_their_declared_contexts` expects seven builds while the current release publisher defines ten. The test and `docs/LOCAL_RELEASE_PROCEDURE.md` are stale relative to the committed ten-image publisher. |
| Focused release/ACL tests | **PASS** | Redis ACL generator, release bundle, and release environment validators: 12 tests passed in a separate targeted invocation. |
| Release lifecycle tests | **PASS** | `python3 -m unittest discover -s scripts/phase38f2 -p 'test_*.py'`: 51 tests passed. |
| Dashboard tests and JSON | **PASS** | Camera Telemetry and infrastructure dashboard tests: 19 passed; all four provisioned dashboard JSON files parsed. |
| Ansible syntax | **PASS** | `deploy-streaming.yml`, `deploy-streaming-monitoring.yml`, `install-phase426b-customer-ingress.yml`, and `install-external-gateway.yml` passed syntax checks (inventory-pattern warnings only). |
| Compose with monitoring disabled/enabled | **PASS** | Both quiet configurations passed with synthetic, temporary interpolation values. No services were started by these checks. |
| Existing MediaMTX/playback and per-camera Agent runtime evidence | **REUSED PASS** | The Phase 4.4C.2B playback/Redis acceptance and Phase 4.4C.3E two-camera Agent recovery acceptance remain valid for their recorded scopes; see `docs/TEST_INVENTORY.md` and their sanitized evidence. |
| Release upgrade and rollback rehearsal | **BLOCKED / NOT RUN** | No qualified target release artifact exists. A same-release rollback rehearsal would not validate compatibility from the installed v4.2.6 baseline. |
| Fresh Redis ACL upgrade runtime | **NOT RUN** | Earlier Phase 4.4C.2B evidence verified additive permissions preserve existing password hashes and playback behavior; the focused ACL tests also passed. No release rehearsal changed Redis configuration, passwords, data, or volumes. |

## iMac operational metrics after a compatible upgrade

The independent iMac Prometheus configuration at `deploy/monitoring/imac/prometheus.yml` currently scrapes host, cAdvisor, the restricted Docker collector, MediaMTX, and Prometheus. It has no Stream Service or video-ingest-agent scrape jobs. The `camera-telemetry` action in `deploy/ansible/deploy-streaming-monitoring.yml` installs the dashboard and acceptance helper; it does not add those jobs or credentials.

Therefore, the existing infrastructure series and MediaMTX per-camera/path series are available through the independent monitoring project. Upgrading the Stream Service and Agent images alone will not make playback-session or FFmpeg resource/recovery metrics operational in that project. Those dashboard panels will remain **No data** until authenticated, private Stream Service and Agent scrape integration is implemented and accepted. The standard Streaming monitoring profile has scrape definitions for Stream Service, Agent, and MediaMTX, but that is a different Prometheus deployment.

Stream Service application-served response bytes are not public edge delivery bytes. The External Gateway edge collector and its private scrape integration are absent from the committed candidate and remain **PENDING** until separately deployed and accepted. Uncommitted collector and ingress-template edits in the working tree were excluded. No billing claim is supported.

| Release feature | Committed evidence | iMac readiness after image upgrade |
|---|---|---|
| Independent infrastructure monitoring | Existing monitoring project and dashboards; separate deployment lifecycle | Existing host/container monitoring remains available. |
| MediaMTX per-camera telemetry | Phase 4.4C.1 runtime evidence and Camera Telemetry dashboard | Scraped by the independent iMac Prometheus configuration. |
| Playback session observability | Phase 4.4C.2B Java/runtime evidence and dashboard queries | Stream Service metrics are not scraped by the independent iMac Prometheus configuration. |
| Edge delivery traffic | Stream Service application-served body metrics are implemented; they do not measure public edge delivery | No public-edge collector in the committed release. External Gateway accounting is pending. |
| Agent FFmpeg resources and recovery | Phase 4.4C.3E runtime evidence and dashboard query acceptance | Agent metrics are not scraped by the independent iMac Prometheus configuration. |
| Provisioned dashboards | Dashboard validation tests and Phase 4.4C.3E Grafana query acceptance | Dashboard files can be copied, but Agent/playback panels remain No data until their scrape paths are accepted. |

## Upgrade and rollback ordering

These are operator command patterns for a future qualified release. They were **not executed** against iMac or VMware. Replace paths with protected files for the intended isolated or operational host; never put credentials in command arguments.

1. Validate the release manifest/image IDs and the migration compatibility review. Preserve the current v4.2.6 release, application data, monitoring volumes, and protected ACL backup.
2. Update the existing Redis ACL from the protected environment with `scripts/generate-streaming-redis-acl.py --upgrade-existing --backup <protected-backup-path> <mode-0600-env>`. This adds only the PlaybackDeliveryTracker namespace and required commands to the existing application principal, preserving its password hash and all other principals. The release playbook backs up the old file and restarts only Redis when a read-only permission probe still returns `NOPERM`. Redis has RDB and AOF disabled, so that restart clears ephemeral in-memory keys including rate-limit state; obtain the operator's maintenance approval before applying. Do not rotate passwords, run key deletion commands, replace volumes, or use `down -v`.
3. Upgrade Stream Service and Agent through the normal locked release playbook. Check application readiness, existing playback authorization/tenant isolation, quotas, Agent API compatibility, and MediaMTX output before updating the separate monitoring project.
4. Install the dashboard with the separate monitoring playbook. Do not treat a dashboard copy as scrape acceptance; authenticated Agent and Stream Service targets still need to be added and verified.
5. For rollback, restore the prior application image release first. Then restore the protected pre-upgrade ACL and reconcile Redis. Keep both monitoring volumes and all application volumes.

Example upgrade invocation after all release blockers close:

```sh
STREAMING_DEPLOY_LOCK_FILE=/secure/streaming/deploy.lock \
  scripts/run-streaming-deploy-locked.sh \
  ansible-playbook -i /secure/streaming/imac.yml \
  deploy/ansible/deploy-streaming.yml \
  -e @/secure/streaming/phase44-upgrade-vars.json
```

The protected upgrade vars file supplies `streaming_local_release`, manifest and image-env paths, source path, install root, deployment host assertion, existing protected environment/secret paths, and the reviewed migration acknowledgement. It contains paths and flags, not credential values.

Prepare a fail-closed rollback review against the observed installed release state, then run the same playbook with the previous v4.2.6 manifest/image env and `streaming_rollback_mode: true` in a protected vars file:

```sh
python3 scripts/phase38f2/release-transition.py \
  --scope customer-platform \
  --target-manifest /secure/releases/v4.2.6-demo.1/release-manifest.json \
  --current-status /opt/smart-surveillance/streaming/streaming-release-status.json \
  --known-good-history /opt/smart-surveillance/streaming/streaming-known-good-releases.json \
  --rollback --check-images \
  --rollback-review /secure/streaming/rollback-compatibility-review.json

STREAMING_DEPLOY_LOCK_FILE=/secure/streaming/deploy.lock \
  scripts/run-streaming-deploy-locked.sh \
  ansible-playbook -i /secure/streaming/imac.yml \
  deploy/ansible/deploy-streaming.yml \
  -e @/secure/streaming/phase44-rollback-vars.json
```

The rollback vars must point to the previous manifest and image env, set `streaming_rollback_mode: true`, and set `required_rollback_compatibility_review_file` to the generated review. After the application rollback succeeds, restore/reconcile the protected old Redis ACL. Do not restore the old ACL while a new Stream Service instance is still running.

The independent monitoring dashboard-only command is:

```sh
ANSIBLE_LOCAL_TEMP=/tmp/ansible-imac-camera-telemetry \
  ansible-playbook -i /secure/streaming/imac.yml \
  deploy/ansible/deploy-streaming-monitoring.yml \
  -e monitoring_action=camera-telemetry
```

This command does not change the Prometheus scrape configuration, application services, or volumes.

## Release blockers

1. Resolve the three Java test-fixture/slice issues and provide an isolated fixture for the runtime credential acceptance test; rerun the complete relevant Java suites and inspect their JUnit reports.
2. Align the release-image-count test and local release documentation with the committed ten-image publisher.
3. Add and accept private authenticated Stream Service/Agent scrape integration for the independent iMac monitoring project, or explicitly stage those panels as unavailable.
4. Keep External Gateway edge accounting out of this release until its collector deployment and private scrape path pass acceptance.
5. Retain the exact previous player build configuration fingerprint inputs or otherwise complete old-release manifest validation.
6. After the above, build a new immutable release from a reviewed clean commit, record all image IDs/references and checksums, then run isolated upgrade, Redis ACL, ordering, rollback, and volume-preservation rehearsal before considering operational deployment.
