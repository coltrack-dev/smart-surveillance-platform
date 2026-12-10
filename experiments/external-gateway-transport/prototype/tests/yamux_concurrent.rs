use external_gateway_transport_prototype::{
    ws_stream::{WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::{YamuxSession, MAX_CONCURRENT_STREAMS},
};
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use futures_util::stream::FuturesUnordered;
use futures_util::StreamExt;
use std::time::Duration;
use tokio::{net::TcpListener, task::JoinSet};
use tokio_tungstenite::{accept_async, connect_async};
use yamux::{Config, Connection, Mode};

async fn pair() -> (YamuxSession, YamuxSession) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let accepting = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        WsByteStream::new(accept_async(socket).await.unwrap(), DEFAULT_BUFFER_CAPACITY)
    });
    let (socket, _) = connect_async(format!("ws://{address}")).await.unwrap();
    let agent = accepting.await.unwrap();
    let mut config = Config::default();
    config.set_max_num_streams(MAX_CONCURRENT_STREAMS);
    config.set_max_connection_receive_window(Some(
        MAX_CONCURRENT_STREAMS * yamux::DEFAULT_CREDIT as usize,
    ));
    (
        YamuxSession::new(Connection::new(
            WsByteStream::new(socket, DEFAULT_BUFFER_CAPACITY),
            config.clone(),
            Mode::Client,
        )),
        YamuxSession::new(Connection::new(agent, config, Mode::Server)),
    )
}

fn payload(side: &str, id: usize, kind: &str) -> Vec<u8> {
    let mut value = format!("{side}:{id}:{kind}:binary-").into_bytes();
    value.extend_from_slice(&[0, 0xff]);
    value
}

async fn serve_n(session: &mut YamuxSession, count: usize) {
    let mut work = JoinSet::new();
    for _ in 0..count {
        let mut stream = session.accept_stream().await.expect("session closed");
        work.spawn(async move {
            let mut header = [0u8; 1];
            stream.read_exact(&mut header).await.unwrap();
            let length = header[0] as usize;
            let mut request = vec![0; length];
            stream.read_exact(&mut request).await.unwrap();
            let response = [b"ack:".as_slice(), &request].concat();
            stream
                .write_all(&(response.len() as u16).to_be_bytes())
                .await
                .unwrap();
            stream.write_all(&response).await.unwrap();
            (header[0], request, response)
        });
    }
    while let Some(result) = work.join_next().await {
        let (_, request, response) = result.unwrap();
        assert_eq!(&response[4..], request);
    }
}

async fn initiate_n(session: &YamuxSession, count: usize, side: &'static str) {
    let mut work = FuturesUnordered::new();
    for id in 0..count {
        let session = session;
        work.push(async move {
            let request = payload(side, id, "request");
            assert!(request.len() < 256);
            let mut stream = session.open_stream().await.unwrap();
            // Yamux 0.13.10 emits the SYN with the first write, so do not wait
            // for accept_stream before sending this initial nonempty payload.
            stream.write_all(&[request.len() as u8]).await.unwrap();
            stream.write_all(&request).await.unwrap();
            stream.flush().await.unwrap();
            let mut size = [0; 2];
            stream.read_exact(&mut size).await.unwrap();
            let mut response = vec![0; u16::from_be_bytes(size) as usize];
            stream.read_exact(&mut response).await.unwrap();
            assert_eq!(response, [b"ack:".as_slice(), &request].concat());
            (id, request, response)
        });
    }
    let mut seen = Vec::new();
    while let Some(result) = work.next().await {
        seen.push(result);
    }
    seen.sort_by_key(|entry| entry.0);
    for (id, request, response) in seen {
        assert_eq!(request, payload(side, id, "request"));
        assert_eq!(response, [b"ack:".as_slice(), &request].concat());
    }
}

#[tokio::test]
async fn concurrent_10_gateway_streams() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (gateway, mut agent) = pair().await;
        let serving = tokio::spawn(async move { serve_n(&mut agent, 10).await });
        initiate_n(&gateway, 10, "gateway").await;
        serving.await.unwrap();
    })
    .await
    .expect("CONCURRENT-01 timeout");
}

#[tokio::test]
async fn concurrent_20_gateway_streams() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (gateway, mut agent) = pair().await;
        let serving = tokio::spawn(async move { serve_n(&mut agent, 20).await });
        initiate_n(&gateway, 20, "gateway").await;
        serving.await.unwrap();
    })
    .await
    .expect("CONCURRENT-02 timeout");
}

#[tokio::test]
async fn both_endpoints_initiate_concurrently() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (mut gateway, mut agent) = pair().await;
        let mut g_stream = gateway.open_stream().await.unwrap();
        let mut a_stream = agent.open_stream().await.unwrap();
        let g_payload = payload("gateway", 0, "request");
        let a_payload = payload("agent", 0, "request");
        g_stream.write_all(&[g_payload.len() as u8]).await.unwrap();
        g_stream.write_all(&g_payload).await.unwrap();
        a_stream.write_all(&[a_payload.len() as u8]).await.unwrap();
        a_stream.write_all(&a_payload).await.unwrap();
        let (mut on_agent, mut on_gateway) =
            tokio::join!(gateway.accept_stream(), agent.accept_stream());
        let mut on_agent = on_agent.take().unwrap();
        let mut on_gateway = on_gateway.take().unwrap();
        let mut size = [0; 1];
        on_agent.read_exact(&mut size).await.unwrap();
        let mut got_g = vec![0; size[0] as usize];
        on_agent.read_exact(&mut got_g).await.unwrap();
        on_gateway.read_exact(&mut size).await.unwrap();
        let mut got_a = vec![0; size[0] as usize];
        on_gateway.read_exact(&mut got_a).await.unwrap();
        let mut observed = vec![got_g, got_a];
        observed.sort();
        let mut expected = vec![g_payload, a_payload];
        expected.sort();
        assert_eq!(observed, expected);
    })
    .await
    .expect("CONCURRENT-03 timeout");
}

#[tokio::test]
async fn closing_one_stream_does_not_interrupt_another() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (gateway, mut agent) = pair().await;
        let mut stream_a = gateway.open_stream().await.unwrap();
        let request_a = b"stream-A-initial";
        stream_a.write_all(&[request_a.len() as u8]).await.unwrap();
        stream_a.write_all(request_a).await.unwrap();

        let mut stream_b = gateway.open_stream().await.unwrap();
        let request_b = b"stream-B-initial";
        stream_b.write_all(&[request_b.len() as u8]).await.unwrap();
        stream_b.write_all(request_b).await.unwrap();

        // Accept both streams before testing independent closure.
        let mut remote_a = None;
        let mut remote_b = None;
        for _ in 0..2 {
            let mut candidate = agent.accept_stream().await.unwrap();
            let mut size = [0; 1];
            candidate.read_exact(&mut size).await.unwrap();
            let mut initial = vec![0; size[0] as usize];
            candidate.read_exact(&mut initial).await.unwrap();
            if initial == request_a {
                remote_a = Some(candidate);
            } else {
                assert_eq!(initial, request_b);
                remote_b = Some(candidate);
            }
        }
        let mut remote_a = remote_a.expect("stream A accepted");
        let mut remote_b = remote_b.expect("stream B accepted");

        // Stream B proves it is active before A is closed.
        remote_b
            .write_all(b"B-response-before-A-close")
            .await
            .unwrap();
        let mut response = [0; 25];
        stream_b.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"B-response-before-A-close");

        stream_a.close().await.unwrap();
        let mut eof_probe = [0; 1];
        assert_eq!(remote_a.read(&mut eof_probe).await.unwrap(), 0);

        // A is closed; B continues in both directions with intact bytes.
        let after_close = b"B-request-after-A-close";
        stream_b.write_all(after_close).await.unwrap();
        let mut got_request = vec![0; after_close.len()];
        remote_b.read_exact(&mut got_request).await.unwrap();
        assert_eq!(got_request, after_close);
        let after_close_response = b"B-response-after-A-close";
        remote_b.write_all(after_close_response).await.unwrap();
        let mut got_response = vec![0; after_close_response.len()];
        stream_b.read_exact(&mut got_response).await.unwrap();
        assert_eq!(got_response, after_close_response);

        // A fresh logical stream confirms the Yamux session itself remains usable.
        let mut stream_c = gateway.open_stream().await.unwrap();
        let request_c = b"stream-C-after-close";
        stream_c.write_all(&[request_c.len() as u8]).await.unwrap();
        stream_c.write_all(request_c).await.unwrap();
        let mut remote_c = agent.accept_stream().await.unwrap();
        let mut size = [0; 1];
        remote_c.read_exact(&mut size).await.unwrap();
        let mut got_c = vec![0; size[0] as usize];
        remote_c.read_exact(&mut got_c).await.unwrap();
        assert_eq!(got_c, request_c);
    })
    .await
    .expect("CONCURRENT-04 timeout");
}

#[tokio::test]
async fn payloads_are_routed_without_cross_stream_mixing() {
    tokio::time::timeout(Duration::from_secs(8), async {
        let (gateway, mut agent) = pair().await;
        let serving = tokio::spawn(async move { serve_n(&mut agent, 20).await });
        initiate_n(&gateway, 20, "isolated").await;
        serving.await.unwrap();
    })
    .await
    .expect("CONCURRENT-05 timeout");
}
