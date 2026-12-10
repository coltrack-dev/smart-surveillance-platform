use external_gateway_transport_prototype::{
    ws_stream::{websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::{ManagedStream, YamuxSession},
};
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use std::time::Duration;
use tokio::net::TcpListener;
use tokio_tungstenite::{accept_async_with_config, connect_async_with_config};
use yamux::Mode;

async fn pair_with_capacity(capacity: usize) -> (YamuxSession, YamuxSession) {
    pair_with_limits(capacity, 16).await
}

async fn pair_with_limits(capacity: usize, stream_limit: usize) -> (YamuxSession, YamuxSession) {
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
    let (socket, _) =
        connect_async_with_config(format!("ws://{address}"), Some(websocket_config()), false)
            .await
            .unwrap();
    let peer = server.await.unwrap();
    (
        YamuxSession::with_limits(
            WsByteStream::new(socket, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
            stream_limit,
            capacity,
        ),
        YamuxSession::with_limits(peer, Mode::Server, stream_limit, capacity),
    )
}

#[tokio::test]
async fn resource_01_native_active_stream_limit_and_recovery() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (client, mut server) = pair_with_limits(8, 4).await;
        let mut local = Vec::new();
        let mut remote: Vec<Option<ManagedStream>> = (0..4).map(|_| None).collect();
        for id in 0..4 {
            let mut stream = client.open_stream().await.unwrap();
            let request = format!("limit-{id}");
            send_initial(&mut stream, request.as_bytes()).await;
            local.push(stream);
        }
        for _ in 0..4 {
            let mut stream = server.accept_stream().await.unwrap();
            let request = read_initial(&mut stream).await;
            assert!(request.starts_with(b"limit-"));
            let id = (request[b"limit-".len()] - b'0') as usize;
            remote[id] = Some(stream);
        }

        let rejected = client.open_stream().await;
        assert!(matches!(rejected, Err("application stream limit reached")));

        // Existing sessions remain usable while native stream capacity is full.
        remote[1]
            .as_mut()
            .unwrap()
            .write_all(b"active-at-limit")
            .await
            .unwrap();
        let mut response = [0; 15];
        local[1].read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"active-at-limit");

        local[0].close().await.unwrap();
        let mut eof = [0; 1];
        assert_eq!(remote[0].as_mut().unwrap().read(&mut eof).await.unwrap(), 0);
        drop(local.remove(0));
        drop(remote[0].take());

        let mut replacement = client.open_stream().await.unwrap();
        send_initial(&mut replacement, b"replacement").await;
        let mut replacement_remote = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut replacement_remote).await, b"replacement");
        replacement_remote.write_all(b"recovered").await.unwrap();
        let mut recovered = [0; 9];
        replacement.read_exact(&mut recovered).await.unwrap();
        assert_eq!(&recovered, b"recovered");
    })
    .await
    .expect("RESOURCE-01 timed out");
}

async fn send_initial(stream: &mut ManagedStream, bytes: &[u8]) {
    stream.write_all(&[bytes.len() as u8]).await.unwrap();
    stream.write_all(bytes).await.unwrap();
    stream.flush().await.unwrap();
}

async fn read_initial(stream: &mut ManagedStream) -> Vec<u8> {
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
