use external_gateway_transport_prototype::{
    ws_stream::{WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::YamuxSession,
};
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use std::time::Duration;
use tokio::net::TcpListener;
use tokio_tungstenite::{accept_async, connect_async};
use yamux::{Config, Connection, Mode};

async fn pair_with_capacity(capacity: usize) -> (YamuxSession, YamuxSession) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        WsByteStream::new(accept_async(socket).await.unwrap(), DEFAULT_BUFFER_CAPACITY)
    });
    let (socket, _) = connect_async(format!("ws://{address}")).await.unwrap();
    let peer = server.await.unwrap();
    let mut config = Config::default();
    config.set_max_num_streams(16);
    config.set_max_connection_receive_window(Some(16 * yamux::DEFAULT_CREDIT as usize));
    (
        YamuxSession::with_inbound_capacity(
            Connection::new(
                WsByteStream::new(socket, DEFAULT_BUFFER_CAPACITY),
                config.clone(),
                Mode::Client,
            ),
            capacity,
        ),
        YamuxSession::with_inbound_capacity(Connection::new(peer, config, Mode::Server), capacity),
    )
}

async fn send_initial(stream: &mut yamux::Stream, bytes: &[u8]) {
    stream.write_all(&[bytes.len() as u8]).await.unwrap();
    stream.write_all(bytes).await.unwrap();
    stream.flush().await.unwrap();
}

async fn read_initial(stream: &mut yamux::Stream) -> Vec<u8> {
    let mut length = [0; 1];
    stream.read_exact(&mut length).await.unwrap();
    let mut bytes = vec![0; length[0] as usize];
    stream.read_exact(&mut bytes).await.unwrap();
    bytes
}

#[tokio::test]
async fn resource_04_full_inbound_queue_does_not_block_driver() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (client, mut server) = pair_with_capacity(2).await;

        // Stream A is accepted independently and remains active throughout.
        let mut stream_a = client.open_stream().await.unwrap();
        send_initial(&mut stream_a, b"A-request-1").await;
        let mut remote_a = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut remote_a).await, b"A-request-1");
        remote_a.write_all(b"A-response-1").await.unwrap();
        let mut response = [0; 12];
        stream_a.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"A-response-1");

        // Two streams enter the bounded inbound queue. The next accepted
        // Yamux stream is dropped by try_send overflow policy and reset.
        let mut queued_1 = client.open_stream().await.unwrap();
        send_initial(&mut queued_1, b"queued-one").await;
        let mut queued_2 = client.open_stream().await.unwrap();
        send_initial(&mut queued_2, b"queued-two").await;
        let mut overflow = client.open_stream().await.unwrap();
        send_initial(&mut overflow, b"overflow").await;

        // Observe reset/termination without draining the queue. Yamux RST is
        // processed while the session driver continues to service stream A.
        let mut probe = [0; 1];
        let overflow_result =
            tokio::time::timeout(Duration::from_secs(2), overflow.read(&mut probe))
                .await
                .expect("overflow stream did not terminate");
        assert!(overflow_result.is_err() || overflow_result.unwrap() == 0);

        stream_a.write_all(b"A-request-2").await.unwrap();
        let mut request = [0; 11];
        remote_a.read_exact(&mut request).await.unwrap();
        assert_eq!(&request, b"A-request-2");
        remote_a.write_all(b"A-response-2").await.unwrap();
        let mut response = [0; 12];
        stream_a.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"A-response-2");

        // Draining releases queue slots; a fresh stream is then accepted.
        assert_eq!(
            read_initial(&mut server.accept_stream().await.unwrap()).await,
            b"queued-one"
        );
        assert_eq!(
            read_initial(&mut server.accept_stream().await.unwrap()).await,
            b"queued-two"
        );
        let mut after_drain = client.open_stream().await.unwrap();
        send_initial(&mut after_drain, b"after-drain").await;
        let mut remote_new = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut remote_new).await, b"after-drain");
        remote_new.write_all(b"new-response").await.unwrap();
        let mut new_response = [0; 12];
        after_drain.read_exact(&mut new_response).await.unwrap();
        assert_eq!(&new_response, b"new-response");
    })
    .await
    .expect("RESOURCE-04 timed out");
}
