# Phase 4.5B — Safe Repository Consolidation

Date: 2026-12-20

## Result

Created branch `phase45-repository-consolidation` in `~/projects3/worktrees/phase45-repository-consolidation`, starting at `a26379f`, and merged `phase44-production-rollout` at `f0cb906` with a normal non-squash merge. The merge conflict was limited to `docs/TEST_INVENTORY.md`. The production inventory was retained and the historical readiness report/evidence from the main side were preserved. Both original commits remain ancestors of the integration branch. The main checkout was not switched, reset, cleaned or edited during this phase.

The phase 4.5A report and a historical-status update were added. The update preserves the original 2026-12-18 BLOCKED snapshot and links the later v4.4.0-demo.1 production acceptance. The `docs/TEST_INVENTORY.md` entry distinguishes those historical blockers from later rollout results. `.gitignore` now covers local runtime data, the YOLO model, Gateway Rust targets, local Gateway diagnostics, and offline release distributions. No broad `acceptance-evidence/` ignore was added.

## Backup and preservation

Before the merge, a mode-0700 directory was created at `/home/tatarino/projects3/backups/phase45b-20261220`. It contains a mode-0600 binary patch of all tracked unstaged changes on main, a refs snapshot, and copies of the untracked collector source/config, collector test, reset helper and Phase 4.5A report. `SHA256SUMS` was checked successfully for all eight entries: six copied files, the refs snapshot, and the tracked diff patch. Runtime data, model weights, recordings, acceptance evidence, diagnostics and release artifacts were not copied or changed. The main worktree remains dirty exactly as before this consolidation, plus its pre-existing Phase 4.5A report.

## Local change reclassification against the merged tree

All 16 modified tracked main files were compared with the integration tree:

- **5 identical:** `deploy/monitoring/streaming-production.yml`, `deploy/nginx/streaming-edge.conf.j2`, `scripts/tests/test_streaming_local_build_definitions.py`, `scripts/tests/test_streaming_monitoring_dashboard.py`, and `MediaCredentialPropertiesTest.java`.
- **7 superseded/replaced:** the old `deploy-streaming.yml` collector edits are superseded by the production implementation; local release procedure and two observability document edits are superseded by the production docs; `BroadcastPlaybackController.java` is superseded by the production version, which also guards legacy playback with missing tenant/camera IDs; the local delivery test is superseded by the production test plus a legacy-playback regression; and the MediaMTX HTTP fixture UUID-only differences have no unique behavioral change.
- **4 unique but incomplete and not transferred:** `external-gateway-browser-allowlist.conf.j2`, `external-gateway-edge.conf.j2`, `customer-routes.conf.j2`, and `local-ingress.conf.j2`. These retain local final-edge hooks without collector lifecycle/scrape/runtime integration in their deployment playbooks. They remain only in the main worktree and its protected backup.

The three untracked single-host collector Python/service/logrotate files from main are byte-identical to the production merge. The untracked collector test differs: it adds assertions for the unintegrated Customer Ingress and External Gateway templates. That local variant was preserved in the backup but not copied; the production-branch collector test was run. `scripts/reset-surveillance-test-data.sh` was backed up but excluded from Git. No local source edits outside the accepted production implementation were introduced by the merge.

## Verification

- **PASS — ancestry:** `a26379f` and `f0cb906` are both ancestors of the merge commit. C2C was not merged separately; it is already an ancestor of production.
- **PASS — Python focused tests:** 99 executions across backup contracts/offline images, monitoring deployment/application scrapes, edge collector source, release definitions/environment/bundle, dashboard, Prometheus client provisioner, deployment finalization, and the two changed `phase38f2` lifecycle classes. 0 failures, 0 errors, 0 skips.
- **PASS — Stream Service focused Gradle tests:** `BroadcastPlaybackDeliveryTelemetryTest` (3), `MediaMtxAuthHttpSecurityTest` (3), and `MediaCredentialPropertiesTest` (4): 10 executions, 0 failures/errors/skips. JUnit XML contained only these three selected classes. The first Gradle attempt stopped before test execution because the shared build cache returned `Permission denied`; the same filtered task passed with `--no-build-cache`, without changing or clearing the cache.
- **PASS — `git diff --check`.**

No full repository regression, Docker command, image build, Ansible deployment, edge runtime test, rollback, iMac operation, or VPS operation was performed.

## Commits and remaining workflow

The integration worktree contains the ordinary two-parent merge commit plus the documentation and ignore changes required for this consolidation. `main` was not switched or advanced and nothing was pushed. Review the integration branch before any separate approval to move `main` or publish it.
