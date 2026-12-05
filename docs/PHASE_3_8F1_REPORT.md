# Phase 3.8F.1 — Dedicated Physical Host Deployment

**Status: PASS — `v3.8.0-local.3` is running on the isolated physical iMac and the required functional acceptance passed.** The earlier blocked preflight in this report was superseded after the `imac-staging` SSH target was supplied. The VMware deployment was not modified. No image was rebuilt, published, or pulled during deployment; `.7` remains imported but undeployed.

> Phase 3.8F.2 later deployed `.7`, reconciled it, and rolled back to `.3`; the current `.3` state and accepted operator-confirmed browser playback are recorded in [the F.2 report](PHASE_3_8F2_REPORT.md). The `.7` images remain imported and available, not active. Details below are the original F.1 checkpoint and should not be read as the current deployment state where they say `.7` was not yet deployed.

## Release and host

| Item | Result |
|---|---|
| Host | `iMac18-2`, Ubuntu 24.04.5, kernel 7.0.0-44-generic, x86_64, Core i5-7400 (4 CPUs); SSH host-key trust verified |
| Runtime | Docker Engine 29.10.1, Compose 5.8.1; Ansible Core 2.18.6 using `/usr/bin/python3.12` remotely |
| Storage | WD40EFPX HDD, `/dev/sdb2` ext4; 3.6 TiB filesystem, 24 GiB used, 3.4 TiB free. Apple APFS disk untouched. SMART health passed in host preflight. |
| Release | `v3.8.0-local.3`, source `d734284638a9325241068939ba9fbe9081acb997` |
| Candidate retained | `v3.8.0-local.7`, source `b61883978472ca22192a9235ca695753e3a5be43`; imported and verified, not deployed |
| Transport | `/pgdata/streaming-release-bundles/phase38f1-imac18-2-v3.8.0-local.3-and.7`; transferred to `/var/tmp/phase38f1-release-bundle`; checksums and all 14 application image IDs verified on target. The bundle contains the five pinned infrastructure images and offline Compose overlay. |
| Compose isolation | Project `phase38c-imac18-2`; dedicated PostgreSQL, Keycloak PostgreSQL, Kafka and HLS volumes. All application ports are loopback-bound. |

The `.3` application image IDs match the accepted manifest and Phase 3.8D/3.8E evidence:

| Image | Image ID |
|---|---|
| Camera Service | `ea461075d5b6e952cc028ff2ff3a86c66ea4e218af1a0532779135e055efb383` |
| Stream Service | `d40058fb38140d2d8ece70b310797c1449746bdee993f2509f1f758a537e7972` |
| Identity Service | `cfadc412b9674da25cc0df5c0f74f2705de42155d572c72a35a340356c7b51d0` |
| WebSocket Service | `14a75b7477dac8a801a5b847df4bdd7d694de11c6b9309a5d5fa1ce76c18a523` |
| Camera Gateway | `da93c5a2eb7fd39282fc69bd61bfd279d04602bbaa61654dc3fb594332a2bb75` |
| Video Ingest Agent | `667fd35c01ca7cfc4e57650ac34b97aa7116c203e566202f6a77c5c70064b490` |
| Broadcast Player | `cad843ee3c1295ab730adb1d8eff4bfe69a4903e151297aaa6241e0e42593e7d` |

## Acceptance results

| Check | Result | Evidence |
|---|---|---|
| SSH trust and host preflight | PASS | Connected through the existing `imac-staging` alias with host-key checking enabled. Verified Ubuntu/kernel, CPU/AVX2, RAM/swap, root HDD, Docker/Compose, Python, disk and existing listeners. No Docker socket or host security settings were changed. |
| Offline release transfer | PASS | Bundle checksum validation and destination image-ID verification passed for `.3`, `.7`, and all five infrastructure image references. No registry, GitHub Actions, GHCR, or image build was used. Deployment commands used `--pull never`. |
| Configuration and secrets | PASS | Independent staging realm, identities, credentials and tokens are protected outside Git with mode `0600`. Production endpoints remain loopback-only; no real production secrets were used. |
| Migrations and dependencies | PASS | Identity, Camera and Stream Flyway histories report successful version 6 migrations. Kafka and both PostgreSQL services are healthy; Stream logs confirm Kafka group assignment. Keycloak OIDC authentication succeeded. |
| Application readiness | PASS | Final status records 13 services, no missing services, healthy probes for Gateway, Identity, Camera, Stream, WebSocket, Agent, Kafka, Redis and both PostgreSQL services; other services are running. Pending deployment journal is absent. |
| PRIVATE playback | PASS | Official one-viewer, five-second OIDC smoke: 13 requests; 3 admission/renewal, 6 playlists, 3 segments, 1 release; zero failures; p50 29.92 ms, p95 112.22 ms, 211,592 response bytes. A synthetic H.264 source traversed Agent, scoped MediaMTX and Gateway. |
| Unauthorized access | PASS | No-token PRIVATE admission returned HTTP 401; invalid playback grant returned HTTP 401; unauthenticated protected API returned HTTP 401. |
| Frontend and management isolation | PASS | Player returned HTTP 200. Unauthenticated Gateway and Stream Prometheus returned HTTP 401; Stream readiness returned HTTP 200. Only Gateway (`28081`), player (`25173`) and Keycloak (`28180`) have host bindings, each on `127.0.0.1`; MediaMTX, HLS, databases, Kafka, Redis, callbacks and management endpoints have no host bindings. LAN-address probes to Gateway/player failed (`000`). Inspected Gateway access logs contain paths without query strings. |
| Persistence and restart policy | PASS | PostgreSQL, Keycloak PostgreSQL, Kafka and HLS volumes are attached. All 13 project containers report `unless-stopped` and restart count 0. `.3` remains active; `.7` remains available for Phase 3.8F.2. |
| Deployment idempotency | PASS | A second no-pull/no-build Compose reconciliation returned all 13 services as `Running` without recreating them. The deployment status was finalized through the existing Ansible smoke/status tasks, which cleared the pending journal only after smoke passed. |

## Resource observation

At the one-camera synthetic workload, the host had 10 GiB available RAM, 5.5 GiB used, and 380 KiB of 4 GiB swap used. Root/Docker storage had 3.4 TiB free. A three-sample `iostat -xz 1 3` observation showed CPU idle 79–82%, iowait 2.3–3.6%, HDD utilization 0–21.8%, and observed write await approximately 8.9–14.7 ms. These are light-workload observations, not capacity qualification.

`docker stats` peaked at the sample: Keycloak 569 MiB/1 GiB; Kafka 538 MiB/1 GiB; Camera 354 MiB/768 MiB; Stream 326 MiB/1 GiB; Gateway 255 MiB/768 MiB; WebSocket 243 MiB/512 MiB; Identity 228 MiB/768 MiB; Agent 45 MiB/2 GiB. The synthetic Agent publisher used about 13% CPU in the sample. Total deployment startup duration was not captured. No ten-Camera/twenty-viewer capacity claim is made.

## Corrections and limitations

- The first staging env used `BROADCAST_PLAYBACK_TTL=60`; Spring parsed this as 60 milliseconds, so grants expired before HLS authorization. The protected staging value is now `PT90S`. No application image changed.
- The initial finite synthetic RTSP publisher expired; it was restarted inside the existing Agent container. An early smoke also overlapped a Camera fixture update and observed a transient playlist 404. The deployment playbook now retries its exact PRIVATE smoke up to five times with three-second spacing and retains all admission/playlist/segment/release assertions; syntax validation passed.
- Some complete second-stage Ansible replays stopped at the Camera start task while the container remained healthy; Ansible suppressed the task detail under `no_log`. After confirming the runtime, the existing playbook was resumed at its PRIVATE smoke gate; it passed, wrote `playbackSmoke=PASS`, verified all 13 services and cleared the pending journal. The root cause of the intermittent full-replay Camera task result is not established.
- No external DNS, production TLS certificate, public firewall ingress, browser-on-a-separate-device, `.7` upgrade, GPU inference, extended soak, or ten-Camera/twenty-viewer qualification was performed. Those remain separate deployment/capacity gates.

## Commands and evidence

The main deployment invocation used the pinned Ansible environment, explicit remote host and interpreter, protected second-stage vars, and the exact `.3` manifest. The final recovery command resumed at `Verify authorized PRIVATE HLS playback through the configured TLS edge`; its seven tasks passed and the release journal records `.3`, source revision above, and `playbackSmoke=PASS`. The target-side image verifier returned `PASS` for `.3` and `.7`. No commits or pushes were made.

The reproducible transfer and deployment procedure, including the staging inventory shape and TTL guidance, is in [`REMOTE_HOST_DEPLOYMENT.md`](REMOTE_HOST_DEPLOYMENT.md). Preserve the running project and its volumes; proceed with `.7` only in the separately authorized upgrade/rollback phase.
