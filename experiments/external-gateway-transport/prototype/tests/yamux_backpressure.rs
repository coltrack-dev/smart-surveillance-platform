use external_gateway_transport_prototype::{
    ws_stream::{websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::{ManagedStream, YamuxSession},
};
use futures_util::{
    future::poll_fn,
    io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt},
    stream::FuturesUnordered,
    StreamExt,
};
use std::{
    future::Future,
    pin::Pin,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    },
    task::Poll,
    time::Duration,
};
use tokio::{
    io::copy_bidirectional,
    net::{TcpListener, TcpStream},
    sync::oneshot,
    task::{JoinHandle, JoinSet},
};
use tokio_tungstenite::{accept_async_with_config, connect_async_with_config};
use yamux::Mode;

struct AbortableTcpProxy {
    abort: Option<oneshot::Sender<()>>,
    task: JoinHandle<()>,
}

impl AbortableTcpProxy {
    async fn start(target: std::net::SocketAddr) -> (std::net::SocketAddr, Self) {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let (abort, mut aborted) = oneshot::channel();
        let task = tokio::spawn(async move {
            let (mut downstream, _) = tokio::select! {
                result = listener.accept() => match result { Ok(value) => value, Err(_) => return },
                _ = &mut aborted => return,
            };
            let mut upstream = tokio::select! {
                result = TcpStream::connect(target) => match result { Ok(value) => value, Err(_) => return },
                _ = &mut aborted => return,
            };
            tokio::select! {
                _ = &mut aborted => {}
                _ = copy_bidirectional(&mut downstream, &mut upstream) => {}
            }
            // Both owned TCP sockets are dropped here; no WebSocket close frame
            // or Yamux shutdown is sent by the proxy.
        });
        (
            address,
            Self {
                abort: Some(abort),
                task,
            },
        )
    }

    async fn abort_and_wait(mut self) {
        let _ = self.abort.take().unwrap().send(());
        tokio::time::timeout(Duration::from_secs(2), self.task)
            .await
            .expect("TCP proxy forwarding task did not terminate")
            .expect("TCP proxy task panicked");
    }
}

async fn pair_through_abortable_proxy() -> (
    YamuxSession,
    YamuxSession,
    AbortableTcpProxy,
    external_gateway_transport_prototype::ws_stream::WsTaskObserver,
    external_gateway_transport_prototype::ws_stream::WsTaskObserver,
) {
    let backend_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let backend_address = backend_listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        let (socket, _) = backend_listener.accept().await.unwrap();
        WsByteStream::new(
            accept_async_with_config(socket, Some(websocket_config()))
                .await
                .unwrap(),
            DEFAULT_BUFFER_CAPACITY,
        )
    });
    let (proxy_address, proxy) = AbortableTcpProxy::start(backend_address).await;
    let (socket, _) = connect_async_with_config(
        format!("ws://{proxy_address}"),
        Some(websocket_config()),
        false,
    )
    .await
    .unwrap();
    let peer = server.await.unwrap();
    let client_ws = WsByteStream::new(socket, DEFAULT_BUFFER_CAPACITY);
    let server_ws = peer;
    let client_observer = client_ws.task_observer();
    let server_observer = server_ws.task_observer();
    (
        YamuxSession::new(client_ws, Mode::Client),
        YamuxSession::new(server_ws, Mode::Server),
        proxy,
        client_observer,
        server_observer,
    )
}

async fn pair_with_capacity(capacity: usize) -> (YamuxSession, YamuxSession) {
    pair_with_limits(capacity, 16).await
}

async fn pair_with_limits(capacity: usize, stream_limit: usize) -> (YamuxSession, YamuxSession) {
    pair_with_asymmetric_limits(capacity, stream_limit, stream_limit).await
}

async fn pair_with_asymmetric_limits(
    capacity: usize,
    client_limit: usize,
    server_limit: usize,
) -> (YamuxSession, YamuxSession) {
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
            client_limit,
            capacity,
        ),
        YamuxSession::with_limits(peer, Mode::Server, server_limit, capacity),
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

fn concurrent_payload(id: usize) -> Vec<u8> {
    format!("control-request-{id}-distinct").into_bytes()
}

async fn serve_control_streams(session: &mut YamuxSession, count: usize) {
    let mut work = JoinSet::new();
    for _ in 0..count {
        let mut stream = session.accept_stream().await.expect("session closed");
        work.spawn(async move {
            let mut length = [0; 1];
            stream.read_exact(&mut length).await.unwrap();
            let mut request = vec![0; length[0] as usize];
            stream.read_exact(&mut request).await.unwrap();
            let response = [b"control-ack:".as_slice(), &request].concat();
            stream
                .write_all(&(response.len() as u16).to_be_bytes())
                .await
                .unwrap();
            stream.write_all(&response).await.unwrap();
            (request, response)
        });
    }
    while let Some(result) = work.join_next().await {
        let (request, response) = result.unwrap();
        assert_eq!(response, [b"control-ack:".as_slice(), &request].concat());
    }
}

async fn initiate_control_streams(session: &YamuxSession, count: usize) {
    let mut work = FuturesUnordered::new();
    for id in 0..count {
        let session = session;
        work.push(async move {
            let request = concurrent_payload(id);
            assert!(request.len() < 256);
            let mut stream = session.open_stream().await.unwrap();
            // The first nonempty write emits Yamux 0.13.10's lazy SYN.
            stream.write_all(&[request.len() as u8]).await.unwrap();
            stream.write_all(&request).await.unwrap();
            let mut response_size = [0; 2];
            stream.read_exact(&mut response_size).await.unwrap();
            let mut response = vec![0; u16::from_be_bytes(response_size) as usize];
            stream.read_exact(&mut response).await.unwrap();
            assert_eq!(request, concurrent_payload(id));
            assert_eq!(response, [b"control-ack:".as_slice(), &request].concat());
        });
    }
    while work.next().await.is_some() {}
}

async fn initiate_churn_round(session: &YamuxSession, round: usize, count: usize) {
    let mut work = FuturesUnordered::new();
    for id in 0..count {
        let session = session;
        work.push(async move {
            let request = format!("churn:{round}:{id}").into_bytes();
            let mut stream = session.open_stream().await.unwrap();
            stream.write_all(&[request.len() as u8]).await.unwrap();
            stream.write_all(&request).await.unwrap();
            let mut size = [0; 2];
            stream.read_exact(&mut size).await.unwrap();
            let mut response = vec![0; u16::from_be_bytes(size) as usize];
            stream.read_exact(&mut response).await.unwrap();
            assert_eq!(response, [b"ack:".as_slice(), &request].concat());
            stream.close().await.unwrap();
        });
    }
    while work.next().await.is_some() {}
}

async fn serve_churn_round(session: &mut YamuxSession, count: usize) {
    let mut work = JoinSet::new();
    for _ in 0..count {
        let mut stream = session.accept_stream().await.expect("session closed");
        work.spawn(async move {
            let mut length = [0];
            stream.read_exact(&mut length).await.unwrap();
            let mut request = vec![0; length[0] as usize];
            stream.read_exact(&mut request).await.unwrap();
            let response = [b"ack:".as_slice(), &request].concat();
            stream
                .write_all(&(response.len() as u16).to_be_bytes())
                .await
                .unwrap();
            stream.write_all(&response).await.unwrap();
            let mut eof = [0];
            assert_eq!(stream.read(&mut eof).await.unwrap(), 0);
            stream.close().await.unwrap();
            drop(stream);
            request
        });
    }
    while let Some(result) = work.join_next().await {
        assert!(String::from_utf8(result.unwrap())
            .unwrap()
            .starts_with("churn:"));
    }
}

#[tokio::test]
async fn resource_05_sequential_and_concurrent_stream_churn_recovers_capacity() {
    const CHURN_COUNT: usize = 1_000;
    const ROUND_COUNT: usize = 50;
    const STREAMS_PER_ROUND: usize = 20;

    tokio::time::timeout(Duration::from_secs(60), async {
        let (client, mut server) = pair_with_limits(32, 64).await;

        // Sequential churn over one physical connection. Both ends perform a
        // FIN/EOF close handshake before dropping each managed stream.
        for id in 0..CHURN_COUNT {
            let request = format!("sequential:{id}").into_bytes();
            let mut local = client.open_stream().await.unwrap();
            local.write_all(&[request.len() as u8]).await.unwrap();
            local.write_all(&request).await.unwrap();
            let mut remote = server.accept_stream().await.unwrap();
            let mut length = [0];
            remote.read_exact(&mut length).await.unwrap();
            let mut received = vec![0; length[0] as usize];
            remote.read_exact(&mut received).await.unwrap();
            assert_eq!(received, request);
            let response = [b"ack:".as_slice(), &request].concat();
            remote.write_all(&(response.len() as u16).to_be_bytes()).await.unwrap();
            remote.write_all(&response).await.unwrap();
            let mut response_size = [0; 2];
            local.read_exact(&mut response_size).await.unwrap();
            let mut actual = vec![0; u16::from_be_bytes(response_size) as usize];
            local.read_exact(&mut actual).await.unwrap();
            assert_eq!(actual, response);
            local.close().await.unwrap();
            let mut eof = [0];
            assert_eq!(remote.read(&mut eof).await.unwrap(), 0);
            remote.close().await.unwrap();
            drop(local);
            drop(remote);
        }
        eprintln!("RESOURCE-05A completed {CHURN_COUNT} sequential request-response close cycles");

        // A long-lived stream remains active while 1,000 short-lived streams
        // are created and fully closed in concurrent batches on this session.
        let mut long_lived = client.open_stream().await.unwrap();
        long_lived.write_all(b"long-lived").await.unwrap();
        let mut long_remote = server.accept_stream().await.unwrap();
        let mut initial = [0; 10];
        long_remote.read_exact(&mut initial).await.unwrap();
        assert_eq!(&initial, b"long-lived");

        for round in 0..ROUND_COUNT {
            let server_round = tokio::spawn(async move {
                serve_churn_round(&mut server, STREAMS_PER_ROUND).await;
                server
            });
            initiate_churn_round(&client, round, STREAMS_PER_ROUND).await;
            server = server_round.await.unwrap();

            let ping = format!("round-progress-{round}").into_bytes();
            long_lived.write_all(&(ping.len() as u8).to_be_bytes()).await.unwrap();
            long_lived.write_all(&ping).await.unwrap();
            let mut size = [0];
            long_remote.read_exact(&mut size).await.unwrap();
            let mut received = vec![0; size[0] as usize];
            long_remote.read_exact(&mut received).await.unwrap();
            assert_eq!(received, ping);
            long_remote.write_all(&ping).await.unwrap();
            let mut echo = vec![0; ping.len()];
            long_lived.read_exact(&mut echo).await.unwrap();
            assert_eq!(echo, ping);
        }
        eprintln!("RESOURCE-05B completed {ROUND_COUNT} rounds of {STREAMS_PER_ROUND} concurrent streams; long-lived stream progressed in every round");

        long_lived.close().await.unwrap();
        let mut eof = [0];
        assert_eq!(long_remote.read(&mut eof).await.unwrap(), 0);
        long_remote.close().await.unwrap();
        drop(long_lived);
        drop(long_remote);

        let mut recovered = client.open_stream().await.unwrap();
        send_initial(&mut recovered, b"capacity-recovered").await;
        let mut recovered_remote = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut recovered_remote).await, b"capacity-recovered");
        recovered_remote.write_all(b"usable").await.unwrap();
        let mut response = [0; 6];
        recovered.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"usable");
    })
    .await
    .expect("RESOURCE-05 churn timed out");
}

#[tokio::test]
async fn resource_05c_cancelled_opens_and_rejected_inbound_release_admission() {
    tokio::time::timeout(Duration::from_secs(12), async {
        let (client, mut server) = pair_with_limits(8, 4).await;

        // Poll open_stream exactly until it has enqueued its request and is
        // waiting for the driver reply, then cancel that pending caller.
        let mut cancelled_open = Box::pin(client.open_stream());
        let completed_immediately = poll_fn(|cx| match cancelled_open.as_mut().poll(cx) {
            Poll::Pending => Poll::Ready(false),
            Poll::Ready(result) => {
                drop(result);
                Poll::Ready(true)
            }
        })
        .await;
        assert!(
            !completed_immediately,
            "open request was not pending for cancellation"
        );
        drop(cancelled_open);
        eprintln!("RESOURCE-05C cancelled outbound open while awaiting driver reply");

        // If cancellation leaked its application permit, all four opens could
        // not be admitted here. The first write initializes each lazy SYN.
        let mut locals = Vec::new();
        for id in 0..4 {
            eprintln!("RESOURCE-05C requesting replacement outbound slot {id}");
            let mut local = client.open_stream().await.unwrap();
            eprintln!("RESOURCE-05C opened outbound stream {id} after cancelled request");
            send_initial(&mut local, format!("after-cancel-{id}").as_bytes()).await;
            eprintln!("RESOURCE-05C initialized outbound stream {id}");
            locals.push(local);
        }
        let mut remotes = Vec::new();
        for id in 0..4 {
            let mut remote = server.accept_stream().await.unwrap();
            let expected = format!("after-cancel-{id}");
            let payload = read_initial(&mut remote).await;
            assert!(payload.starts_with(b"after-cancel-"));
            remote.write_all(b"ok").await.unwrap();
            let mut response = [0; 2];
            locals[id].read_exact(&mut response).await.unwrap();
            assert_eq!(&response, b"ok");
            assert_eq!(payload, expected.as_bytes());
            remotes.push(remote);
        }
        for (local, remote) in locals.iter_mut().zip(remotes.iter_mut()) {
            local.close().await.unwrap();
            let mut eof = [0];
            assert_eq!(remote.read(&mut eof).await.unwrap(), 0);
            remote.close().await.unwrap();
        }
        drop(locals);
        drop(remotes);
        eprintln!(
            "RESOURCE-05C all four client permits recovered after cancelled open and normal close"
        );

        // Fill this endpoint's application admission with outbound streams;
        // an additional peer-initiated stream must be rejected without taking
        // a permit or disturbing the already active streams.
        let (mut client, server) = pair_with_asymmetric_limits(8, 4, 2).await;
        let mut server_locals = Vec::new();
        let mut client_remotes = Vec::new();
        for id in 0..2 {
            let mut local = server.open_stream().await.unwrap();
            send_initial(&mut local, format!("server-active-{id}").as_bytes()).await;
            let mut remote = client.accept_stream().await.unwrap();
            assert_eq!(
                read_initial(&mut remote).await,
                format!("server-active-{id}").as_bytes()
            );
            server_locals.push(local);
            client_remotes.push(remote);
        }
        eprintln!("RESOURCE-05C receiver admission saturated with two outbound streams");

        let mut rejected = client.open_stream().await.unwrap();
        send_initial(&mut rejected, b"inbound-over-admission-limit").await;
        let mut probe = [0];
        let rejection = tokio::time::timeout(Duration::from_secs(2), rejected.read(&mut probe))
            .await
            .expect("rejected inbound stream did not terminate");
        assert!(rejection.is_err() || rejection.unwrap() == 0);
        eprintln!("RESOURCE-05C peer observed rejected inbound stream termination");

        for (local, remote) in server_locals.iter_mut().zip(client_remotes.iter_mut()) {
            remote.write_all(b"still-active").await.unwrap();
            let mut bytes = [0; 12];
            local.read_exact(&mut bytes).await.unwrap();
            assert_eq!(&bytes, b"still-active");
            local.close().await.unwrap();
            let mut eof = [0];
            assert_eq!(remote.read(&mut eof).await.unwrap(), 0);
            remote.close().await.unwrap();
        }
        drop(server_locals);
        drop(client_remotes);
        eprintln!("RESOURCE-05C saturated permits released after active streams closed");

        let mut replacement = server.open_stream().await.unwrap();
        send_initial(&mut replacement, b"inbound-capacity-recovered").await;
        let mut replacement_remote = client.accept_stream().await.unwrap();
        assert_eq!(
            read_initial(&mut replacement_remote).await,
            b"inbound-capacity-recovered"
        );
        replacement_remote.write_all(b"recovered").await.unwrap();
        let mut response = [0; 9];
        replacement.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"recovered");
        eprintln!("RESOURCE-05C replacement inbound stream completed");

        // Fill the receiver queue after permits have been acquired for two
        // accepted streams. Further inbound streams acquire permits before
        // try_send rejects them; dropping those managed streams must return
        // their permits as well.
        let (client, mut server) = pair_with_limits(2, 4).await;
        let mut queued_senders = Vec::new();
        for id in 0..2 {
            let mut sender = client.open_stream().await.unwrap();
            let request = format!("queue-full-{id}");
            send_initial(&mut sender, request.as_bytes()).await;
            queued_senders.push((id, sender));
        }
        // With two SYN-bearing streams already sent in order, the next
        // stream is the single overflow probe. open_stream succeeds locally,
        // proving client admission is available; its first write sends SYN.
        let mut overflow_sender = client.open_stream().await.unwrap();
        send_initial(&mut overflow_sender, b"queue-overflow-id-2").await;
        let mut probe = [0];
        let result = tokio::time::timeout(Duration::from_secs(2), overflow_sender.read(&mut probe))
            .await
            .expect("identified queue-overflow stream did not terminate");
        assert!(result.is_err() || result.unwrap() == 0);
        eprintln!("RESOURCE-05C stream id 2 was reset/closed by full inbound queue");

        // Drain and identify both queued streams; the overflow permit must
        // already have been returned when that rejected ManagedStream dropped.
        for (expected_id, sender) in &queued_senders {
            let mut accepted = server.accept_stream().await.unwrap();
            assert_eq!(
                read_initial(&mut accepted).await,
                format!("queue-full-{expected_id}").as_bytes()
            );
            drop(accepted);
            let _ = sender;
        }
        drop(queued_senders);
        drop(overflow_sender);

        let mut recovered_senders = Vec::new();
        let mut recovered_receivers = Vec::new();
        for id in 0..4 {
            let mut sender = client.open_stream().await.unwrap();
            send_initial(&mut sender, format!("queue-recovered-{id}").as_bytes()).await;
            let mut accepted = server.accept_stream().await.unwrap();
            assert_eq!(
                read_initial(&mut accepted).await,
                format!("queue-recovered-{id}").as_bytes()
            );
            accepted.write_all(b"ok").await.unwrap();
            let mut reply = [0; 2];
            sender.read_exact(&mut reply).await.unwrap();
            assert_eq!(&reply, b"ok");
            recovered_senders.push(sender);
            recovered_receivers.push(accepted);
        }
        assert!(matches!(client.open_stream().await, Err("application stream limit reached")));
        assert_eq!(recovered_senders.len(), 4);
        assert_eq!(recovered_receivers.len(), 4);
        drop(recovered_senders);
        drop(recovered_receivers);
        eprintln!("RESOURCE-05C recovered and simultaneously held all four permits after inbound queue overflow");
    })
    .await
    .expect("RESOURCE-05C timed out");
}

#[tokio::test]
async fn resource_06_abortable_proxy_terminates_physical_session() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (client, mut server, proxy, _, _) = pair_through_abortable_proxy().await;
        let mut local = client.open_stream().await.unwrap();
        send_initial(&mut local, b"proxy-request").await;
        let mut remote = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut remote).await, b"proxy-request");
        remote.write_all(b"proxy-response").await.unwrap();
        let mut response = [0; 14];
        local.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"proxy-response");

        proxy.abort_and_wait().await;
        let mut probe = [0; 1];
        let read_result = tokio::time::timeout(Duration::from_secs(2), local.read(&mut probe))
            .await
            .expect("logical stream read remained pending after physical abort");
        assert!(read_result.is_err() || read_result.unwrap() == 0);

        let open_result = tokio::time::timeout(Duration::from_secs(2), client.open_stream())
            .await
            .expect("open_stream remained pending after physical abort");
        assert!(
            open_result.is_err(),
            "session accepted a stream after abort"
        );
    })
    .await
    .expect("RESOURCE-06 proxy abort test timed out");
}

#[tokio::test]
async fn resource_06_pending_stream_operations_terminate_on_physical_loss() {
    tokio::time::timeout(Duration::from_secs(10), async {
        let (client, mut server, proxy, _, _) = pair_through_abortable_proxy().await;

        let mut read_sender = client.open_stream().await.unwrap();
        send_initial(&mut read_sender, b"pending-read").await;
        let mut pending_reader = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut pending_reader).await, b"pending-read");
        let (read_pending_tx, read_pending_rx) = oneshot::channel();
        let pending_read = tokio::spawn(async move {
            let mut sent = Some(read_pending_tx);
            poll_fn(
                |cx| match Pin::new(&mut pending_reader).poll_read(cx, &mut [0; 1]) {
                    Poll::Pending => {
                        if let Some(tx) = sent.take() {
                            let _ = tx.send(());
                        }
                        Poll::Pending
                    }
                    Poll::Ready(result) => Poll::Ready(result),
                },
            )
            .await
        });
        tokio::time::timeout(Duration::from_secs(2), read_pending_rx)
            .await
            .unwrap()
            .unwrap();

        let mut slow_sender = client.open_stream().await.unwrap();
        send_initial(&mut slow_sender, b"pending-write").await;
        let mut slow_receiver = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut slow_receiver).await, b"pending-write");
        let (write_pending_tx, write_pending_rx) = oneshot::channel();
        let pending_write = tokio::spawn(async move {
            let mut signal = Some(write_pending_tx);
            let mut offset = 0usize;
            let chunk = [0x5a; 16 * 1024];
            while offset < 2 * 1024 * 1024 {
                let count = (2 * 1024 * 1024 - offset).min(chunk.len());
                let mut written = 0;
                while written < count {
                    let n = poll_fn(|cx| {
                        match Pin::new(&mut slow_sender).poll_write(cx, &chunk[written..count]) {
                            Poll::Pending => {
                                if let Some(tx) = signal.take() {
                                    let _ = tx.send(());
                                }
                                Poll::Pending
                            }
                            result => result,
                        }
                    })
                    .await?;
                    if n == 0 {
                        return Err(std::io::Error::new(
                            std::io::ErrorKind::WriteZero,
                            "zero write",
                        ));
                    }
                    written += n;
                    offset += n;
                }
            }
            Ok::<_, std::io::Error>(())
        });
        tokio::time::timeout(Duration::from_secs(3), write_pending_rx)
            .await
            .unwrap()
            .unwrap();

        let mut open_future = Box::pin(client.open_stream());
        let was_pending = poll_fn(|cx| match open_future.as_mut().poll(cx) {
            Poll::Pending => Poll::Ready(true),
            Poll::Ready(result) => {
                drop(result);
                Poll::Ready(false)
            }
        })
        .await;
        assert!(
            was_pending,
            "outbound open was not pending before physical abort"
        );

        proxy.abort_and_wait().await;
        let read_result = tokio::time::timeout(Duration::from_secs(2), pending_read)
            .await
            .unwrap()
            .unwrap();
        assert!(read_result.is_err() || read_result.unwrap() == 0);
        let write_result = tokio::time::timeout(Duration::from_secs(2), pending_write)
            .await
            .unwrap()
            .unwrap();
        assert!(
            write_result.is_err(),
            "blocked writer completed after physical abort"
        );
        let open_result = tokio::time::timeout(Duration::from_secs(2), open_future)
            .await
            .unwrap();
        // Yamux 0.13.10 creates outbound handles locally; SYN is emitted by
        // the first nonempty write. The open can therefore win the race with
        // the driver's observation of the TCP failure. A handle is not proof
        // that the peer established the logical stream.
        let mut late_handle = match open_result {
            Err(error) => {
                eprintln!("pending outbound open returned terminal error: {error}");
                None
            }
            Ok(stream) => {
                eprintln!(
                    "pending outbound open returned local Yamux handle before driver failure"
                );
                Some(stream)
            }
        };
        assert!(
            tokio::time::timeout(Duration::from_secs(2), client.open_stream())
                .await
                .unwrap()
                .is_err()
        );
        assert!(
            tokio::time::timeout(Duration::from_secs(2), server.accept_stream())
                .await
                .expect("server session did not terminate after transport loss")
                .is_none(),
            "server Yamux session remained active after physical abort"
        );
        if let Some(stream) = late_handle.as_mut() {
            let mut byte = [0];
            let read = tokio::time::timeout(Duration::from_secs(2), stream.read(&mut byte))
                .await
                .expect("late local handle read remained pending after session termination");
            assert!(read.is_err() || read.unwrap() == 0);
        }
        drop(read_sender);
        drop(slow_receiver);
    })
    .await
    .expect("RESOURCE-06 pending operations timed out");
}

#[tokio::test]
async fn resource_06c_physical_loss_releases_owned_tasks_and_resources() {
    tokio::time::timeout(Duration::from_secs(10), async {
        let (client, mut server, proxy, client_pumps, server_pumps) =
            pair_through_abortable_proxy().await;
        let mut local = client.open_stream().await.unwrap();
        send_initial(&mut local, b"lifecycle").await;
        let mut remote = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut remote).await, b"lifecycle");

        // Queue an additional inbound stream so its ManagedStream is owned by
        // the session receiver when the physical connection is lost.
        let mut queued_sender = client.open_stream().await.unwrap();
        send_initial(&mut queued_sender, b"queued-before-loss").await;

        proxy.abort_and_wait().await;
        tokio::time::timeout(Duration::from_secs(2), client.wait_terminated())
            .await
            .expect("client Yamux driver did not terminate");
        tokio::time::timeout(Duration::from_secs(2), server.wait_terminated())
            .await
            .expect("server Yamux driver did not terminate");
        tokio::time::timeout(Duration::from_secs(2), client_pumps.wait_terminated())
            .await
            .expect("client WebSocket pumps did not terminate");
        tokio::time::timeout(Duration::from_secs(2), server_pumps.wait_terminated())
            .await
            .expect("server WebSocket pumps did not terminate");

        // Drop session-owned queued streams, then user-owned handles, and
        // observe all client admission permits return to the semaphore.
        drop(server);
        drop(local);
        drop(remote);
        drop(queued_sender);
        assert_eq!(client.available_stream_permits(), 64);
        assert!(client.open_stream().await.is_err());

        // Cleanup of one failed physical session does not poison independent
        // sessions created afterward.
        let (fresh_client, mut fresh_server) = pair_with_limits(8, 4).await;
        let mut fresh = fresh_client.open_stream().await.unwrap();
        send_initial(&mut fresh, b"fresh-session").await;
        let mut fresh_peer = fresh_server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut fresh_peer).await, b"fresh-session");
        fresh_peer.write_all(b"fresh-ok").await.unwrap();
        let mut reply = [0; 8];
        fresh.read_exact(&mut reply).await.unwrap();
        assert_eq!(&reply, b"fresh-ok");
    })
    .await
    .expect("RESOURCE-06c cleanup timed out");
}

fn synthetic_byte(offset: usize) -> u8 {
    ((offset.wrapping_mul(31).wrapping_add(7)) % 251) as u8
}

#[tokio::test]
async fn resource_02_slow_consumer_does_not_block_independent_streams() {
    const RECEIVE_WINDOW_BYTES: usize = yamux::DEFAULT_CREDIT as usize;
    const SYNTHETIC_BYTES: usize = 2 * 1024 * 1024;
    const CHUNK_BYTES: usize = 16 * 1024;
    const CONTROL_STREAMS: usize = 10;

    tokio::time::timeout(Duration::from_secs(8), async {
        let (client, mut server) = pair_with_limits(32, 64).await;

        let mut slow_writer = client.open_stream().await.unwrap();
        send_initial(&mut slow_writer, b"slow-consumer-start").await;
        let mut slow_reader = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut slow_reader).await, b"slow-consumer-start");
        // Leave slow_reader unread while the sender fills Yamux's per-stream
        // receive window. The default stream credit is 256 KiB; the configured
        // aggregate connection window is 128 * 256 KiB = 32 MiB.

        let written = Arc::new(AtomicUsize::new(0));
        let writer_progress = written.clone();
        let (pending_tx, pending_rx) = tokio::sync::oneshot::channel();
        let writer = tokio::spawn(async move {
            let mut pending_tx = Some(pending_tx);
            let mut offset = 0usize;
            let mut chunk = vec![0; CHUNK_BYTES];
            while offset < SYNTHETIC_BYTES {
                let count = (SYNTHETIC_BYTES - offset).min(CHUNK_BYTES);
                for (index, byte) in chunk[..count].iter_mut().enumerate() {
                    *byte = synthetic_byte(offset + index);
                }
                let mut chunk_offset = 0usize;
                while chunk_offset < count {
                    let result = poll_fn(|cx| {
                        match Pin::new(&mut slow_writer).poll_write(cx, &chunk[chunk_offset..count])
                        {
                            Poll::Pending => {
                                if let Some(sender) = pending_tx.take() {
                                    let _ = sender.send(());
                                }
                                Poll::Pending
                            }
                            ready => ready,
                        }
                    })
                    .await?;
                    if result == 0 {
                        return Err(std::io::Error::new(
                            std::io::ErrorKind::WriteZero,
                            "slow-consumer stream accepted zero bytes",
                        ));
                    }
                    chunk_offset += result;
                    offset += result;
                    writer_progress.store(offset, Ordering::Release);
                }
            }
            slow_writer.flush().await?;
            Ok::<usize, std::io::Error>(offset)
        });

        tokio::time::timeout(Duration::from_secs(3), pending_rx)
            .await
            .expect("slow stream never reached observable Poll::Pending")
            .expect("slow writer task ended before reporting backpressure");
        let blocked_at = written.load(Ordering::Acquire);
        assert!(
            blocked_at >= RECEIVE_WINDOW_BYTES - CHUNK_BYTES,
            "writer blocked at {blocked_at} bytes, below the expected receive-window boundary"
        );
        assert!(blocked_at < SYNTHETIC_BYTES);
        eprintln!(
            "RESOURCE-02 observed stream write Poll::Pending after {blocked_at} synthetic bytes (Yamux initial credit: {RECEIVE_WINDOW_BYTES} bytes)"
        );

        // The slow writer is parked on the Yamux stream's registered waker.
        // Independent streams use the same physical WebSocket and session.
        let server_work = tokio::spawn(async move {
            serve_control_streams(&mut server, CONTROL_STREAMS).await;
            server
        });
        initiate_control_streams(&client, CONTROL_STREAMS).await;
        let mut server = server_work.await.unwrap();
        assert_eq!(
            written.load(Ordering::Acquire),
            blocked_at,
            "slow-consumer writer progressed while its receive window was not being read"
        );
        assert!(!writer.is_finished());
        eprintln!("RESOURCE-02 ten unrelated request-response streams completed while the slow writer remained pending");

        // Resume consumption in a fixed-size buffer and validate the generated
        // payload incrementally; the complete 2 MiB body is never allocated.
        let mut received = 0usize;
        let mut read_buffer = [0u8; CHUNK_BYTES];
        while received < SYNTHETIC_BYTES {
            let count = (SYNTHETIC_BYTES - received).min(read_buffer.len());
            slow_reader
                .read_exact(&mut read_buffer[..count])
                .await
                .unwrap();
            for (index, actual) in read_buffer[..count].iter().enumerate() {
                assert_eq!(*actual, synthetic_byte(received + index));
            }
            received += count;
        }
        let written_total = tokio::time::timeout(Duration::from_secs(3), writer)
            .await
            .expect("slow writer did not resume after reads restarted")
            .unwrap()
            .unwrap();
        assert_eq!(written_total, SYNTHETIC_BYTES);
        assert_eq!(received, SYNTHETIC_BYTES);
        eprintln!("RESOURCE-02 slow writer resumed; verified all {received} synthetic bytes");

        // The session remains usable after the slow stream finishes.
        let mut final_stream = client.open_stream().await.unwrap();
        send_initial(&mut final_stream, b"after-slow-consumer").await;
        let mut final_remote = server.accept_stream().await.unwrap();
        assert_eq!(
            read_initial(&mut final_remote).await,
            b"after-slow-consumer"
        );
        final_remote.write_all(b"session-alive").await.unwrap();
        let mut final_response = [0; 13];
        final_stream.read_exact(&mut final_response).await.unwrap();
        assert_eq!(&final_response, b"session-alive");
    })
    .await
    .expect("RESOURCE-02 timed out");
}

#[tokio::test]
async fn resource_03_multiple_slow_consumers_are_isolated() {
    const RECEIVE_WINDOW_BYTES: usize = yamux::DEFAULT_CREDIT as usize;
    const SLOW_STREAMS: usize = 5;
    const SYNTHETIC_BYTES: usize = 2 * 1024 * 1024;
    const CHUNK_BYTES: usize = 16 * 1024;
    const CONTROL_STREAMS: usize = 10;

    tokio::time::timeout(Duration::from_secs(8), async {
        let (client, mut server) = pair_with_limits(32, 64).await;
        let mut slow_readers: Vec<Option<ManagedStream>> =
            (0..SLOW_STREAMS).map(|_| None).collect();
        let mut writers = Vec::with_capacity(SLOW_STREAMS);
        let mut pending_receivers = Vec::with_capacity(SLOW_STREAMS);
        let mut progress = Vec::with_capacity(SLOW_STREAMS);

        for id in 0..SLOW_STREAMS {
            let mut writer_stream = client.open_stream().await.unwrap();
            let initial = format!("slow-{id}-initial");
            send_initial(&mut writer_stream, initial.as_bytes()).await;
            let mut reader_stream = server.accept_stream().await.unwrap();
            let accepted_payload = read_initial(&mut reader_stream).await;
            let accepted_id = std::str::from_utf8(&accepted_payload)
                .unwrap()
                .strip_prefix("slow-")
                .unwrap()
                .strip_suffix("-initial")
                .unwrap()
                .parse::<usize>()
                .unwrap();
            assert!(accepted_id < SLOW_STREAMS);
            assert!(slow_readers[accepted_id].is_none());
            assert_eq!(accepted_payload, initial.as_bytes());
            // Keep this accepted stream unread while its sender exhausts its
            // own Yamux stream credit.
            slow_readers[accepted_id] = Some(reader_stream);

            let written = Arc::new(AtomicUsize::new(0));
            let writer_progress = written.clone();
            let (pending_tx, pending_rx) = tokio::sync::oneshot::channel();
            let writer = tokio::spawn(async move {
                let mut pending_tx = Some(pending_tx);
                let mut offset = 0usize;
                let mut chunk = vec![0; CHUNK_BYTES];
                while offset < SYNTHETIC_BYTES {
                    let count = (SYNTHETIC_BYTES - offset).min(CHUNK_BYTES);
                    for (index, byte) in chunk[..count].iter_mut().enumerate() {
                        *byte = synthetic_byte(id * SYNTHETIC_BYTES + offset + index);
                    }
                    let mut chunk_offset = 0usize;
                    while chunk_offset < count {
                        let result = poll_fn(|cx| {
                            match Pin::new(&mut writer_stream)
                                .poll_write(cx, &chunk[chunk_offset..count])
                            {
                                Poll::Pending => {
                                    if let Some(sender) = pending_tx.take() {
                                        let _ = sender.send(());
                                    }
                                    Poll::Pending
                                }
                                ready => ready,
                            }
                        })
                        .await?;
                        if result == 0 {
                            return Err(std::io::Error::new(
                                std::io::ErrorKind::WriteZero,
                                "slow-consumer stream accepted zero bytes",
                            ));
                        }
                        chunk_offset += result;
                        offset += result;
                        writer_progress.store(offset, Ordering::Release);
                    }
                }
                writer_stream.flush().await?;
                Ok::<usize, std::io::Error>(offset)
            });
            writers.push(writer);
            pending_receivers.push(pending_rx);
            progress.push(written);
        }

        let mut blocked_at = Vec::with_capacity(SLOW_STREAMS);
        for (id, pending) in pending_receivers.into_iter().enumerate() {
            tokio::time::timeout(Duration::from_secs(3), pending)
                .await
                .unwrap_or_else(|_| panic!("slow stream {id} never reached Poll::Pending"))
                .unwrap_or_else(|_| panic!("slow stream {id} writer ended before backpressure"));
            let bytes = progress[id].load(Ordering::Acquire);
            assert!(
                bytes >= RECEIVE_WINDOW_BYTES - CHUNK_BYTES,
                "slow stream {id} blocked too early at {bytes} bytes"
            );
            assert!(bytes < SYNTHETIC_BYTES);
            blocked_at.push(bytes);
            eprintln!("RESOURCE-03 slow stream {id} observed Poll::Pending after {bytes} synthetic bytes");
        }

        let server_work = tokio::spawn(async move {
            serve_control_streams(&mut server, CONTROL_STREAMS).await;
            server
        });
        initiate_control_streams(&client, CONTROL_STREAMS).await;
        let mut server = server_work.await.unwrap();
        for id in 0..SLOW_STREAMS {
            assert_eq!(progress[id].load(Ordering::Acquire), blocked_at[id]);
            assert!(!writers[id].is_finished());
        }
        eprintln!("RESOURCE-03 ten normal exchanges completed while all five slow writers remained blocked");

        // Resume one receiver at a time. Each corresponding sender must finish
        // while every other slow sender remains at its observed blocked offset.
        for resumed_id in 0..SLOW_STREAMS {
            eprintln!(
                "RESOURCE-03 before recovery {resumed_id}: counters={:?}",
                progress
                    .iter()
                    .map(|counter| counter.load(Ordering::Acquire))
                    .collect::<Vec<_>>()
            );
            let mut received = 0usize;
            let mut read_buffer = [0; CHUNK_BYTES];
            while received < SYNTHETIC_BYTES {
                let count = (SYNTHETIC_BYTES - received).min(read_buffer.len());
                slow_readers[resumed_id]
                    .as_mut()
                    .expect("slow reader accepted")
                    .read_exact(&mut read_buffer[..count])
                    .await
                    .unwrap();
                for (index, actual) in read_buffer[..count].iter().enumerate() {
                    assert_eq!(
                        *actual,
                        synthetic_byte(resumed_id * SYNTHETIC_BYTES + received + index),
                        "payload mismatch on slow stream {resumed_id} at byte {}",
                        received + index
                    );
                }
                received += count;
            }
            let total = tokio::time::timeout(Duration::from_secs(3), &mut writers[resumed_id])
                .await
                .unwrap_or_else(|_| panic!("slow stream {resumed_id} writer did not resume"))
                .unwrap()
                .unwrap();
            assert_eq!(total, SYNTHETIC_BYTES);
            assert_eq!(received, SYNTHETIC_BYTES);
            eprintln!(
                "RESOURCE-03 after recovery {resumed_id}: counters={:?}",
                progress
                    .iter()
                    .map(|counter| counter.load(Ordering::Acquire))
                    .collect::<Vec<_>>()
            );
            for other_id in (resumed_id + 1)..SLOW_STREAMS {
                    assert_eq!(
                        progress[other_id].load(Ordering::Acquire),
                        blocked_at[other_id],
                        "slow stream {other_id} advanced while only stream {resumed_id} was read"
                    );
                    assert!(!writers[other_id].is_finished());
            }
            eprintln!("RESOURCE-03 slow stream {resumed_id} resumed and all {received} bytes matched");
        }

        let mut final_stream = client.open_stream().await.unwrap();
        send_initial(&mut final_stream, b"after-five-slow-streams").await;
        let mut final_remote = server.accept_stream().await.unwrap();
        assert_eq!(read_initial(&mut final_remote).await, b"after-five-slow-streams");
        final_remote.write_all(b"session-alive").await.unwrap();
        let mut response = [0; 13];
        final_stream.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"session-alive");
    })
    .await
    .expect("RESOURCE-03 timed out");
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
