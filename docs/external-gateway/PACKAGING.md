# External Gateway component packaging

This packaging is for local reproducible builds and an isolated investor-demo deployment rehearsal. It does not qualify WAN deployment or capacity.

## Images and build

From the repository root, build sequentially:

```sh
docker build --build-arg SOURCE_REVISION="$(git rev-parse HEAD)" -f gateways/Dockerfile.external-gateway -t surveillance/external-gateway:0.1.0 .
docker build --build-arg SOURCE_REVISION="$(git rev-parse HEAD)" -f gateways/Dockerfile.gateway-agent -t surveillance/gateway-agent:0.1.0 .
docker build --build-arg SOURCE_REVISION="$(git rev-parse HEAD)" -f gateways/Dockerfile.gateway-admin -t surveillance/gateway-admin:0.1.0 .
```

The Dockerfiles build release-mode Rust binaries with each component's committed lockfile and the sibling `gateway-transport-core` source. The builder Rust version is 1.100; runtime is Debian bookworm-slim. Gateway and Agent run as UID/GID 10001; Admin also runs non-root and requires its state/key directories to be writable by that UID. Admin operator commands are available through `docker run --rm surveillance/gateway-admin:0.1.0 <command> ...`. Tags use `0.1.0` for this packaging baseline; release automation should replace it with a source revision/version pair and publish an immutable digest.

Phase 4.2B.6a built the following local images: External Gateway `surveillance/external-gateway:0.1.0` (30,894,217 bytes; image ID `b1f8ad2a13bb`), Agent `surveillance/gateway-agent:0.1.0` (30,658,475 bytes; `0f1531976f88`), Admin `surveillance/gateway-admin:0.1.0` (32,019,695 bytes; `3545be101375`). Each image runs as UID/GID 10001 and labels version `0.1.0`, source revision `8e2c632+dirty`. All builds pin Rust builder digest `sha256:e8e9a26557403bec5a37ba8b0c3f57ec0992f984ade7dee820071ab418a86b85` and Debian runtime digest `sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e`.

The runtime entrypoints accept one config path. Mount configuration and certificate directories read-only. Gateway requires server chain/private key and Agent CA files; Agent requires Gateway CA, Agent certificate and private key. Private keys must be readable by UID 10001 while remaining mode 0400/0440 and never group/world writable. Do not bake secrets into image layers. Gateway binds a private loopback HTTP listener and an Agent TLS listener. Its image does not publish ports itself.

## Deployment roles and boundaries

The external-server role consists of the query-safe Nginx edge, External Gateway and operator-provisioned explicit installation registry. Set `EXTERNAL_EDGE_IMAGE` to the immutable `nginx@sha256:...` reference recorded from the release manifest; the Compose profile requires this input. It shares the Gateway network namespace with Nginx so Gateway HTTP stays loopback/private while Nginx can proxy it; host publishing defaults to `127.0.0.1:443` and requires deliberate bind-address change for a reviewed deployment. The Agent mTLS listener is reached through Nginx SNI pass-through. The Nginx sample route policy is default-deny; adding application routes requires separately reviewed auth-aware locations. Nginx native error messages can contain complete request URIs. The maintained policy suppresses raw error records (`error_log /dev/null emerg`) and retains query-free access status, request/upstream timings and stream byte/session diagnostics. This loses detailed socket/parser causes; use application/Agent diagnostics. Container stdout/stderr rotation is bounded at Docker `local` driver `max-size: 10m`, `max-file: 5`; central retention must also be bounded and access controlled. Historical acceptance logs containing grants are separate, still retained, and must expire only under approved retention after evidence preservation.

The customer role consists of the existing `docker-compose.streaming.yml` platform plus the Gateway Agent and a locally managed ingress. Agent configuration pins `upstream` to the local ingress private listener; it must not point at arbitrary user input. The Agent has no published port and should join only the outbound Gateway network and the ingress network. The ingress connects only to frontend, Keycloak protocol endpoints and Java Gateway, uses the canonical HTTPS issuer and internal JWKS URL, and can be independently reached on the customer LAN over HTTPS. Do not connect Agent to database, Kafka or MediaMTX networks. The RTSP camera ingest remains on the existing platform/MediaMTX path, independently of the reverse Gateway tunnel.

`deploy/nginx/external-gateway-edge.conf.example`, `deploy/external-gateway/compose.yml`, `deploy/customer-gateway/agent.compose.yml` and `deploy/nginx/streaming-edge.conf.j2` are configuration starting points, not complete generated tenant installations. Both new Compose profiles pass `docker compose config -q` with synthetic paths. Replace all example domains, certificates, installation registry values and listener addresses through a controlled render step. Do not use the historical acceptance UUIDs or `/tmp/phase425*` configuration as deployment input. The Gateway/Agent images were launched together in a separate internal Docker network using copies of the existing test PKI and read-only config/certificate mounts; Gateway logged `tunnel_published`, and SIGTERM shutdown logged `shutdown_complete`. No public ports were published and the existing integration project was not interrupted. The Agent container was stopped successfully. Admin `fingerprint` worked after its runtime image was amended to include OpenSSL and CA certificates.

Ansible remains the host provisioning mechanism; Phase 4.2B.6 must add validated render templates/variables, atomic installation registry updates, local ingress network creation/wiring, certificate distribution/revocation, image manifest and rollback procedure. Compose restart policy is `unless-stopped`; Gateway images have no built-in health endpoint, so deployment needs an external tunnel-health probe. The customer overlay expects pre-created external `gateway-egress` and `local-ingress` networks and a fixed IP upstream because the Agent config accepts a socket address, not a DNS name. Certificate private-key mount permissions must allow UID 10001 read access while remaining non-group/world-readable. The smoke test used the host UID solely because Docker bind mounts could not be chowned in this environment; production UID 10001 key mount permissions remain an operator provisioning check.

## Unified local release

The existing Phase 3.8 local release builder is extended rather than replaced. It now coordinates ten first-party images: the seven customer streaming platform images and the three Gateway images above. Local releases require a clean Git worktree so image labels and manifest provenance refer to one exact commit. A dirty tree is rejected before builds begin. The same manifest validator retains compatibility with earlier seven-image manifests; those manifests cannot be mistaken for a unified generation because schema 3 requires all ten images.

Example bounded invocation from a clean checkpoint (builds all ten first-party images sequentially and requires the configured disk-space guard):

```sh
RELEASE_MODE=local RELEASE_VERSION=v4.2.6-demo.1 \
STREAMING_PUBLIC_API_URL=https://api.example.invalid \
STREAMING_OIDC_ISSUER_URI=https://id.example.invalid/realms/streaming \
STREAMING_OIDC_REDIRECT_URI=https://watch.example.invalid/ \
STREAMING_RELEASE_OUTPUT_DIR="$PWD/local-releases/v4.2.6-demo.1" \
bash scripts/build-streaming-local-release.sh

python3 scripts/merge-streaming-release-env.py \
  /etc/smart-surveillance/streaming-production.env \
  local-releases/v4.2.6-demo.1/streaming-local-images.env \
  /etc/smart-surveillance/releases/v4.2.6-demo.1.env --local

python3 scripts/validate-streaming-release-manifest.py \
  local-releases/v4.2.6-demo.1/release-manifest.json \
  /etc/smart-surveillance/releases/v4.2.6-demo.1.env --local
```

`release-manifest.json` schema 3 records version, exact source commit/tree, clean worktree assertion, UTC build time, `linux/amd64`, first-party local Docker image IDs, player OIDC/API configuration fingerprint, deployment configuration and migration inventory fingerprints, and the maintained third-party image tags, local IDs and registry digests reported by Docker. A local Docker image ID is a content identity in that Docker engine; it is not a registry manifest digest. No registry digest is fabricated for locally built images. Registry mode (schema 2) records immutable first-party registry digests. New release output includes a mode-0600 `player-build-config.env` with the three API/OIDC/redirect inputs used to compute the player fingerprint; `SHA256SUMS` covers it alongside the manifest and private rendered image environment. The offline bundle carries and verifies that file. Older artifacts without it remain readable, but must receive a separately controlled config that matches their manifest fingerprint. The validator checks the checksum inventory, exact image set, environment references, image IDs and source labels; for unified releases it also compares installed third-party IDs and any observed `RepoDigests` with the manifest.

The manifest rejects missing images and mixed first-party generations. `scripts/streaming-release-image-bundle.py` accepts unified schema 3 for export/preflight/load/verification while retaining read support for prior schema 2 local bundles. Release tags are explicit and existing tags are never overwritten. Failed local builds leave a mode-0600 `BUILD_INCOMPLETE` marker and artifacts for diagnosis; output directories are never reused. Builds use the existing Docker/Cargo/Gradle caches and do not delete cache or image data.

The six third-party image references required by the current MVP Compose profiles are captured as release inventory: Nginx `1.28.0-alpine`, PostgreSQL `16.13-alpine`, Keycloak `26.8.2`, Kafka `3.9.1`, Redis `8.12.0-alpine3.23`, and MediaMTX `1.13.1`. Registry digests are recorded only where the local Docker metadata supplies them. The offline image-bundle helper now includes the External Gateway edge in the infrastructure archive and generated Compose aliases for unified schema-3 releases. Legacy five-image infrastructure bundles remain readable; unified releases require the edge pin. An accepted release still needs protected infrastructure digest inputs for production deployment; version tags alone are not a registry immutability guarantee.

The VMware host inventory inspected for Phase 4.2B.6b reported these registry digests (the corresponding local Docker IDs are recorded in the command evidence, not substituted for these digests):

| Image | Registry digest |
|---|---|
| `nginx:1.28.0-alpine` | `sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284` |
| `postgres:16.13-alpine` | `sha256:4e6e670bb069649261c9c18031f0aded7bb249a5b6664ddec29c013a89310d50` |
| `quay.io/keycloak/keycloak:26.8.2` | `sha256:7e66a96e4739239070aeaf72e4c5decf0f7f682cfc725b9f7ea2b336eaba38b3` |
| `apache/kafka:3.9.1` | `sha256:4ceccc577f03f51f6af8dbfda55194d0d892f4fa7913ffbded567ce3895622ed` |
| `redis:8.12.0-alpine3.23` | `sha256:5af80107c1eeecb484a2269b80a26d12bfa6521787da4663bd9f19f60a163483` |
| `bluenviron/mediamtx:1.13.1` | `sha256:0296ef41522724a35d0be1c42f84824f8aa3e664e4af949cdddc2bdf30b6c364` |

Phase 4.2B.6b initially validated the builder and synthetic manifests; its first real invocation was rejected by the clean-worktree guard. Phase 4.2B.6b.1 then created packaging checkpoint `3d307707b4165a5862102e20f9b8ae35e503f990` and built release `v4.2.6-demo.1` from a clean detached worktree at that exact revision. The ten first-party image IDs/sizes, six third-party registry digests, manifest verification, artifact checksums, Compose validation, build duration and disk figures are recorded in the [unified release run record](../saas/phase-3.8/UNIFIED_RELEASE_MANIFEST.md). This is a completed local release build, not installation or authenticated runtime acceptance. Configuration and migration hashes are inventory fingerprints, not a claim that arbitrary database schema rollback is safe. Phase 3.8 deployment and rollback constraints continue to apply.

Production UID 10001 private-key ownership remains pending. Keep bounded Docker log rotation and query-safe Nginx logging in the maintained profiles. Historical grant-bearing Docker records remain an operational retention risk and are not bundled or automatically deleted. Maintain canonical OIDC issuer/internal JWKS configuration and independent local HTTPS operation. Installation provisioning, certificate distribution/revocation, atomic registry updates, image promotion and update/rollback automation remain Phase 4.2B.6 work. Capacity of roughly 10 cameras and 10–20 viewers is a target only; WAN, failure-domain, load and soak qualification remain open.
