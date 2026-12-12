//! Fail-closed TLS, registry, WebSocket, and registration composition.

use crate::{
    certificate_identity::CertificateFingerprint,
    installation_registry::{
        AuthorizationError, AuthorizedInstallationContext, InstallationRegistry,
    },
    registration_handshake::{register_agent, register_gateway, RegistrationHandshakeError},
    tls::{connect_verified, AgentMtlsAcceptor},
    ws_stream::{WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::{ManagedStream, YamuxSession, YamuxSessionObserver},
};
use std::{fmt, sync::Arc, time::Duration};
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;
use tokio_tungstenite::{
    client_async_with_config, tungstenite::client::IntoClientRequest, WebSocketStream,
};
use uuid::Uuid;
use yamux::Mode;

pub const WEBSOCKET_UPGRADE_TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Debug)]
pub enum AuthenticatedRegistrationError {
    Tls(anyhow::Error),
    Identity(anyhow::Error),
    Unauthorized(AuthorizationError),
    Upgrade(tokio_tungstenite::tungstenite::Error),
    Registration(RegistrationHandshakeError),
    ClientSetup(anyhow::Error),
}

impl fmt::Display for AuthenticatedRegistrationError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "authenticated registration failed: {self:?}")
    }
}

impl std::error::Error for AuthenticatedRegistrationError {}

/// The connection and its trusted authorization data remain bound in one value.
///
/// External callers cannot create this value from a WebSocket:
///
/// ```compile_fail
/// use external_gateway_transport_prototype::{
///     authenticated_registration::RegisteredGatewayConnection,
///     certificate_identity::CertificateFingerprint,
///     installation_registry::AuthorizedInstallationContext,
/// };
/// use tokio_tungstenite::WebSocketStream;
///
/// let connection = RegisteredGatewayConnection::<tokio::net::TcpStream> {
///     websocket: todo!(),
///     installation: todo!(),
///     fingerprint: todo!(),
/// };
/// ```
pub struct RegisteredGatewayConnection<S> {
    websocket: WebSocketStream<S>,
    installation: AuthorizedInstallationContext,
    fingerprint: CertificateFingerprint,
}

impl<S> RegisteredGatewayConnection<S> {
    pub fn websocket_mut(&mut self) -> &mut WebSocketStream<S> {
        &mut self.websocket
    }

    pub fn installation(&self) -> &AuthorizedInstallationContext {
        &self.installation
    }

    pub fn certificate_fingerprint(&self) -> CertificateFingerprint {
        self.fingerprint
    }

    /// Consumes this successfully registered transport and binds its trusted
    /// installation context to the resulting Gateway-side Yamux session.
    ///
    /// This uses the prototype's established WebSocket buffer limits and
    /// Gateway/server Yamux role. Raw `YamuxSession` construction remains
    /// available for transport experiments, but cannot produce this type.
    pub fn into_authorized_yamux_session(self) -> AuthorizedGatewayYamuxSession
    where
        S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
    {
        self.into_authorized_yamux_session_with_heartbeat(
            crate::ws_stream::HeartbeatConfig::default(),
        )
        .expect("the default WebSocket heartbeat configuration is valid")
    }

    /// Converts the registered Gateway transport using an explicit heartbeat policy.
    pub fn into_authorized_yamux_session_with_heartbeat(
        self,
        heartbeat: crate::ws_stream::HeartbeatConfig,
    ) -> Result<AuthorizedGatewayYamuxSession, crate::ws_stream::HeartbeatConfigError>
    where
        S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
    {
        let RegisteredGatewayConnection {
            websocket,
            installation,
            fingerprint,
        } = self;
        let byte_stream =
            WsByteStream::new_with_heartbeat(websocket, DEFAULT_BUFFER_CAPACITY, heartbeat)?;
        let websocket_observer = byte_stream.task_observer();
        let session = YamuxSession::new(byte_stream, Mode::Server);
        Ok(AuthorizedGatewayYamuxSession {
            session,
            websocket_observer,
            installation,
            fingerprint,
        })
    }
}

/// A Gateway Yamux session created only by consuming a registered connection.
///
/// The private fields prevent callers from attaching an independently
/// supplied installation context to a raw transport or Yamux session.
///
/// ```compile_fail
/// use external_gateway_transport_prototype::{
///     authenticated_registration::AuthorizedGatewayYamuxSession,
///     certificate_identity::CertificateFingerprint,
///     installation_registry::AuthorizedInstallationContext,
///     yamux_session::YamuxSession,
/// };
///
/// let authorized = AuthorizedGatewayYamuxSession {
///     session: todo!(),
///     installation: todo!(),
///     fingerprint: todo!(),
/// };
/// ```
///
/// Conversion consumes the registered connection, so it cannot be reused:
///
/// ```compile_fail
/// use external_gateway_transport_prototype::authenticated_registration::RegisteredGatewayConnection;
/// use tokio::io::{AsyncRead, AsyncWrite};
///
/// fn convert<S>(registered: RegisteredGatewayConnection<S>)
/// where
///     S: AsyncRead + AsyncWrite + Unpin + Send + 'static,
/// {
///     let _authorized = registered.into_authorized_yamux_session();
///     let _reused = registered;
/// }
/// ```
pub struct AuthorizedGatewayYamuxSession {
    session: YamuxSession,
    websocket_observer: crate::ws_stream::WsTaskObserver,
    installation: AuthorizedInstallationContext,
    fingerprint: CertificateFingerprint,
}

impl AuthorizedGatewayYamuxSession {
    pub fn installation(&self) -> &AuthorizedInstallationContext {
        &self.installation
    }

    pub fn certificate_fingerprint(&self) -> CertificateFingerprint {
        self.fingerprint
    }

    pub async fn open_stream(&self) -> Result<ManagedStream, &'static str> {
        self.session.open_stream().await
    }

    pub async fn accept_stream(&mut self) -> Option<ManagedStream> {
        self.session.accept_stream().await
    }

    pub async fn wait_terminated(&self) {
        self.session.wait_terminated().await;
    }

    pub fn observer(&self) -> YamuxSessionObserver {
        self.session.observer()
    }

    /// Non-owning lifecycle observer for the native WebSocket reader/writer pumps.
    pub fn websocket_observer(&self) -> crate::ws_stream::WsTaskObserver {
        self.websocket_observer.clone()
    }

    pub fn available_stream_permits(&self) -> usize {
        self.session.available_stream_permits()
    }
}

/// Runs mandatory mTLS, registry authorization, WebSocket upgrade, then registration.
pub async fn register_gateway_connection(
    tcp: TcpStream,
    acceptor: &AgentMtlsAcceptor,
    registry: &InstallationRegistry,
) -> Result<
    RegisteredGatewayConnection<tokio_rustls::server::TlsStream<TcpStream>>,
    AuthenticatedRegistrationError,
> {
    let verified = acceptor
        .accept(tcp)
        .await
        .map_err(AuthenticatedRegistrationError::Tls)?;
    let identity = *verified.identity();
    let fingerprint = identity.fingerprint();
    let installation = registry
        .authorize(&identity)
        .map_err(AuthenticatedRegistrationError::Unauthorized)?;
    let expected_id = installation.installation_id().as_uuid();
    let verified = verified
        .upgrade_websocket()
        .await
        .map_err(AuthenticatedRegistrationError::Tls)?;
    let (websocket, _same_identity) = verified.into_parts();
    let websocket = register_gateway(websocket, expected_id)
        .await
        .map_err(AuthenticatedRegistrationError::Registration)?;
    Ok(RegisteredGatewayConnection {
        websocket,
        installation,
        fingerprint,
    })
}

/// Establishes verified client mTLS and returns only a successfully registered Agent socket.
pub async fn register_agent_connection(
    tcp: TcpStream,
    connector: &TlsConnector,
    gateway_hostname: &str,
    websocket_uri: &str,
    installation_id: Uuid,
) -> Result<
    WebSocketStream<tokio_rustls::client::TlsStream<TcpStream>>,
    AuthenticatedRegistrationError,
> {
    let tls = connect_verified(connector, gateway_hostname, tcp)
        .await
        .map_err(AuthenticatedRegistrationError::Tls)?;
    let request = websocket_uri
        .into_client_request()
        .map_err(|error| AuthenticatedRegistrationError::ClientSetup(anyhow::anyhow!(error)))?;
    let (websocket, _) = tokio::time::timeout(
        WEBSOCKET_UPGRADE_TIMEOUT,
        client_async_with_config(request, tls, Some(crate::ws_stream::websocket_config())),
    )
    .await
    .map_err(|_| {
        AuthenticatedRegistrationError::ClientSetup(anyhow::anyhow!("WebSocket upgrade timed out"))
    })?
    .map_err(AuthenticatedRegistrationError::Upgrade)?;
    register_agent(websocket, installation_id)
        .await
        .map_err(AuthenticatedRegistrationError::Registration)
}

pub fn shared_registry(registry: InstallationRegistry) -> Arc<InstallationRegistry> {
    Arc::new(registry)
}
