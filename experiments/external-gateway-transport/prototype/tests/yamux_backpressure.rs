use external_gateway_transport_prototype::{
    ws_stream::{websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::{ManagedStream, YamuxSession},
};
use futures_util::{
    future::poll_fn,
    io::{AsyncReadExt, AsyncWrite, AsyncWriteExt},
    stream::FuturesUnordered,
    StreamExt,
};
use std::{
    pin::Pin,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    },
    task::Poll,
    time::Duration,
};
use tokio::net::TcpListener;
use tokio::task::JoinSet;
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
