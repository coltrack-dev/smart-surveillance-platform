# Phase 4.2B.6c.1 — Physical staging host preparation and release distribution

**Distribution: PASS. Deployment intentionally not started.** The accepted `v4.2.6-demo.1` release was preserved, bundled, transferred to the physical iMac, imported, and verified. Existing deployments and persistent data were left intact.

## Accepted release and artifacts

- Source checkpoint: `3d307707b4165a5862102e20f9b8ae35e503f990`.
- Durable release metadata: `release-artifacts/v4.2.6-demo.1/`.
- Manifest SHA-256: `4843cb4598290d4ec1cfdff891c55771ffbe1c952565446b15f303beaf8f312b`.
- The copied manifest matches `/tmp/phase426b-release-output/v4.2.6-demo.1/release-manifest.json` byte for byte. `sha256sum -c SHA256SUMS` passed for both accepted release files.
- Distribution bundle: `release-artifacts/distribution/v4.2.6-demo.1-unified/`.
- Bundle size: 1,698,932,404 bytes apparent size (1.6 GiB allocated). Component sizes: `images.tar` 1,034,690,048 bytes; `infrastructure-images.tar` 661,925,888 bytes; `source.bundle` 2,282,620 bytes. The distribution helper `SHA256SUMS` covers all eight bundle files.
- The helper's unified schema-3 format requires the complete ten-image manifest set. Accordingly, the archive contains all seven customer Streaming images and the three Gateway role images; all six pinned infrastructure images are also included. No application images were rebuilt or substituted.

The initial export helper invocation rejected a bare commit SHA as an empty Git bundle ref after successfully writing `images.tar`. That archive was retained and reused; a complete source bundle was generated from the existing `main` ref and verified to contain the accepted checkpoint. The helper then produced the checksum inventory and infrastructure archive. The final bundle verifier passed on VMware and again on iMac after transfer.

## Host preflight

| Host | CPU and memory | Filesystem and Docker | Network |
|---|---|---|---|
| VMware (`VMware-Ryzen`) | x86_64, 6 online CPUs; 25 GiB RAM, about 20 GiB available; 4 GiB swap | `/` and `/var/lib/docker`: 246 GiB total, 65 GiB available before bundle export. Docker Engine 29.1.3, Compose 2.40.3; Docker root `/var/lib/docker`, `overlayfs`. | `192.168.13.128/24` and `192.168.50.39/24`; Ansible Core 2.18.6 control environment present. Existing listeners include `0.0.0.0:5432`, `0.0.0.0:8080`, and `*:18897`; do not allocate these. |
| iMac (`iMac18-2`) | x86_64, Intel Core i5-7400, 4 CPUs; 15 GiB RAM, about 13 GiB available; 4 GiB swap | Ubuntu 24.04, Docker Engine 29.10.1, Compose 5.8.1. Docker root `/var/lib/docker`, `overlayfs`; 3.6 TiB filesystem, 3.4 TiB available before transfer/import. | `192.168.50.143/24` on Wi-Fi; SSH alias `imac-staging` and Ansible ping both succeeded. Existing listeners are SSH/mail plus loopback system services; proposed application ports below were free at inspection. |

The iMac is `linux/amd64`, matching the release platform. After import Docker reported 30 images, 9.721 GB image storage, 15 existing containers (none running), and the existing six volumes. No resource or network settings were changed.

## Previous installations and preservation

- On iMac, all containers in `phase38c-imac18-2` and `phase38f2-source-publisher` were already stopped. No stop operation was needed. The old `phase38c-imac18-2_default` and `phase38c-imac18-2_media-auth` networks and four named persistent volumes (`streaming-db-data`, `streaming-hls-data`, `streaming-kafka-data`, `streaming-keycloak-db-data`) remain present. Container/image IDs and old release files were retained.
- On VMware, all inspected `phase425a1` containers were already exited about ten hours before this phase. Its `phase425a1_default` and `phase425a1_media-auth` networks and four named data volumes remain present. This task did not alter that environment.
- No containers, images, databases, networks or volumes were deleted. No database was created or migrated.

Container IDs, image tags and last observed status are retained here as an exact pre-upgrade snapshot. Exit codes reflect the state observed before this phase; they are not health claims.

| iMac container | Container ID | Image | Last status |
|---|---|---|---|
| `phase38c-imac18-2-camera-gateway-1` | `364e4fc054186316d5ab889c5bfaa9290e1377e188aa51f376882b25f93a2784` | `surveillance/streaming-camera-gateway:v3.8.0-local.3` | Exited (143) |
| `phase38c-imac18-2-websocket-service-1` | `c7de6255e1800369752fe072e95ddf2c3dc94b986f4670982b8301939000f518` | `surveillance/streaming-websocket-service:v3.8.0-local.3` | Exited (143) |
| `phase38c-imac18-2-broadcast-player-1` | `9300d8750b7d4083f9f4880423b039fba5263e2098739caa4a4cc68febacb989` | `surveillance/streaming-broadcast-player:v3.8.0-local.3` | Exited (0) |
| `phase38c-imac18-2-stream-service-1` | `39c7617932f60821d0096ca93246fc6b61651b0940b1996bd14b0af3caa03bbb` | `surveillance/streaming-stream-service:v3.8.0-local.3` | Exited (143) |
| `phase38c-imac18-2-camera-service-1` | `0e90a5d7c7b401386c82ae435c1716aa27e4958903d2e53ecf418196f2e0c6ba` | `surveillance/streaming-camera-service:v3.8.0-local.3` | Exited (143) |
| `phase38c-imac18-2-identity-service-1` | `6e8fd46c2481cc8ad2149ecdf8beb4318d983954a1c6725a5f92cc0166c3adfb` | `surveillance/streaming-identity-service:v3.8.0-local.3` | Exited (143) |
| `phase38c-imac18-2-video-ingest-agent-1` | `44d301b5adbb9716b728b101d177d604dbe38b62a330f7be3acd1d1bf3b1a429` | `surveillance/streaming-video-ingest-agent:v3.8.0-local.3` | Exited (0) |
| `phase38c-imac18-2-streaming-postgres-1` | `9f1745174ecb81c4a7e113270727b5b7ed3b799a83e65d88cbe1ed5e2a094e1b` | `surveillance/offline-postgres:phase38f1` | Exited (0) |
| `phase38c-imac18-2-keycloak-postgres-1` | `100baa3e62d5f4c78530e536badc3218b7f62821e8b6065f0a72e216a76571fe` | `surveillance/offline-postgres:phase38f1` | Exited (0) |
| `phase38c-imac18-2-mediamtx-1` | `340579d5bdc564867bb9e23733e3db1c2a01ba01f7289ed5b625065ac63dc3fe` | `surveillance/offline-mediamtx:phase38f1` | Exited (2) |
| `phase38c-imac18-2-keycloak-1` | `55d911f27e301b3d07925e9880588f56b84f68c0d94108c9d02ad6991a79057d` | `surveillance/offline-keycloak:phase38f1` | Exited (143) |
| `phase38c-imac18-2-playback-rate-limiter-1` | `b812a0e68152d48ee04cdf016493771f699d93d40217f8f4c1372e81715a954f` | `surveillance/offline-redis:phase38f1` | Exited (0) |
| `phase38c-imac18-2-kafka-1` | `08aff1ba4e7cf9d33d2bc3e9d01dfd19ad8e2496a0102916986cb3549bee82a4` | `surveillance/offline-kafka:phase38f1` | Exited (137) |
| `phase38f2-source-publisher` | `65ecd37cdab83094ff2a02bd83ff01cb06294e254e671fc0b5e32f29477c1c26` | `surveillance/streaming-video-ingest-agent:v3.8.0-local.3` | Exited (1) |

| VMware container | Container ID | Image | Last status |
|---|---|---|---|
| `phase425a1-broadcast-player-1` | `64750a8b1a31c7fd33c22180caeca9d2586e53558c7f40cf4a96d8603108724d` | `surveillance/broadcast-player:phase425a1-protected-hls-final` | Exited (0) |
| `phase425a1-camera-gateway-1` | `c72e1c189ccf08cc8a16ca4d8120aed155a8ed0fc3b571e5ac373dfcdd3bdf15` | `surveillance/camera-gateway:streaming` | Exited (143) |
| `phase425a1-identity-service-1` | `44595b89d926317134a6891ffe244b4c13219b7f849986403db0b13d9e6fec7f` | `surveillance/identity-service:phase425a1-viewerquota` | Exited (143) |
| `phase425a1-video-ingest-agent-1` | `c0a8c6c665004891017c27e8821578179fe14e1523d6f585a24f27ca8677d1cf` | `surveillance/video-ingest-agent:phase425a1-current` | Exited (0) |
| `phase425a1-camera-service-1` | `fd0e6ca6a38ab515446225f4109580b06173b98ace0b7fe6706e19a1e313e541` | `surveillance/camera-service:phase425a1-current` | Exited (143) |
| `phase425a1-stream-service-1` | `02ca7c63a2335fe7ca1945fd185dc6b5ac6b9e23a4d28c93bcd14b5dc5857f82` | `surveillance/stream-service:phase425a1-current` | Exited (143) |
| `phase425a1-websocket-service-1` | `294fd13b089b63f93b244b49bca14354095eda643a3366a47d150fa03aa7dfde` | `surveillance/websocket-service:streaming` | Exited (143) |
| `phase425a1-keycloak-1` | `64f7ebcd3ed2ec02dcb0cd9102d63ca0183ca4ca844083ea94b6e1ced7e513e5` | `quay.io/keycloak/keycloak:26.8.2` | Exited (143) |
| `phase425a1-keycloak-postgres-1` | `be0052d0a3c93d177f72bc13be0120070af6fbeed44c1310e6469b16e0564e49` | `postgres:16.13-alpine` | Exited (0) |
| `phase425a1-streaming-postgres-1` | `2a2551c735c2d1ab76c67001371e1e87e94c56d464360cbc85b745fa6602e554` | `postgres:16.13-alpine` | Exited (0) |
| `phase425a1-playback-rate-limiter-1` | `305222211cd07265de4461b9c6ee3ffa3a1dfe09336b8693b0bea44ca40a210f` | `redis:8.12.0-alpine3.23` | Exited (0) |
| `phase425a1-kafka-1` | `57686d731cbf1d23e215ec64c6ae9b7ac6231090980476ab8b6e80bdcbba897a` | `apache/kafka:3.9.1` | Exited (143) |
| `phase425a1-mediamtx-1` | `ffb3bfa4d7b737352e413dad01fcc4ebe5fdf0c05cac47bb1fa796d3e5bd3fab` | `bluenviron/mediamtx:1.13.1` | Exited (2) |

## Transfer and imported image verification

The 1.6 GiB bundle was transferred resumably with rsync checksum verification over SSH to `/var/tmp/phase426b-v4.2.6-demo.1-bundle` in **105.63 seconds**. All eight bundle files passed `sha256sum -c SHA256SUMS` on iMac. Bundle metadata/source verification passed before import. The offline helper loaded 10 unified first-party images and six infrastructure images; no registry pull or build was used. Post-import helper `verify --images` passed.

| First-party image | Imported image ID |
|---|---|
| `surveillance/streaming-camera-service:v4.2.6-demo.1` | `sha256:aa57aac3459fba444153e3dec25d3894469e28cb3629224109ac523a23b05ab5` |
| `surveillance/streaming-stream-service:v4.2.6-demo.1` | `sha256:b2eb6cb362fc92325eec6a8e89f8657e2c432bc52ea5908370da776d6bdcdf33` |
| `surveillance/streaming-identity-service:v4.2.6-demo.1` | `sha256:b67f820828f43c9645e33682b1399f82164273c0859785c42be19b4635afd32f` |
| `surveillance/streaming-websocket-service:v4.2.6-demo.1` | `sha256:6f553d712e36a570fe491cc5c88e42e58f518c302fbb4108cda506be03c61422` |
| `surveillance/streaming-camera-gateway:v4.2.6-demo.1` | `sha256:6283b2c7b720bfa05ae51a1ad4f8be6983c7c1b14d86f86f80a159b7327a486c` |
| `surveillance/streaming-video-ingest-agent:v4.2.6-demo.1` | `sha256:5e1b8e68d2d3e6ea83d20da5b574717d512f79a77a49673acc59ef484fca9120` |
| `surveillance/streaming-broadcast-player:v4.2.6-demo.1` | `sha256:cd0d38af2b2aa28115fa2eda96307bcc9ecd78a2c2986ad76bd9cee7213dc27b` |
| `surveillance/external-gateway:v4.2.6-demo.1` | `sha256:61ac1578b1f3c037f715c99ee479e407675eb5f015f4905684b5c201fdd13428` |
| `surveillance/gateway-agent:v4.2.6-demo.1` | `sha256:70c22f9e5e98e2c9947d603b2792bc9ced12b266470ced24f4f4724b72ff1a58` |
| `surveillance/gateway-admin:v4.2.6-demo.1` | `sha256:e3277f539211fb7570c9fb6fbd196fc827ae1cc386eb9d4892ce081427757e72` |

All ten imported IDs matched the accepted manifest. Every first-party image reports OCI label `org.opencontainers.image.revision=3d307707b4165a5862102e20f9b8ae35e503f990`. The six infrastructure image IDs match the accepted manifest's digest-pinned identities: Nginx `sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284`; PostgreSQL `sha256:4e6e670bb069649261c9c18031f0aded7bb249a5b6664ddec29c013a89310d50`; Keycloak `sha256:7e66a96e4739239070aeaf72e4c5decf0f7f682cfc725b9f7ea2b336eaba38b3`; Kafka `sha256:4ceccc577f03f51f6af8dbfda55194d0d892f4fa7913ffbded567ce3895622ed`; Redis `sha256:5af80107c1eeecb484a2269b80a26d12bfa6521787da4663bd9f19f60a163483`; MediaMTX `sha256:0296ef41522724a35d0be1c42f84824f8aa3e664e4af949cdddc2bdf30b6c364`.

## Proposed isolated inventory and deployment boundary

`deploy/ansible/inventory/phase426b-staging.example.yml` defines separate VMware External Gateway and iMac customer groups. Compose project names are `phase426b-vmware-gateway` and `phase426b-imac18-2`; their install roots are version-specific. The Streaming deployment guard now accepts both this `phase426b-*` pattern and the existing `phase38c-*` pattern. The playbook's `streaming_local_release` and `streaming_remote_local_release` mode switches are play-level variables, so a future invocation must explicitly set them as extra vars. A future Compose invocation will create project-prefixed networks/volumes separate from the retained projects.

Proposed listeners are loopback-only: External Gateway on VMware `127.0.0.1:443`; customer Gateway/player/Keycloak on iMac `127.0.0.1:28082`, `127.0.0.1:25174`, and `127.0.0.1:28181`. These iMac ports were free in preflight and avoid the previous installation's documented `28081`, `25173`, and `28180`. VMware's occupied host listeners are not reused. The External Gateway remains on VMware; no LAN/public bind, DNS, firewall or TLS change is proposed.

## Remaining installation blockers

- The bundle is imported, but installation directory `/opt/smart-surveillance/streaming-v4.2.6-demo.1` is not yet created and no new Compose project/network/volume exists.
- No deployment secrets, realm export, customer OIDC origin, Gateway/Agent PKI, explicit installation registry, or production route allowlist was generated or installed. Reserved `.invalid` build URLs cannot serve as runtime identity origins.
- The repository has no maintained Ansible deployment role for the External Gateway server; its Compose/config examples need protected operator-rendered configuration and certificate/registry provisioning before deployment.
- The accepted migration inventory fingerprint is not a migration compatibility assessment. Review database compatibility and backup/rollback policy before starting the customer services.
- Do not deploy until loopback port choices and the Gateway server's private entry path are reviewed. The VMware task did not change published ports; no new listener was created.

## Current validation and scope

- PASS: accepted release checksums and exact manifest SHA-256; local export bundle verifier; transferred bundle checksums; iMac bundle verifier before and after image import; all 10 imported IDs and OCI revision labels; all six infrastructure digest identities; Ansible ping; `git diff --check` (record after final edits).
- PASS: host/resource/Docker/network/port inspection and old deployment stopped-state inventory.
- NOT RUN by design: starting any new container, deployment/migrations, creating databases/volumes/networks, TLS/PKI generation, public ingress, browser/runtime acceptance, and phase425a1 reconciliation. No test suite or image build was run.
