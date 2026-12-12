# Gateway Agent Certificate Operations

`gateway-admin` is an offline, operator-run CLI. It uses the production fingerprint and installation validation from `gateway-transport-core`; it does not run a network service or distribute Agent private keys. OpenSSL 3 command-line tools must be available on the administrative host.

Build and inspect the command set:

```sh
cargo build --locked --manifest-path gateways/gateway-admin/Cargo.toml
gateways/gateway-admin/target/debug/gateway-admin
```

## Agent CA

Create the parent directory with restrictive permissions, then create a new CA in a path that does not already exist:

```sh
install -d -m 0700 /srv/gateway-admin
gateway-admin ca-init /srv/gateway-admin/agent-ca 3650
gateway-admin ca-inspect /srv/gateway-admin/agent-ca
```

The CLI refuses to overwrite the CA directory. It creates a 3072-bit RSA CA key with mode `0600` and a public CA certificate. The CA certificate has critical `CA:TRUE,pathlen:0` constraints and `keyCertSign,cRLSign` key usage. Validity is specified in days (1–3650). Keep the CA directory in offline administrative custody, outside Gateway and Agent runtime deployments. Copy only `agent-ca.crt` to Gateway trust configuration. The CA key is an unencrypted PEM protected by filesystem permissions; the CLI does not manage encrypted backups or hardware key storage, so protect the administrative host and backups with the organization's offline/storage encryption controls.

Browser HTTPS certificates and their issuer remain separate. They are not generated or managed by this CLI.

## Register and issue an Agent credential

Use one private mode-`0700` state directory for this operator database. Register an existing canonical installation UUID and one or more tenant UUIDs, or ask the tool to create the installation UUID:

```sh
gateway-admin installation-add /srv/gateway-admin/state INSTALLATION_UUID TENANT_UUID[,TENANT_UUID...]
# or
gateway-admin installation-new /srv/gateway-admin/state TENANT_UUID[,TENANT_UUID...]
```

The state file is bounded to 64 KiB and mode `0600`. Duplicate installations, tenants, and certificate fingerprints are rejected. A newly registered record is pending and has no authorized certificate until issuance. Tenant IDs are trusted installation metadata; they do not establish browser user authorization.

On the installation host, create the private key and CSR in a new directory whose parent is private:

```sh
install -d -m 0700 /etc/gateway-agent/credentials
gateway-admin agent-keygen INSTALLATION_UUID /etc/gateway-agent/credentials/credential-v1
```

The installation-side key is RSA 3072 and mode `0600`; the CSR contains only the canonical installation UUID as its CN and the matching `urn:coltrack:installation:<uuid>` SAN. Transfer only `agent.csr` to the administrator through the approved private channel. Never transfer the private key.

After verifying the request belongs to the expected installation, issue the client certificate:

```sh
gateway-admin issue-agent /srv/gateway-admin/state /srv/gateway-admin/agent-ca INSTALLATION_UUID ./approved-agent.csr ./issued-agent.crt 365
gateway-admin fingerprint ./issued-agent.crt
```

Validity is specified in days (1–825). Issuance verifies the CSR signature and exact installation subject, ignores CSR-requested extensions, and issues a CA:FALSE certificate with critical digital-signature/key-encipherment usage, critical `clientAuth` EKU, and the installation SAN. The CLI computes the lowercase SHA-256 fingerprint over the complete DER certificate and atomically adds it to the authorized installation record. A valid CA signature alone does not authorize a certificate.

Return only the issued certificate to the installation host. Create its Agent runtime configuration with the existing fixed upstream and Gateway endpoints:

```sh
gateway-admin agent-config INSTALLATION_UUID \
  wss://gateway.example.invalid:443/tunnel gateway.example.invalid 203.0.113.10:443 \
  127.0.0.1:9000 /etc/gateway-agent/gateway-ca.pem \
  /etc/gateway-agent/credentials/credential-v1/agent.crt \
  /etc/gateway-agent/credentials/credential-v1/agent.key \
  /etc/gateway-agent/agent-v1.conf
```

The Agent configuration is bounded, validated, mode `0600`, and contains credential paths rather than key contents. Keep the private key local to the installation. The `upstream` is a fixed socket address; arbitrary per-request destinations are not supported.

## Export and apply Gateway authorization

Start from a protected base Gateway configuration containing listener addresses, the browser-independent Gateway server certificate/key, the public Agent CA certificate path, handshake limit, and existing fallback upstream. The internal HTTP listener must remain loopback-only. Export registry data from the local state:

```sh
gateway-admin gateway-export /srv/gateway-admin/state ./gateway-base.conf ./gateway-next.conf
```

The export is no larger than 64 KiB, mode `0600`, validated with `InstallationRegistry`, and uses `registry_mode=explicit` plus repeated installation entries. The explicit marker allows a deliberately empty authorization registry after the last fingerprint is removed; Gateway then starts with no authorized Agent identities. Install the reviewed output atomically and restart Gateway to apply it. Gateway configuration is a startup snapshot; state edits do not affect a running process.

The state directory is a small local operator store, not a multi-host database. A create-new lock serializes CLI writers; a stale `.admin.lock` is never silently reclaimed and requires an operator to verify that no writer remains before removing it. State replacement and config output use temporary files, fsync, and atomic rename/link operations. Keep state and generated config out of Git and restrict them to administrators.

## Manual certificate rotation and rollback

1. Preserve the current Agent config, certificate, and key in protected backup storage. Generate a new key/CSR on the installation host with `agent-keygen` into a new output directory.
2. Issue the CSR with `issue-agent`. This authorizes the new fingerprint beside the old fingerprint.
3. Export and apply the overlapping Gateway registry, then restart Gateway. All existing tunnels disconnect; unaffected Agents reconnect through the existing supervisor. Verify the Agent installation remains authorized under both fingerprints.
4. Stop the old Agent process, switch its config to the new certificate and key, then start it. Do not run two Agents for the same installation concurrently: duplicate active installation publication is rejected and does not replace the original.
5. Verify fresh tunnel publication and installation-specific GET/POST behavior. Retain the old key/config and Gateway backup until this succeeds.
6. Remove the old fingerprint with `revoke`, export the final Gateway config, install it, and restart Gateway. Verify the new certificate reconnects and the old certificate is rejected.

Before step 6, rollback by restoring the old Agent config/certificate/key and the prior Gateway config, then restart Gateway and Agent. If the old fingerprint has already been removed, first authorize its still-valid certificate again (the `authorize` command validates CA, client-auth EKU and installation SAN), export/apply the Gateway config, and restart. This is a manual sequential rotation, not an uninterrupted or dual-tunnel handoff.

## Authorization removal

Obtain the canonical fingerprint with `fingerprint`, then remove it from its installation:

```sh
gateway-admin revoke /srv/gateway-admin/state INSTALLATION_UUID LOWERCASE_SHA256_FINGERPRINT
gateway-admin gateway-export /srv/gateway-admin/state ./gateway-base.conf ./gateway-next.conf
```

Fingerprint removal is Gateway authorization removal, not formal PKI CRL/OCSP revocation. It becomes effective only after the exported configuration is installed and Gateway restarts. That controlled restart terminates all Gateway sessions; unaffected Agents reconnect automatically. After the restart, a removed certificate cannot authenticate a new tunnel. Do not claim immediate revocation while an old Gateway process still holds the previous registry. No live reload, selective active-session eviction, CRL, or OCSP is implemented.

## Operational limits

- CA signing is a local OpenSSL operation; there is no enrollment endpoint or automated certificate delivery.
- CA and Agent private keys are unencrypted PEM files required by the current runtime loader and rely on restrictive filesystem permissions and protected hosts/backups.
- The admin lock coordinates cooperating CLI processes on one local filesystem; multi-host concurrent administration is unsupported.
- Gateway authorization changes require a controlled process restart and interrupt all current tunnels.
- The loopback HTTP selector is an isolated acceptance interface, not end-user authorization or public ingress. Production browser routes remain fail-closed pending application authorization integration.
