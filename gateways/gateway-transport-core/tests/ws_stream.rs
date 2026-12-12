use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use futures_util::SinkExt;
use gateway_transport_core::ws_stream::{
    websocket_config, HeartbeatConfig, WsByteStream, DEFAULT_BUFFER_CAPACITY, MAX_MESSAGE_SIZE,
};
use tokio::{net::TcpListener, time::timeout};
use tokio_tungstenite::{
    accept_async_with_config, connect_async_with_config, tungstenite::Message,
};

async fn pair() -> (WsByteStream, WsByteStream) {
    pair_with_heartbeat(HeartbeatConfig::default()).await
}

async fn pair_with_heartbeat(config: HeartbeatConfig) -> (WsByteStream, WsByteStream) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        WsByteStream::new_with_heartbeat(
            accept_async_with_config(socket, Some(websocket_config()))
                .await
                .unwrap(),
            DEFAULT_BUFFER_CAPACITY,
            config,
        )
        .unwrap()
    });
    let (client, _) =
        connect_async_with_config(format!("ws://{address}"), Some(websocket_config()), false)
            .await
            .unwrap();
    let client = WsByteStream::new_with_heartbeat(client, DEFAULT_BUFFER_CAPACITY, config).unwrap();
    (client, server.await.unwrap())
}

fn short_heartbeat() -> HeartbeatConfig {
    HeartbeatConfig {
        interval: std::time::Duration::from_millis(120),
        pong_timeout: std::time::Duration::from_millis(80),
    }
}

#[tokio::test]
async fn heartbeat_01_healthy_idle_connection_answers_multiple_native_pings() {
    timeout(std::time::Duration::from_secs(3), async {
        let (mut a, mut b) = pair_with_heartbeat(short_heartbeat()).await;
        let mut observed = a.task_observer();
        let stats = observed.wait_for_heartbeats(3, 3).await;
        assert!(stats.pings_sent >= 3);
        assert!(stats.matching_pongs_received >= 3);
        assert!(!observed.is_terminated());

        let payload = b"idle-still-open\0\xff";
        a.write_all(payload).await.unwrap();
        let mut received = vec![0; payload.len()];
        b.read_exact(&mut received).await.unwrap();
        assert_eq!(&received, payload);
    })
    .await
    .expect("HEARTBEAT-01 timed out");
}

#[tokio::test]
async fn heartbeat_02_concurrent_binary_traffic_keeps_liveness_and_integrity() {
    timeout(std::time::Duration::from_secs(5), async {
        let (mut a, mut b) = pair_with_heartbeat(short_heartbeat()).await;
        let observer = a.task_observer();
        let chunk_size = 8 * 1024;
        let chunk_count = 128;
        let length = chunk_size * chunk_count;
        let payload: Vec<u8> = (0usize..length)
            .map(|i| (i.wrapping_mul(37) % 251) as u8)
            .collect();
        let expected = payload.clone();
        let termination_observer = observer.clone();
        let writer_finished = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let writer_finished_flag = writer_finished.clone();
        let mut heartbeat_observer = observer;
        let heartbeat_waiter = tokio::spawn(async move {
            let stats = heartbeat_observer.wait_for_heartbeats(2, 2).await;
            !writer_finished.load(std::sync::atomic::Ordering::SeqCst)
                && stats.matching_pongs_received >= 2
        });
        let writer = tokio::spawn(async move {
            for chunk in payload.chunks(chunk_size) {
                a.write_all(chunk).await.unwrap();
                tokio::time::sleep(std::time::Duration::from_millis(3)).await;
            }
            writer_finished_flag.store(true, std::sync::atomic::Ordering::SeqCst);
            a
        });
        let mut received = vec![0; length];
        b.read_exact(&mut received).await.unwrap();
        let mut a = writer.await.unwrap();
        assert_eq!(received, expected);

        assert!(
            heartbeat_waiter.await.unwrap(),
            "application traffic ended before multiple correlated Pong frames"
        );
        assert!(!termination_observer.is_terminated());

        let reverse = b"reverse\0payload\xfe";
        b.write_all(reverse).await.unwrap();
        let mut echo = vec![0; reverse.len()];
        a.read_exact(&mut echo).await.unwrap();
        assert_eq!(echo, reverse);
    })
    .await
    .expect("HEARTBEAT-02 timed out");
}

#[test]
fn heartbeat_config_rejects_zero_and_unbounded_timeouts() {
    assert!(HeartbeatConfig {
        interval: std::time::Duration::ZERO,
        pong_timeout: std::time::Duration::from_millis(1)
    }
    .validate()
    .is_err());
    assert!(HeartbeatConfig {
        interval: std::time::Duration::from_secs(1),
        pong_timeout: std::time::Duration::ZERO
    }
    .validate()
    .is_err());
    assert!(HeartbeatConfig {
        interval: std::time::Duration::from_secs(1),
        pong_timeout: std::time::Duration::from_secs(1)
    }
    .validate()
    .is_err());
}

#[tokio::test]
async fn heartbeat_stale_pongs_do_not_extend_liveness_deadline() {
    // Exclude one-time crypto RNG initialization from the 500 ms liveness budget.
    tokio::task::spawn_blocking(|| {
        let mut nonce = [0_u8; 16];
        aws_lc_rs::rand::fill(&mut nonce).unwrap();
    })
    .await
    .unwrap();
    timeout(std::time::Duration::from_secs(2), async {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let (stop_stale, mut stop_rx) = tokio::sync::oneshot::channel();
        let stale_count = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let peer_stale_count = stale_count.clone();
        let peer = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            let mut websocket = accept_async_with_config(socket, Some(websocket_config()))
                .await
                .unwrap();
            // Raw server Pong frames avoid Tungstenite's automatic matching Pong:
            // this peer intentionally never reads the incoming Ping.
            let stale_frame = [
                0x8a, 10, b's', b't', b'a', b'l', b'e', b'-', b'p', b'o', b'n', b'g',
            ];
            let mut stale_pong = tokio::time::interval(std::time::Duration::from_millis(8));
            loop {
                tokio::select! {
                    _ = stale_pong.tick() => {
                        if tokio::io::AsyncWriteExt::write_all(websocket.get_mut(), &stale_frame).await.is_err() {
                            break;
                        }
                        peer_stale_count.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                    }
                    _ = &mut stop_rx => break,
                }
            }
        });
        let (websocket, _) = connect_async_with_config(
            format!("ws://{address}"),
            Some(websocket_config()),
            false,
        )
        .await
        .unwrap();
        let config = short_heartbeat();
        let stream = WsByteStream::new_with_heartbeat(websocket, DEFAULT_BUFFER_CAPACITY, config)
            .unwrap();
        let observer = stream.task_observer();
        let started = tokio::time::Instant::now();
        timeout(
            std::time::Duration::from_millis(500),
            observer.clone().wait_terminated(),
        )
        .await
        .expect("stale Pong frames extended the heartbeat deadline");
        let elapsed = started.elapsed();
        assert!(elapsed < std::time::Duration::from_millis(300), "stale Pong response took {elapsed:?}");
        assert!(stale_count.load(std::sync::atomic::Ordering::SeqCst) >= 3);
        assert_eq!(observer.heartbeat_stats().matching_pongs_received, 0);
        assert_eq!(observer.heartbeat_stats().pings_sent, 1);
        drop(stream);
        let _ = stop_stale.send(());
        timeout(std::time::Duration::from_secs(1), peer)
            .await
            .unwrap()
            .unwrap();
    })
    .await
    .expect("stale Pong correlation test timed out");
}

#[tokio::test]
async fn heartbeat_05_drop_cancels_owned_pumps_and_observers_finish() {
    timeout(std::time::Duration::from_secs(2), async {
        let (a, b) = pair_with_heartbeat(short_heartbeat()).await;
        let observer_a = a.task_observer();
        let observer_b = b.task_observer();
        drop((a, b));
        tokio::join!(observer_a.wait_terminated(), observer_b.wait_terminated(),);
    })
    .await
    .expect("HEARTBEAT-05 pump cancellation timed out");
}

#[tokio::test]
async fn heartbeat_bounded_inbound_backpressure_cannot_park_liveness_pumps() {
    timeout(std::time::Duration::from_secs(2), async {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let mut peer = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            let mut websocket = accept_async_with_config(socket, Some(websocket_config()))
                .await
                .unwrap();
            for _ in 0..128 {
                if websocket
                    .send(Message::Binary(vec![0x7b; MAX_MESSAGE_SIZE].into()))
                    .await
                    .is_err()
                {
                    break;
                }
            }
        });
        let (websocket, _) =
            connect_async_with_config(format!("ws://{address}"), Some(websocket_config()), false)
                .await
                .unwrap();
        let stream =
            WsByteStream::new_with_heartbeat(websocket, DEFAULT_BUFFER_CAPACITY, short_heartbeat())
                .unwrap();
        let observer = stream.task_observer();
        timeout(
            std::time::Duration::from_millis(500),
            observer.wait_terminated(),
        )
        .await
        .expect("bounded data backpressure parked heartbeat processing");
        drop(stream);
        if timeout(std::time::Duration::from_millis(500), &mut peer)
            .await
            .is_err()
        {
            peer.abort();
            let _ = peer.await;
        }
    })
    .await
    .expect("bounded backpressure heartbeat test timed out");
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
