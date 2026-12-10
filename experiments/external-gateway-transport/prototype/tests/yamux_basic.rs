use external_gateway_transport_prototype::ws_stream::{
    websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY,
};
use external_gateway_transport_prototype::yamux_session::YamuxSession;
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use std::time::Duration;
use tokio::net::TcpListener;
use tokio_tungstenite::{accept_async_with_config, connect_async_with_config};
use yamux::Mode;

#[tokio::test]
async fn yamux_stream_over_real_websocket() {
    tokio::time::timeout(Duration::from_secs(5), async {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server_ws = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            WsByteStream::new(
                accept_async_with_config(socket, Some(websocket_config()))
                    .await
                    .unwrap(),
                DEFAULT_BUFFER_CAPACITY,
            )
        });
        let (client_ws, _) =
            connect_async_with_config(format!("ws://{address}"), Some(websocket_config()), false)
                .await
                .unwrap();
        let client_ws = WsByteStream::new(client_ws, DEFAULT_BUFFER_CAPACITY);
        let server_ws = server_ws.await.unwrap();

        let mut client = YamuxSession::new(client_ws, Mode::Client);
        let server = YamuxSession::new(server_ws, Mode::Server);

        // Exercise reverse initiation from the WebSocket server/Yamux server side.
        let mut gateway_stream = server.open_stream().await.unwrap();
        eprintln!("outbound stream created; first payload write starting");
        let request = b"deterministic-yamux-request\0\xff";
        gateway_stream.write_all(request).await.unwrap();
        gateway_stream.flush().await.unwrap();
        eprintln!("first payload flushed");
        let mut agent_stream = client.accept_stream().await.unwrap();
        eprintln!("inbound stream accepted");
        let mut received = vec![0; request.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        eprintln!("request received");
        assert_eq!(received, request);

        let response = b"yamux-response-integrity-ok";
        agent_stream.write_all(response).await.unwrap();
        agent_stream.flush().await.unwrap();
        eprintln!("response flushed");
        let mut returned = vec![0; response.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        eprintln!("response received");
        assert_eq!(returned, response);

        // Keep the opposite direction's accept queue alive while asserting the
        // session remains usable after the stream exchange.
        assert!(gateway_stream.write_all(b"still-open").await.is_ok());
    })
    .await
    .expect("Yamux loopback exchange timed out");
}
