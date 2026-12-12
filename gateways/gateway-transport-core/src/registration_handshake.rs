//! Registration gate for an already established, bounded WebSocket connection.

use crate::registration_codec::{
    decode_registration_request, decode_registration_response, encode_acknowledgement,
    encode_rejection, RegistrationCodecError, RegistrationRequest, RegistrationResponse,
};
use futures_util::{SinkExt, StreamExt};
use std::{fmt, time::Duration};
use tokio::time::{timeout_at, Instant};
use tokio_tungstenite::{tungstenite::Message, WebSocketStream};
use uuid::Uuid;

pub const REGISTRATION_TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Debug)]
pub enum RegistrationHandshakeError {
    Timeout,
    Codec(RegistrationCodecError),
    InstallationMismatch,
    Rejected,
    UnexpectedMessage,
    ConnectionClosed,
    WebSocket(tokio_tungstenite::tungstenite::Error),
}

impl fmt::Display for RegistrationHandshakeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Timeout => f.write_str("registration handshake timed out"),
            Self::Codec(error) => write!(f, "invalid registration message: {error}"),
            Self::InstallationMismatch => f.write_str("registration installation UUID mismatch"),
            Self::Rejected => f.write_str("registration was rejected by the Gateway"),
            Self::UnexpectedMessage => {
                f.write_str("unexpected WebSocket message during registration")
            }
            Self::ConnectionClosed => f.write_str("WebSocket closed during registration"),
            Self::WebSocket(error) => write!(f, "WebSocket registration error: {error}"),
        }
    }
}

impl std::error::Error for RegistrationHandshakeError {}

impl From<RegistrationCodecError> for RegistrationHandshakeError {
    fn from(error: RegistrationCodecError) -> Self {
        Self::Codec(error)
    }
}

/// Registers the Agent and returns its WebSocket only after receiving a valid ACK.
pub async fn register_agent<S>(
    mut websocket: WebSocketStream<S>,
    installation_id: Uuid,
) -> Result<WebSocketStream<S>, RegistrationHandshakeError>
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin,
{
    let deadline = Instant::now() + REGISTRATION_TIMEOUT;
    let result = async {
        let request = RegistrationRequest { installation_id };
        timeout_at(
            deadline,
            websocket.send(Message::Binary(
                crate::registration_codec::encode_registration_request(request)
                    .to_vec()
                    .into(),
            )),
        )
        .await
        .map_err(|_| RegistrationHandshakeError::Timeout)?
        .map_err(RegistrationHandshakeError::WebSocket)?;

        let message = receive_application_message(&mut websocket, deadline).await?;
        let Message::Binary(payload) = message else {
            return Err(RegistrationHandshakeError::UnexpectedMessage);
        };
        match decode_registration_response(&payload)? {
            RegistrationResponse::Acknowledged => Ok(()),
            RegistrationResponse::Rejected => Err(RegistrationHandshakeError::Rejected),
        }
    }
    .await;

    match result {
        Ok(()) => Ok(websocket),
        Err(error) => {
            close_best_effort(&mut websocket, deadline).await;
            Err(error)
        }
    }
}

/// Validates the claimed installation UUID and returns the connection only after ACK.
/// The expected UUID is a comparison input; this function creates no auth context.
pub async fn register_gateway<S>(
    mut websocket: WebSocketStream<S>,
    expected_installation_id: Uuid,
) -> Result<WebSocketStream<S>, RegistrationHandshakeError>
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin,
{
    let deadline = Instant::now() + REGISTRATION_TIMEOUT;
    let result = async {
        let message = receive_application_message(&mut websocket, deadline).await?;
        let Message::Binary(payload) = message else {
            return Err(RegistrationHandshakeError::UnexpectedMessage);
        };
        let request = decode_registration_request(&payload)?;
        if request.installation_id != expected_installation_id {
            return Err(RegistrationHandshakeError::InstallationMismatch);
        }
        timeout_at(
            deadline,
            websocket.send(Message::Binary(encode_acknowledgement().to_vec().into())),
        )
        .await
        .map_err(|_| RegistrationHandshakeError::Timeout)?
        .map_err(RegistrationHandshakeError::WebSocket)?;
        Ok(())
    }
    .await;

    match result {
        Ok(()) => Ok(websocket),
        Err(error) => {
            if !matches!(error, RegistrationHandshakeError::Timeout) {
                let _ = timeout_at(
                    deadline,
                    websocket.send(Message::Binary(encode_rejection().to_vec().into())),
                )
                .await;
            }
            close_best_effort(&mut websocket, deadline).await;
            Err(error)
        }
    }
}

async fn receive_application_message<S>(
    websocket: &mut WebSocketStream<S>,
    deadline: Instant,
) -> Result<Message, RegistrationHandshakeError>
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin,
{
    loop {
        let next = timeout_at(deadline, websocket.next())
            .await
            .map_err(|_| RegistrationHandshakeError::Timeout)?;
        match next {
            Some(Ok(Message::Ping(_) | Message::Pong(_))) => continue,
            Some(Ok(Message::Close(_))) | None => {
                return Err(RegistrationHandshakeError::ConnectionClosed)
            }
            Some(Ok(message)) => return Ok(message),
            Some(Err(error)) => return Err(RegistrationHandshakeError::WebSocket(error)),
        }
    }
}

async fn close_best_effort<S>(websocket: &mut WebSocketStream<S>, deadline: Instant)
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin,
{
    let _ = timeout_at(deadline, websocket.close(None)).await;
}
