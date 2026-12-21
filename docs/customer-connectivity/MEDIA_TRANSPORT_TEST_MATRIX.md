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
