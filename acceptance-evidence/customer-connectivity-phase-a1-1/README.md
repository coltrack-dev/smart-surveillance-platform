# Customer Connectivity Phase A.1.1 Evidence

This directory contains isolated experimental code and sanitized evidence for the bounded Secure Publisher Qualification. It is not production code and is not wired into a maintained deployment.

## Reproduction boundary

- Repository revision at start: `fcf4031a0a91eb6e3eae46098d584323c3c9feef`.
- Compose project: `customer-connectivity-phase-a1-1`; exact containers use `cc-a11-*` names.
- MediaMTX: `bluenviron/mediamtx:1.13.1`, runtime reported `v1.13.1`, image `sha256:0296ef41522724a35d0be1c42f84824f8aa3e664e4af949cdddc2bdf30b6c364`.
- Synthetic camera container: `linuxserver/ffmpeg:7.1.1`, image `sha256:aea59a11c54291ac456bb2d67000445e5a8994f70bc3d96cdc29f022fbbf89fb`.
- Customer Edge VM: Ubuntu 26.04.1 x86-64, native FFmpeg `8.0.1-3ubuntu2`, libavformat `62.3.100`, libavcodec `62.11.100`, libavutil `60.8.100`.
- Prototype was linked against the same FFmpeg 8.0.1 library versions installed on the Customer VM.
- The `.135` customer VM and `.128` VMware-Ryzen test endpoint were reachable on the same L2 subnet in the earlier topology check. This evidence does not qualify NAT/CGNAT media transport.
- No inbound listener was installed on the Customer VM. Host ports on `.128` were only the isolated synthetic test RTSPS, HLS and SRT endpoints; MediaMTX API and metrics had no host binding.

## Artifacts

- `secure_publisher.c`: isolated libavformat publisher prototype. Credentials are read from stdin, never argv/env; the prototype rejects credential-bearing caller URLs, suppresses libavformat logs, limits core dumps and disables process dumpability.
- `auth_server.py`: synthetic test-only MediaMTX HTTP auth callback with agent/tenant/camera assignment checks and aggregate-only counters.
- `run_phase_a11.py`: bounded test harness. It creates synthetic credentials in memory and mode-0600 temporary state, runs the checks and writes only sanitized statuses/timings/counts.
- `compose.yml`, `mediamtx.yml`, `Dockerfile`: isolated lab configuration. Public test certificate material is present; private test keys and runtime auth state are not retained here.
- `phase-a1-1-results.json`: final sanitized run. 26 checks: 25 PASS, 1 FAIL, 0 BLOCKED, 0 NOT RUN. The failure is active-session termination by callback expiry.
- `test-ca.crt`, `server-public.crt`: public synthetic test certificates only.

## Final artifact hashes

```text
12511aacd2ae020d042ed30cded32ce5d3684ecb9b710f4bddb97ecfc5fb24a6  run_phase_a11.py
32173207e7c88350c24bc462a2545e11044b706ded8d090d5ce93b098f8c1c33  secure_publisher.c
e54a1b61f9547356b42a28c4039c44030cc7e77c3fa7ae3839ba6cf6eb5535c0  auth_server.py
605ce813be4956b2e6533f8cd8281ed241ce9edc1d80ec1d81e19b2a460ba3e3  compose.yml
6df2179658655bebbfc07aa2a537fb87c5d1524b844fc124dc23c6d80ff7bac8  mediamtx.yml
5c79745c3e9da41b1c4572d7253bc98823517074f1c27ca9f564fc1c5f34081a  phase-a1-1-results.json
```

To repeat, first provision only the isolated project and verify the exact target resources; then run:

```bash
python3 acceptance-evidence/customer-connectivity-phase-a1-1/run_phase_a11.py
```

The script uses SSH only for the dedicated Customer Edge VM test binary and synthetic probes. Do not point it at another host or reuse its temporary credentials. Raw secrets, auth state, private keys and raw logs were removed after the final scan. The artifact scan found zero exact synthetic credential matches.
