use external_gateway_transport_prototype::ws_stream::{
    websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY, MAX_MESSAGE_SIZE,
};
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use futures_util::SinkExt;
use tokio::{net::TcpListener, time::timeout};
use tokio_tungstenite::{
    accept_async_with_config, connect_async_with_config, tungstenite::Message,
};

async fn pair() -> (WsByteStream, WsByteStream) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        WsByteStream::new(
            accept_async_with_config(socket, Some(websocket_config()))
                .await
                .unwrap(),
            DEFAULT_BUFFER_CAPACITY,
        )
    });
    let (client, _) =
        connect_async_with_config(format!("ws://{address}"), Some(websocket_config()), false)
            .await
            .unwrap();
    let client = WsByteStream::new(client, DEFAULT_BUFFER_CAPACITY);
    (client, server.await.unwrap())
}

#[tokio::test]
async fn transfers_small_binary_payload() {
    timeout(std::time::Duration::from_secs(3), async {
        let (mut a, mut b) = pair().await;
        let payload = [0, 1, 2, 0xff, 0x80];
        a.write_all(&payload).await.unwrap();
        a.flush().await.unwrap();
        let mut received = [0; 5];
        b.read_exact(&mut received).await.unwrap();
        assert_eq!(received, payload);
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn forwards_payload_larger_than_one_message() {
    timeout(std::time::Duration::from_secs(5), async {
        let (mut a, mut b) = pair().await;
        let payload: Vec<u8> = (0..DEFAULT_BUFFER_CAPACITY * 5)
            .map(|i| (i % 251) as u8)
            .collect();
        let expected = payload.clone();
        let writer = tokio::spawn(async move {
            a.write_all(&payload).await.unwrap();
            a
        });
        let mut received = vec![0; expected.len()];
        b.read_exact(&mut received).await.unwrap();
        let _writer_stream = writer.await.unwrap();
        assert_eq!(received, expected);
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn supports_partial_reads() {
    let (mut a, mut b) = pair().await;
    let payload = vec![42; 4096];
    let writer = tokio::spawn(async move {
        a.write_all(&payload).await.unwrap();
        a
    });
    let mut received = Vec::new();
    let mut chunk = [0; 37];
    while received.len() < 4096 {
        let n = b.read(&mut chunk).await.unwrap();
        received.extend_from_slice(&chunk[..n]);
    }
    let _writer_stream = writer.await.unwrap();
    assert_eq!(received, vec![42; 4096]);
}

#[tokio::test]
async fn supports_bidirectional_transfer() {
    timeout(std::time::Duration::from_secs(3), async {
        let (mut a, mut b) = pair().await;
        let tx_a = tokio::spawn(async move {
            a.write_all(b"from-a").await.unwrap();
            let mut r = [0; 6];
            a.read_exact(&mut r).await.unwrap();
            r
        });
        let tx_b = tokio::spawn(async move {
            b.write_all(b"from-b").await.unwrap();
            let mut r = [0; 6];
            b.read_exact(&mut r).await.unwrap();
            r
        });
        assert_eq!(tx_a.await.unwrap(), *b"from-b");
        assert_eq!(tx_b.await.unwrap(), *b"from-a");
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn websocket_close_produces_eof() {
    timeout(std::time::Duration::from_secs(3), async {
        let (a, mut b) = pair().await;
        drop(a);
        let mut byte = [0; 1];
        assert_eq!(b.read(&mut byte).await.unwrap(), 0);
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn ws_limit_01_large_stream_payload_uses_multiple_bounded_messages() {
    timeout(std::time::Duration::from_secs(5), async {
        let config = websocket_config();
        assert_eq!(config.max_message_size, Some(MAX_MESSAGE_SIZE));
        let (mut sender, mut receiver) = pair().await;
        let payload: Vec<u8> = (0..MAX_MESSAGE_SIZE * 3 + 17)
            .map(|i| (i % 239) as u8)
            .collect();
        let expected = payload.clone();
        let writer = tokio::spawn(async move {
            sender.write_all(&payload).await.unwrap();
            sender
        });
        let mut got = vec![0; expected.len()];
        receiver.read_exact(&mut got).await.unwrap();
        let _sender = writer.await.unwrap();
        assert_eq!(got, expected);
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn ws_limit_02_rejects_oversized_inbound_message() {
    timeout(std::time::Duration::from_secs(4), async {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let peer = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            let mut peer_config = websocket_config();
            peer_config.max_message_size = Some(MAX_MESSAGE_SIZE + 1);
            peer_config.max_frame_size = Some(MAX_MESSAGE_SIZE + 1);
            let mut ws = accept_async_with_config(socket, Some(peer_config))
                .await
                .unwrap();
            ws.send(Message::Binary(vec![7; MAX_MESSAGE_SIZE + 1].into()))
                .await
                .unwrap();
        });
        let (ws, _) =
            connect_async_with_config(format!("ws://{address}"), Some(websocket_config()), false)
                .await
                .unwrap();
        let mut stream = WsByteStream::new(ws, DEFAULT_BUFFER_CAPACITY);
        let mut byte = [0];
        assert_eq!(stream.read(&mut byte).await.unwrap(), 0);
        peer.await.unwrap();
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn ws_limit_03_accepts_boundary_sized_binary_message() {
    timeout(std::time::Duration::from_secs(4), async {
        let (mut sender, mut receiver) = pair().await;
        let payload = vec![0xa5; MAX_MESSAGE_SIZE];
        let writer = tokio::spawn(async move {
            sender.write_all(&payload).await.unwrap();
            sender
        });
        let mut got = vec![0; MAX_MESSAGE_SIZE];
        receiver.read_exact(&mut got).await.unwrap();
        let _sender = writer.await.unwrap();
        assert_eq!(got, vec![0xa5; MAX_MESSAGE_SIZE]);
    })
    .await
    .unwrap();
}
