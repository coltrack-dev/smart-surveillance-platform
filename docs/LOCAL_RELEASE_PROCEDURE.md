# Local Streaming release procedure

This procedure builds the seven Streaming application images on the current VMware Ubuntu host. It does not use GitHub Actions, GHCR, registry login, or a local registry. The existing GHCR workflow remains a separately gated future path.

## Release inputs

- A reviewed, clean Git commit. The builder refuses a dirty worktree and records `HEAD`, its tree hash, release version, player configuration fingerprint, image tags and each local Docker image ID.
- Docker Engine with BuildKit support. The local builder uses sequential `DOCKER_BUILDKIT=1 docker build` commands and reuses the Engine's existing BuildKit/image cache; it does not publish or require a registry. The qualified VMware run completed all seven images with this local mode. Docker Buildx is used by the separate GHCR path and may be used for optional Dockerfile `--check` validation, but it is not a local-release publication dependency.

If Buildx is absent and you need the optional `buildx build --check` validation, the tested Ubuntu 24.04 setup extracts the pinned plugin under a temporary Docker CLI config without changing the Docker installation:

```sh
apt-get download docker-buildx=0.30.1-0ubuntu1~24.04.1
mkdir -p /tmp/phase38c-docker-package /tmp/phase38c-docker-config/cli-plugins
dpkg-deb -x docker-buildx_0.30.1-0ubuntu1~24.04.1_amd64.deb /tmp/phase38c-docker-package
ln -s /tmp/phase38c-docker-package/usr/libexec/docker/cli-plugins/docker-buildx \
  /tmp/phase38c-docker-config/cli-plugins/docker-buildx
DOCKER_CONFIG=/tmp/phase38c-docker-config docker buildx inspect default
```

Set the same `DOCKER_CONFIG` for the local release build. The plugin is isolated from the committed source and does not alter Docker socket permissions or system configuration.

- `RELEASE_VERSION` must be explicit, for example `v3.8.0-local.1`. Existing local tags or a release output directory with that version cause a hard failure.
- Player API, issuer and redirect values must use HTTPS or loopback-only HTTP. Example loopback values:

  ```sh
  export RELEASE_VERSION=v3.8.0-local.1
  export STREAMING_PUBLIC_API_URL=http://127.0.0.1:28081/api
  export STREAMING_OIDC_ISSUER_URI=http://127.0.0.1:28180/realms/streaming
  export STREAMING_OIDC_REDIRECT_URI=http://127.0.0.1:25173/
  DOCKER_CONFIG=/tmp/phase38c-docker-config ./scripts/build-streaming-local-release.sh
  ```

The public URL variables are build configuration, not credentials. Never export secrets as build arguments. The secret validator rejects unsafe/placeholder credential values.

The Agent Dockerfile caches Cargo registry and Git downloads, while the compiled `target/` output stays in the builder stage filesystem so the runtime stage can copy the executable. Do not mount `/build/target` as a BuildKit cache: cache-mount contents are not part of the stage filesystem and cannot be copied by the runtime stage.

The default artifact directory is `local-releases/$RELEASE_VERSION/` (ignored by Git, mode `0700`). It contains `release-manifest.json` and `streaming-local-images.env` (mode `0600`). The manifest is only complete if all seven sequential builds and image-ID inspections finish. On any failure it contains `BUILD_INCOMPLETE`; the produced image tags are retained and the same tag cannot be overwritten. Diagnose the failed image and choose a reviewed recovery procedure; do not prune Docker state.

Local image references look like `surveillance/streaming-camera-service:v3.8.0-local.1`. A local manifest uses schema 2 and stores both the reference and `sha256:` image ID. Validation inspects the local Docker daemon and rejects a missing tag or changed ID. These images are not portable by manifest alone.

## Space and retention

The last cached seven-image set is about 6.7 GB when summing displayed image sizes; two release sets are approximately 13.5 GB before shared layers. Reserve another 4–8 GB for incremental builder cache/temporary layers: plan on 18–22 GB for two releases. The builder requires at least 28 GiB free at launch and checks for at least 10 GiB before each image. At inspection the host had 34 GiB free and Docker already held 31.59 GB of build cache.

Keep the current and previous approved local manifests, image tags and source worktrees. The builder never deletes old images, volumes or caches. If additional releases are needed, review which older release is no longer required, obtain explicit cleanup authorization, and remove only its recorded image IDs/worktree. Never run `docker system prune`, `docker image prune`, or volume cleanup for this purpose.

## Local verification before deployment

```sh
python3 scripts/merge-streaming-release-env.py \
  /secure/phase38c/streaming-local.env \
  local-releases/v3.8.0-local.1/streaming-local-images.env \
  /tmp/phase38c-rendered.env --local
python3 scripts/validate-streaming-release-manifest.py \
  local-releases/v3.8.0-local.1/release-manifest.json \
  /tmp/phase38c-rendered.env --local
python3 scripts/validate-streaming-production-secrets.py \
  /tmp/phase38c-rendered.env --local-images
```

`/secure/phase38c/streaming-local.env` contains all required non-secret settings, synthetic random credentials, infrastructure images pinned by digest, protected file paths, and loopback port/subnet selections. Keep it mode `0600`; the merged file is created mode `0600` and refuses a different manifest for the same rendered release path.

The manifest validator checks the local Docker image IDs. The production secret validator verifies credential entropy, encryption keys, Redis ACL/config file permissions, and infrastructure image digests; the seven application references may be local tags only when `--local-images` is explicit.

## GHCR path stays separate

The existing `.github/workflows/publish-streaming-release.yml` continues to invoke the shared builder in its default `ghcr` mode and keeps digest-pinned schema 1 output, Buildx provenance/SBOM and package permissions. It is manual-only and has a job gate on `STREAMING_RELEASE_ENABLED == 'true'`. Current repository settings were not touched. The local path does not call that workflow or alter its artifact names.
