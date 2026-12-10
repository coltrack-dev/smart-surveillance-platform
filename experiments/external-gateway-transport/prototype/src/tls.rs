//! Verified, server-only TLS building blocks for the experimental tunnel.
//!
//! This module deliberately does not configure client-certificate
//! authentication. It is an intermediate transport layer, not the eventual
//! authenticated Agent endpoint.

use anyhow::{anyhow, ensure, Context, Result};
use rustls::{
    pki_types::{CertificateDer, PrivateKeyDer, ServerName},
    version, ClientConfig, RootCertStore, ServerConfig, SupportedProtocolVersion,
};
use std::{
    fs::{self, OpenOptions},
    io::{BufReader, Read},
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::{
    io::{AsyncRead, AsyncWrite},
    time::timeout,
};
use tokio_rustls::{client::TlsStream as ClientTlsStream, server::TlsStream as ServerTlsStream};

pub const TLS_HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(10);
pub const MAX_TLS_MATERIAL_FILE_BYTES: u64 = 1024 * 1024;

const TLS_VERSIONS: &[&SupportedProtocolVersion] = &[&version::TLS13, &version::TLS12];
const HTTP_1_1_ALPN: &[u8] = b"http/1.1";

/// Builds a RootCertStore from explicitly supplied trusted CA certificates.
pub fn trusted_roots(
    certificates: impl IntoIterator<Item = CertificateDer<'static>>,
) -> Result<RootCertStore> {
    let mut roots = RootCertStore::empty();
    let mut count = 0;
    for certificate in certificates {
        roots
            .add(certificate)
            .context("invalid certificate in configured TLS trust store")?;
        count += 1;
    }
    ensure!(
        count > 0,
        "TLS trust store must contain at least one CA certificate"
    );
    Ok(roots)
}

/// Creates a client config that verifies the server chain and hostname using
/// only the explicitly provided trust roots. No client certificate is sent.
pub fn server_auth_client_config(roots: RootCertStore) -> Result<Arc<ClientConfig>> {
    let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let mut config = ClientConfig::builder_with_provider(provider)
        .with_protocol_versions(TLS_VERSIONS)
        .context("configure supported TLS versions")?
        .with_root_certificates(roots)
        .with_no_client_auth();
    config.alpn_protocols = vec![HTTP_1_1_ALPN.to_vec()];
    Ok(Arc::new(config))
}

/// Creates an intermediate server-only TLS config. Do not use this function
/// for an Agent listener that is required to authenticate client certificates.
pub fn server_only_config(
    certificate_chain: Vec<CertificateDer<'static>>,
    private_key: PrivateKeyDer<'static>,
) -> Result<Arc<ServerConfig>> {
    ensure!(
        !certificate_chain.is_empty(),
        "TLS server certificate chain must not be empty"
    );
    let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let mut config = ServerConfig::builder_with_provider(provider)
        .with_protocol_versions(TLS_VERSIONS)
        .context("configure supported TLS versions")?
        .with_no_client_auth()
        .with_single_cert(certificate_chain, private_key)
        .context("server certificate and private key do not form a valid identity")?;
    config.alpn_protocols = vec![HTTP_1_1_ALPN.to_vec()];
    Ok(Arc::new(config))
}

/// Loads a PEM certificate chain from a regular, non-symlink file.
pub fn load_certificate_chain(path: impl AsRef<Path>) -> Result<Vec<CertificateDer<'static>>> {
    let path = path.as_ref();
    let bytes = read_regular_file(path, false)?;
    let mut reader = BufReader::new(bytes.as_slice());
    let certificates = rustls_pemfile::certs(&mut reader)
        .collect::<std::result::Result<Vec<_>, _>>()
        .with_context(|| format!("parse certificate chain from {}", path.display()))?;
    ensure!(
        !certificates.is_empty(),
        "no certificates found in {}",
        path.display()
    );
    Ok(certificates)
}

/// Loads one PEM private key from a regular, non-symlink file. On Unix, the
/// file must be mode 0400 or 0600. Encrypted private-key PEM is not supported.
pub fn load_private_key(path: impl AsRef<Path>) -> Result<PrivateKeyDer<'static>> {
    let path = path.as_ref();
    let bytes = read_regular_file(path, true)?;
    rustls_pemfile::private_key(&mut BufReader::new(bytes.as_slice()))
        .with_context(|| format!("parse private key from {}", path.display()))?
        .ok_or_else(|| {
            anyhow!(
                "no supported unencrypted private key found in {}",
                path.display()
            )
        })
}

/// Loads a server-only identity and builds its TLS config.
pub fn server_only_config_from_pem(
    certificate_path: impl AsRef<Path>,
    private_key_path: impl AsRef<Path>,
) -> Result<Arc<ServerConfig>> {
    server_only_config(
        load_certificate_chain(certificate_path)?,
        load_private_key(private_key_path)?,
    )
}

/// Completes a client TLS handshake with the supplied DNS name and bounded
/// duration. Rustls performs normal chain, validity, and hostname validation.
pub async fn connect_verified<IO>(
    connector: &tokio_rustls::TlsConnector,
    hostname: &str,
    io: IO,
) -> Result<ClientTlsStream<IO>>
where
    IO: AsyncRead + AsyncWrite + Unpin,
{
    let server_name = ServerName::try_from(hostname.to_owned())
        .with_context(|| format!("invalid TLS server hostname {hostname:?}"))?;
    timeout(TLS_HANDSHAKE_TIMEOUT, connector.connect(server_name, io))
        .await
        .context("TLS client handshake timed out")?
        .context("TLS server authentication failed")
}

/// Completes a server TLS handshake with a bounded duration.
pub async fn accept_server_tls<IO>(
    acceptor: &tokio_rustls::TlsAcceptor,
    io: IO,
) -> Result<ServerTlsStream<IO>>
where
    IO: AsyncRead + AsyncWrite + Unpin,
{
    timeout(TLS_HANDSHAKE_TIMEOUT, acceptor.accept(io))
        .await
        .context("TLS server handshake timed out")?
        .context("TLS client handshake failed")
}

fn read_regular_file(path: &Path, private: bool) -> Result<Vec<u8>> {
    let before_open = fs::symlink_metadata(path)
        .with_context(|| format!("inspect TLS material at {}", path.display()))?;
    ensure!(
        before_open.file_type().is_file(),
        "TLS material must be a regular non-symlink file: {}",
        path.display()
    );
    if private {
        validate_private_file_mode(&before_open, path)?;
    }

    let file = OpenOptions::new()
        .read(true)
        .open(path)
        .with_context(|| format!("open TLS material at {}", path.display()))?;
    let opened = file
        .metadata()
        .with_context(|| format!("inspect opened TLS material at {}", path.display()))?;
    ensure!(opened.is_file(), "TLS material is not a regular file");
    ensure_same_file(&before_open, &opened, path)?;
    ensure!(
        opened.len() <= MAX_TLS_MATERIAL_FILE_BYTES,
        "TLS material file exceeds the 1 MiB limit: {}",
        path.display()
    );
    if private {
        validate_private_file_mode(&opened, path)?;
    }

    let mut bytes = Vec::new();
    file.take(MAX_TLS_MATERIAL_FILE_BYTES + 1)
        .read_to_end(&mut bytes)
        .with_context(|| format!("read TLS material at {}", path.display()))?;
    ensure!(
        bytes.len() as u64 <= MAX_TLS_MATERIAL_FILE_BYTES,
        "TLS material file grew beyond the 1 MiB limit: {}",
        path.display()
    );
    ensure!(
        !bytes.is_empty(),
        "TLS material file is empty: {}",
        path.display()
    );
    Ok(bytes)
}

#[cfg(unix)]
fn validate_private_file_mode(metadata: &fs::Metadata, path: &Path) -> Result<()> {
    use std::os::unix::fs::MetadataExt;

    let mode = metadata.mode() & 0o7777;
    ensure!(
        metadata.uid() == unsafe { libc::geteuid() },
        "private key file must be owned by the current process user: {}",
        path.display()
    );
    ensure!(
        matches!(mode, 0o400 | 0o600),
        "private key file must have mode 0400 or 0600: {}",
        path.display()
    );
    Ok(())
}

#[cfg(not(unix))]
fn validate_private_file_mode(_metadata: &fs::Metadata, _path: &Path) -> Result<()> {
    anyhow::bail!("private key file permission validation is unsupported on this platform")
}

#[cfg(unix)]
fn ensure_same_file(before: &fs::Metadata, opened: &fs::Metadata, path: &Path) -> Result<()> {
    use std::os::unix::fs::MetadataExt;

    ensure!(
        before.dev() == opened.dev() && before.ino() == opened.ino(),
        "TLS material path changed while opening: {}",
        path.display()
    );
    Ok(())
}

#[cfg(not(unix))]
fn ensure_same_file(_before: &fs::Metadata, _opened: &fs::Metadata, _path: &Path) -> Result<()> {
    anyhow::bail!("race-resistant TLS material path validation is unsupported on this platform")
}
