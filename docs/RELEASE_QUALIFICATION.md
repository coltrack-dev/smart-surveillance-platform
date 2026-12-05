# Streaming release qualification

This document tracks local release and single-host deployment qualification, not public production approval.

## Current result (2026-12-06)

| Qualification item | Result | Evidence / limitation |
|---|---|---|
| Seven-image release mapping | **PASS** | Camera, Stream, Identity, WebSocket, Gateway, Ingest Agent and Broadcast Player match builder, manifest and Compose references. |
| Local release build and provenance | **PASS** | `.3` and `.7` are complete local releases with source commit/tree metadata, coordinated manifests and verified Docker image IDs. Builds were performed sequentially without GHCR publication. |
| Manifest and local image-ID validation | **PASS** | Seven `.3` and seven `.7` application image IDs were verified. Physical-host import also verified all pinned infrastructure images. |
| GHCR publication workflow | **NOT RUN** | The separate manual workflow remains available. No remote workflow, registry login or publication was performed for the local releases. |
| Local source/build reproducibility | **PASS with limits** | Clean source and artifact identity are recorded. Upstream base tags and package repositories are not all immutable snapshots, so independent rebuilds are not guaranteed bit-for-bit. |
| Disk guards and cache retention | **PASS** | Local builder enforces 28 GiB free before build and at least 10 GiB during builds, checking Docker and containerd storage filesystems. Verified builds retained caches and old releases. |
| Ansible toolchain and deployment | **PASS** | Pinned Ansible Core 2.18.6 was used; syntax/inventory validation and local/remote deployment paths were exercised. |
| Isolated VMware deployment | **PASS** | Phase 3.8D created the isolated local rehearsal, completed migrations/readiness, OIDC and PRIVATE playback checks. |
| Physical-host offline deployment | **PASS** | `.3` application images plus five pinned infrastructure images were transferred/imported and verified on `iMac18-2`; no registry was needed. |
| Upgrade, idempotency and rollback | **PASS** | `.3` → `.7`, `.7` reconciliation, and rollback to `.3` passed. The active host remains on `.3`; data and volume continuity passed. |
| Playback during transitions | **NOT MEASURED** | A continuous probe ended without aggregate output. No zero-downtime claim is supported. |
| Backup restoration on physical host | **DEFERRED** | Protected pre-upgrade archive integrity passed; actual restore on the physical host has not been qualified. |
| Capacity qualification | **DEFERRED** | The short synthetic 10-Camera/25-viewer VM run is not a sustained or physical-host capacity guarantee. |
| Production deployment | **OPEN GATES** | Real DNS/TLS, firewall/source boundary, production secrets, off-host backups, measured recovery, monitoring installation and deployment-specific media sizing remain. |

Detailed execution records: [Phase 3.8D](PHASE_3_8D_REPORT.md), [Phase 3.8E](PHASE_3_8E_REPORT.md), [Phase 3.8F.1](PHASE_3_8F1_REPORT.md), and [Phase 3.8F.2](PHASE_3_8F2_REPORT.md). The [local release procedure](LOCAL_RELEASE_PROCEDURE.md) and [remote deployment guide](REMOTE_HOST_DEPLOYMENT.md) contain operator instructions.

## Promotion and rollback rules

- Build from a reviewed clean commit and retain the coordinated release manifest, all seven application images, and source provenance.
- For offline deployment, retain the infrastructure image bundle and its SHA-256 inventory as well.
- Keep current and previous accepted images/manifests. Do not overwrite release tags or remove old artifacts automatically.
- Before upgrade, validate the manifest/image IDs, protected configuration, backup, project identity and migration compatibility.
- Image rollback does not reverse database migrations. Restore a database only through the reviewed recovery process and with the matching preserved media credential encryption key.
- Do not perform broad Docker cleanup. Identify exact unreferenced images/caches and obtain approval before deletion.
- Keep GHCR publishing separate from local releases. Publication requires explicit authorization and the repository's configured Environment controls.
