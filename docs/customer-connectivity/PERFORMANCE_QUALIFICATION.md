# Phase A.2 — Performance and Stability Qualification

## Status

Execution is directly on VMware-Ryzen; SSH to `.128` is unnecessary. The sandbox blocks host socket access, so authorized host execution is required for Docker and network operations. Docker is invoked directly without sudo. Read-only SSH to the Customer Edge VM (`192.168.13.135`) confirmed 2 vCPU, 3.27 GiB RAM and FFmpeg/libavformat 8.0.1. The A.1.1 publisher is rebuilt from its preserved source and transferred only to a run-owned temporary directory. No permissions, sudoers, SSH settings, deployments or networking were changed. The earlier environment record is preserved; the newer [resume check](../../acceptance-evidence/customer-connectivity-phase-a2/resume-environment-check.json) supersedes its same-host SSH conclusion.

The thresholds below were declared before measurement. Direct-host execution completed all four profiles. Phase A.2 is closed as a completed performance investigation; the predeclared full performance qualification did not pass. The measured limitations are accepted as inputs to MVP development, not as a production performance approval. No capacity estimate is claimed.

## Qualified inputs and topology

- Central test host: VMware-Ryzen `192.168.13.128`; Customer Edge VM: `192.168.13.135` (2 vCPU, 3.3 GiB RAM).
- MediaMTX: pinned `bluenviron/mediamtx:1.13.1`, digest `sha256:0296ef41522724a35d0be1c42f84824f8aa3e664e4af949cdddc2bdf30b6c364`.
- Publisher: the A.1.1 secure libavformat 62 prototype on the Customer VM, passing synthetic credentials through stdin and verifying the test CA and server identity. No credential-bearing FFmpeg CLI invocation is acceptable.
- Camera source: one central deterministic `testsrc2` generator encodes synthetic H.264 at 640×360, 15 fps, 400 kbit/s target and fixed 2-second GOP (30 frames), with no audio. It remains a live continuous stream throughout each run; the Customer VM publisher and MediaMTX use stream copy. No encoding runs on the Customer VM.
- Viewer: authenticated HLS clients start at one viewer per camera, then hold the playlist open and fetch every advertised media segment at normal playback cadence. Count successful segment bytes and verify decodable H.264 frames, increasing media sequence/timestamps, and no unplanned playlist or segment gaps. Authorized session counts alone do not satisfy playback acceptance.
- All paths, credentials, certificates, Compose project/network/volumes and HLS identities are synthetic and phase-local. Bind only the ports needed by the isolated test. Do not change existing containers, deployments, firewall rules, VMware networking, or production code.

## Workload and thresholds (declared before runtime)

| Profile | Publishers | Simultaneous HLS viewers | Duration / activity |
| --- | ---: | ---: | --- |
| A2-S1 | 1 | 1 | 2-minute warm-up, then 10-minute scored interval; 5 disconnect/reconnect cycles |
| A2-S5 | 5 | 5 | 2-minute warm-up, then 10-minute scored interval; 5 disconnect/reconnect cycles distributed across publishers |
| A2-S10 | 10 | 20 | 2-minute warm-up, then 30-minute sustained measurement; 5 disconnect/reconnect cycles per publisher, staggered |
| A2-STABILITY | 10 | 20 | 2-minute warm-up, then 60-minute continuous stability measurement; no planned interruptions during the scored interval |

Use paced input at 1.0× media time. Each HLS viewer continuously downloads and validates actual media. Record a baseline after warm-up and sample process/VM/container resources once per second; summarize mean, p95 and maximum. Record host and Customer VM network counter deltas over the exact scored interval.

| Measure | PASS threshold |
| --- | --- |
| HLS startup | p95 from first playlist request to first decodable media frame ≤5 s; every viewer receives actual segment bytes |
| Media continuity | ≥99.9% of expected 15 fps frames per viewer; no decoder errors; no unexplained timestamp/sequence gap >2 s after startup or during steady state |
| HLS delivery | 0 failed media-segment requests after warm-up; successful segment bytes and session count both recorded |
| Recovery | p95 publisher disconnect-to-first-decodable-HLS-frame ≤10 s across scored cycles; every publisher returns to exactly one active path session |
| Customer publisher CPU | Aggregate secure-publisher CPU mean ≤100% of one logical CPU across 10 streams and p95 ≤150%; no single publisher p95 >25% of one logical CPU |
| Customer VM aggregate resources | Total VM CPU mean ≤70% and p95 ≤85% of the 2-vCPU capacity; available memory remains ≥512 MiB; aggregate publisher RSS ≤512 MiB; no OOM event or publisher restart outside planned recovery |
| MediaMTX resources | Mean CPU ≤150% of one logical CPU, p95 ≤200%; RSS ≤1 GiB; no process restart or OOM |
| Memory stability | RSS growth from post-warm-up baseline to final 10-minute window ≤100 MiB for the aggregate publisher set and ≤100 MiB for MediaMTX |
| Socket/FD stability | No unbounded growth; final steady-state socket and FD counts within 5% (or 2 descriptors, whichever is larger) of post-warm-up baseline, excluding planned viewer reconnects |
| Throughput | Per-camera H.264 payload rate within ±10% of 400 kbit/s over each 60-second window; publisher input and MediaMTX HLS output are measured independently |
| RTSPS/TCP overhead | Customer-side RTSPS wire bytes no more than 15% above observed H.264 payload bytes, reported with sampling method and TLS/TCP caveats |
| Termination | After publisher termination and viewer shutdown, test media traffic and HLS segment growth return to idle baseline within 5 s; publisher session count reaches zero |
| Stability | No unplanned publisher/viewer/MediaMTX exit, HLS delivery failure, or monotonic memory growth beyond the above bound during the 60-minute interval |

Any unavailable counter or unmeasured criterion is NOT RUN, not PASS. A run interrupted by the environment is BLOCKED unless measured behavior itself breaches a threshold; observed threshold breaches are FAIL.

## Measurements and capacity estimate

Record for each profile: publisher per-process CPU/RSS and aggregate RSS, Customer VM `MemAvailable`/CPU, MediaMTX CPU/RSS, source and output bitrate, network-byte deltas, actual HLS response bytes, frame counts/gaps, startup and recovery latency, process restarts, open FDs, sockets, and session counts. Sanitize IDs and omit credentials, private keys, raw auth state, command lines containing secrets, and raw logs.

Estimate supported cameras only from the largest profile that meets every resource and delivery threshold. Apply a 25% capacity reserve: `supported_camera_count = floor(0.75 × min(Edge_CPU_bound, Edge_memory_bound, MediaMTX_CPU_bound, MediaMTX_memory_bound, measured stable camera count))`. Do not extrapolate above the measured 10-camera workload. Report the first measured bottleneck and distinguish publisher-side limits on the 2-vCPU Edge VM from central MediaMTX/viewer limits.

## Transport comparison and limits

RTSPS/TCP is the primary candidate. SRT/UDP is comparable only if the secure publisher implementation has a previously qualified secret path for SRT credentials and passphrase. The A.1.1 secure libavformat prototype specifically constructs RTSPS credential URLs and has no qualified SRT passphrase channel; native FFmpeg SRT CLI evidence exposed credentials in argv and failure diagnostics. Therefore SRT performance is **BLOCKED** unless an already-qualified secure SRT publisher is available. Do not use the insecure CLI to fill this row.

The earlier tests placed both VMs on the same L2 subnet. A.2 cannot claim NAT traversal, CGNAT behavior, UDP-block fallback, packet-loss tolerance, or public-network performance. Those checks belong to Phase A.3.

## Current disposition

The operator harness is [`run_phase_a2_acceptance.py`](../../acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py). It checks that it is running directly on VMware-Ryzen, confirms the Customer VM and exact FFmpeg library packages, builds the previously qualified A.1.1 publisher from its preserved source, and compares builder and Customer VM library package versions before deployment. It creates a uniquely named Compose project with pinned MediaMTX 1.13.1 and local-only API/metrics mappings. Publisher credentials travel through stdin; HLS and API credentials stay in memory. It decodes actual downloaded HLS segments and samples MediaMTX resources every second through an isolated PID-namespace sidecar. Customer VM publisher CPU/RSS are sampled from run-owned PID files without reading protected executable links; publisher FD counts remain unavailable because the publisher deliberately disables dumpability.

Run from the repository root on VMware-Ryzen in a host execution context with Docker and network access. The harness uses the Docker CLI directly and never invokes sudo.

```bash
cd /home/tatarino/projects3/smart-surveillance-platform
python3 acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py --smoke
```

The smoke command validates publisher startup, authenticated HLS segment download and decode, and cleanup. It is capped at 35 seconds of delivery probing (in addition to bounded image/build/setup commands). Its `SMOKE_*` result is separate from full acceptance and records `performance_qualification: NOT RUN`.

Run the full acceptance separately:

```bash
cd /home/tatarino/projects3/smart-surveillance-platform
python3 acceptance-evidence/customer-connectivity-phase-a2/run_phase_a2_acceptance.py
```

`A2_DOCKER_PREFIX` is unset by default or must be exactly `docker`; sudo-prefixed values are rejected before resource creation. The synthetic H.264 fixture uses timestamped MPEG-TS so ffprobe can validate 15 fps from timestamps; acceptance remains H.264 640x360, 15 fps, GOP 30 and 360–440 kbit/s H.264 payload. Diagnostics report expected and measured stream, cadence, keyframes, GOP and bitrate values separately from MPEG-TS overhead.

The default run is bounded to the four documented profiles (about two hours of scored workload plus warm-up and recovery). It writes one mode-0600 sanitized `runtime-<run-id>.json` file and prints its path and cleanup status. SRT remains optional and is recorded BLOCKED; no CLI credential path is used.

| Status | A.2 scope |
| --- | --- |
| PASS | Latest smoke [`runtime-4cf92ea190.json`](../../acceptance-evidence/customer-connectivity-phase-a2/runtime-4cf92ea190.json): authenticated HLS delivery and decode, first frame in 4.083 s, shutdown/session/TCP removal, traffic cessation, sampler and isolated cleanup. |
| FAIL | A2-S1 in [`runtime-ce51c007cf.json`](../../acceptance-evidence/customer-connectivity-phase-a2/runtime-ce51c007cf.json): 600 s, frame ratio 1.01007, 0 segment errors, startup p95 4.090 s, recovery p95 5.926 s, input 404.924 kbit/s, RTSPS overhead 7.458%. The complete resource gate is NOT RUN because publisher FD counts are inaccessible; measured VM CPU p95 was 100% against an 85% limit. |
| FAIL | A2-S5 in `runtime-ce51c007cf.json`: 600 s, three HTTP 404 media-segment responses, frame ratio 1.00436, startup p95 4.070 s, recovery p95 4.132 s, input/overhead/session/traffic checks PASS. Resource gate is NOT RUN; measured VM CPU p95 was 100%. |
| FAIL | A2-S10 in [`runtime-8c7f75263e.json`](../../acceptance-evidence/customer-connectivity-phase-a2/runtime-8c7f75263e.json): all 1800 s and 50 planned reconnects completed; 20 HTTP 404 media-segment responses and maximum decoder timestamp gap 2.133 s exceeded continuity limits. Frame ratio was 1.00160, startup p95 4.137 s, recovery p95 4.589 s, input/overhead/session/traffic checks PASS. Resource gate is NOT RUN because publisher FD counts are unavailable; measured VM CPU p95 was 100%. Cleanup passed. |
| FAIL | A2-STABILITY in [`runtime-d18ece69cd.json`](../../acceptance-evidence/customer-connectivity-phase-a2/runtime-d18ece69cd.json): the full 3600 seconds completed with 20 viewers, no segment/decode errors and no sequence gaps, but maximum timestamp gap was 2.400 s (limit 2 s). Frame ratio was 0.99902 and startup p95 4.169 s. Input bitrate, overhead, session and traffic checks passed. VM CPU p95 was 100%; the complete resource gate is NOT RUN because publisher FD counts are inaccessible. Cleanup passed. |
| BLOCKED | SRT comparison: no previously qualified secure SRT publisher implementation. |
| NOT RUN | Capacity estimate, because no 10-camera profile has passed every delivery and resource threshold. NAT/CGNAT/UDP-block qualification is deferred to A.3. |

The corrected central live source, timestamp-based bitrate calculation, one-second MediaMTX sampler, reconnect shutdown handling and lower-latency decoder passed repeated smoke runs. All four performance profiles completed and cleaned up. A2-S5 and A2-S10 show HLS segment 404s under reconnect workload; A2-S10 and A2-STABILITY exceeded the 2-second timestamp-gap limit. Every 10-camera profile measured VM CPU p95 at 100%, above the 85% limit. The complete resource gate remains NOT RUN because the accepted non-dumpable publisher prevents FD sampling. Overall performance qualification is FAIL; capacity estimate remains NOT RUN. SRT remains BLOCKED and A.3 network cases remain deferred.

## Closeout disposition and deferred technical debt

Phase A.2 is **closed as a completed performance investigation**, with its measured limitations accepted for MVP development. It is **not** a passed full performance qualification and does not establish production performance readiness.

Deferred technical debt:

- Eliminate HLS media-segment 404s during reconnect workloads (3 in A2-S5 and 20 in A2-S10) and reduce timestamp gaps to the declared ≤2 s limit (2.133 s in A2-S10 and 2.400 s in A2-STABILITY).
- Resolve the measured Customer VM total CPU p95 of 100% against the 85% threshold before making a capacity claim.
- Define a publisher FD measurement method compatible with the publisher's non-dumpable security boundary. Until then, FD stability and the complete resource gate remain NOT RUN.
- Rerun performance qualification only after separately authorized optimization or instrumentation work; this closeout does not convert any FAIL, BLOCKED or NOT RUN result into PASS.

Production release remains blocked by the outstanding security requirements in [SECURITY_MODEL.md](SECURITY_MODEL.md): production Agent certificate enrollment and identity binding; server-derived tenant ownership and persisted Agent-to-Camera assignment in the authorization path; the production secure publisher credential interface and customer-side encrypted credential-store integration; exact-session fencing, explicit active-session revocation and reconciliation; bounded local publisher leases during control outages; and security review/failure-injection acceptance. Do not send camera credentials through FFmpeg CLI arguments or environment. The A.1.1 publisher and A.1.2 credential-store results are prototypes, not completed production integrations. Routed/NAT, CGNAT, UDP-block and packet-loss behavior remains unqualified for Phase A.3.
