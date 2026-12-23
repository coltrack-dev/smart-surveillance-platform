# Customer Edge Agent MVP

This standalone Linux Rust service implements the Agent Manager control protocol 1.0 and Stream Service media capability contract. It does not replace or modify `video-ingest-agent`, and it opens no inbound network listener.

## Modules

- `config`: validates control/media endpoints and loads local camera mappings.
- `enrollment`, `identity`, `storage`: create an Ed25519 key, prove possession, redeem a single-use enrollment, verify certificate/key binding, and persist the identity using host-encrypted systemd credentials.
- `control`: outbound mTLS WebSocket, protocol 1.0 validation, heartbeat, bounded reconnect, certificate renewal, command acknowledgements, capability requests and publication observations.
- `reconcile`, `lease`: assignment generation/session fencing, a durable idempotent command journal and 90-second capability lease enforcement with renewal at 30 seconds and retries before expiry.
- `camera`: validates local RTSP source settings and rejects URLs with embedded credentials.
- `publisher`: supervises the qualified libavformat publisher helper. Camera and publication credentials are written only to its stdin; they never appear in argv or environment.

The Rust process supervises one publisher per assigned camera. It uses H.264 stream-copy and contains no transcoder. Camera/source state remains local. On control disconnect it stops local publication, reconnects with exponential backoff and jitter, then uses the new epoch and fresh desired snapshot. It never restores an old media grant after restart.

## Linux runtime requirements

- systemd with `systemd-creds`, a host credential key and `LoadCredentialEncrypted=` support.
- A dedicated `customer-edge-agent` system user and a protected `/var/lib/customer-edge-agent` state directory.
- OpenSSL 3 command-line tools for certificate parsing during enrollment/rotation, `curl` for the HTTPS one-time redemption request, and the Rust agent binary.
- The `secure-libav-publisher` helper built from the included qualified libavformat source. Build it against the pinned secure FFmpeg/libavformat 8.0.1 GnuTLS build and retain CA/hostname verification. Do not substitute the FFmpeg CLI.
- Outbound HTTPS to enrollment and outbound TLS/WSS to Agent Manager, plus outbound RTSPS/TCP to the configured media endpoint. No inbound customer port is needed.

Build the Rust agent with `cargo build --release --locked`. Build the publisher helper on a machine with the pinned libavformat development packages using `./build-secure-publisher.sh`. The helper requires the native development packages; an installed `ffmpeg` executable alone is insufficient.

## Enrollment

An authorized tenant administrator creates the one-time enrollment through `POST /api/v1/enrollments`. Deliver the returned credential using an approved secret channel. On the customer device, pass it over stdin, not an argument or environment variable:

```sh
sudo systemd-ask-password 'Agent Manager enrollment credential' \
  | sudo /usr/bin/customer-edge-agent enroll \
      https://agent-manager.example/api/v1/enrollments/redeem \
      /etc/customer-edge-agent/agent-manager-ca.pem \
      /etc/credstore.encrypted/customer-edge-agent/identity.cred
```

The client generates Ed25519 locally, signs the exact Agent Manager enrollment proof, validates the server CA and hostname through HTTPS, and checks that the issued certificate contains the generated public key. It encrypts the identity bundle with `systemd-creds --with-key=host`; the one-time credential is not persisted. `enroll` prints only the certificate expiry and does not print response credentials.

## Local camera configuration and storage

Create a local JSON file in a tmpfs with mode `0600`, for example:

```json
{
  "cameras": [
    {
      "cameraId": "ce58bfe6-d1e2-4b12-a400-cc802b4d318d",
      "sourceUrl": "rtsp://192.168.10.20:554/stream1",
      "username": "camera-user",
      "password": "local-camera-secret"
    }
  ]
}
```

Then encrypt it with the host key as `cameras.cred`, install it under `/etc/credstore.encrypted/customer-edge-agent/`, and remove the tmpfs plaintext:

```sh
sudo systemd-creds encrypt --with-key=host --name=cameras \
  /dev/shm/customer-edge-cameras.json \
  /etc/credstore.encrypted/customer-edge-agent/cameras.cred
sudo chmod 0600 /etc/credstore.encrypted/customer-edge-agent/cameras.cred
sudo rm /dev/shm/customer-edge-cameras.json
```

Configure only the camera ID-to-source mapping locally. The assignment camera ID comes from Agent Manager. Reject URL userinfo, query and fragment data; source credentials are separate fields and never leave the customer device. Until the qualified libavformat adapter has expanded character escaping tests, usernames/passwords must use only ASCII letters, digits, `-`, `_`, `.` and `~`.

The included systemd unit loads identity and camera credentials through read-only runtime credentials. The private key and camera passwords are absent from process arguments, environment, logs and platform messages. Protect the host credential key separately; host-root compromise remains outside this storage boundary.

## Control and media lifecycle

The client verifies the configured Agent Manager CA and DNS server identity, presents the enrolled certificate and accepts protocol major version 1.0 only. It handles `SESSION_ESTABLISHED`, `DESIRED_STATE_SYNC`, `COMMAND`, command acknowledgements, heartbeat, certificate renewal and the D.3 media capability/lease/publication messages. It rejects stale epochs/generations, expired commands and repeated command IDs using a durable local journal.

For `RUNNING`, the client requests a publish-only capability, verifies camera/path/generation/epoch and lease data, then starts the native publisher once. It renews after 30 seconds and retries an unanswered renewal every five seconds until the lease ends. At expiry, assignment stop, unassignment, epoch change or shutdown it terminates the local child and reports state when the control session is available. Stream Service independently denies stale reconnects and reconciles exact MediaMTX sessions.

Certificate renewal is installed to a mode-`0600` certificate metadata file under the service state directory and causes reconnect with the same private key. Key rotation is prepared on the device with `prepare-rotation`; submit its public key/proof to the authorized Manager certificate rotation endpoint, save its JSON response, then run `install-rotation` as root. The rotation response is checked against the separately host-encrypted pending key before replacing `identity.cred`.

## Deployment boundary and current integration limits

Agent Manager scans its existing durable command outbox once per second and delivers pending commands on the currently authenticated WebSocket. A command remains durable until acknowledgement or expiry; reconnect snapshots, epoch and generation checks, and the agent's idempotent command journal remain in force. The focused Java test covers delivery after assignment changes without reconnect. Live Rust-to-Java delivery still requires deployment acceptance.

The isolated three-service mTLS interoperability test, operator-approved credential provisioning, native publisher build on the customer OS, runtime grants, authenticated playback, and cleanup are the current E.2 acceptance work. Camera source credentials may both be empty for an anonymous RTSP source; if used, they remain paired and are held only in local encrypted configuration. No installer, frontend, discovery or SRT support is included.
