# Customer Camera Connectivity: Media Transport Spike

**Result status:** Phase A.1 and A.1.1 investigations completed on the available customer VM. Production media transport qualification, routed/NAT and network recovery qualification remain open; this is not production deployment approval.
**Repository revision:** `fcf4031a0a91eb6e3eae46098d584323c3c9feef`.
**Earlier Compose environment:** isolated project `customer-connectivity-phase-a` with synthetic input and temporary credentials; no maintained deployment was targeted.
**Phase A.1 environment:** isolated project `customer-connectivity-phase-a1`, with one MediaMTX container on a dedicated bridge. RTSPS/HLS/SRT were bound only to VMware-Ryzen `192.168.13.128`; API 9997 had no host binding. Customer VM: `192.168.13.135`, Ubuntu 26.04.1 x86-64. Synthetic inputs, IDs, credentials and certificates only. No production deployment, host firewall, SSH configuration or VMware network setting changed.

## Exact tested versions

| Component | Version and evidence |
| --- | --- |
| MediaMTX central and synthetic source | `bluenviron/mediamtx:1.13.1`; exact image tag used in the isolated Compose manifest. |
| FFmpeg synthetic source/publisher/probe | `linuxserver/ffmpeg:7.1.1`; runtime reports FFmpeg 7.1.1, libavutil 59.39 and libavformat 61.7. Build has `--enable-libsrt`, `--enable-openssl`, `--enable-libx264`. |
| Repository Rust ingest runtime | Existing Dockerfile uses `rust:1.89-bookworm` builder and Debian Bookworm slim runtime with apt-installed FFmpeg not version-pinned. That production source image was not the experiment binary; transport results apply to the exact pinned FFmpeg 7.1.1 test image only. |
| A.1.1 native libavformat publisher prototype | Customer VM FFmpeg `8.0.1-3ubuntu2`; libavformat `62.3.100`, libavcodec `62.11.100`, libavutil `60.8.100`. Experimental C helper was linked to these installed libraries and is retained under `acceptance-evidence/customer-connectivity-phase-a1-1/`. |

### Phase A.1 customer build comparison

| Build | Exact runtime | Relevant build features |
| --- | --- | --- |
| Container | `linuxserver/ffmpeg:7.1.1`; libavutil 59.39.100, libavcodec 61.19.101, libavformat 61.7.x | `--enable-libsrt`, `--enable-openssl`; RTSP muxer help exposed no `tls_verify`, `ca_file` or `verifyhost`. |
| Customer VM native | Ubuntu `ffmpeg 8.0.1-3ubuntu2`; libavutil 60.8.100, libavcodec 62.11.100, libavformat 62.3.100 | `--enable-gnutls`, `--enable-libsrt`, `--enable-libx264`; RTSP muxer and demuxer exposed `tls_verify`, `ca_file`, `verifyhost`. |

## Topology and configuration

Compose created three synthetic services: source MediaMTX with internal RTSP, FFmpeg H.264 generator (640x360 at 15 fps, 700 kbit/s target), and central MediaMTX. The central MediaMTX exposed RTSP only as RTSPS on 8322, HLS on internal 8888 and SRT on internal 8890. API, metrics, pprof, RTMP and WebRTC were disabled. Central publish/read users were action/path scoped to one synthetic camera path. SRT used a path-specific passphrase. Test certificates and credentials were generated outside the repository under `/tmp`; the evidence directory contains redacted configuration templates and results only.

Publisher used `-c:v copy` / no encoder for forwarding. Protected HLS was accessed with synthetic read principals. The current harness and public synthetic certificates are retained under `acceptance-evidence/customer-connectivity-phase-a1/`.

## Phase A.1 customer VM topology

Customer VM `ens33=192.168.13.135/24` used default gateway `192.168.13.2`, 2 vCPU, 3.3 GiB RAM and an 18 GiB filesystem with about 13 GiB free. VMware-Ryzen had `ens33=192.168.13.128/24` and `ens37=192.168.50.39/24`. `tracepath` to `.128` reached it directly in one hop and `ip route get` selected the on-link `/24`. Thus media traffic to `.128` bypassed `.2` and was **not a NAT traversal test**. The route to `.50.39` selected `.2`; `tracepath` got no further response. HTTPS egress from the customer VM succeeded and an external address-echo service returned a public egress address (value intentionally not retained), proving upstream source NAT somewhere beyond the VM. This does not identify the NAT device or prove UDP behavior through it.

Before testing, customer VM listeners included SSH, local DNS, NTP and SMTP; there was no Edge Agent. The test created no customer-facing listener. During test, RTSPS 8322/TCP and HLS 8889/TCP were reachable from `.135`; API 9997 was closed from `.135`. SRT 8890/UDP was proven only on the directly connected `/24`.

## RTSPS TCP

**Functional and security:** MediaMTX 1.13.1 accepted native FFmpeg 8.0.1 RTSPS/TCP with the generated CA and IP SAN. Protected HLS returned 200. Wrong CA and wrong `verifyhost` each failed (FFmpeg exit 251). `-c:v copy` was requested; HLS codec remained H.264. The private MediaMTX API listed the exact active RTSPS session; `POST /v3/rtspssessions/kick/{id}` returned 200, removed that session and the FFmpeg publisher exited. The API had no host port mapping and was closed from the customer VM.

The pinned FFmpeg 7.1.1 build remains **FAIL** for RTSPS identity: wrong CA and wrong hostname options both still returned success. Its RTSP muxer help exposed no TLS verification options. Do not use that build for RTSPS on an untrusted network. Native FFmpeg 8.0.1/GnuTLS is the tested secure build.

**Credential handling:** synthetic publisher credentials were visible in process arguments for both builds; native SRT passphrases were visible too. Native FFmpeg SRT auth failures emitted synthetic username/password and passphrase in stderr. RTSPS TLS failure diagnostics did not contain the password in the tested scan; MediaMTX logs had zero exact synthetic-secret matches. No real secrets or raw logs/argv were retained. The CLI credential path is a product blocker.

## Phase A.1.1 secure publisher qualification

An isolated libavformat 62 prototype was run from the Customer VM against synthetic camera and publisher identities on the isolated MediaMTX 1.13.1 project. It accepted credentials through stdin, rejected credential-bearing caller URLs, created authenticated URLs in process memory, suppressed FFmpeg diagnostics, disabled core dumps and made the process non-dumpable. It passed the trusted synthetic CA and expected server-name path, copied H.264 without transcoding and delivered protected HLS (HTTP 200). Twenty generated username/password values had zero exact matches in the remote process argv/environment snapshot, application and MediaMTX/callback logs, generic diagnostics, metrics or checked acceptance evidence. Wrong publisher credentials and malformed credential-bearing URLs were rejected with generic results. The FFmpeg CLI architecture has no verified secure RTSP credential-input mechanism; the libavformat result is a separate prototype, not a fix to CLI argument handling.

The synthetic callback checked agent binding, tenant ownership, camera assignment, canonical path, action and expiry. It denied a mismatched agent/tenant binding, same-tenant unassigned agent, cross-tenant credential, unauthorized path and read/publish scope confusion; concurrent publication to the occupied path was rejected. This is test-only callback behavior: the existing platform callback lacks Agent ID/assignment input. Platform credential state and active-session management were not wired into the test.

Rotation succeeded after the old session was explicitly fenced. Changing a credential to revoked denied reconnect but did not close the established session; the private MediaMTX 1.13.1 API kick returned 200 and the client exited in 0.313 s. An 18-second callback `expireAt` did not terminate an active session, although a fresh connection after expiry was denied. Treat expiry authorization and active session termination separately. MediaMTX exact-session kick works, so a gateway is not required by this evidence; production must implement assignment-bound auth, bounded Agent leases and session reconciliation. Customer-only local credential persistence was not tested: synthetic state was held on the test host and the process received test values over stdin.

The complete sanitized status record, isolated harness, hashes and reproduction boundary are in `acceptance-evidence/customer-connectivity-phase-a1-1/`; see [the updated matrix](MEDIA_TRANSPORT_TEST_MATRIX.md). Final bounded runner result: 25 PASS, 1 FAIL (`expireAt` did not terminate an active session), 0 BLOCKED, 0 NOT RUN. Separate production callback binding, local secret storage, broader concurrency and repeated network-race testing remain NOT RUN.

## SRT caller mode over encrypted UDP

**Functional and authorization:** both FFmpeg builds support `libsrt`. MediaMTX 1.13.1 accepted caller-mode publication with distinct synthetic user/password principals scoped to `tenant-a/camera-1` and `tenant-b/camera-1`, and a passphrase configured per path. Native FFmpeg 8.0.1 and container FFmpeg 7.1.1 both published via stream-copy; authenticated HLS probed H.264 640x360 at 15 fps. Tenant-B identity published/read its path. Tenant-A identity could not publish to tenant-B path; tenant-A viewer received 401 on tenant-B HLS. Wrong SRT credentials and wrong passphrase each returned FFmpeg exit 251. These results validate MediaMTX's configured per-path authorization, not Agent Manager enrollment or dynamic credentials.

For native and container SRT publishers, `POST /v3/srtconns/kick/{id}` returned 200. The selected connection disappeared from the list and FFmpeg exited. This verifies active-session revocation on the test server. The publisher principals were static internal MediaMTX users; unique Agent certificate binding, credential expiry/rotation and revocation propagated from platform state were not tested. A private HTTP auth callback can be evaluated for those platform decisions.

Packet-loss, UDP-blocked egress/fallback, transport reconnect and 30–60 minute stability were **NOT RUN**. The VM exists, but the media endpoint shared its `/24`; no NAT traversal was exercised. Do not infer SRT WAN resilience from same-L2 success.

## Direct MediaMTX vs ingress adapter

**Decision:** no dedicated Media Ingress Gateway is required for the initial transport. Direct MediaMTX 1.13.1 provided tested per-path publisher identities, cross-path denial and targeted active kick for RTSPS and SRT. Keep its administrative API private and unpublished. Production dynamic identity should use a reviewed MediaMTX auth callback backed by platform Agent/tenant/Camera assignment. Add an ingress adapter only if that callback or MediaMTX isolation cannot meet capability expiry, revocation, protocol conversion or network policy.

## Measurements and evidence limits

Earlier A.2 Compose samples remain historical and are not comparable to A.1. Native FFmpeg 8.0.1 stream-copy sample: RTSPS 4.4% CPU / 57,832 KiB RSS / 3 threads; SRT 3.5% / 57,652 KiB / 6 threads. SRT FFmpeg progress reported 853.8 kbit/s mux bitrate and 647,472 bytes for the short run; source file reported 755,594 bit/s. No protocol-level overhead was isolated. Container FFmpeg 7.1.1 SRT sample: 1.94% CPU / 8.273 MiB RSS / 6 PIDs; central MediaMTX 4.79% CPU / 18.78 MiB RSS / 11 PIDs. These are one-time samples on different VM/container accounting and not a fair capacity comparison. Dropped frames were not measured. HLS ffprobe returned H.264. Detailed sanitized evidence is in `acceptance-evidence/customer-connectivity-phase-a1/`.

No 30–60 minute stability run was performed. Such a run and any broader/load/soak testing require approval under repository policy. No full platform Stream Service/Gateway playback path was run; MediaMTX-protected HLS was verified directly within the isolated project only.

## Recommendation

1. Reject FFmpeg 7.1.1 for public RTSPS; pin a customer client build with effective CA/hostname validation, such as the tested native FFmpeg 8.0.1/GnuTLS build.
2. Carry RTSPS/TCP as the initial primary candidate and SRT caller as UDP alternative into Phase A.2, pending actual NAT, UDP-block, interruption and reconnect qualification.
3. Use direct MediaMTX first with a platform-backed auth callback and private targeted-kick API. Phase A.1 evidence does not require a dedicated Media Ingress Gateway.
4. Do not implement credential-bearing FFmpeg CLI URLs; argv and SRT error output leaked the synthetic credentials. Carry the isolated libavformat approach forward only after its secret source, local encrypted storage, diagnostics and integration boundary are reviewed; it is not production-ready.
