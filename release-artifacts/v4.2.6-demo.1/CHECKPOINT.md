# End-of-day checkpoint — 2026-12-14

## Release preservation

Release `v4.2.6-demo.1` was copied from `/tmp/phase426b-release-output/v4.2.6-demo.1/` to this durable directory. The two entries in `SHA256SUMS` both verified successfully after copying. The release bundle contains `release-manifest.json`, `streaming-local-images.env`, and `SHA256SUMS`.

## Project state

- Branch: `main`
- HEAD: `7a970d3` (`docs(release): record unified release build acceptance`)
- Next task: **Phase 4.2B.6c — Automated Installation**
- No tracked or staged changes were present at checkpoint time. The repository had pre-existing untracked paths; they were not altered. Copying this checkpoint and release bundle adds this directory as untracked content.
- The requested three uncommitted release documentation changes were not present in the checkout's `git status`, staged diff, or working diff. No documentation files were changed or reconstructed; verify their source/checkout before resuming if they were expected elsewhere.
- No commit or push was made.

## Environment shutdown

Docker ownership was confirmed from Compose labels for the integration containers (`com.docker.compose.project=phase425a1`, working directory `/home/tatarino/projects3/smart-surveillance-platform`). The two Nginx containers are named `phase425a5b-*`; the FFmpeg publisher and RTSP fixture are `phase425a5d-*`. These exact containers were stopped gracefully. No active container or host process for External Gateway or Gateway Agent was found. All containers, networks, volumes, images, build caches, certificates, and databases were retained.

Stopped container exit states were checked with `docker ps -a`: all are `Exited`. FFmpeg, MediaMTX, Nginx, External Gateway, and Gateway Agent were absent from the host process list after shutdown.

## Restore commands

Run from any directory with access to this Docker daemon to restart the preserved containers without recreating them:

```bash
docker start \
  phase425a1-broadcast-player-1 \
  phase425a1-camera-gateway-1 \
  phase425a1-identity-service-1 \
  phase425a1-video-ingest-agent-1 \
  phase425a1-camera-service-1 \
  phase425a1-stream-service-1 \
  phase425a1-websocket-service-1 \
  phase425a1-keycloak-1 \
  phase425a1-keycloak-postgres-1 \
  phase425a1-streaming-postgres-1 \
  phase425a1-playback-rate-limiter-1 \
  phase425a1-kafka-1 \
  phase425a1-mediamtx-1 \
  phase425a5b-https-edge \
  phase425a5b-local-ingress \
  phase425a5d-testsrc-publisher \
  phase425a5d-rtsp-fixture
```

External Gateway and Gateway Agent had no active matching processes or containers at shutdown, so this checkpoint has no restore command for them. If they are needed in Phase 4.2B.6c, start them using that phase's documented installation procedure.
