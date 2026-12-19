# Phase 4.4C.4D — isolated release acceptance (2026-12-19)

## Baseline recovery — PASS

The interrupted first install was recovered through the supported Ansible playbook in isolated Compose project `phase44c4d-upg2-20261219`. The final recap was `ok=88 changed=4 failed=0 skipped=44`. Required service readiness and live migration-history recording passed. The release status now records `v4.2.6-demo.1`, source `3d307707b4165a5862102e20f9b8ae35e503f990`, `knownGood=true`, `playbackSmoke=PASS`, and verified migration state; the pending journal is absent.

The synthetic RTSP source was restarted as two project-scoped services after its stopped state was found by the read-only source probe. The source then returned H.264. A one-viewer PRIVATE playback smoke passed through the loopback Gateway: 13 HTTP requests, 3 admission/renewal requests, 6 playlist requests, 3 segment requests, 1 release request and 0 failures. The test used a synthetic `X-Forwarded-For: 127.0.0.1` value because the existing trusted proxy configuration classifies the isolated Docker peer as a proxy.

Sanitized machine-readable evidence: `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/baseline-recovery.json`.

## Candidate preflight — PASS with open blockers

The candidate bundle checksum inventory passed. Read-only identity checks matched all 10 application image IDs and source labels and all 6 third-party image IDs/digests to the candidate manifest. No images were rebuilt.

The rejected candidate is `v3.8.0-local.8` at source `530c6b6023406c0db8a1c7240fc8b58d3546f7e6`, which sorts below the installed baseline `v4.2.6-demo.1`. It will not be used for an in-place upgrade. The next candidate version is `v4.4.0-demo.1`: it follows the repository's `vMAJOR.MINOR.PATCH-demo.N` convention and compares higher than the baseline. No release with that version has been built or validated yet.

The old bundle lacks `player-build-config.env`. The baseline config is not a substitute because its values do not match the candidate's recorded fingerprint; that SHA-256 fingerprint cannot recover the original values. No exact candidate URLs were recovered from the existing verified metadata, and none are inferred here. Release tooling now writes the three build inputs (`STREAMING_PUBLIC_API_URL`, `STREAMING_OIDC_ISSUER_URI`, `STREAMING_OIDC_REDIRECT_URI`) to a private `player-build-config.env`, includes it in `SHA256SUMS`, and carries/validates it in offline bundles. The fixed build arguments remain `VITE_AUTH_MODE=oidc`, `VITE_OIDC_CLIENT_ID=streaming-vue`, and `VITE_OIDC_REALM=streaming`.

The `v3.8.0-local.8` bundle passes its checksum and source-bundle verification. The image-aware verifier could not run because those exact Docker tags are absent from this engine; the bundle was not loaded or retagged. Earlier Phase 4.4C.4D evidence records the candidate's 10 application and 6 infrastructure image identity checks. The supported local publisher always builds all 10 first-party images and stamps each with the source revision and release version; the bundle tool only packages the exact manifest tags. The old images therefore cannot be promoted as `v4.4.0-demo.1` without rebuilding. A new candidate artifact is not ready until its configured ten-image build completes and its manifest, bundle, and runtime acceptance pass.

## Verification record

- **PASS — focused deployment-operation tests:** `test_interrupted_first_install_recovery_accepts_partial_target_status` and `test_interrupted_first_install_retry_without_known_good_prior_release_does_not_require_backup`, one execution each.
- **PASS — focused release-manifest regression:** `test_unified_manifest_verifies_ten_image_ids_and_artifact_checksums`, one execution; it covers installed image identity with an additional offline repository alias.
- **PASS — static checks:** Ansible playbook syntax check and playback smoke CLI help check.
- **PASS — bundle and image identity:** all bundle checksum entries; all 16 candidate application/third-party identities matched.
- **FAIL, resolved before final acceptance — intermediate recovery attempts:** the first-install classifier rejected a partial status, immutable environment rendering rejected a changed proxy setting, the release validator rejected an additional repository alias, and an initial playback attempt used an expired token with the synthetic publisher stopped. Each cause was addressed in this dedicated worktree; the final Ansible recovery and playback gates passed.
- **NOT RUN — candidate upgrade, rollback, backup preparation, and reapply:** blocked by unresolved release ordering and the missing candidate player build configuration artifact. No upgrade or rollback was started.
- **NOT RUN — full regression, broad integration, and load/stress testing.**

The recovery and release-tooling follow-up is recorded below. All changes remain in the dedicated release worktree; the main repository working tree was not used.

## Phase 4.4C.4D.1 — release preparation follow-up

`v4.4.0-demo.1` is the selected version for the next release artifact, not a claim that the artifact exists. The transition preflight now parses the repository's SemVer subset and requires upgrade targets to sort strictly after the active release; only the explicit rollback path permits a lower version, subject to its known-good and compatibility checks. The publisher stamps the version/source into ten first-party image tags and OCI labels, so existing `v3.8.0-local.8` images cannot be reused through the supported release tooling. A sequential rebuild is required for release integrity. It was not started because the source and output must first be committed/clean and the image build is resource-intensive; this work stops before any upgrade rehearsal.

The release build now emits a checksummed player build config with the three exact URL inputs used for the manifest fingerprint. The offline bundle helper preserves it and checks that it matches the manifest, while legacy bundles without the file remain readable. Build configuration values for a new candidate still must come from the approved release environment; this work does not supply or invent them.

The old bundle passed checksum and Git source-bundle verification. Image-aware verification was attempted but could not inspect the candidate because its tags are not loaded in the current Docker engine. No image archive was loaded, no existing tag was changed, and no Docker resource was removed. Earlier acceptance evidence retains the full old candidate image identity result.

Focused current tests and final elapsed times are recorded in `docs/TEST_INVENTORY.md`. The upgrade and rollback rehearsal, backup preparation, and reapply remain NOT RUN. New-release image build and runtime validation also remain NOT RUN.

## Alternative strategy: clean installation plus controlled data migration

The rejected `v3.8.0-local.8` candidate will not be attempted as an in-place upgrade. A future `v4.4.0-demo.1` candidate must be built and independently validated before the clean-install migration strategy or upgrade path can be rehearsed.

The preferred architectural alternative is a separately qualified target release in a dedicated Docker Compose project, with new application and Keycloak PostgreSQL resources, an empty Kafka journal and new consumer offsets, and isolated MediaMTX, Agent, HLS, Redis, network and monitoring state. Import only validated authoritative application and identity data through a versioned application-level migration contract; carry encryption keys under protected custody or explicitly decrypt/re-encrypt. Preserve recording object bytes and catalog if Recording is enabled. Keep the known-good baseline, volumes, broker and secrets untouched until cutover and consistency sign-off.

Source investigation finds that Kafka can start empty only after producer/worker quiescence, topic/group/DLT inventory and disposition, pending Analytics/Recording reconciliation, and startup synchronization from authoritative PostgreSQL state. Kafka is not a universal source of truth, but unconsumed analytics events or lifecycle commands may represent work not yet persisted elsewhere. Current reconciliation is incomplete: Stream Manager rebuilds enabled Broadcast leases but does not create absent autoStart Camera leases; Camera status probing is not scheduled; WebSocket snapshots need re-publication; and separate PostgreSQL advisory locks do not fence old and new installations. These gaps must be resolved before any new workers contact live cameras.

The required inventory, Kafka assessment, migration design, clean transition and acceptance scenarios are in `docs/deployment/PERSISTENT_STATE_INVENTORY.md`, `docs/deployment/KAFKA_RESET_FEASIBILITY.md`, `docs/deployment/USER_DATA_MIGRATION.md`, `docs/deployment/CLEAN_INSTALL_TRANSITION.md` and `docs/deployment/MIGRATION_ACCEPTANCE_PLAN.md`.

This is an architectural/source investigation only. No Kafka state was reset, no volume or database was changed, no migration or target deployment was performed, and no public VPS was contacted. The design is ready for implementation of a dry-run exporter/importer prototype, but not for production data migration: Keycloak version compatibility, target schema mapping, credential-safe tooling, full state reconciliation and end-to-end rehearsal remain unproven. Clean-install migration acceptance scenarios are NOT RUN.
