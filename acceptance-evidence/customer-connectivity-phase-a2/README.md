# Phase A.2 operator runtime evidence

This directory holds Phase A.2 environment snapshots and, after an operator run, sanitized `runtime-<run-id>.json` results. It must not contain MediaMTX configs, credentials, private TLS keys, raw logs, or publisher stdin data.

The harness runs directly on VMware-Ryzen. The repository sandbox cannot access the host Docker socket, so authorized runs use the host execution context; Docker is invoked directly as `docker`, without sudo. The Python process uses SSH only to `tatarino@192.168.13.135` and does not connect to the local VMware-Ryzen host over SSH.

From the repository root, an operator with existing Docker authorization can run the complete RTSPS qualification with:

```bash
python3 acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py
```

Run the bounded one-publisher/one-viewer wiring check first:

```bash
python3 acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py --smoke
```

The smoke mode builds and starts the isolated stack, establishes one secure publisher, downloads and decodes actual HLS media for at most 35 seconds, then stops the publisher and removes only resources created by that run. It atomically updates sanitized runtime evidence after each startup, session, HLS, signal, process, connection, MediaMTX removal and traffic check. It reports `SMOKE_PASS`, `SMOKE_FAIL` or `SMOKE_BLOCKED`, with `performance_qualification: NOT RUN`. It does not execute or contribute results to the workload profiles below.

`A2_DOCKER_PREFIX` is unset by default or may be exactly `docker`. Sudo prefixes are rejected. Empty or malformed values stop at configuration preflight and produce sanitized BLOCKED evidence; the harness does not run Docker commands with a partially parsed prefix.

The harness uses unique Compose project and network names, pinned MediaMTX 1.13.1, the A.1.1 libavformat publisher source, synthetic H.264 and credentials, and the Customer VM at `192.168.13.135`. A temporary sidecar shares only the isolated MediaMTX PID namespace to sample its RSS, descriptors and sockets. It measures actual authenticated HLS segment downloads and decoding. The expected duration is approximately two hours plus setup and recovery. Per-command and per-session timeouts are bounded.

The fixture is synthetic H.264 in timestamped MPEG-TS. ffprobe validation records stream properties, decoded frame count and cadence, keyframe positions, GOP intervals, H.264 packet payload bitrate and TS bitrate separately. Raw Annex-B has no timestamps and can make ffprobe report guessed frame rates, so it is not used for FPS acceptance. Failure evidence includes sanitized expected and actual fixture values. Cleanup removes only the run's Compose project/network, uniquely tagged publisher builder image, and marker-owned `/tmp/cc-a2-<run-id>` directory on the Customer VM. Shared base images are retained. Failure evidence reports NOT RUN or BLOCKED separately; it does not infer PASS for missing measurements. SRT is optional and remains BLOCKED because there is no previously qualified secure SRT passphrase path.

`environment-check.json` preserves the earlier failed same-host SSH attempt. `resume-environment-check.json` records the later direct-host discovery and current Docker limitation. Neither file represents a media performance run.
