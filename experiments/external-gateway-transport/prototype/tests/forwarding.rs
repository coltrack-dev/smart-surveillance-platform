use external_gateway_transport_prototype::{
    forwarding::{ForwardResult, TcpForwarder},
    ws_stream::{websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::YamuxSession,
};
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use futures_util::{stream::FuturesUnordered, StreamExt};
use std::{net::SocketAddr, time::Duration};
use tokio::{net::TcpListener, sync::mpsc};
use tokio_tungstenite::{accept_async_with_config, connect_async_with_config};
use yamux::Mode;

async fn platform_pair() -> (YamuxSession, YamuxSession) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let accept = tokio::spawn(async move {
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
    let agent_io = accept.await.unwrap();
    (
        YamuxSession::new(
            WsByteStream::new(socket, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        ),
        YamuxSession::new(agent_io, Mode::Server),
    )
}

async fn echo_listener(listener: TcpListener) {
    loop {
        let (mut socket, _) = listener.accept().await.unwrap();
        tokio::spawn(async move {
            let (mut reader, mut writer) = socket.split();
            tokio::io::copy(&mut reader, &mut writer).await.unwrap();
            tokio::io::AsyncWriteExt::shutdown(&mut writer)
                .await
                .unwrap();
        });
    }
}

async fn run_forwarder(agent: YamuxSession, address: SocketAddr) -> mpsc::Receiver<ForwardResult> {
    let (tx, rx) = mpsc::channel(64);
    tokio::spawn(TcpForwarder::new(address).serve(agent, tx));
    rx
}

async fn gateway_echo(gateway: &YamuxSession, payload: &[u8]) {
    let mut stream = gateway.open_stream().await.unwrap();
    stream.write_all(payload).await.unwrap();
    stream.close().await.unwrap();
    let mut response = vec![0; payload.len()];
    tokio::time::timeout(Duration::from_secs(4), stream.read_exact(&mut response))
        .await
        .unwrap()
        .unwrap();
    assert_eq!(response, payload);
}

#[tokio::test]
async fn forward_01_fixed_upstream_bidirectional_echo() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = upstream.local_addr().unwrap();
        tokio::spawn(echo_listener(upstream));
        let (gateway, agent) = platform_pair().await;
        let mut events = run_forwarder(agent, address).await;
        let payload = b"fixed-upstream-bidirectional-payload\0\xff";
        gateway_echo(&gateway, payload).await;
        let event = tokio::time::timeout(Duration::from_secs(2), events.recv())
            .await
            .unwrap()
            .unwrap();
        assert!(
            event.result.is_ok(),
            "forwarding failed: {:?}",
            event.result
        );
    })
    .await
    .expect("FORWARD-01 timed out");
}

#[tokio::test]
async fn forward_02_ten_concurrent_streams_share_one_session() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = upstream.local_addr().unwrap();
        tokio::spawn(echo_listener(upstream));
        let (gateway, agent) = platform_pair().await;
        let mut events = run_forwarder(agent, address).await;
        let mut tasks = FuturesUnordered::new();
        for id in 0..10usize {
            let gateway = &gateway;
            tasks.push(async move {
                let mut payload = format!("forward-stream-{id}-unique\0").into_bytes();
                payload.push(0xff);
                gateway_echo(gateway, &payload).await;
            });
        }
        while tasks.next().await.is_some() {}
        for _ in 0..10 {
            assert!(events.recv().await.unwrap().result.is_ok());
        }
    })
    .await
    .expect("FORWARD-02 timed out");
}

#[tokio::test]
async fn forward_03_upstream_failure_is_observable_and_session_survives() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let unavailable = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = unavailable.local_addr().unwrap();
        drop(unavailable);
        let (gateway, agent) = platform_pair().await;
        let mut events = run_forwarder(agent, address).await;

        let mut failed = gateway.open_stream().await.unwrap();
        failed.write_all(b"upstream-unavailable").await.unwrap();
        failed.close().await.unwrap();
        let failure = tokio::time::timeout(Duration::from_secs(3), events.recv())
            .await
            .unwrap()
            .unwrap();
        assert!(
            failure.result.is_err(),
            "unavailable upstream was not reported"
        );

        let recovered_listener = TcpListener::bind(address).await.unwrap();
        tokio::spawn(echo_listener(recovered_listener));
        gateway_echo(&gateway, b"session-still-usable").await;
        let recovered = tokio::time::timeout(Duration::from_secs(2), events.recv())
            .await
            .unwrap()
            .unwrap();
        assert!(recovered.result.is_ok());
    })
    .await
    .expect("FORWARD-03 timed out");
}
