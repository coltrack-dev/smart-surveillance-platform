# Phase 4.2B.6d.1 — Automated Upgrade and Rollback Engineering

**Implementation status: transition preflight and customer-platform transaction gates implemented; final same-release customer runtime acceptance BLOCKED before installer execution.** The existing v4.2.6-demo.1 deployment was not changed. No release images were built, retagged, removed or downloaded. Phase 6d.1/6d.1a remain open pending the actual installer protected-playback gate and post-state comparison.

## Accepted implementation checkpoint

- Local checkpoint commit: `8b490320e9eb44a95196481bbc1ae0456bbabd7f` (`feat(deployment): checkpoint phase 4.2B staging installers`). This contains the reviewed Phase 4.2B.6c installers, provisioning, protected-ingress acceptance tooling and reports. It excludes release artifacts, credentials, encrypted archives, generated evidence, data directories, build output and unrelated uncommitted files.
- The accepted source checkpoint and manifest remain `3d307707b4165a5862102e20f9b8ae35e503f990` and SHA-256 `4843cb4598290d4ec1cfdff891c55771ffbe1c952565446b15f303beaf8f312b`. The manifest was not modified.
- The previously unrelated/untracked evidence, data, model, build directories and historical encrypted backup remain unstaged. No push was performed.

## Lifecycle changes

`scripts/phase38f2/release-transition.py` extends the Phase 3.8 transition tooling rather than adding a second deployment runner. It validates the target manifest artifacts and checksums, target release/source identity, scope-specific image inventory, local Docker image IDs, and first-party OCI source-revision labels. It emits a secret-free plan for `external-gateway`, `gateway-agent`, or `customer-platform`.

Migration policy is fail-closed:

- Identical migration-inventory fingerprints are classified as `no-schema-change`.
- A changed inventory requires a JSON review bound to the exact from/to release versions, source revisions and migration fingerprints.
- The review must classify the transition as `proven-backward-compatible` and include owner, timestamp and evidence. The target must be declared forward-compatible.
- Image rollback after schema changes additionally requires `rollbackCompatible: true`. `unverified`, `incompatible` and `destructive` classifications are rejected. No automated database restore is offered.
- Every rollback, including a no-schema-change rollback, separately requires an exact release-pair application/state compatibility review and a known-good target history entry. Matching migration fingerprints alone never authorize rollback.
- Rollback requires the selected target to appear in the maintained known-good release history. The customer Ansible workflow records a release only after health and protected playback acceptance.

`deploy/ansible/deploy-streaming.yml` now runs this preflight before the existing encrypted backup and pending-journal/service transition. The journal records source, target, scope and phase; release status records manifest and migration identities. The existing backup, ordered migrations, readiness polling, PRIVATE playback gate and journal clearing remain the transaction boundaries. Existing project-specific Compose images, worktrees and release directories are retained; no cleanup is added.

The External Gateway and customer Agent installers now accept a selected release manifest, verify its `SHA256SUMS`, choose image references from that manifest and check local image IDs before starting/replacing services. The Agent's existing certificate, installation identity and config paths remain explicit inputs and are not regenerated as part of selecting an image. Gateway/Agent cross-version combinations must be listed as exact accepted version pairs in a compatibility contract; unlisted pairs fail closed in the transition verifier.

## Supported operating procedure

For the customer platform, use the existing Ansible playbook and inventory. Supply the target manifest/image environment, local offline bundle when applicable, protected secret/config files and PRIVATE playback credentials as in [`Phase 4.2B.6c.2b`](PHASE_4_2B_6C2B_REPORT.md). The playbook validates the manifest and local images, preflights the migration review, requires encrypted backup inputs for an existing deployment, writes its pending journal, deploys without building/pulling in local mode, waits for readiness, performs protected playback, records status/history and clears the journal only after acceptance.

For External Gateway, invoke `deploy/ansible/install-external-gateway.yml` with `required_gateway_release_manifest` and `required_gateway_active_agent_release_version`, retaining the existing `gateway_install_root`, project name, runtime PKI, installation UUID, tenant mapping and registry state. For Agent, invoke `deploy/ansible/install-phase426b-customer-agent.yml` with `required_customer_agent_release_manifest` and `required_gateway_active_release_version`, retaining the current Agent identity/config paths. Both installers validate manifest checksums and local image IDs before replacement. If versions differ, provide a versioned `required_gateway_agent_compatibility_contract` that lists the exact pair and links its acceptance evidence. Run the transition verifier for the affected scope with explicit `--active-*` and `--target-*` version arguments before either playbook. Do not transition Gateway and Agent independently to an unlisted compatibility pair.

Same-release validation command (using a mode-restricted current-status JSON produced by the installer):

```sh
python3 scripts/phase38f2/release-transition.py \
  --scope customer-platform \
  --target-manifest release-artifacts/v4.2.6-demo.1/release-manifest.json \
  --current-status /protected/install-root/streaming-release-status.json \
  --check-images
```

For rollback, also pass `--rollback --known-good-history /protected/install-root/streaming-known-good-releases.json --rollback-review /protected/rollback-review.json`. If migration inventories differ, supply `--migration-review` with the exact transition-specific classification as well. Do not run a previous binary against a changed schema unless both reviews prove migration and persisted-state compatibility. If schema restoration is required, stop the application transition and use a separately reviewed database restore plan; restore is not an ordinary image rollback.

The Gateway and Agent are separate Compose projects and can be changed independently after pair compatibility preflight. Customer platform maintenance does not require stopping the VMware Gateway. Gateway maintenance does not stop iMac ingest or local loopback playback; external browser availability is expected to be interrupted while Edge/Gateway is unavailable. The Agent should be upgraded/restarted only after the target Gateway is available and the exact pair is accepted.

## Backup and recovery rules

The existing encrypted backup script captures Streaming and Keycloak PostgreSQL dumps, Kafka topic/ACL/group metadata, protected environment/configuration and checksums. It does **not** capture Kafka records/offsets or PostgreSQL/HLS Docker volume data. Its README requires a quiesced, encrypted off-host cold snapshot of the Kafka volume for records/offset recovery. Persistent volumes remain attached during ordinary image rollback. No automated destructive restore or migration reversal is performed. A restore must be an explicit operator recovery, after data loss scope and target database state are reviewed.

An interrupted customer deployment resumes only the exact journaled release with `streaming_recover_interrupted=true`. A failed readiness or protected playback gate leaves the journal and does not mark the new release known-good. Operators must inspect sanitized diagnostics and either resume that exact release or execute a separately preflighted compatible transition; the workflow does not automatically roll back databases.

## Validation

- PASS — `python3 scripts/phase38f2/test_release_transition.py`: 9/9 focused tests. Covers unchanged schemas, missing/mismatched review, rejected migration classes, separate rollback state compatibility, local image mismatch, and Gateway/Agent pair allowlisting.
- PASS — Python bytecode compilation for the transition helper and its tests.
- PASS — Ansible 2.18.6 syntax checks for the customer, Gateway and Agent playbooks.
- PASS — read-only iMac customer-platform preflight against the installed `.1` status, manifest, imported Docker images and OCI revision labels; result `same-release-no-op`, `no-schema-change`.
- PASS — read-only iMac Agent-scope preflight against the same manifest and actual local Agent image identity.
- PASS — Docker Compose `config --quiet` for customer Agent and External Gateway using nonsecret temporary interpolation files.
- NOT RUN — actual `--check-images` against the remote iMac/Gateway Docker daemons, full same-release Ansible invocation after these lifecycle changes, and cross-version rollout/rollback. This phase does not build `.2`; no distinct target manifest exists to exercise a genuine cross-version transition.
- NOT RUN — `nginx -t`; Nginx config files were not changed. No service was started, stopped or replaced in this phase.
- PASS — final `git diff --check` (see closeout status).

The release transition helper and customer Ansible workflow are prepared for a fresh same-release no-op and negative preflight run on the physical iMac. The earlier Phase 6c.3 70.28-second repeat-install result is historical evidence; it is not claimed as an execution of this new transition gate.

## Phase 4.2B.6d.1 — final customer runtime acceptance preflight (2026-12-15)

- **PASS — pinned Ansible preflight:** Ansible 2.18.6 exists at `$HOME/.local/share/smart-surveillance/ansible-control-2.18.6/bin/ansible-playbook`; PATH absence was not an availability blocker. Syntax checks passed for `deploy/ansible/deploy-streaming.yml` and `deploy/ansible/install-phase426b-customer-agent.yml` with a private temporary local directory. The earlier OIDC restoration entry's statement that Ansible CLI was unavailable is superseded.
- **PASS — targeted tests:** lifecycle 10/10, release transition 9/9, Agent tunnel helper 6/6, OIDC refresh helper 7/7. Python compilation, Node `--check` and `git diff --check` passed. These checks do not constitute runtime installer acceptance.
- **PASS — sanitized pre-install baseline:** `acceptance-evidence/phase426b-6d1-20261215/customer-baseline.json` (mode 0600) records container/image IDs, four persistent volumes, successful Identity/Camera/Stream migrations through V6, tenant/camera/broadcast/membership state, installation UUID, certificate fingerprints, protected-file metadata/fingerprints, external strict-TLS status, internal JWKS status, release status and pending-journal state. No protected file contents or tokens are included.
- **Prior staging membership change:** before this baseline, the existing `phase426b-owner` principal's ACTIVE OWNER membership for tenant `776a1197-d333-4a5a-bcbd-2fb7463b1406` was restored using its OIDC `sub`, without changing the account password or regenerating credentials. The baseline explicitly records this as an existing prior change. The reason the membership row was absent is **unknown**; duplicate staging email principals in current data are evidence of ambiguity, not proof of cause. Historical membership preservation is not claimed.
- **BLOCKED — mandatory backup prerequisite:** read-only inspection found no pre-mounted protected off-host backup destination and no existing GPG recipient key in the staging operator/root keyrings. The maintained playbook requires `streaming_backup_destination`, `streaming_backup_gpg_recipient` and backup environment inputs for any existing deployment before it writes the pending journal or changes services. The backup helper additionally requires a pre-mounted directory with mode 0700 (no group/other access) and a usable existing recipient key. No key was generated/imported, no backup was attempted, and the installer was not invoked. The realm import file was subsequently corrected from mode 0664 to 0600 under explicit user authorization; SHA-256 remained `5e0841e35ee9d1f03c90f641bfa1181076b213371c73f14e119ea6261126effe` and owner remained `1000:1000`. Evidence: `acceptance-evidence/phase426b-6d1-20261215/realm-permission-correction.json`.
- **Customer installer and protected HLS gate: NOT RUN.** Consequently there is no installer duration/Ansible recap or post-install comparison. Do not close Phase 6d.1/6d.1a based on the previous API-only OIDC smoke. Gateway and Agent lifecycle acceptance remain historical accepted results and were not repeated.
- **Required operator input to resume:** provide the path and mount identity of the already provisioned encrypted off-host destination (mounted on iMac, mode 0700), plus the fingerprint and importable public-key file for an already available GPG recipient key. Do not send private keys or credentials. The realm mode correction is complete. Once backup inputs are provisioned, repeat fresh browser PKCE, transfer token state using the protected mode-0600 workflow, run the complete `.1` customer playbook with late OIDC refresh, and verify actual protected HLS playback before reporting closure.

## Backup admission policy review (2026-12-15)

The former unconditional admission rule treated every existing install as requiring a new backup before the transition, without distinguishing an operation that provably makes no protected changes. `scripts/phase38f2/deployment-operation.py` now classifies fresh install, verified same-release no-op, same-release reconfiguration/repair, upgrade, rollback, database migration, interrupted recovery, and uncertain state. Only fresh install and a fully verified no-op may omit a new backup. Rollback and interrupted recovery remain backup-gated; recovery must still name the exact release/source/manifest in the pending journal. Any missing fingerprint or inconsistent evidence is `uncertain` and requires backup.

A no-op requires the target and installed manifest checksums to match the accepted status; the release validator to verify `SHA256SUMS`, manifest and local image identities; runtime image IDs to match the manifest; Compose service hashes to match the running containers; protected configuration input fingerprints (content, owner and mode) to match; migration inventory and verified migration state to match; all expected services to be healthy; no pending journal; and prior playback/known-good status. A verified no-op ends the play before protected configuration writes, journal updates, Compose reconciliation, migration startup or status/history writes. It is a read-only classification result, not a playback acceptance run.

The captured `.1` status lacks the manifest SHA, deployment configuration fingerprint, migration inventory fingerprint, verified migration marker and recorded live Flyway history needed by this policy. Running the classifier against the captured baseline returns `uncertain` / `backupRequired: true`; matching the release version and source alone does not exempt it. The customer installer has not been rerun.

Focused regression is `python3 scripts/phase38f2/test_deployment_operation.py` (16 tests), including live Flyway history mismatch, configuration content/mode drift, image mismatch, unresolvable configuration references, missing migration history and exact pending recovery. **PASS:** customer and Agent Ansible 2.18.6 syntax checks, Python compilation, and `git diff --check`.

For Phase 6d.2 customer platform admission, prepare on iMac: a mounted off-host encrypted backup target, with `BACKUP_DESTINATION` pointing at the actual mount and directory mode 0700; an existing recipient public key available in the Ansible remote execution user's keyring, with its exact fingerprint supplied as `BACKUP_GPG_RECIPIENT`; and `streaming_backup_extra_environment` mapping the protected backup inputs and their `*_FILE` paths. The backup helper validates the mount, recipient and protected inputs and writes an encrypted archive before service changes. Separately capture an encrypted, quiesced off-host cold snapshot of the Kafka volume when record/offset recovery is in scope; the helper's database/configuration archive does not contain database/HLS volumes or Kafka records/offsets. Do not generate or import new keys as part of routine release admission.

## Phase 4.2B.6d.2 requirements — distinct v4.2.6-demo.2

Create a new clean release from a new source checkpoint with a new immutable manifest and image IDs; retain `.1` tags/images and artifacts. Before rollout, review the `.2` migration inventory against `.1` and provide an exact-pair migration review; no review may infer rollback safety from fingerprints alone. If a migration is not reversible/backward-compatible, test upgrade and rollback against isolated copied data and provide a separately reviewed restore plan; never restore over staging automatically.

Acceptance must exercise real `.1` → `.2` transitions without retagging IDs: Gateway-only upgrade, customer platform upgrade, Agent compatibility transition, exact image/OCI identity, transactional pending/recovery behavior, service readiness and protected browser playback. Then perform an actual rollback to the preserved `.1` images only if the schema review permits it, measuring interruption duration and verifying tenants, Cameras, users, credentials, installation UUID, Gateway registry, volumes/recordings and local ingest/playback continuity. Also qualify Gateway maintenance with local playback active, Agent reconnect, protected external playback after both directions, an injected target-image preflight rejection and recovery from a deliberately interrupted isolated rehearsal. Capture container/image/volume/config/certificate fingerprints and complete `git diff --check`/targeted validation. Do not use a `.1` → `.1` retag as upgrade evidence.

## Remaining limitations

The current accepted `.1` installation was not changed to stamp its historic manifest fingerprint into its existing status file. A same-version preflight safely falls back to the target manifest's fingerprint; a cross-version transition from this older status requires an explicit reviewed migration declaration. The current `.1` Gateway/Agent pair is recorded in `deploy/release-compatibility/phase426b-staging.json`; no `.2` pair or real cross-version status exists. Gateway/Agent installers do not yet maintain independent pending journals and known-good history or automatically revert a failed process replacement; their cross-version transaction/recovery remains a required 6d.2 implementation gate. Backup archive restore is not runtime-qualified. Exact `.2` rollout interruption, rollback, migration compatibility, and repeatability remain Phase 6d.2 acceptance gates.


## Customer OIDC smoke authentication restoration (2026-12-15)

The remaining smoke-token blocker was not Keycloak or TLS availability. The temporary local acceptance state from 6c had expired: the workstation had no DNS entry for `browser.phase426b.test`, no SSH SOCKS listener, no isolated Chromium NSS trust profile, and no local copy of the protected owner credentials. After rebuilding that access path, the existing `phase426b-owner` authenticated successfully. The Camera API still failed because its authenticated Identity membership endpoint returned an empty list; the existing staging tenant had no active membership for the owner's current OIDC `sub`.

The existing staging owner bootstrap state and account were preserved. Using the OIDC `sub` from a successful browser login, the existing bootstrap helper restored only the ACTIVE OWNER membership for the existing account and tenant `776a1197-d333-4a5a-bcbd-2fb7463b1406`. It did not reset or regenerate credentials. A subsequent fresh browser login completed Authorization Code + PKCE S256 using client `streaming-vue`, the exact redirect `https://browser.phase426b.test/`, canonical issuer `https://browser.phase426b.test/realms/streaming`, and audience `streaming-api`. The actual authenticated `GET /api/v1/cameras` returned HTTP 200.

`frontend/tests/phase426b-oidc-smoke.mjs` now provides the repeatable browser workflow. It requires an existing owner credential JSON file with mode `0600`, uses a fresh Chromium context with strict TLS, records only an Authorization Code + PKCE S256 token response, verifies issuer/audience and Camera API authorization, and writes access/refresh tokens atomically to a mode-`0600` file without printing them. The staging hostname is mapped only inside Chromium and reaches iMac loopback ingress through an SSH SOCKS4 tunnel. The public OIDC discovery document was separately fetched from iMac through VMware Edge using the staging CA with strict TLS; issuer, authorization, token and JWKS endpoints all matched the canonical HTTPS origin.

The former `refresh-oidc-smoke-token.py` password-grant implementation has been replaced. When `streaming_refresh_oidc_smoke_token=true`, the customer playbook refreshes the browser-issued refresh token immediately before the protected playback gate. The helper connects to the canonical HTTPS token endpoint with the staging CA and canonical hostname/SNI, verifies issuer and `streaming-api` audience, requires at least 120 seconds of remaining access-token lifetime, and atomically replaces the mode-`0600` token state. This workflow neither enables nor uses Direct Access Grants/password grant.

Operator sequence:

```sh
install -d -m 700 /tmp/phase426b-auth
(umask 077; ssh imac-staging 'sudo -n cat /opt/smart-surveillance/streaming-v4.2.6-demo.1/config/owner-bootstrap-credentials.json' > /tmp/phase426b-auth/owner-credentials.json)
scp imac-staging:/opt/smart-surveillance/streaming-v4.2.6-demo.1/operator/browser-ca/ca.crt /tmp/phase426b-auth/browser-ca.crt
mkdir -m 700 -p /tmp/phase426b-browser-home/.pki/nssdb
certutil -N --empty-password -d sql:/tmp/phase426b-browser-home/.pki/nssdb
certutil -A -d sql:/tmp/phase426b-browser-home/.pki/nssdb -n phase426b-staging-ca -t 'C,,' -i /tmp/phase426b-auth/browser-ca.crt
ssh -N -D 127.0.0.1:1080 imac-staging
```

In another terminal run `PHASE426B_OWNER_CREDENTIAL_FILE=/tmp/phase426b-auth/owner-credentials.json PHASE426B_SMOKE_TOKEN_FILE=/tmp/phase426b-auth/oidc-smoke-token.json PHASE426B_BROWSER_HOME=/tmp/phase426b-browser-home node frontend/tests/phase426b-oidc-smoke.mjs`. Copy the resulting file with `scp -p /tmp/phase426b-auth/oidc-smoke-token.json imac-staging:/tmp/phase426b-oidc-smoke-token.json`. Run the existing customer playbook with `required_playback_smoke_token_file=/tmp/phase426b-oidc-smoke-token.json`, `streaming_refresh_oidc_smoke_token=true`, `required_playback_smoke_oidc_client_id=streaming-vue`, `required_playback_smoke_oidc_token_url=https://browser.phase426b.test/realms/streaming/protocol/openid-connect/token`, `required_playback_smoke_oidc_issuer=https://browser.phase426b.test/realms/streaming`, `required_playback_smoke_oidc_ca_file=/opt/smart-surveillance/streaming-v4.2.6-demo.1/operator/browser-ca/ca.crt`, and `required_playback_smoke_oidc_connect_address=192.168.50.39`. The playbook's late refresh task issues a new access token immediately before playback. Remove the local and remote token-state files after acceptance.

**Current verification:** strict-TLS OIDC discovery PASS; existing account login PASS; PKCE S256 and exact redirect PASS; missing membership diagnosed and restored for the existing staging owner; fresh access token PASS (300 seconds); authenticated Camera API PASS (HTTP 200), both before and after refresh; PKCE refresh-token grant PASS with TLS verification and 300-second lifetime. No Gateway/Agent/customer installer, image build, release, playback gate, commit or push was run for this restoration. The isolated browser and token material were removed after validation. Broad tests and customer installer execution remain NOT RUN.
