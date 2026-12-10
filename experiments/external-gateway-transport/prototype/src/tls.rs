//! Verified TLS building blocks for the experimental tunnel.
//!
//! Server-only TLS is kept separate for browser endpoints and isolated tests.
//! Agent tunnels must use the dedicated mandatory-mTLS configuration.

use anyhow::{anyhow, ensure, Context, Result};
use rustls::{
    pki_types::{CertificateDer, PrivateKeyDer, ServerName},
    server::WebPkiClientVerifier,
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

/// Acceptor whose configuration is always built with the mandatory Agent verifier.
pub struct AgentMtlsAcceptor(tokio_rustls::TlsAcceptor);

/// A completed connection accepted by `AgentMtlsAcceptor`, paired with its identity.
///
/// External callers cannot construct this value without passing through the
/// mandatory-mTLS acceptor:
///
/// ```compile_fail
/// use external_gateway_transport_prototype::{
///     certificate_identity::AuthenticatedAgentIdentity,
///     tls::VerifiedAgentTls,
/// };
///
/// let verified = VerifiedAgentTls::<tokio::net::TcpStream> {
///     stream: todo!(),
///     identity: todo!(),
/// };
/// ```
pub struct VerifiedAgentTls<IO> {
    stream: ServerTlsStream<IO>,
    identity: crate::certificate_identity::AuthenticatedAgentIdentity,
}

impl AgentMtlsAcceptor {
    pub fn new(
        server_certificate_chain: Vec<CertificateDer<'static>>,
        server_private_key: PrivateKeyDer<'static>,
        client_roots: RootCertStore,
    ) -> Result<Self> {
        Ok(Self(tokio_rustls::TlsAcceptor::from(
            agent_mtls_server_config(server_certificate_chain, server_private_key, client_roots)?,
        )))
    }

    pub async fn accept<IO>(&self, io: IO) -> Result<VerifiedAgentTls<IO>>
    where
        IO: AsyncRead + AsyncWrite + Unpin,
    {
        let stream = accept_server_tls(&self.0, io).await?;
        let identity =
            crate::certificate_identity::AuthenticatedAgentIdentity::from_verified_peer(&stream)?;
        Ok(VerifiedAgentTls { stream, identity })
    }
}

impl<IO> VerifiedAgentTls<IO> {
    pub fn protocol_version(&self) -> rustls::ProtocolVersion {
        self.stream.get_ref().1.protocol_version().unwrap()
    }

    pub fn identity(&self) -> &crate::certificate_identity::AuthenticatedAgentIdentity {
        &self.identity
    }

    pub fn into_parts(
        self,
    ) -> (
        ServerTlsStream<IO>,
        crate::certificate_identity::AuthenticatedAgentIdentity,
    ) {
        (self.stream, self.identity)
    }

    pub async fn upgrade_websocket(self) -> Result<VerifiedAgentWebSocket<IO>>
    where
        IO: AsyncRead + AsyncWrite + Unpin,
    {
        let (stream, identity) = self.into_parts();
        let websocket = tokio::time::timeout(
            Duration::from_secs(5),
            tokio_tungstenite::accept_async_with_config(
                stream,
                Some(crate::ws_stream::websocket_config()),
            ),
        )
        .await
        .context("Agent WebSocket upgrade timed out")??;
        Ok(VerifiedAgentWebSocket {
            websocket,
            identity,
        })
    }
}

pub struct VerifiedAgentWebSocket<IO> {
    websocket: tokio_tungstenite::WebSocketStream<ServerTlsStream<IO>>,
    identity: crate::certificate_identity::AuthenticatedAgentIdentity,
}

impl<IO> VerifiedAgentWebSocket<IO> {
    pub fn identity(&self) -> &crate::certificate_identity::AuthenticatedAgentIdentity {
        &self.identity
    }

    pub fn into_parts(
        self,
    ) -> (
        tokio_tungstenite::WebSocketStream<ServerTlsStream<IO>>,
        crate::certificate_identity::AuthenticatedAgentIdentity,
    ) {
        (self.websocket, self.identity)
    }
}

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
    config.resumption = rustls::client::Resumption::disabled();
    config.enable_early_data = false;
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
    disable_resumption_and_early_data(&mut config);
    config.alpn_protocols = vec![HTTP_1_1_ALPN.to_vec()];
    Ok(Arc::new(config))
}

/// Creates the dedicated Agent endpoint config. Rustls requires a client
/// certificate chaining to `client_roots`; anonymous clients are not allowed.
pub fn agent_mtls_server_config(
    server_certificate_chain: Vec<CertificateDer<'static>>,
    server_private_key: PrivateKeyDer<'static>,
    client_roots: RootCertStore,
) -> Result<Arc<ServerConfig>> {
    ensure!(
        !server_certificate_chain.is_empty(),
        "TLS server certificate chain must not be empty"
    );
    let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let client_verifier =
        WebPkiClientVerifier::builder_with_provider(Arc::new(client_roots), provider.clone())
            .build()
            .context("build mandatory Agent client certificate verifier")?;
    let mut config = ServerConfig::builder_with_provider(provider)
        .with_protocol_versions(TLS_VERSIONS)
        .context("configure supported TLS versions")?
        .with_client_cert_verifier(client_verifier)
        .with_single_cert(server_certificate_chain, server_private_key)
        .context("server certificate and private key do not form a valid identity")?;
    disable_resumption_and_early_data(&mut config);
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

/// Loads the server identity and mandatory Agent CA roots from PEM files.
pub fn agent_mtls_server_config_from_pem(
    server_certificate_path: impl AsRef<Path>,
    server_private_key_path: impl AsRef<Path>,
    client_ca_path: impl AsRef<Path>,
) -> Result<Arc<ServerConfig>> {
    agent_mtls_server_config(
        load_certificate_chain(server_certificate_path)?,
        load_private_key(server_private_key_path)?,
        trusted_roots(load_certificate_chain(client_ca_path)?)?,
    )
}

/// Creates the Agent client config. It verifies the Gateway chain and
/// hostname and presents the configured client certificate chain.
pub fn agent_client_config(
    server_roots: RootCertStore,
    client_certificate_chain: Vec<CertificateDer<'static>>,
    client_private_key: PrivateKeyDer<'static>,
) -> Result<Arc<ClientConfig>> {
    ensure!(
        !client_certificate_chain.is_empty(),
        "Agent client certificate chain must not be empty"
    );
    let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let mut config = ClientConfig::builder_with_provider(provider)
        .with_protocol_versions(TLS_VERSIONS)
        .context("configure supported TLS versions")?
        .with_root_certificates(server_roots)
        .with_client_auth_cert(client_certificate_chain, client_private_key)
        .context("Agent certificate and private key do not form a valid identity")?;
    config.resumption = rustls::client::Resumption::disabled();
    config.enable_early_data = false;
    config.alpn_protocols = vec![HTTP_1_1_ALPN.to_vec()];
    Ok(Arc::new(config))
}

/// Loads the Agent client certificate and key and builds its verified TLS
/// client config using the explicitly supplied Gateway CA PEM file.
pub fn agent_client_config_from_pem(
    server_ca_path: impl AsRef<Path>,
    client_certificate_path: impl AsRef<Path>,
    client_private_key_path: impl AsRef<Path>,
) -> Result<Arc<ClientConfig>> {
    agent_client_config(
        trusted_roots(load_certificate_chain(server_ca_path)?)?,
        load_certificate_chain(client_certificate_path)?,
        load_private_key(client_private_key_path)?,
    )
}

/// Returns the verified peer certificate chain from a completed server-side
/// mTLS handshake. This authenticates the certificate key holder only; it does
/// not authorize an installation or tenant.
pub fn verified_peer_certificates<IO>(
    stream: &ServerTlsStream<IO>,
) -> Result<&[CertificateDer<'static>]> {
    stream
        .get_ref()
        .1
        .peer_certificates()
        .context("TLS connection has no authenticated peer certificate")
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

    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK);
    }
    let file = options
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

fn disable_resumption_and_early_data(config: &mut ServerConfig) {
    // Keep TLS endpoint policies independent and require a full certificate
    // authentication handshake for every Agent connection. No 0-RTT is used.
    config.session_storage = Arc::new(rustls::server::NoServerSessionStorage {});
    config.send_tls13_tickets = 0;
    config.max_tls13_tickets = 0;
    config.max_early_data_size = 0;
    config.send_half_rtt_data = false;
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
