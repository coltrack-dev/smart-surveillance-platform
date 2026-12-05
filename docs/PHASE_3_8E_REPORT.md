# Phase 3.8E — Local Upgrade and Rollback Qualification

**Status: PASS — local upgrade and application rollback qualified.** This is an isolated VMware/Compose rehearsal, not production deployment or capacity qualification.

## Baseline and provenance

The accepted Phase 3.8D report and baseline documentation were already committed separately as `bbf816b37056547d57df4622f1ca29f34be5e018` and `252e33d`. The accepted baseline was `v3.8.0-local.3`, source `d734284638a9325241068939ba9fbe9081acb997`, project `phase38c-r38d3-20261205`, state `/tmp/phase38d-state-20261205`. Phase 3.8D evidence records successful OIDC authentication and PRIVATE playback before this phase. The baseline manifest and all seven images were retained.

The qualified candidate was `v3.8.0-local.7`, built from clean source revision `b61883978472ca22192a9235ca695753e3a5be43`; manifest and image environment are under `/tmp/phase38e-release-artifacts/v3.8.0-local.7`. `.7` includes the reviewed local encrypted-backup corrections and has accurate source metadata. No application image was rebuilt during rollback. A deployment-only fix selects the active release's backup helper for local rollback to a legacy release; it is commit `c9403f6e2958547813ecf437760751ebffb20778` (`fix(deployment): use active backup helper for local rollback`). Ansible syntax validation passed after this correction.

| Application image | `.3` image ID | `.7` image ID |
|---|---|---|
| Camera Service | `ea461075d5b6e952cc028ff2ff3a86c66ea4e218af1a0532779135e055efb383` | `7534cc37012e540d18a325e75acddb8f8ea3740927260a2b1aee8d7d00ec7eab` |
| Stream Service | `d40058fb38140d2d8ece70b310797c1449746bdee993f2509f1f758a537e7972` | `e3176f6f10747b0876c3a35cdf51f4306d2115ee109f60cd8f0454cac2306440` |
| Identity Service | `cfadc412b9674da25cc0df5c0f74f2705de42155d572c72a35a340356c7b51d0` | `36ceff5d552b7173a66b3a3d0f41225c81eb3f012c63299b83c6becbcf9d7c36` |
| WebSocket Service | `14a75b7477dac8a801a5b847df4bdd7d694de11c6b9309a5d5fa1ce76c18a523` | `4da5640f989cedcad5c809701463cd40ce04eb1be7ae38897946970f4be1d3e8` |
| Camera Gateway | `da93c5a2eb7fd39282fc69bd61bfd279d04602bbaa61654dc3fb594332a2bb75` | `a8007a81476bdc9a3715c2ef6d21e47a62ce6cc9064ff5f65cd12ff485f19866` |
| Video Ingest Agent | `667fd35c01ca7cfc4e57650ac34b97aa7116c203e566202f6a77c5c70064b490` | `41ddbd560b7b3f11e3e5081e745666aa95c2f9ef8a572176678c25db20b14ea8` |
| Broadcast Player | `cad843ee3c1295ab730adb1d8eff4bfe69a4903e151297aaa6241e0e42593e7d` | `25ba561b7aa43cf4e5d9282b16c7a7bee73d6ed18ee21f9a9f27674c0022cc86` |

Both manifests were validated against local Docker image IDs. The rollback manifest check reported seven application images and the expected `.3` revision. No registry was used.

## Acceptance results

| Check | Result | Evidence |
|---|---|---|
| Baseline preservation and OIDC/PRIVATE playback | PASS | Reused the accepted Phase 3.8D baseline evidence; synthetic fixture and isolated project identifiers were checked before deployment. No maintained or unrelated environment was targeted. |
| Upgrade preflight and backup | PASS | Local lock wrapper serialized deployment. Release manifest, image IDs, secret/config files, Compose render, project isolation and migration acknowledgement passed before mutation. Ansible created a pre-upgrade encrypted backup. Archive mode was `0600`; decrypt and tar listing integrity checks passed. |
| Upgrade `.3` → `.7` | PASS | Automated Ansible deployment completed in **286.65 s**. All 13 services were running; readiness gates and authenticated PRIVATE playback smoke passed. Status recorded `.7` and source `b618839…`; pending journal cleared only after acceptance. |
| Upgrade service availability | FAIL for zero-downtime criterion | A one-viewer, 360.02-second request sample overlapping the transition recorded 331 requests and 113 failures (34.14%), p50 22.88 ms, p95 60.08 ms, and 3,382,609 bytes. The exact contiguous outage duration was not measured. The release is functionally successful but this replacement deployment is not zero-downtime. |
| Rollback `.7` → `.3` | PASS | The rollback used the validated local Ansible playbook and completed in **288.00 s**. Its encrypted pre-rollback backup passed decrypt and tar-list integrity checks. All 13 services returned to running/readiness state; PRIVATE playback smoke passed and the journal cleared. |
| Image rollback and database compatibility | PASS | `.3` manifest resolved to all seven original `.3` IDs. No database restore was performed. No migration files differ between `.3` and `.7`; latest successful Flyway versions after rollback were Identity 6, Camera 6 and Stream 6. Image rollback does not reverse migrations. |
| Persistent and application data continuity | PASS | Existing volumes remained attached: `streaming-db-data`, `streaming-keycloak-db-data`, `streaming-kafka-data`, and `streaming-hls-data` within the isolated project. DB/Kafka volume creation times predate this qualification. Post-rollback synthetic counts matched baseline: 1 tenant, 1 Camera, 1 Broadcast, 2 media credentials, 1 Stream consumer lease, 0 viewer sessions. |
| OIDC and authorized playback after rollback | PASS | Rollback's authenticated PRIVATE HLS smoke obtained/used the synthetic viewer authorization and retrieved playlist and segment before session release. |
| Unauthorized access and endpoint isolation | PASS | Loopback HTTP checks: unauthenticated PRIVATE session admission `401`; internal media-auth callback `401`; Prometheus endpoint `401`; player frontend `200`. Gateway/player/Keycloak remain loopback-bound; MediaMTX has no host port binding. |
| Release and failure preconditions | PASS | Reused focused evidence: incomplete manifest, image-ID mismatch and missing image are rejected; missing backup inputs and missing migration acknowledgement stop before deployment mutation. Exact-release interrupted-journal guard was exercised. |
| Interrupted rollout recovery | NOT RUN | No deliberately interrupted service rollout was induced. Recovery remains constrained to the exact journaled version and source revision. |
| Controlled readiness failure | NOT RUN | Not induced; no persistent data was put at risk to manufacture this failure. |
| Restart counts and precise downtime | NOT RUN | Restart counts and contiguous unavailability seconds were not captured. The request sample demonstrates transition failures but cannot establish exact outage duration. |

Three encrypted archives are present in `/tmp/phase38e-backups`; the two actual deployment archives are `streaming-20261205T065417Z.tar.gz.gpg` (upgrade) and `streaming-20261205T070104Z.tar.gz.gpg` (rollback), both mode `0600`. Their contents are encrypted and were integrity-checked without extracting them. Kafka records and consumer offsets are not in the logical metadata archive; the Kafka data volume was preserved throughout.

## Resource observations and limits

Before/after operation checks showed 25 GiB RAM, about 16 GiB available, 4 GiB swap with approximately 380 KiB used, 85 GiB free on `/`, and 383 GiB free on `/pgdata`. A final point-in-time rehearsal sample used about 2.4 GiB container memory; notable processes were Keycloak 557 MiB, Kafka 533 MiB, Camera Service 315 MiB, Gateway 234 MiB, WebSocket 222 MiB, Stream Service 264 MiB, Identity Service 189 MiB and PostgreSQL 58 MiB. These are samples, not peaks or capacity guarantees. During the active playback sample, Agent and Stream CPU samples reached 13.40% and 7.95%, respectively.

No full regression, new image build during rollback, database restore, public ingress, or destructive cleanup was performed. Phase 3.8E local upgrade/rollback acceptance is closed; production readiness, capacity qualification and zero-downtime behavior remain outside this result.
