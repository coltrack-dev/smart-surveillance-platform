# Customer Camera Connectivity: Media Transport Test Matrix

**Repository revision:** `fcf4031a0a91eb6e3eae46098d584323c3c9feef`
**Phase A.1 test project:** `customer-connectivity-phase-a1`, isolated Compose project; MediaMTX 1.13.1.
**Customer VM:** `192.168.13.135`, Ubuntu 26.04.1 x86-64. VMware-Ryzen endpoint `192.168.13.128`.
**Evidence:** `acceptance-evidence/customer-connectivity-phase-a1/`. Synthetic credentials only; no plaintext secret is stored in evidence.

## Transport and security results

| ID | Test | FFmpeg 7.1.1 container | Native FFmpeg 8.0.1 | Status / notes |
| --- | --- | --- | --- | --- |
| CC-A1-01 | Exact FFmpeg, libav and MediaMTX versions | PASS | PASS | Container: 7.1.1, libavutil 59.39.100, libavformat 61.7.x, OpenSSL/libsrt. Native: 8.0.1-3ubuntu2, libavutil 60.8.100, libavformat 62.3.100, GnuTLS/libsrt. MediaMTX 1.13.1. |
| CC-A1-02 | RTSPS TCP publisher connects and publishes H.264 | PASS | PASS | Native was verified with CA and IP SAN. Container also connected, but accepted invalid server identity. Both used synthetic source and stream copy. |
| CC-A1-03 | Correct CA and hostname accepted | NOT RUN | PASS | Native 8.0.1 published with trusted test CA and `verifyhost=192.168.13.128`. |
| SEC-A1-01 | Wrong CA rejected | FAIL | PASS | FFmpeg 7.1.1 returned success with unrelated CA; native 8.0.1 failed (exit 251). |
| SEC-A1-02 | Wrong hostname rejected | FAIL | PASS | FFmpeg 7.1.1 returned success with wrong `verifyhost`; native 8.0.1 failed (exit 251). |
| CC-A1-04 | SRT caller mode, encrypted path publication | PASS | PASS | Both builds published to MediaMTX using per-path SRT passphrase. Test was on the same L2 subnet. |
| SEC-A1-03 | Unique SRT per-camera publisher auth | NOT RUN | PASS | Native test used separate tenant-A and tenant-B usernames/passwords with per-path publish permissions and path passphrases. Tenant-B's own publisher succeeded. |
| SEC-A1-04 | SRT wrong publisher identity, wrong passphrase and cross-tenant publish denied | NOT RUN | PASS | Native FFmpeg returned 251 for all three. MediaMTX log contained authentication failure markers and no exact configured secret matches. |
| SEC-A1-05 | Cross-tenant HLS read denied; owner read allowed | NOT RUN | PASS | Viewer A read A (200); Viewer A read B (401); Viewer B read B and FFprobe returned H.264 640x360. |
| SEC-A1-06 | Protected HLS from stream-copy input | PASS | PASS | FFmpeg 7.1.1 SRT publication was probed through HLS as H.264 640x360 at 15 fps. Native FFmpeg 8.0.1 tenant-B SRT publication also probed as H.264. |
| SEC-A1-07 | Active SRT session revocation | PASS | PASS | MediaMTX 1.13.1 private `POST /v3/srtconns/kick/{id}` returned 200; session disappeared and publisher exited. |
| SEC-A1-08 | Active RTSPS session revocation | NOT RUN | PASS | Private `POST /v3/rtspssessions/kick/{id}` returned 200; session disappeared and native publisher exited. |
| SEC-A1-13 | Media credential expiry/rotation and credential revocation, independent of explicit session kick | NOT RUN | NOT RUN | Tests used static synthetic MediaMTX users/passphrases. No expiry, rotation, certificate revocation or dynamic platform capability was configured. Active-session kick is covered separately above. |
| SEC-A1-09 | MediaMTX Control API hidden from customer network | PASS | PASS | Port 9997 had no host mapping and was closed from `192.168.13.135`; test helper accessed it only on the isolated Compose bridge. |
| SEC-A1-10 | Publish credentials absent from process arguments | FAIL | FAIL | Synthetic username/password appeared in FFmpeg process argv for both builds. SRT passphrase appeared in native SRT argv. |
| SEC-A1-11 | Publish credentials absent from failure diagnostics | NOT RUN | FAIL | Native SRT authorization failures emitted the synthetic username/password and SRT passphrase in stderr. Native RTSPS CA/hostname failure logs did not contain the password. No container FFmpeg SRT failure-log case was retained. |
| SEC-A1-12 | MediaMTX logs contain no exact test secret | PASS | PASS | In-memory scan of isolated MediaMTX logs found zero exact configured synthetic-secret matches. Raw logs were not retained. |
| NET-A1-01 | Actual topology and outbound HTTPS egress | PASS | PASS | Customer VM is `192.168.13.135/24`, gateway `.2`; VMware-Ryzen `.128` is on-link and reached directly. External HTTPS egress returned a public address, showing upstream NAT. Media traffic to `.128` bypassed the gateway. |
| NET-A1-02 | SRT outbound through NAT/CGNAT | BLOCKED | BLOCKED | UDP test endpoint was on the same L2 subnet; this does not prove NAT traversal. No external synthetic SRT endpoint was available. |
| NET-A1-03 | UDP-blocked fallback and packet loss | NOT RUN | NOT RUN | No impairment or firewall rule was introduced. |
| CC-A1-05 | Dedicated Media Ingress Gateway necessity | PASS | PASS | Not required for tested direct path auth and session kick. Dynamic platform authorization callback and threat/isolation review remain future gates. |
| CC-A1-06 | Interruption/reconnect and 30–60 minute stability | NOT RUN | NOT RUN | Not part of this bounded security run. Extended/soak run not performed. |

## Resource samples

| Build / path | CPU | RSS | Threads/PIDs | Reported mux/output bitrate | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| Native 8.0.1 / RTSPS stream-copy | 4.4% | 57,832 KiB | 3 threads | NOT RUN | Six-second single-stream sample; FFmpeg reported N/A for network output bitrate. |
| Native 8.0.1 / SRT stream-copy | 3.5% | 57,652 KiB | 6 threads | 853.8 kbit/s | Six-second run, 647,472 output bytes; synthetic source file reported 755,594 bit/s. SRT/UDP wire overhead not isolated. |
| Container 7.1.1 / SRT stream-copy | 1.94% | 8.273 MiB | 6 PIDs | NOT RUN | One Docker stats sample. Host-network Docker NetIO was 0B; not a wire-rate measurement. |
| MediaMTX 1.13.1 | 4.79% | 18.78 MiB | 11 PIDs | NOT RUN | One Docker stats sample during FFmpeg 7.1.1 SRT publication; NetIO includes other test requests. |

These measurements are instantaneous and run on different VM/container accounting. They are not a fair capacity comparison. No dropped-frame measurement or protocol-level overhead calculation was retained.

## Evidence inventory

- `compose.yml`, `mediamtx.yml`: isolated project and credential-placeholder config.
- `test-ca.crt`, `server-public.crt`: public synthetic certificates only; private key not stored.
- `phase-a1-results.json`: sanitized test outcomes, topology and credential-scan counts.
- `resource-measurements.json`: one-sample CPU/RSS/bitrate figures and limits.

No test modified maintained Surveillance/Streaming containers, data, volumes, Redis ACLs, certificates, DNS, Nginx, firewall, SSH configuration or VMware networking. No Kubernetes, Agent Manager or Customer Edge Agent product code was introduced.

## Phase A.1.1 secure publisher qualification

**Pinned runtime:** MediaMTX `1.13.1`; Customer VM FFmpeg `8.0.1-3ubuntu2`, libavformat `62.3.100`, libavcodec `62.11.100`, libavutil `60.8.100`; Ubuntu guest packages match those runtime versions. Prototype linked directly to these installed libraries. The publisher was experimental code under the evidence directory, not production Rust or shared media-core code.

| ID | Test | Result | Evidence / limitation |
| --- | --- | --- | --- |
| CC-A11-01 | libavformat secure-credential publisher build and remote start | PASS | Credentials supplied on stdin; process argv/env scan contained no credential. H.264 was stream-copied. |
| CC-A11-01a | Prototype RTSPS CA and hostname validation | PASS | The libavformat prototype published only with the synthetic test CA and expected `mediamtx` certificate name; wrong-CA and wrong-host negative cases remain covered by Phase A.1 native FFmpeg evidence. |
| CC-A11-01b | Existing FFmpeg CLI secure credential-input mechanism | NOT RUN | No CLI mechanism was verified that keeps RTSP user/password out of argv/environment. Prior A.1 CLI tests directly observed secret-bearing argv. The libavformat prototype is a separate alternative, not evidence that the CLI architecture is safe. |
| CC-A11-01c | Restricted local media relay | NOT RUN | Not justified for the tested authorization/session-kick path; no relay was implemented. Revisit only if direct MediaMTX cannot meet a reviewed isolation or protocol requirement. |
| CC-A11-02 | Exact synthetic secret scan across argv, env, logs, diagnostics, metrics and evidence | PASS | 20 generated username/password values; zero exact matches. Process snapshot count was zero at final scan. Prototype suppresses library diagnostics and returns generic errors. Does not prove memory erasure or all crash paths. |
| CC-A11-03 | Wrong publisher secret | PASS | Generic denied result; no publish admitted. |
| CC-A11-04 | Credential-bearing malformed URL | PASS | Rejected by wrapper before network I/O; generic result. |
| CC-A11-05 | Customer VM protected HLS playback | PASS | Authenticated synthetic viewer got HTTP 200 from isolated HLS endpoint. |
| CC-A11-06 | Agent-to-tenant binding | PASS (test callback) | Deliberately mismatched synthetic agent/tenant principal rejected. Current platform callback does not carry Agent identity; production binding is NOT RUN. |
| CC-A11-07 | Agent-to-camera assignment | PASS (test callback) | Same-tenant agent without camera assignment rejected. Production assignment persistence/integration is NOT RUN. |
| CC-A11-08 | Unauthorized camera path | PASS | Valid publisher identity for camera 1 could not publish camera 2 path. |
| CC-A11-09 | Cross-tenant publisher identity | PASS | Tenant-B publisher credential rejected on tenant-A path. |
| CC-A11-10 | Publish-only permission / read attempt | PASS | Publish identity could not read; camera read identity could not publish. |
| CC-A11-11 | Concurrent publisher admission | PASS | Second publisher to occupied path rejected while first publisher stayed active. Broader concurrency/load is NOT RUN. |
| CC-A11-12 | Credential rotation | PASS | Old session kick returned 200, old process ended and session disappeared; new generation started. Old credential reconnect rejected. |
| CC-A11-13 | Explicit revocation vs active session termination | PASS | Callback state change alone left active media session running. Exact private API kick returned 200; process exit latency after kick was 0.313 s; auth-state-change to process exit was 1.485 s in this run. This measures kick execution, not callback revocation. |
| CC-A11-14 | Revoked credential reconnect | PASS | New publisher attempt with revoked credential denied. |
| CC-A11-15 | Credential expiry rejects reconnect | PASS | Expired credential denied for a fresh session. |
| CC-A11-16 | Credential expiry terminates already active session | FAIL | An 18-second callback `expireAt` did not close the active publisher on MediaMTX 1.13.1. Keep Agent execution lease and explicit session fencing; do not infer termination from expiry alone. |
| CC-A11-17 | Authorization callback returns 503 | PASS | New publication failed closed. |
| CC-A11-18 | Authorization callback unavailable | PASS | New publication failed closed while callback container was stopped. |
| CC-A11-19 | Production platform callback Agent binding | NOT RUN | Existing code has tenant/camera/action credential checks but no Agent identity/assignment input. Mock results above do not close this gap. |
| CC-A11-20 | Concurrent publishers across distinct assigned cameras and tenants | NOT RUN | Only same-path duplicate admission and bounded cross-tenant denial were exercised; no load test authorized. |
| CC-A11-21 | Credential rotation/revocation races under repeated network reconnect | NOT RUN | Basic kick/session-ID race was addressed by re-resolving the current path session; systematic race/failure injection is outstanding. |
| CC-A11-22 | Customer-only source credential persistence and at-rest protection | NOT RUN | The synthetic harness held auth state on the test host and passed values into the remote prototype through the test channel. It verified process/log/metrics exposure only, not a product local credential store or exclusive customer-side custody. |

### A.1.1 sanitized runtime evidence

`acceptance-evidence/customer-connectivity-phase-a1-1/phase-a1-1-results.json` is the sanitized result record. It contains 26 checks: 25 PASS, 1 FAIL, 0 BLOCKED, 0 NOT RUN in the final bounded runner invocation. The detailed rows above separate test-callback checks from production integration status. The initial two lifecycle runs had a stale-session-ID harness race and are not represented as final results; the corrected runner re-resolves the current MediaMTX path session before kick. Raw secrets, auth state, private test TLS keys and raw logs are not retained. Synthetic runtime state was held under mode-0600 `/tmp` storage and removed after testing.

Reproduction is limited to an isolated Compose project `customer-connectivity-phase-a1-1`, synthetic RTSP source and synthetic credentials, plus the Customer Edge VM. The harness command is `python3 acceptance-evidence/customer-connectivity-phase-a1-1/run_phase_a11.py`. It may run only against the dedicated `cc-a11-*` resources described in that evidence directory; it is not a production acceptance script.

## Phase A.1.2 authorization, lease and lifecycle qualification

**Architecture candidate:** reuse the platform's existing MediaMTX callback and `MediaCredentialService`, extended with registered Agent identity, server-derived tenant, persisted Agent-to-Camera assignment, publish-only scope, generation, expiry and explicit revocation. Agent Manager owns desired state, session epoch and per-camera generation. Stream Service owns media grants and the 90-second lease renewed every 30 seconds; its existing service hosts a logical reconciliation worker for session enumeration and exact-ID termination, independent of Agent Manager availability. The callback alone and Agent cooperation alone are insufficient to enforce active-session revocation.

**Acceptance bounds:** Agent stops at lease deadline with no more than 5 seconds clock-skew allowance; new sessions fail closed on manager/auth outage; a revoked/expired active session is gone within 5 seconds; reconciler polls every 2 seconds; restart session classification completes within 15 seconds before new starts; a delayed command is effective only for matching command expiry, Agent epoch, camera generation and MediaMTX session ID. Rotation is serialized per path: old session gone before new generation admission. Real publisher runtime checks passed the server-side bounds below. The 90/30 production lease profile, Agent stop skew, and 15-second full platform restart classification remain design targets, not production integration evidence.

| ID | Test | Result | Evidence / limit |
| --- | --- | --- | --- |
| CC-A12-01 | Authorization model reuses current media credential path | DESIGN | Existing callback/service already checks tenant/camera/path/action/state/expiry/secret. Agent registration and assignment are absent in production code; extend the existing components rather than add a service. |
| CC-A12-02 | Lease renewal bounded to current epoch/generation and 90-second horizon | PASS (reference + runtime-scaled lease) | Eight reference-model cases pass. A real publisher remained active past its original deadline after renewal. The runtime used short synthetic test leases; configured candidate remains 90/30 seconds. |
| CC-A12-03 | Same-path concurrent publisher and credential rotation | PASS (runtime prototype) | Pinned MediaMTX rejected a second authorized publisher without displacing the current publisher. Old generation was revoked/kicked before the new generation published; old reconnect was denied. |
| CC-A12-04 | Revoke active session and deny reconnect | PASS (runtime prototype) | Worker kicked the exact session and the client exited in 0.746 seconds; revoked credential reconnect was denied. |
| CC-A12-05 | Credential expiry closes active session | FAIL (A.1.1) | Pinned MediaMTX `expireAt` did not close an active 18-second credential session. Agent lease plus server reconciliation remain mandatory. |
| CC-A12-06 | Stale session ID and delayed kick cannot stop a newer publisher | PASS (runtime prototype) | Stale ID and stale generation commands were no-ops while the newly authorized publisher remained active. |
| CC-A12-07 | Authorization outage fails new publish closed; active lease still reconciles | PASS (runtime prototype) | Stopped callback denied a fresh publisher; the independent reconciler removed an active publisher at its lease deadline. |
| CC-A12-08 | Reconciler restart recovers durable revoke before new admission | PASS (runtime prototype) | A fresh worker loaded a durable revoked row and removed the session in 0.482 seconds. |
| CC-A12-09 | Reconciliation API outage retains pending revoke and recovers | PASS (injected API failure) | Injected MediaMTX API failure left state REVOKED and did not mark the session CLOSED. Restart after API recovery removed it in 0.821 seconds. |
| CC-A12-10 | Customer-only encrypted credential store and dedicated identity | PASS (Customer VM) | Load and restart, host-key encryption, service read, write denial, and same-mount-namespace unrelated-UID denial passed. Runtime credential file was root:root `0440` with a named service-UID read ACL; directory was root:root `0550` with a named service-UID traverse ACL. The credential mount was read-only tmpfs with `noswap`. Supplemental read-only inspection confirmed unit unloaded, identity and processes absent, and all temporary credential/runtime paths removed. Original result's `unit_stop` was a redundant stop after the unit had unloaded; original FAIL record is preserved with supplemental PASS evidence. |
| CC-A12-11 | Secret absent from argv, environment, logs and diagnostics | PASS (MediaMTX prototype and Customer VM) | Fourteen synthetic MediaMTX values and two VM synthetic values had zero exact matches across checked argv/environment/log/output bytes, including the temporary unit journal. |
| CC-A12-12 | Reconciliation expiry/revoke within 5s and restart recovery | PASS (runtime prototype) | Measured lease expiry 0.627 seconds, explicit revoke 0.746 seconds, worker restart 0.482 seconds, API recovery 0.821 seconds. All are below 5 seconds using short lab leases and synthetic IDs. |
| CC-A12-13 | Performance and routed/NAT/network qualification | NOT RUN | A.1.2 did not change transport or run performance/network tests. |

The real-session results are in `acceptance-evidence/customer-connectivity-phase-a1-2/phase-a1-2-runtime-results.json`: 12 PASS, 0 FAIL, 0 BLOCKED and 0 NOT RUN. The project used pinned MediaMTX 1.13.1 with no host port mappings and was removed after the run. Customer VM evidence is split between the preserved initial `customer-vm-storage-results.json` and `customer-vm-cleanup-supplemental.json`; the first retains its FAIL aggregate and `unit_stop`, while the latter verifies the final clean state. The reference model and regression tests are in the same directory. A.1.2 is accepted; performance and network qualification remains NOT RUN for Phase A.2. Runtime prototype PASS does not claim production platform integration.

## Phase A.2 performance and stability qualification

The workload, thresholds, measurement method and capacity formula are declared in [PERFORMANCE_QUALIFICATION.md](PERFORMANCE_QUALIFICATION.md). Evidence is in `acceptance-evidence/customer-connectivity-phase-a2/environment-check.json`.

| ID | Test | Result | Evidence / limitation |
| --- | --- | --- | --- |
| CC-A2-01 | Verify harness host location | PASS | VMware virtualization and shared PID/network/mount namespaces confirm the process is on the `.128` VM. SSH to the same host is unnecessary. The current sandbox blocks bind calls. |
| CC-A2-01b | Docker API access for current unprivileged process | BLOCKED | `/var/run/docker.sock` is `0660 nobody:nogroup`; Docker returned permission denied. No permission or sudoers change was made. Operator harness supports an existing authorized `sudo -n docker` path. |
| CC-A2-02 | Customer VM baseline and FFmpeg library check | PASS | Read-only SSH from VMware host to `.135`: 2 vCPU, 3,430,996 KiB total, 2,776,320 KiB available; FFmpeg and libavformat/libavcodec/libavutil packages are `8.0.1-3ubuntu2`. Earlier A.1.1 publisher binary is absent. |
| CC-A2-03 | RTSPS 1 publisher / 1 HLS viewer | NOT RUN | Central isolated MediaMTX could not be provisioned. |
| CC-A2-04 | RTSPS 5 publishers / 5 HLS viewers | NOT RUN | Central isolated MediaMTX could not be provisioned. |
| CC-A2-05 | RTSPS 10 publishers / 20 HLS viewers | NOT RUN | No actual HLS media delivery or resource data collected. |
| CC-A2-06 | 30-minute sustained workload | NOT RUN | Workload did not start. |
| CC-A2-07 | 60-minute stability workload | NOT RUN | Workload did not start. |
| CC-A2-08 | Repeated publisher disconnect and recovery | NOT RUN | No publisher sessions were created. |
| CC-A2-09 | Publisher/customer VM/MediaMTX CPU and RSS | NOT RUN | No runtime processes were started. |
| CC-A2-10 | Input/output bitrate, RTSPS/TCP overhead and actual HLS bytes | NOT RUN | Requires isolated publisher and HLS sessions. |
| CC-A2-11 | Frame continuity/loss, HLS startup and recovery latency | NOT RUN | Requires actual decoded media delivery. |
| CC-A2-12 | Socket/FD counts, memory growth and traffic cessation | NOT RUN | No runtime interval was available to measure. |
| CC-A2-13 | Comparable secure SRT/UDP performance | BLOCKED | The A.1.1 publisher has no previously qualified SRT passphrase channel; FFmpeg CLI credentials were exposed in A.1. Do not benchmark through that path. |
| CC-A2-14 | NAT/CGNAT/UDP-block qualification | NOT RUN | Explicitly deferred to Phase A.3; no same-subnet result is represented as traversal. |

Phase A.2 runtime qualification remains NOT RUN and is not accepted. The direct-host and Customer VM read-only prerequisites passed; Docker invocation remains BLOCKED for the current unprivileged process. The operator harness and exact execution command are documented in [PERFORMANCE_QUALIFICATION.md](PERFORMANCE_QUALIFICATION.md). The earlier [`environment-check.json`](../../acceptance-evidence/customer-connectivity-phase-a2/environment-check.json) is preserved; [`resume-environment-check.json`](../../acceptance-evidence/customer-connectivity-phase-a2/resume-environment-check.json) records the direct-host discovery. No load was launched, so no runtime PASS or measured FAIL is claimed. SRT remains optional and BLOCKED.

**Resume update — 2026-12-21:** the historical rows above are preserved. Direct Docker execution succeeded in the authorized host context without sudo. Smoke evidence `runtime-62c636fb6c.json` is `SMOKE_PASS`, including actual HLS segment decode, shutdown, traffic cessation, PID namespace FD/socket sampler preflight and run-owned cleanup. Full qualification is running in unique project `customer-connectivity-a2-f8403631c4`; current status is in [PERFORMANCE_QUALIFICATION.md](PERFORMANCE_QUALIFICATION.md) and `runtime-f8403631c4.json`.

**Final direct-host execution update — 2026-12-22:** the historical NOT RUN/BLOCKED rows above are preserved as the earlier environment state. Docker was run directly on VMware-Ryzen without sudo; SSH was used only for read-only checks on the Customer VM `.135`, not the local `.128` host. Latest smoke [`runtime-4cf92ea190.json`](../../acceptance-evidence/customer-connectivity-phase-a2/runtime-4cf92ea190.json) is `SMOKE_PASS`; run-owned Compose, image, VM temp and local temp cleanup passed for every completed runtime.

| Profile | Result | Measured outcome |
| --- | --- | --- |
| A2-S1, `runtime-ce51c007cf.json` | FAIL | 600 s; HLS continuity, segment delivery, bitrate, session and traffic checks passed. Customer VM total CPU p95 was 100% against 85%. Full resource gate is NOT RUN because the secure publisher's FD count is hidden by its non-dumpable setting. |
| A2-S5, `runtime-ce51c007cf.json` | FAIL | 600 s; three media-segment HTTP 404s. Frame ratio 1.00436 and recovery p95 4.132 s. Customer VM CPU p95 was 100%; full resource gate is NOT RUN for unavailable publisher FDs. |
| A2-S10, `runtime-8c7f75263e.json` | FAIL | 1800 s and 50 reconnects completed. Twenty media-segment HTTP 404s and maximum timestamp gap 2.133 s exceeded continuity limits. Frame ratio 1.00160, startup p95 4.137 s, recovery p95 4.589 s. Customer VM CPU p95 was 100%; full resource gate is NOT RUN for unavailable publisher FDs. |
| A2-STABILITY, `runtime-d18ece69cd.json` | FAIL | 3600 s, 20 viewers; 0 segment/decode errors and 0 sequence gaps, but max timestamp gap was 2.400 s. Frame ratio 0.99902; startup p95 4.169 s. Customer VM CPU p95 was 100%; full resource gate is NOT RUN for unavailable publisher FDs. |

Phase A.2 is closed as a completed performance investigation. The full performance qualification remains FAIL; its limitations are accepted as inputs to MVP development, not as production performance approval. Deferred debt is HLS segment 404s under reconnect, timestamp gaps above 2 seconds, VM CPU p95 above threshold and unavailable publisher FD measurement. Capacity estimate remains NOT RUN. Secure SRT remains BLOCKED; NAT/CGNAT, UDP-block and packet-loss cases remain deferred to A.3. Production security blockers remain in [SECURITY_MODEL.md](SECURITY_MODEL.md), including production Agent identity/assignment, secure publisher credential integration, customer-side encrypted credential storage and exact-session revocation/reconciliation.

## Phase A.3 — Initial access attempt (2026-12-23; superseded by final qualification below)

**Historical status: BLOCKED at the initial access attempt.** The authorized runtime could not authenticate to VMware-Ryzen at `192.168.13.128`, so no tests ran in that attempt. The approved SSH alias and topology became available in a later resumed run; the final A.3 qualification below supersedes this checkpoint without erasing it.

| ID | Test | Result | Evidence / limitation |
| --- | --- | --- | --- |
| CC-A3-01 | Inspect current VMware topology and routing | BLOCKED | No current host route/interface output could be collected. Historical A.1 evidence records `.135/24`, gateway `.2`, and `.128` on-link; it is not a current A.3 observation. |
| CC-A3-02 | Prove media source translation at receiver | NOT RUN | No isolated NAT route or endpoint capture was established. Historical outbound HTTPS NAT does not prove translation of the media flow. |
| CC-A3-03 | Outbound-only RTSPS/TCP publication through controlled NAT | NOT RUN | Secure A.1.1 publisher and A.2 isolated MediaMTX harness were not launched. |
| CC-A3-04 | Authenticated HLS delivery and frame decode, without transcode | NOT RUN | No A.3 publisher or viewer session ran. A.1/A.2 results remain historical direct-path evidence. |
| CC-A3-05 | Controlled interruption, recovery, publisher stop and cleanup | NOT RUN | No media network was interrupted and no run-owned resources were created. |
| CC-A3-06 | Trusted CA/server identity accepted; invalid CA and mismatched identity rejected | REUSED (A.1/A.1.1) | Prior native FFmpeg 8.0.1 evidence remains valid for unchanged TLS verification behavior; it does not establish the A.3 route. |
| CC-A3-07 | Invalid publisher credential rejected | REUSED (A.1.1) | Prior secure libavformat publisher evidence remains valid for unchanged publisher behavior; it does not establish NAT traversal. |
| CC-A3-08 | Cross-tenant path denied | REUSED (A.1.1/A.1.2) | Prior isolated authorization evidence remains valid for unchanged authorization behavior; no A.3 runtime check occurred. |
| CC-A3-09 | Revoked credential denied on reconnect | REUSED (A.1.1/A.1.2) | Prior isolated lifecycle evidence remains valid for unchanged revocation behavior; no A.3 runtime check occurred. |
| CC-A3-10 | Credentials absent from argv, environment, logs and evidence | NOT RUN (A.3) | A.1.1 qualified the libavformat publisher channel, but no A.3 process or evidence scan ran. No credential-bearing command was issued in this attempt. |
| CC-A3-11 | Controlled lab NAT vs real ISP CGNAT | NOT RUN | No NAT topology was established. Real ISP CGNAT remains expressly out of scope. |

The initial sanitized access outcome is retained in [`runtime-access-blocked.json`](../../acceptance-evidence/customer-connectivity-phase-a3/runtime-access-blocked.json). The prior same-subnet route was not NAT qualification. SRT, UDP loss, long stability runs, performance optimization, capacity estimation and real ISP CGNAT remain NOT RUN/out of scope.

## Phase A.3 — Final controlled NAT qualification (2026-12-23)

**Status: PASS / CLOSED for the mandatory A.3 scope.** Tests ran from VMware-Ryzen against the existing Customer VM and an isolated MediaMTX 1.13.1 Compose project on iMac `iMac18-2`. The Customer VM route to `192.168.50.161` used gateway `192.168.13.2`. A header-only SYN capture on iMac interface `enp3s0f0` observed source `192.168.50.238`; it did not observe the Customer VM's original `192.168.13.135` address. This is controlled laboratory NAT evidence, not real ISP CGNAT evidence.

| ID | Test | Result | Evidence / limitation |
| --- | --- | --- | --- |
| CC-A3-01 | Verify execution context, SSH targets and route | PASS | VMware-Ryzen had `.128/24` and `.39/24`; Customer VM `.135/24` routed the iMac `.161` through `.2`; `.161/24` was owned by SSH target `iMac18-2` (`imac-staging`). |
| CC-A3-02 | Prove source translation at receiving endpoint | PASS | iMac physical-interface SYN capture on dedicated RTSPS port 18554 observed `192.168.50.238`, not `.135`. No packet payload was captured or retained. |
| CC-A3-03 | Outbound RTSPS/TCP publication through NAT; no Customer-side listener | PASS | A.1.1 secure libavformat publisher opened the test RTSPS/TCP path. No Customer listener existed on test ports 18554/18888; no port forwarding was configured. |
| CC-A3-04 | Authenticated HLS delivery and frame decoding | PASS | Viewer credentials were sent in HTTP Authorization headers. Five HLS requests returned HTTP 200; two segments totaling 199,368 bytes plus a 692-byte init segment decoded 60 H.264 frames. |
| CC-A3-05 | No transcoding | PASS | The qualified publisher used libavformat packet stream copy. Decoded HLS remained H.264, 640×360 at 15 fps. |
| CC-A3-06 | Controlled interruption and recovery | PASS | Restarted only the isolated MediaMTX/source services. The old publisher transport ended; a fresh publisher session and HLS decode succeeded. |
| CC-A3-07 | Publisher termination and cleanup | PASS | SIGTERM stopped the publisher and its MediaMTX publish session disappeared. Test Compose project, temporary directories and listeners were removed. All 24 pre-existing iMac container IDs remained unchanged. |
| CC-A3-08 | Correct TLS CA/identity accepted; wrong CA and mismatched identity rejected | PASS | The valid CA/IP identity published successfully. Both negative identity cases returned generic rejection. |
| CC-A3-09 | Invalid publisher credentials rejected | PASS | Wrong publisher secret was rejected before publication with a generic result. |
| CC-A3-10 | Other-tenant publish/read isolation | PASS | Tenant-A publisher could not publish Tenant-B path; Tenant-A HLS viewer received an HTTP error for Tenant-B path. |
| CC-A3-11 | Revoked publisher credentials cannot reconnect | PASS | Removed the active publisher identity from test authorization, restarted only the isolated service and confirmed the old credential could not reconnect. |
| CC-A3-12 | No plaintext credentials in process arguments, environment, logs or evidence | PASS | Publisher credentials were supplied only on stdin; `env -i` supplied no credential variables. Exact secret scans found zero matches in sampled active process arguments, server logs, captured command output or acceptance evidence. The secure publisher is non-dumpable; A.1.1 process-environment scan evidence is reused for that property. |
| CC-A3-13 | Real ISP CGNAT | NOT RUN / OUT OF SCOPE | The test qualifies this controlled VMware laboratory NAT path only. |

Sanitized runtime evidence and reproducible harness are in [`customer-connectivity-phase-a3/`](../../acceptance-evidence/customer-connectivity-phase-a3/). MediaMTX 1.13.1 used dedicated ports `.161:18554` (RTSPS/TCP), `.161:18888` (HLS) and loopback-only API `127.0.0.1:19997`. Existing iMac deployments, production MediaMTX, VMware network settings, firewall rules and management connectivity were left unchanged. Phase A.2 benchmarks were not repeated.
