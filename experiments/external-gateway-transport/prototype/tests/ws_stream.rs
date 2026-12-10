use external_gateway_transport_prototype::ws_stream::{WsByteStream, DEFAULT_BUFFER_CAPACITY};
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use tokio::{net::TcpListener, time::timeout};
use tokio_tungstenite::{accept_async, connect_async};

async fn pair() -> (WsByteStream, WsByteStream) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        WsByteStream::new(accept_async(socket).await.unwrap(), DEFAULT_BUFFER_CAPACITY)
    });
    let (client, _) = connect_async(format!("ws://{address}")).await.unwrap();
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
