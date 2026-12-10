use external_gateway_transport_prototype::{
    registration_codec::{
        encode_acknowledgement, encode_registration_request, RegistrationRequest,
    },
    registration_handshake::{register_agent, register_gateway, RegistrationHandshakeError},
    ws_stream::websocket_config,
};
use futures_util::{SinkExt, StreamExt};
use std::time::Duration;
use tokio::{net::TcpListener, time::timeout};
use tokio_tungstenite::{
    accept_async_with_config, connect_async_with_config, tungstenite::Message,
};
use uuid::Uuid;

const INSTALLATION: Uuid = Uuid::from_u128(0x11111111111141118111111111111111);
const OTHER_INSTALLATION: Uuid = Uuid::from_u128(0x22222222222242228222222222222222);

async fn connect_pair() -> (
    tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>,
    tokio_tungstenite::WebSocketStream<tokio::net::TcpStream>,
) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        accept_async_with_config(socket, Some(websocket_config()))
            .await
            .unwrap()
    });
    let (client, _) =
        connect_async_with_config(format!("ws://{address}"), Some(websocket_config()), false)
            .await
            .unwrap();
    (client, server.await.unwrap())
}

#[tokio::test]
async fn successful_registration_then_binary_payload_has_no_registration_leak() {
    timeout(Duration::from_secs(3), async {
        let (agent_ws, gateway_ws) = connect_pair().await;
        let gateway = tokio::spawn(register_gateway(gateway_ws, INSTALLATION));
        let mut agent = register_agent(agent_ws, INSTALLATION).await.unwrap();
        let mut gateway = gateway.await.unwrap().unwrap();
        let payload = b"application payload";
        agent
            .send(Message::Binary(payload.to_vec().into()))
            .await
            .unwrap();
        assert_eq!(
            gateway.next().await.unwrap().unwrap(),
            Message::Binary(payload.to_vec().into())
        );
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn uuid_mismatch_is_rejected_and_connection_fails() {
    let (agent_ws, gateway_ws) = connect_pair().await;
    let gateway = tokio::spawn(register_gateway(gateway_ws, OTHER_INSTALLATION));
    let error = register_agent(agent_ws, INSTALLATION).await.unwrap_err();
    assert!(matches!(error, RegistrationHandshakeError::Rejected));
    assert!(matches!(
        gateway.await.unwrap(),
        Err(RegistrationHandshakeError::InstallationMismatch)
    ));
}

#[tokio::test]
async fn malformed_request_is_rejected() {
    let (mut agent, gateway_ws) = connect_pair().await;
    let gateway = tokio::spawn(register_gateway(gateway_ws, INSTALLATION));
    agent
        .send(Message::Binary(vec![1, 1, 0].into()))
        .await
        .unwrap();
    assert_eq!(
        agent.next().await.unwrap().unwrap(),
        Message::Binary(vec![3, 1].into())
    );
    assert!(matches!(
        gateway.await.unwrap(),
        Err(RegistrationHandshakeError::Codec(_))
    ));
}

#[tokio::test]
async fn registration_times_out_after_five_seconds() {
    let (agent_ws, _gateway_ws) = connect_pair().await;
    let started = tokio::time::Instant::now();
    let result = register_agent(agent_ws, INSTALLATION).await;
    assert!(matches!(result, Err(RegistrationHandshakeError::Timeout)));
    assert!(started.elapsed() >= Duration::from_secs(5));
}

#[tokio::test]
async fn malformed_acknowledgement_is_rejected() {
    let (agent_ws, mut gateway) = connect_pair().await;
    let peer = tokio::spawn(async move {
        gateway.next().await.unwrap().unwrap();
        gateway
            .send(Message::Binary(vec![2, 1, 0].into()))
            .await
            .unwrap();
    });
    assert!(matches!(
        register_agent(agent_ws, INSTALLATION).await,
        Err(RegistrationHandshakeError::Codec(_))
    ));
    peer.await.unwrap();
}

#[tokio::test]
async fn explicit_rejected_acknowledgement_is_rejected_by_agent() {
    let (agent_ws, mut gateway) = connect_pair().await;
    let peer = tokio::spawn(async move {
        gateway.next().await.unwrap().unwrap();
        gateway
            .send(Message::Binary(vec![3, 1].into()))
            .await
            .unwrap();
    });
    assert!(matches!(
        register_agent(agent_ws, INSTALLATION).await,
        Err(RegistrationHandshakeError::Rejected)
    ));
    peer.await.unwrap();
}

#[tokio::test]
async fn registration_request_codec_is_sent_as_a_single_binary_message() {
    let (agent_ws, mut gateway) = connect_pair().await;
    let expected = encode_registration_request(RegistrationRequest {
        installation_id: INSTALLATION,
    });
    let peer = tokio::spawn(async move {
        let request = gateway.next().await.unwrap().unwrap();
        gateway
            .send(Message::Binary(encode_acknowledgement().to_vec().into()))
            .await
            .unwrap();
        request
    });
    let _agent = register_agent(agent_ws, INSTALLATION).await.unwrap();
    let request = peer.await.unwrap();
    let Message::Binary(payload) = request else {
        panic!("registration must be a binary WebSocket message");
    };
    assert_eq!(&payload[..], &expected);
}
