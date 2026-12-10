//! Fail-closed TLS, registry, WebSocket, and registration composition.

use crate::{
    certificate_identity::CertificateFingerprint,
    installation_registry::{
        AuthorizationError, AuthorizedInstallationContext, InstallationRegistry,
    },
    registration_handshake::{register_agent, register_gateway, RegistrationHandshakeError},
    tls::{connect_verified, AgentMtlsAcceptor},
};
use std::{fmt, sync::Arc, time::Duration};
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;
use tokio_tungstenite::{
    client_async_with_config, tungstenite::client::IntoClientRequest, WebSocketStream,
};
use uuid::Uuid;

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
