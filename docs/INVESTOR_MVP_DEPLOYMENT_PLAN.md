# Investor demonstration MVP deployment plan

## Target

Prepare an isolated demonstration on the existing VMware Ubuntu instance using Docker Compose. Demonstration target: up to 10 active Cameras and 10–20 concurrent viewers. No public exposure, new VM, Kubernetes, or new service is needed for this local rehearsal.

Phase 3.8A produced a short synthetic pilot record at 10 active Cameras / 25 viewers with no failed requests in that bounded run. This exceeds the planned viewer count but is not a capacity guarantee. Extended capacity qualification and the 24-hour soak are deferred, not waived.

## Deployment sequence

1. Review and authorize the pending Phase 3.8C code/doc changes; commit them only with explicit approval. Preserve every prior commit hash and use a clean commit for local release identity.
2. Generate local synthetic secrets, encryption keys, realm and a PRIVATE playback token in protected files. Keep them outside Git and verify mode/ownership with the existing secret validator.
3. Build the seven local images sequentially with an explicit release version. Verify the local manifest and image IDs. Never publish this release.
4. Run Ansible semantic syntax checks in the pinned isolated venv, then run the exact Phase 3.8D localhost command from `LOCAL_DEPLOYMENT_REHEARSAL.md`.
5. Verify readiness, login/issuer consistency, private route denial, PUBLIC and PRIVATE playback, renewal, stream recovery, log redaction, and source/port/project isolation.
6. Seed only synthetic Cameras and Broadcasts for the demonstration. Check Camera pipelines, recording policy, playback and host resource use before inviting viewers.
7. Back up the isolated databases and encryption keys. Record release manifest, image IDs, demo data inventory, status report and recovery instructions.

## Sizing and safeguards

At inspection the host had 6 vCPU, 25 GiB RAM, 17 GiB available memory and 34 GiB free disk. Local service memory ceilings total about 9.7 GiB and CPU ceilings about 11.25 vCPU; CPU limits are not reservations. The host also runs unrelated containers. The resource profile is provisional and must be qualified during Phase 3.8D before claiming the demo target.

Two application release sets are estimated at roughly 13.5 GB of displayed image sizes before shared layers, plus 4–8 GB of build cache/temporary layers. The local builder refuses to start below 28 GiB free and aborts an in-progress release below 10 GiB. Do not reclaim Docker images, volumes, or caches automatically.

The local Compose project is `phase38c-rehearsal`; host-published services bind only to loopback ports 25173, 28081 and 28180. Compose project names isolate default/media-auth networks and named PostgreSQL/Kafka volumes. No Nginx or firewall settings are modified in local mode.

## External gates before any public investor access

- A dedicated deployment host and an explicitly reviewed ingress/firewall source boundary.
- Real DNS/TLS, protected production credentials and realm, demo user controls, and certificate renewal.
- Off-host encrypted backups plus tested restore and deployment rollback.
- Actual edge/public-route, secret/logging, OIDC and playback recovery checks at the deployment boundary.
- Capacity measurement for the final cameras, bitrates, segment sizing, viewer count and network egress. Current short pilot results are not a commercial capacity guarantee.

Do not open a public firewall rule until the deployment-specific edge gates pass. The local rehearsal is private and does not provision or publish production secrets or images.
