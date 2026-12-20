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

### Phase 4.4C.4D.2 — VMware upgrade acceptance (2026-12-19)

This entry supersedes the earlier “upgrade NOT RUN” status above. It records the later authorized rehearsal from `v4.2.6-demo.1` to the independently validated `v4.4.0-demo.1` artifact in isolated project `phase44c4d-upg2-20261219`. The main working tree, operational iMac and public VPS were not accessed.

- **PASS — pre-upgrade baseline and backup:** baseline status was known-good with verified migrations and no pending journal. Sanitized tenant/user/role/membership, Keycloak subject, camera/broadcast UUIDs, Flyway inventory and persistent volume names are in `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/pre-upgrade-state.json`. The encrypted logical backup was decrypted in memory and its 33 archived checksum entries passed; encrypted archive SHA-256 and scope are recorded in `post-upgrade-acceptance.json`. Kafka records and offsets are not in that logical backup; the original Kafka volume was preserved.
- **PASS — supported target transition:** Ansible first applied the target, then an expired short-lived HLS token caused its final playback acceptance gate to fail. After a fresh token, a direct target HLS check passed and the same pending target journal was recovered through the supported `streaming_recover_interrupted=true` path. This was recovery of the same transition, not a second upgrade. Final recap: `ok=87 changed=5 failed=0 skipped=45`; no pending journal remains. The status file records target `knownGood=true`, `playbackSmoke=PASS` and verified database migrations.
- **PASS — data and runtime preservation:** tenant, user, membership, Keycloak subject, camera and broadcast identifiers and ownership relationships remained unchanged. The migration inventory fingerprint was unchanged. Authentication, stored encrypted credential use (source probe ONLINE), own-tenant access (HTTP 200), foreign-tenant rejection (HTTP 404), synthetic H.264 ingest/published RTSP, Kafka readiness/topic provisioning and Redis health passed. The final one-viewer PRIVATE HLS smoke passed with 13 requests, 3 segments, 5,321,645 bytes and zero failures. Public player build endpoints remained unchanged; VMware traffic used isolated loopback routing and was not sent to production.
- **PASS — artifact and safety constraints:** the already validated v4.4.0-demo.1 artifacts were used; no release image was rebuilt. Existing named PostgreSQL, HLS, Kafka and Keycloak volumes were preserved. No prune, rollback, second upgrade, iMac operation or public VPS operation occurred.
- **PARTIAL / BLOCKED — independent monitoring acceptance:** monitoring was not activated because the secret-file validator required Grafana UID/GID ownership and the managed host denied `chown`. The safety check was not bypassed. Prometheus/Grafana activation, host/container metrics, per-camera MediaMTX traffic, Agent FFmpeg CPU/RSS/lifecycle, Stream Service playback sessions/bytes, edge-delivery metrics, dashboard checks, and playback while Prometheus is stopped followed by scrape recovery are all **NOT RUN**. No monitoring containers were started. Historical Phase 4.4C.4A.2 runtime results do not substitute for this target-release acceptance.
- **NOT RUN — rollback:** rollback acceptance remains NOT RUN by instruction; implementation and backups were preserved.
- **Duration and downtime:** the initial target Ansible invocation took 286 seconds and exact-journal recovery took 241 seconds (527 seconds total Ansible operation time). Service downtime is **NOT MEASURED**; no continuous outage probe or usable lifecycle event interval was captured. HLS HTTP request latency is not end-to-end video latency.
- **Evidence:** `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/post-upgrade-acceptance.json`; pre-upgrade state is in the adjacent `pre-upgrade-state.json`. Earlier entries in this report remain historical records of the state before the build and upgrade were authorized.

**Disposition:** application upgrade, migration/data preservation and playback acceptance passed. The complete Phase 4.4C.4D.2 request is **PARTIAL**, pending independent monitoring acceptance; it is not a full monitoring or rollback acceptance.

### Phase 4.4C.4D.3 — monitoring OAuth blocker (2026-12-19)

- **BLOCKED — Stream Service and Camera Gateway OAuth scrape:** Prometheus reported `invalid_client` for both targets. Read-only Admin API access to the isolated VMware Keycloak realm `streaming` confirmed that client `streaming-prometheus` is not registered. A registered secret, client authentication mode, service account, roles, scopes, audience or secret match therefore cannot be evaluated.
- **PASS — endpoint isolation:** the scrape configuration uses the internal Keycloak token endpoint `http://keycloak:8080/realms/streaming/protocol/openid-connect/token`; no production endpoint was contacted. The failure is OAuth client authentication, not a blackbox probe.
- **Provisioning gap:** repository search found no supported provisioner for this monitoring client. `prepare-phase426b-customer-env.py` generates a monitoring secret file and renders the `streaming-vue` browser client, but does not register `streaming-prometheus`; the development realm fixture also has no such client. Existing deployment playbooks do not add it.
- **NOT RUN:** secret synchronization, OAuth scopes/audience validation, Stream Service/Gateway authenticated scrape recovery, playback metric verification, Grafana/dashboard acceptance and Prometheus outage/recovery test. Creating a missing client would change Keycloak clients, which this acceptance instruction forbids.
- **Evidence:** `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/monitoring-oidc-client-check.json`. No user, client, realm, application service, credential value or production endpoint was modified or exposed.

**Disposition:** final monitoring acceptance remains **BLOCKED** until an authorized provisioning path for the isolated monitoring service client is supplied. Alertmanager remains deferred; edge delivery remains separately deferred/out of scope.

#### Phase 4.4C.4D.3 — OAuth client provisioning and VMware monitoring runtime (2026-12-19)

This follow-up resolves the preceding missing-client blocker in the isolated VMware realm only.

- **PASS — focused provisioner tests:** `python3 -m unittest scripts.tests.test_provision_streaming_prometheus_client` (2 tests). The reusable procedure is `scripts/provision-streaming-prometheus-client.py`; it refuses any Keycloak container outside the exact isolated project, creates only when absent, and validates rather than overwrites an existing client.
- **PASS — Keycloak client:** confidential `client-secret` client credentials, service account enabled, browser/implicit/direct grants disabled, default scope `streaming-api-audience`, token audience `streaming-api`, matching dedicated monitoring secret; no administrative/client role grants. Provisioner returned created-and-validated, then a second run returned existing-client-validated. Token claims were checked without recording token contents.
- **PASS — authorized scraping:** Stream Service, Camera Gateway, Agent, PostgreSQL, Keycloak PostgreSQL, Kafka, Redis, MediaMTX, host, cAdvisor and Prometheus targets reported UP. Unauthenticated metrics requests to Stream Service and Camera Gateway were rejected. A client-credentials token without tenant membership received HTTP 404 from the protected camera business API.
- **PASS — telemetry:** host CPU/memory, container CPU/network, positive MediaMTX per-path RX/TX bytes, Agent FFmpeg CPU/RSS, playback application-served bytes and playback session gauge series were present. A short authorized PRIVATE HLS playlist and segment succeeded; a five-minute application-byte increase was positive. Session gauges returned to zero after the smoke ended.
- **PASS — Grafana:** service healthy, Prometheus datasource health `OK`, and the four provisioned dashboards were present: Camera Telemetry, Containers, Infrastructure and Platform Overview.
- **PASS — outage/recovery:** authorized PRIVATE HLS playlist and segment succeeded while only Prometheus was stopped. Prometheus restarted healthy and Stream Service/Agent targets returned UP.
- **PASS — application preservation:** all 15 application containers remained running with unchanged IDs. No application restart, upgrade, rebuild or volume operation occurred.
- **DEFERRED — Alertmanager:** intentionally stopped by instruction. **DEFERRED / NOT APPLICABLE — streaming-edge-delivery:** the host collector is not installed in this local VMware topology; public edge accounting is out of scope. No new collector was introduced.
- **Evidence:** `acceptance-evidence/phase44c4d-upgrade-rollback-20261219/monitoring-runtime-acceptance.json`. Credentials, tokens and client secret values were not recorded.

**Disposition:** VMware monitoring runtime acceptance is **PASS WITH DEFERRED TARGETS**. No production host or production identity provider was contacted.
