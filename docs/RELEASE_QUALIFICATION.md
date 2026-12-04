# Streaming local release qualification

This file tracks local release readiness, not a GHCR publication or production release. Detailed commands are in [LOCAL_RELEASE_PROCEDURE.md](LOCAL_RELEASE_PROCEDURE.md).

| Qualification item | Result | Record |
|---|---|---|
| Seven application image mapping | PASS | Camera, Stream, Identity, WebSocket, Gateway, Ingest Agent and Broadcast Player names align across builder, Compose variables and manifest validators. |
| Local build mode | PASS / not executed | Uses Docker Engine BuildKit `docker build`, local version tags, local image IDs, clean source commit, unique output, collision refusal, lock, incomplete marker and disk guards. |
| GHCR build/publish mode preserved | PASS / not executed | Workflow remains manual-only, requires `STREAMING_RELEASE_ENABLED=true`, and keeps digest-pinned schema 1 output and Buildx attestations. No registry login or push occurred. |
| Source and artifact identity | PASS / not built | Local manifest records source commit/tree and player build configuration fingerprint. Exact local image IDs are required at deployment. |
| Image overwrite protection | PASS / static | Existing local image tags and release directories fail closed. No tag was created or replaced. |
| Partial build behavior | PASS / static | Missing image/manifest completion leaves a `BUILD_INCOMPLETE` marker and any partial tags are retained. Reuse is refused; no automatic cleanup. |
| Partial GHCR publication behavior | PASS / manual recovery only | The remote publisher checks all tags before starting and refuses to overwrite existing tags. A mid-publication failure can leave a subset published; rerunning that version fails closed. Operator must inspect the package set and use a new approved release version; no automated delete or resume occurs. |
| Two-release storage plan | PASS / estimate | About 18–22 GiB planned for two image sets plus incremental caches/temp data. Gate: 28 GiB free before starting, 10 GiB minimum during build. Actual build-space delta NOT RUN. |
| Base-input reproducibility | BLOCKED / limitation | Source commit and local output IDs are fixed, but upstream base tags and distro package resolution are not fully digest/snapshot pinned. This is deployment reproducibility, not a bit-for-bit rebuild guarantee. |
| Ansible version | BLOCKED | Pinned `ansible-core==2.18.6` venv install could not complete; semantic syntax validation is pending. |
| Local image ID validation | PASS / focused test | Unit test verifies local tags, IDs and manifest consistency against a mocked Docker inspect. Actual seven images are NOT RUN. |
| Local Compose image resolution | NOT RUN | No local release images exist yet. |
| GHCR workflow execution | NOT RUN | No workflow trigger, GHCR login, tag or publication. Repository settings remain untouched. |
| Deployment rehearsal | NOT RUN | No containers, migrations, Nginx changes, networks, volumes or backups were created by this phase. |

## Promotion rules

- Local release: build only from a reviewed clean commit; retain manifest and exact Docker image IDs; run the local secret/Compose preflight; deploy only with the unique Phase 3.8D project and loopback ports.
- GHCR release: requires explicit future approval, repository environment reviewers and `STREAMING_RELEASE_ENABLED=true`. It must remain a separate release artifact and deployment mode.
- Never infer rollback safety from image tags alone. Review Flyway compatibility; restore databases only with explicit operator authorization.
- Do not delete old releases, images, volumes or caches without an explicit cleanup decision.
