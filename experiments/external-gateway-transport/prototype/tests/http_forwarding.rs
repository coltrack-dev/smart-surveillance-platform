use bytes::Bytes;
use external_gateway_transport_prototype::{
    forwarding::{ForwardResult, TcpForwarder},
    http_gateway::HttpGateway,
    ws_stream::{websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::YamuxSession,
};
use http::{Request, StatusCode};
use http_body_util::{combinators::UnsyncBoxBody, BodyExt, Full, StreamBody};
use hyper::{
    body::{Frame, Incoming},
    service::service_fn,
};
use hyper_util::rt::TokioIo;
use std::{convert::Infallible, error::Error, net::SocketAddr, time::Duration};
use tokio::{
    net::{TcpListener, TcpStream},
    sync::{mpsc, oneshot, watch, Mutex},
};
use tokio_tungstenite::{accept_async_with_config, connect_async_with_config};
use yamux::Mode;

const LARGE_RESPONSE_BYTES: usize = 64 * 1024 * 1024;
const LARGE_REQUEST_BYTES: usize = 32 * 1024 * 1024;
const STREAM_CHUNK_BYTES: usize = 16 * 1024;
const TEST_BODY_SEED: u8 = 0x5d;
static LARGE_STREAM_TEST_LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
type TestError = Box<dyn Error + Send + Sync>;
type TestBody = UnsyncBoxBody<Bytes, TestError>;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct BodyProgress {
    bytes: usize,
    complete: bool,
}

fn fill_pattern(output: &mut [u8], offset: usize, seed: u8) {
    for (index, byte) in output.iter_mut().enumerate() {
        let absolute = offset + index;
        *byte = (absolute
            .wrapping_mul(31)
            .wrapping_add(usize::from(seed).wrapping_mul(17))
            ^ (absolute >> 8)) as u8;
    }
}

fn verify_pattern(bytes: &[u8], offset: usize, seed: u8) {
    for (index, actual) in bytes.iter().enumerate() {
        let absolute = offset + index;
        let expected = (absolute
            .wrapping_mul(31)
            .wrapping_add(usize::from(seed).wrapping_mul(17))
            ^ (absolute >> 8)) as u8;
        assert_eq!(*actual, expected, "payload mismatch at byte {}", absolute);
    }
}

fn full_body(bytes: Bytes) -> TestBody {
    Full::new(bytes)
        .map_err(|never: Infallible| match never {})
        .boxed_unsync()
}

fn pattern_body(total: usize, seed: u8, progress: Option<watch::Sender<BodyProgress>>) -> TestBody {
    let chunks =
        futures_util::stream::unfold((0usize, progress), move |(offset, progress)| async move {
            if offset >= total {
                if let Some(progress) = progress {
                    progress.send_replace(BodyProgress {
                        bytes: total,
                        complete: true,
                    });
                }
                return None;
            }
            let size = STREAM_CHUNK_BYTES.min(total - offset);
            let mut chunk = vec![0; size];
            fill_pattern(&mut chunk, offset, seed);
            let next_offset = offset + size;
            if let Some(progress) = &progress {
                progress.send_replace(BodyProgress {
                    bytes: next_offset,
                    complete: next_offset == total,
                });
            }
            Some((
                Ok::<_, Infallible>(Frame::data(Bytes::from(chunk))),
                (next_offset, progress),
            ))
        });
    StreamBody::new(chunks)
        .map_err(|never: Infallible| match never {})
        .boxed_unsync()
}

fn gated_pattern_body(
    total: usize,
    seed: u8,
    gate: oneshot::Receiver<()>,
    completed: oneshot::Sender<()>,
) -> TestBody {
    let chunks = futures_util::stream::unfold(
        (0usize, Some(gate), Some(completed)),
        move |(offset, mut gate, mut completed)| async move {
            if offset == STREAM_CHUNK_BYTES {
                if let Some(gate) = gate.take() {
                    let _ = gate.await;
                }
            }
            if offset >= total {
                if let Some(completed) = completed.take() {
                    let _ = completed.send(());
                }
                return None;
            }
            let size = STREAM_CHUNK_BYTES.min(total - offset);
            let mut chunk = vec![0; size];
            fill_pattern(&mut chunk, offset, seed);
            let next_offset = offset + size;
            if next_offset == total {
                if let Some(completed) = completed.take() {
                    let _ = completed.send(());
                }
            }
            Some((
                Ok::<_, Infallible>(Frame::data(Bytes::from(chunk))),
                (next_offset, gate, completed),
            ))
        },
    );
    StreamBody::new(chunks)
        .map_err(|never: Infallible| match never {})
        .boxed_unsync()
}

async fn verify_stream(body: &mut Incoming, seed: u8) -> usize {
    let mut received = 0;
    while let Some(frame) = body.frame().await {
        let frame = frame.unwrap();
        if let Ok(data) = frame.into_data() {
            verify_pattern(&data, received, seed);
            received += data.len();
        }
    }
    received
}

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

async fn start_gateway(
    upstream: SocketAddr,
    host: String,
) -> (
    SocketAddr,
    tokio::task::JoinHandle<()>,
    mpsc::Receiver<ForwardResult>,
) {
    let (gateway, agent) = platform_pair().await;
    let (events_tx, events_rx) = mpsc::channel(64);
    tokio::spawn(TcpForwarder::new(upstream).serve(agent, events_tx));
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let proxy = HttpGateway::new(host).unwrap();
    let task = tokio::spawn(async move { proxy.serve(listener, gateway).await.unwrap() });
    (address, task, events_rx)
}

async fn serve_upstream(listener: TcpListener) {
    loop {
        let (socket, _) = listener.accept().await.unwrap();
        tokio::spawn(async move {
            let service = service_fn(|request: Request<Incoming>| async move {
                let method = request.method().clone();
                let path = request.uri().path_and_query().unwrap().as_str().to_owned();
                let host = request
                    .headers()
                    .get("host")
                    .unwrap()
                    .to_str()
                    .unwrap()
                    .to_owned();
                let connection = request.headers().get("connection").cloned();
                let body = request.into_body().collect().await.unwrap().to_bytes();
                let (status, bytes) = if path.starts_with("/error") {
                    (
                        StatusCode::IM_A_TEAPOT,
                        Bytes::from_static(b"upstream says no"),
                    )
                } else if method == http::Method::POST {
                    (StatusCode::ACCEPTED, body)
                } else {
                    (StatusCode::CREATED, Bytes::from(format!("{path}|{host}")))
                };
                let mut response = hyper::Response::builder()
                    .status(status)
                    .header("x-upstream", "confirmed")
                    .header("connection", "x-response-hop, keep-alive")
                    .header("x-response-hop", "must-not-reach-client")
                    .body(Full::new(bytes))
                    .unwrap();
                if connection.is_some() {
                    response
                        .headers_mut()
                        .insert("x-connection-seen", "yes".parse().unwrap());
                }
                Ok::<_, std::convert::Infallible>(response)
            });
            let _ = hyper::server::conn::http1::Builder::new()
                .serve_connection(TokioIo::new(socket), service)
                .await;
        });
    }
}

async fn serve_gated_response(
    listener: TcpListener,
    gate: oneshot::Receiver<()>,
    completed: oneshot::Sender<()>,
) {
    let gate = std::sync::Arc::new(Mutex::new(Some(gate)));
    let completed = std::sync::Arc::new(Mutex::new(Some(completed)));
    loop {
        let (socket, _) = listener.accept().await.unwrap();
        let gate = gate.clone();
        let completed = completed.clone();
        tokio::spawn(async move {
            let service = service_fn(move |_request: Request<Incoming>| {
                let gate = gate.clone();
                let completed = completed.clone();
                async move {
                    let gate = gate.lock().await.take().expect("single gated request");
                    let completed = completed
                        .lock()
                        .await
                        .take()
                        .expect("single completion observer");
                    let body = gated_pattern_body(2 * 1024 * 1024, TEST_BODY_SEED, gate, completed);
                    Ok::<_, Infallible>(
                        hyper::Response::builder()
                            .status(StatusCode::OK)
                            .header("content-length", 2 * 1024 * 1024)
                            .body(body)
                            .unwrap(),
                    )
                }
            });
            let _ = hyper::server::conn::http1::Builder::new()
                .serve_connection(TokioIo::new(socket), service)
                .await;
        });
    }
}

async fn serve_upload_upstream(listener: TcpListener, first_chunk: oneshot::Sender<()>) {
    let first_chunk = std::sync::Arc::new(Mutex::new(Some(first_chunk)));
    loop {
        let (socket, _) = listener.accept().await.unwrap();
        let first_chunk = first_chunk.clone();
        tokio::spawn(async move {
            let service = service_fn(move |request: Request<Incoming>| {
                let first_chunk = first_chunk.clone();
                async move {
                    let mut body = request.into_body();
                    let mut received = 0usize;
                    while let Some(frame) = body.frame().await {
                        let frame = frame.unwrap();
                        if let Ok(data) = frame.into_data() {
                            verify_pattern(&data, received, TEST_BODY_SEED);
                            received += data.len();
                            if received >= STREAM_CHUNK_BYTES {
                                if let Some(first_chunk) = first_chunk.lock().await.take() {
                                    let _ = first_chunk.send(());
                                }
                            }
                        }
                    }
                    Ok::<_, Infallible>(
                        hyper::Response::builder()
                            .status(StatusCode::ACCEPTED)
                            .header("x-received-bytes", received)
                            .body(full_body(Bytes::from(format!("verified:{received}"))))
                            .unwrap(),
                    )
                }
            });
            let _ = hyper::server::conn::http1::Builder::new()
                .serve_connection(TokioIo::new(socket), service)
                .await;
        });
    }
}

async fn serve_progress_upstream(listener: TcpListener, progress: watch::Sender<BodyProgress>) {
    loop {
        let (socket, _) = listener.accept().await.unwrap();
        let progress = progress.clone();
        tokio::spawn(async move {
            let service = service_fn(move |request: Request<Incoming>| {
                let progress = progress.clone();
                async move {
                    let path = request.uri().path().to_owned();
                    if path == "/slow-response" || path == "/large-response" {
                        let body = pattern_body(
                            LARGE_RESPONSE_BYTES,
                            TEST_BODY_SEED,
                            (path == "/slow-response").then_some(progress),
                        );
                        return Ok::<_, Infallible>(
                            hyper::Response::builder()
                                .status(StatusCode::OK)
                                .header("content-length", LARGE_RESPONSE_BYTES)
                                .body(body)
                                .unwrap(),
                        );
                    }
                    let _ = request.into_body().collect().await;
                    Ok::<_, Infallible>(
                        hyper::Response::builder()
                            .status(StatusCode::OK)
                            .body(full_body(Bytes::from(path)))
                            .unwrap(),
                    )
                }
            });
            let _ = hyper::server::conn::http1::Builder::new()
                .serve_connection(TokioIo::new(socket), service)
                .await;
        });
    }
}

async fn call(
    address: SocketAddr,
    request: Request<Full<Bytes>>,
) -> (StatusCode, http::HeaderMap, Bytes) {
    let socket = TcpStream::connect(address).await.unwrap();
    let (mut sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(socket))
        .await
        .unwrap();
    let driver = tokio::spawn(async move { connection.await.unwrap() });
    let response = sender.send_request(request).await.unwrap();
    let (parts, body) = response.into_parts();
    let bytes = body.collect().await.unwrap().to_bytes();
    drop(sender);
    tokio::time::timeout(Duration::from_secs(2), driver)
        .await
        .unwrap()
        .unwrap();
    (parts.status, parts.headers, bytes)
}

async fn client_sender(
    address: SocketAddr,
) -> (
    hyper::client::conn::http1::SendRequest<Full<Bytes>>,
    tokio::task::JoinHandle<Result<(), hyper::Error>>,
) {
    let socket = TcpStream::connect(address).await.unwrap();
    let (sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(socket))
        .await
        .unwrap();
    (sender, tokio::spawn(connection))
}

async fn streaming_client_sender(
    address: SocketAddr,
) -> (
    hyper::client::conn::http1::SendRequest<TestBody>,
    tokio::task::JoinHandle<Result<(), hyper::Error>>,
) {
    let socket = TcpStream::connect(address).await.unwrap();
    let (sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(socket))
        .await
        .unwrap();
    (sender, tokio::spawn(connection))
}

fn request(method: http::Method, uri: &str, body: &'static [u8]) -> Request<Full<Bytes>> {
    Request::builder()
        .method(method)
        .uri(uri)
        .header("host", "client-controlled.invalid")
        .header("connection", "x-private-hop, keep-alive")
        .header("x-private-hop", "must-not-reach-upstream")
        .body(Full::new(Bytes::from_static(body)))
        .unwrap()
}

#[tokio::test]
async fn http_01_get_preserves_target_and_returns_permitted_response() {
    tokio::time::timeout(Duration::from_secs(10), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = upstream.local_addr().unwrap();
        tokio::spawn(serve_upstream(upstream));
        let (gateway, _task, _events) = start_gateway(address, format!("{address}")).await;
        let (status, headers, body) = call(
            gateway,
            request(http::Method::GET, "/camera/live?q=one", b""),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(headers["x-upstream"], "confirmed");
        assert!(!headers.contains_key("connection"));
        assert!(!headers.contains_key("x-response-hop"));
        assert!(!headers.contains_key("x-connection-seen"));
        assert_eq!(body, format!("/camera/live?q=one|{address}"));
    })
    .await
    .expect("HTTP-01 timed out");
}

#[tokio::test]
async fn http_02_post_streams_exact_binary_body() {
    tokio::time::timeout(Duration::from_secs(10), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = upstream.local_addr().unwrap();
        tokio::spawn(serve_upstream(upstream));
        let (gateway, _task, _events) = start_gateway(address, format!("{address}")).await;
        let payload: &'static [u8] = b"binary\0request\xffbody";
        let (status, _, body) = call(
            gateway,
            request(http::Method::POST, "/recordings?raw=true", payload),
        )
        .await;
        assert_eq!(status, StatusCode::ACCEPTED);
        assert_eq!(body.as_ref(), payload);
    })
    .await
    .expect("HTTP-02 timed out");
}

#[tokio::test]
async fn http_03_ten_requests_share_one_yamux_session_without_mixing() {
    tokio::time::timeout(Duration::from_secs(12), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = upstream.local_addr().unwrap();
        tokio::spawn(serve_upstream(upstream));
        let (gateway, _task, _events) = start_gateway(address, format!("{address}")).await;
        let mut requests = futures_util::stream::FuturesUnordered::new();
        for id in 0..10 {
            requests.push(async move {
                let path = format!("/concurrent/{id}?token={id}");
                let request = Request::builder()
                    .method("GET")
                    .uri(&path)
                    .body(Full::new(Bytes::new()))
                    .unwrap();
                let (status, _, body) = call(gateway, request).await;
                assert_eq!(status, StatusCode::CREATED);
                assert_eq!(body, format!("{path}|{address}"));
            });
        }
        use futures_util::StreamExt;
        while requests.next().await.is_some() {}
    })
    .await
    .expect("HTTP-03 timed out");
}

#[tokio::test]
async fn http_04_http_errors_forward_and_unavailable_upstream_maps_to_502() {
    tokio::time::timeout(Duration::from_secs(12), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = upstream.local_addr().unwrap();
        tokio::spawn(serve_upstream(upstream));
        let (gateway, _task, _events) = start_gateway(address, format!("{address}")).await;
        let (status, _, body) = call(gateway, request(http::Method::GET, "/error", b"")).await;
        assert_eq!(status, StatusCode::IM_A_TEAPOT);
        assert_eq!(body, "upstream says no");

        let unavailable = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let dead_address = unavailable.local_addr().unwrap();
        drop(unavailable);
        let (failed_gateway, _failed_task, _failed_events) =
            start_gateway(dead_address, format!("{dead_address}")).await;
        let (status, _, body) =
            call(failed_gateway, request(http::Method::GET, "/failure", b"")).await;
        assert_eq!(status, StatusCode::BAD_GATEWAY);
        assert_eq!(body, "upstream connection failed\n");

        let (status, _, body) =
            call(gateway, request(http::Method::GET, "/after-failure", b"")).await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(body, format!("/after-failure|{address}"));
    })
    .await
    .expect("HTTP-04 timed out");
}

#[tokio::test]
async fn http_05_large_response_streams_incrementally_with_exact_integrity() {
    let _large_test = LARGE_STREAM_TEST_LOCK.lock().await;
    tokio::time::timeout(Duration::from_secs(90), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (progress_tx, _) = watch::channel(BodyProgress::default());
        tokio::spawn(serve_progress_upstream(upstream, progress_tx));
        let (gateway, _task, _events) =
            start_gateway(upstream_address, format!("{upstream_address}")).await;
        let (mut sender, driver) = client_sender(gateway).await;
        let response = sender
            .send_request(request(http::Method::GET, "/large-response", b""))
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(
            response.headers()["content-length"],
            LARGE_RESPONSE_BYTES.to_string()
        );
        let (_, mut body) = response.into_parts();
        let received = verify_stream(&mut body, TEST_BODY_SEED).await;
        assert_eq!(received, LARGE_RESPONSE_BYTES);
        eprintln!("HTTP-05 incrementally verified {received} response bytes");
        drop(sender);
        tokio::time::timeout(Duration::from_secs(3), driver)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    })
    .await
    .expect("HTTP-05 timed out");
}

#[tokio::test]
async fn http_06_initial_response_chunk_arrives_before_upstream_finishes() {
    tokio::time::timeout(Duration::from_secs(20), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (release_tx, release_rx) = oneshot::channel();
        let (completed_tx, mut completed_rx) = oneshot::channel();
        tokio::spawn(serve_gated_response(upstream, release_rx, completed_tx));
        let (gateway, _task, _events) =
            start_gateway(upstream_address, format!("{upstream_address}")).await;
        let (mut sender, driver) = client_sender(gateway).await;
        let response = sender
            .send_request(request(http::Method::GET, "/gated-response", b""))
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let (_, mut body) = response.into_parts();
        let mut first = Vec::with_capacity(STREAM_CHUNK_BYTES);
        while first.len() < STREAM_CHUNK_BYTES {
            let frame = body.frame().await.unwrap().unwrap().into_data().unwrap();
            verify_pattern(&frame, first.len(), TEST_BODY_SEED);
            first.extend_from_slice(&frame);
        }
        assert_eq!(first.len(), STREAM_CHUNK_BYTES);
        assert!(
            matches!(
                completed_rx.try_recv(),
                Err(oneshot::error::TryRecvError::Empty)
            ),
            "upstream completed before the client released the body gate"
        );

        release_tx.send(()).unwrap();
        let mut received = first.len();
        while let Some(frame) = body.frame().await {
            let data = frame.unwrap().into_data().unwrap();
            verify_pattern(&data, received, TEST_BODY_SEED);
            received += data.len();
        }
        assert_eq!(received, 2 * 1024 * 1024);
        eprintln!("HTTP-06 received {received} bytes after the initial chunk gate was released");
        tokio::time::timeout(Duration::from_secs(2), &mut completed_rx)
            .await
            .unwrap()
            .unwrap();
        drop(sender);
        tokio::time::timeout(Duration::from_secs(3), driver)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    })
    .await
    .expect("HTTP-06 timed out");
}

#[tokio::test]
async fn http_07_large_request_streams_before_generation_completes() {
    tokio::time::timeout(Duration::from_secs(60), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (first_chunk_tx, first_chunk_rx) = oneshot::channel();
        tokio::spawn(serve_upload_upstream(upstream, first_chunk_tx));
        let (gateway, _task, _events) =
            start_gateway(upstream_address, format!("{upstream_address}")).await;
        let (mut sender, driver) = streaming_client_sender(gateway).await;
        let (release_tx, release_rx) = oneshot::channel();
        let (generated_tx, mut generated_rx) = oneshot::channel();
        let body = gated_pattern_body(
            LARGE_REQUEST_BYTES,
            TEST_BODY_SEED,
            release_rx,
            generated_tx,
        );
        let request = Request::builder()
            .method(http::Method::POST)
            .uri("/large-upload")
            .header("content-length", LARGE_REQUEST_BYTES)
            .body(body)
            .unwrap();
        let send = tokio::spawn(async move { sender.send_request(request).await });

        tokio::time::timeout(Duration::from_secs(10), first_chunk_rx)
            .await
            .expect("upstream did not receive the first request chunk")
            .unwrap();
        assert!(
            matches!(
                generated_rx.try_recv(),
                Err(oneshot::error::TryRecvError::Empty)
            ),
            "request producer completed before it was released"
        );
        release_tx.send(()).unwrap();

        let response = tokio::time::timeout(Duration::from_secs(45), send)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        assert_eq!(response.status(), StatusCode::ACCEPTED);
        assert_eq!(
            response.headers()["x-received-bytes"],
            LARGE_REQUEST_BYTES.to_string()
        );
        assert_eq!(
            response.into_body().collect().await.unwrap().to_bytes(),
            format!("verified:{LARGE_REQUEST_BYTES}")
        );
        eprintln!("HTTP-07 upstream incrementally verified {LARGE_REQUEST_BYTES} request bytes");
        tokio::time::timeout(Duration::from_secs(2), &mut generated_rx)
            .await
            .unwrap()
            .unwrap();
        tokio::time::timeout(Duration::from_secs(3), driver)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    })
    .await
    .expect("HTTP-07 timed out");
}

#[tokio::test]
async fn http_08_slow_http_reader_does_not_block_other_requests() {
    let _large_test = LARGE_STREAM_TEST_LOCK.lock().await;
    tokio::time::timeout(Duration::from_secs(120), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (progress_tx, mut progress_rx) = watch::channel(BodyProgress::default());
        tokio::spawn(serve_progress_upstream(upstream, progress_tx));
        let (gateway, _task, _events) =
            start_gateway(upstream_address, format!("{upstream_address}")).await;
        let (mut slow_sender, slow_driver) = client_sender(gateway).await;
        let slow_response = slow_sender
            .send_request(request(http::Method::GET, "/slow-response", b""))
            .await
            .unwrap();
        assert_eq!(slow_response.status(), StatusCode::OK);
        let (_, mut slow_body) = slow_response.into_parts();

        tokio::time::timeout(Duration::from_secs(20), async {
            loop {
                let progress = *progress_rx.borrow_and_update();
                if progress.bytes >= STREAM_CHUNK_BYTES * 8 {
                    break;
                }
                progress_rx.changed().await.unwrap();
            }
        })
        .await
        .expect("slow response producer did not start");
        let stalled_at = *progress_rx.borrow_and_update();
        assert!(stalled_at.bytes >= STREAM_CHUNK_BYTES * 8);
        assert!(stalled_at.bytes < LARGE_RESPONSE_BYTES);
        assert!(!stalled_at.complete);

        let stall_deadline = tokio::time::Instant::now() + Duration::from_secs(20);
        loop {
            match tokio::time::timeout(Duration::from_millis(250), progress_rx.changed()).await {
                Err(_) => break,
                Ok(Err(_)) => panic!("upstream progress observer closed unexpectedly"),
                Ok(Ok(())) => {
                    let progress = *progress_rx.borrow_and_update();
                    assert!(
                        !progress.complete,
                        "upstream generated the complete response despite the client not reading"
                    );
                    assert!(
                        tokio::time::Instant::now() < stall_deadline,
                        "response producer did not reach backpressure within the bounded interval"
                    );
                }
            }
        }
        let confirmed_stall = *progress_rx.borrow_and_update();
        eprintln!(
            "HTTP-08 upstream body producer stalled after {} of {} bytes",
            confirmed_stall.bytes, LARGE_RESPONSE_BYTES
        );
        let mut controls = futures_util::stream::FuturesUnordered::new();
        for id in 0..10 {
            controls.push(async move {
                let path = format!("/control/{id}");
                let (status, _, body) = call(
                    gateway,
                    Request::builder()
                        .method(http::Method::GET)
                        .uri(&path)
                        .body(Full::new(Bytes::new()))
                        .unwrap(),
                )
                .await;
                assert_eq!(status, StatusCode::OK);
                assert_eq!(body, path);
            });
        }
        use futures_util::StreamExt;
        while controls.next().await.is_some() {}
        let after_controls = *progress_rx.borrow_and_update();
        assert_eq!(
            after_controls, confirmed_stall,
            "slow response advanced while the ten independent requests completed"
        );

        let received = verify_stream(&mut slow_body, TEST_BODY_SEED).await;
        assert_eq!(received, LARGE_RESPONSE_BYTES);
        tokio::time::timeout(Duration::from_secs(5), async {
            while !progress_rx.borrow().complete {
                progress_rx.changed().await.unwrap();
            }
        })
        .await
        .expect("upstream response producer did not resume after client reads restarted");
        assert_eq!(progress_rx.borrow().bytes, LARGE_RESPONSE_BYTES);
        drop(slow_sender);
        tokio::time::timeout(Duration::from_secs(3), slow_driver)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
    })
    .await
    .expect("HTTP-08 timed out");
}
