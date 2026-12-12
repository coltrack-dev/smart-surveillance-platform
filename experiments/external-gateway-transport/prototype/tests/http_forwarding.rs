mod common;

use bytes::Bytes;
use common::abortable_tcp_proxy::AbortableTcpProxy;
use external_gateway_transport_prototype::{
    active_tunnel_registry::{ActiveTunnelHandle, ActiveTunnelRegistry},
    authenticated_registration::{
        register_agent_connection, register_gateway_connection, AuthorizedGatewayYamuxSession,
    },
    forwarding::{ForwardResult, ForwarderObserver, TcpForwarder},
    http_gateway::{HttpGateway, HttpTaskObserver, PROTOTYPE_INSTALLATION_SELECTOR_HEADER},
    installation_registry::{InstallationRegistry, InstallationRegistryEntryConfig},
    tls::{agent_client_config, trusted_roots, AgentMtlsAcceptor},
    ws_stream::{websocket_config, WsByteStream, WsTaskObserver, DEFAULT_BUFFER_CAPACITY},
    yamux_session::{YamuxSession, YamuxSessionObserver, MAX_CONCURRENT_STREAMS},
};
use futures_util::StreamExt;
use http::{Request, StatusCode};
use http_body_util::{combinators::UnsyncBoxBody, BodyExt, Full, StreamBody};
use hyper::{
    body::{Frame, Incoming},
    service::service_fn,
};
use hyper_util::rt::TokioIo;
use rcgen::{
    BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use rustls::pki_types::CertificateDer;
use std::{
    collections::HashMap,
    convert::Infallible,
    error::Error,
    net::SocketAddr,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    },
    time::Duration,
};
use tokio::{
    net::{TcpListener, TcpStream},
    sync::{mpsc, oneshot, watch, Mutex},
};
use tokio_tungstenite::{accept_async_with_config, connect_async_with_config};
use uuid::Uuid;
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

async fn read_verified_prefix(body: &mut Incoming, min_bytes: usize, seed: u8) -> usize {
    let mut received = 0;
    while received < min_bytes {
        let frame = body
            .frame()
            .await
            .expect("body ended before prefix")
            .unwrap();
        let data = frame.into_data().expect("expected data frame");
        verify_pattern(&data, received, seed);
        received += data.len();
    }
    received
}

async fn drain_after_tunnel_failure(
    body: &mut Incoming,
    mut received: usize,
    seed: u8,
) -> (usize, bool) {
    let mut body_error = false;
    while let Some(frame) = body.frame().await {
        match frame {
            Ok(frame) => {
                if let Ok(data) = frame.into_data() {
                    verify_pattern(&data, received, seed);
                    received += data.len();
                }
            }
            Err(_) => {
                body_error = true;
                break;
            }
        }
    }
    (received, body_error)
}

async fn platform_pair_observed() -> (YamuxSession, YamuxSession, WsTaskObserver, WsTaskObserver) {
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
    let gateway_ws = WsByteStream::new(socket, DEFAULT_BUFFER_CAPACITY);
    let agent_ws = accept.await.unwrap();
    let gateway_pumps = gateway_ws.task_observer();
    let agent_pumps = agent_ws.task_observer();
    (
        YamuxSession::new(gateway_ws, Mode::Client),
        YamuxSession::new(agent_ws, Mode::Server),
        gateway_pumps,
        agent_pumps,
    )
}

async fn platform_pair() -> (YamuxSession, YamuxSession) {
    let (gateway, agent, _, _) = platform_pair_observed().await;
    (gateway, agent)
}

async fn platform_pair_through_proxy() -> (
    YamuxSession,
    YamuxSession,
    AbortableTcpProxy,
    WsTaskObserver,
    WsTaskObserver,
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
    let gateway_ws = WsByteStream::new(socket, DEFAULT_BUFFER_CAPACITY);
    let agent_ws = server.await.unwrap();
    let agent_pumps = agent_ws.task_observer();
    let gateway_pumps = gateway_ws.task_observer();
    (
        YamuxSession::new(agent_ws, Mode::Server),
        YamuxSession::new(gateway_ws, Mode::Client),
        proxy,
        agent_pumps,
        gateway_pumps,
    )
}

struct StartedGateway {
    address: SocketAddr,
    events: mpsc::Receiver<ForwardResult>,
    http_tasks: HttpTaskObserver,
    forwarder_tasks: ForwarderObserver,
    forwarder_task: tokio::task::JoinHandle<()>,
    gateway_task: tokio::task::JoinHandle<()>,
    session_observers: Option<(YamuxSessionObserver, YamuxSessionObserver)>,
    tunnel_proxy: Option<AbortableTcpProxy>,
    ws_pumps: Option<(WsTaskObserver, WsTaskObserver)>,
}

impl StartedGateway {
    async fn stop_after_requests(&mut self) {
        self.gateway_task.abort();
        let gateway_result = tokio::time::timeout(Duration::from_secs(2), &mut self.gateway_task)
            .await
            .expect("HTTP Gateway task did not stop")
            .expect_err("HTTP Gateway listener unexpectedly returned normally");
        assert!(gateway_result.is_cancelled());

        if let Some((agent, gateway)) = &mut self.session_observers {
            tokio::time::timeout(Duration::from_secs(2), gateway.wait_terminated())
                .await
                .expect("Gateway Yamux driver did not terminate");
            tokio::time::timeout(Duration::from_secs(2), agent.wait_terminated())
                .await
                .expect("Agent Yamux driver did not terminate");
        }
        if let Some((agent, gateway)) = &mut self.ws_pumps {
            tokio::time::timeout(Duration::from_secs(2), agent.clone().wait_terminated())
                .await
                .expect("Agent WebSocket pumps did not terminate");
            tokio::time::timeout(Duration::from_secs(2), gateway.clone().wait_terminated())
                .await
                .expect("Gateway WebSocket pumps did not terminate");
        }
        tokio::time::timeout(Duration::from_secs(2), self.forwarder_tasks.wait_stopped())
            .await
            .expect("TcpForwarder serve loop did not stop after session closure");
        tokio::time::timeout(Duration::from_secs(2), &mut self.forwarder_task)
            .await
            .expect("TcpForwarder task did not terminate")
            .expect("TcpForwarder task panicked");
    }
}

async fn run_gateway_sessions(
    upstream: SocketAddr,
    host: String,
    event_capacity: usize,
    agent: YamuxSession,
    gateway: YamuxSession,
    tunnel_proxy: Option<AbortableTcpProxy>,
    ws_pumps: Option<(WsTaskObserver, WsTaskObserver)>,
    session_observers: Option<(YamuxSessionObserver, YamuxSessionObserver)>,
) -> StartedGateway {
    let session_observers =
        session_observers.unwrap_or_else(|| (agent.observer(), gateway.observer()));
    let forwarder = TcpForwarder::new(upstream);
    let forwarder_tasks = forwarder.observer();
    let (events_tx, events) = mpsc::channel(event_capacity);
    let forwarder_task = tokio::spawn(forwarder.serve(agent, events_tx));
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let proxy = HttpGateway::new(host).unwrap();
    let http_tasks = proxy.task_observer();
    let gateway_task = tokio::spawn(async move { proxy.serve(listener, gateway).await.unwrap() });
    StartedGateway {
        address,
        events,
        http_tasks,
        forwarder_tasks,
        forwarder_task,
        gateway_task,
        tunnel_proxy,
        ws_pumps,
        session_observers: Some(session_observers),
    }
}

async fn start_gateway_with_lifecycle(
    upstream: SocketAddr,
    host: String,
    event_capacity: usize,
) -> StartedGateway {
    let (gateway, agent, gateway_pumps, agent_pumps) = platform_pair_observed().await;
    run_gateway_sessions(
        upstream,
        host,
        event_capacity,
        agent,
        gateway,
        None,
        Some((agent_pumps, gateway_pumps)),
        None,
    )
    .await
}

async fn start_gateway_with_tunnel_proxy(
    upstream: SocketAddr,
    host: String,
    event_capacity: usize,
) -> StartedGateway {
    let (agent, gateway, proxy, agent_pumps, gateway_pumps) = platform_pair_through_proxy().await;
    let session_observers = (agent.observer(), gateway.observer());
    run_gateway_sessions(
        upstream,
        host,
        event_capacity,
        agent,
        gateway,
        Some(proxy),
        Some((agent_pumps, gateway_pumps)),
        Some(session_observers),
    )
    .await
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

async fn authenticated_route_sessions(
    installations: &[Uuid],
) -> Vec<(
    AuthorizedGatewayYamuxSession,
    YamuxSession,
    AbortableTcpProxy,
)> {
    let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
    ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    ca_params.key_usages = vec![
        KeyUsagePurpose::DigitalSignature,
        KeyUsagePurpose::KeyCertSign,
    ];
    let ca_key = KeyPair::generate().unwrap();
    let ca = ca_params.self_signed(&ca_key).unwrap();
    let issuer = Issuer::new(ca_params, ca_key);

    let mut gateway_params = CertificateParams::new(vec!["localhost".into()]).unwrap();
    gateway_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    gateway_params
        .extended_key_usages
        .push(ExtendedKeyUsagePurpose::ServerAuth);
    let gateway_key = KeyPair::generate().unwrap();
    let gateway_cert = gateway_params.signed_by(&gateway_key, &issuer).unwrap();

    let mut agent_material = Vec::new();
    let mut entries = Vec::new();
    for (index, installation) in installations.into_iter().enumerate() {
        let mut agent_params =
            CertificateParams::new(vec![format!("agent-route-{index}")]).unwrap();
        agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        agent_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let agent_key = KeyPair::generate().unwrap();
        let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
        let fingerprint =
            external_gateway_transport_prototype::certificate_identity::CertificateFingerprint::from_der(
                agent_cert.der().as_ref(),
            );
        let tenant = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa + index as u128);
        entries.push(InstallationRegistryEntryConfig::new(
            installation.to_string(),
            vec![tenant.to_string()],
            true,
            vec![fingerprint.to_hex()],
        ));
        agent_material.push((agent_cert, agent_key));
    }
    let authorization = InstallationRegistry::new(entries).unwrap();
    let ca_der: CertificateDer<'static> = ca.der().clone();
    let acceptor = AgentMtlsAcceptor::new(
        vec![gateway_cert.der().clone(), ca_der.clone()],
        gateway_key.into(),
        trusted_roots([ca_der.clone()]).unwrap(),
    )
    .unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let expected_sessions = installations.len();
    let gateway_task = tokio::spawn(async move {
        let mut sessions = Vec::new();
        for _ in 0..expected_sessions {
            let (tcp, _) = listener.accept().await.unwrap();
            sessions.push(
                register_gateway_connection(tcp, &acceptor, &authorization)
                    .await
                    .unwrap()
                    .into_authorized_yamux_session(),
            );
        }
        sessions
    });

    let mut agents = Vec::new();
    let mut proxies = Vec::new();
    for (index, ((agent_cert, agent_key), installation)) in agent_material
        .into_iter()
        .zip(installations.iter().copied())
        .enumerate()
    {
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der.clone()]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );
        let (proxy_address, proxy) = AbortableTcpProxy::start(address).await;
        let websocket = register_agent_connection(
            TcpStream::connect(proxy_address).await.unwrap(),
            &connector,
            "localhost",
            &format!("wss://localhost/route-{index}"),
            installation,
        )
        .await
        .unwrap();
        agents.push(YamuxSession::new(
            WsByteStream::new(websocket, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        ));
        proxies.push(proxy);
    }
    let gateways = gateway_task.await.unwrap();
    gateways
        .into_iter()
        .zip(agents)
        .zip(proxies)
        .map(|((gateway, agent), proxy)| (gateway, agent, proxy))
        .collect()
}

async fn serve_routing_upstream(
    listener: TcpListener,
    label: &'static str,
    hits: Arc<AtomicUsize>,
    stream_state: HashMap<String, (oneshot::Receiver<()>, oneshot::Sender<()>)>,
    upload_first_chunk: Option<oneshot::Sender<()>>,
) {
    let stream_state = Arc::new(Mutex::new(stream_state));
    let upload_first_chunk = Arc::new(Mutex::new(upload_first_chunk));
    loop {
        let (socket, _) = listener.accept().await.unwrap();
        let hits = hits.clone();
        let stream_state = stream_state.clone();
        let upload_first_chunk = upload_first_chunk.clone();
        tokio::spawn(async move {
            let service = service_fn(move |request: Request<Incoming>| {
                let hits = hits.clone();
                let stream_state = stream_state.clone();
                let upload_first_chunk = upload_first_chunk.clone();
                async move {
                    hits.fetch_add(1, Ordering::SeqCst);
                    let path = request.uri().path().to_owned();
                    let selector_was_forwarded = request
                        .headers()
                        .contains_key(PROTOTYPE_INSTALLATION_SELECTOR_HEADER);
                    if path == "/upload" {
                        let mut body = request.into_body();
                        let mut received = 0usize;
                        while let Some(frame) = body.frame().await {
                            let frame = frame.unwrap();
                            if let Ok(data) = frame.into_data() {
                                verify_pattern(&data, received, TEST_BODY_SEED);
                                received += data.len();
                                if received >= STREAM_CHUNK_BYTES {
                                    if let Some(signal) = upload_first_chunk.lock().await.take() {
                                        let _ = signal.send(());
                                    }
                                }
                            }
                        }
                        return Ok::<_, Infallible>(
                            hyper::Response::builder()
                                .status(StatusCode::ACCEPTED)
                                .header("x-received-bytes", received)
                                .body(full_body(Bytes::from(format!("verified:{received}"))))
                                .unwrap(),
                        );
                    }
                    let _ = request.into_body().collect().await;
                    if path.starts_with("/stream") {
                        let (gate, completed) = stream_state
                            .lock()
                            .await
                            .remove(&path)
                            .expect("the routed streaming request is expected once");
                        let body =
                            gated_pattern_body(2 * 1024 * 1024, TEST_BODY_SEED, gate, completed);
                        return Ok::<_, Infallible>(
                            hyper::Response::builder()
                                .status(StatusCode::OK)
                                .header("content-length", 2 * 1024 * 1024)
                                .header("x-selector-forwarded", selector_was_forwarded.to_string())
                                .body(body)
                                .unwrap(),
                        );
                    }
                    Ok::<_, Infallible>(
                        hyper::Response::builder()
                            .status(StatusCode::CREATED)
                            .header("x-selector-forwarded", selector_was_forwarded.to_string())
                            .body(full_body(Bytes::from(format!("{label}:{path}"))))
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

async fn serve_cancel_upload_upstream(
    listener: TcpListener,
    first_chunk: oneshot::Sender<()>,
    body_ended: oneshot::Sender<()>,
) {
    let first_chunk = std::sync::Arc::new(Mutex::new(Some(first_chunk)));
    let body_ended = std::sync::Arc::new(Mutex::new(Some(body_ended)));
    loop {
        let (socket, _) = listener.accept().await.unwrap();
        let first_chunk = first_chunk.clone();
        let body_ended = body_ended.clone();
        tokio::spawn(async move {
            let service = service_fn(move |request: Request<Incoming>| {
                let first_chunk = first_chunk.clone();
                let body_ended = body_ended.clone();
                async move {
                    if request.uri().path() == "/cancel-upload" {
                        let mut body = request.into_body();
                        let mut received = 0usize;
                        while let Some(frame) = body.frame().await {
                            match frame {
                                Ok(frame) => {
                                    if let Ok(data) = frame.into_data() {
                                        verify_pattern(&data, received, TEST_BODY_SEED);
                                        received += data.len();
                                        if received >= STREAM_CHUNK_BYTES {
                                            if let Some(signal) = first_chunk.lock().await.take() {
                                                let _ = signal.send(());
                                            }
                                        }
                                    }
                                }
                                Err(_) => break,
                            }
                        }
                        if let Some(signal) = body_ended.lock().await.take() {
                            let _ = signal.send(());
                        }
                        return Ok::<_, Infallible>(
                            hyper::Response::builder()
                                .status(StatusCode::BAD_REQUEST)
                                .body(full_body(Bytes::from_static(b"upload interrupted")))
                                .unwrap(),
                        );
                    }
                    let path = request.uri().path().to_owned();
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

async fn serve_partial_http_upstream(
    listener: TcpListener,
    initial_written: oneshot::Sender<()>,
    close_after_initial: oneshot::Receiver<()>,
) {
    let initial_written = std::sync::Arc::new(Mutex::new(Some(initial_written)));
    let close_after_initial = std::sync::Arc::new(Mutex::new(Some(close_after_initial)));
    loop {
        let (mut socket, _) = listener.accept().await.unwrap();
        let initial_written = initial_written.clone();
        let close_after_initial = close_after_initial.clone();
        tokio::spawn(async move {
            use tokio::io::{AsyncReadExt, AsyncWriteExt};
            let mut request_head = Vec::with_capacity(1024);
            let mut byte = [0u8; 1];
            while request_head.len() < 8192 && !request_head.ends_with(b"\r\n\r\n") {
                if socket.read_exact(&mut byte).await.is_err() {
                    return;
                }
                request_head.push(byte[0]);
            }
            let request_line = String::from_utf8_lossy(&request_head);
            let target = request_line
                .split_whitespace()
                .nth(1)
                .unwrap_or("/")
                .to_owned();
            if target == "/truncated" {
                let mut initial = vec![0; STREAM_CHUNK_BYTES];
                fill_pattern(&mut initial, 0, TEST_BODY_SEED);
                let header = format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    1024 * 1024
                );
                if socket.write_all(header.as_bytes()).await.is_err()
                    || socket.write_all(&initial).await.is_err()
                {
                    return;
                }
                if let Some(signal) = initial_written.lock().await.take() {
                    let _ = signal.send(());
                }
                if let Some(wait) = close_after_initial.lock().await.take() {
                    let _ = wait.await;
                }
                drop(socket);
                return;
            }
            let body = target.as_bytes();
            let header = format!(
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                body.len()
            );
            let _ = socket.write_all(header.as_bytes()).await;
            let _ = socket.write_all(body).await;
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

fn routed_request(uri: &str, installation: Option<&str>) -> Request<Full<Bytes>> {
    let mut request = request(http::Method::GET, uri, b"");
    if let Some(installation) = installation {
        request.headers_mut().insert(
            PROTOTYPE_INSTALLATION_SELECTOR_HEADER,
            installation.parse().unwrap(),
        );
    }
    request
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
async fn http_13_normalizes_framing_and_rejects_unsupported_targets() {
    tokio::time::timeout(Duration::from_secs(15), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let upstream_hits = Arc::new(AtomicUsize::new(0));
        let forwarded_framing = Arc::new(Mutex::new(Vec::new()));
        let observed_hits = upstream_hits.clone();
        let observed_framing = forwarded_framing.clone();
        let upstream_task = tokio::spawn(async move {
            loop {
                let (socket, _) = upstream.accept().await.unwrap();
                let hits = observed_hits.clone();
                let framing = observed_framing.clone();
                tokio::spawn(async move {
                    hits.fetch_add(1, Ordering::SeqCst);
                    let service = service_fn(move |request: Request<Incoming>| {
                        let framing = framing.clone();
                        async move {
                        let headers = request.headers().clone();
                        let body = request.into_body().collect().await.unwrap().to_bytes();
                        framing.lock().await.push((
                            headers.contains_key(http::header::CONTENT_LENGTH),
                            headers
                                .get(http::header::TRANSFER_ENCODING)
                                .and_then(|value| value.to_str().ok())
                                .map(str::to_owned),
                            body,
                        ));
                        Ok::<_, Infallible>(hyper::Response::new(full_body(Bytes::from_static(
                            b"upstream-ok",
                        ))))
                        }
                    });
                    let _ = hyper::server::conn::http1::Builder::new()
                        .serve_connection(TokioIo::new(socket), service)
                        .await;
                });
            }
        });
        let (gateway, _task, _events) =
            start_gateway(upstream_address, format!("{upstream_address}")).await;

        let connect = Request::builder()
            .method(http::Method::CONNECT)
            .uri("example.invalid:443")
            .body(Full::new(Bytes::new()))
            .unwrap();
        let (status, _, body) = call(gateway, connect).await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert_eq!(body, "unsupported request form\n");

        let absolute = Request::builder()
            .method(http::Method::GET)
            .uri("http://169.254.169.254/latest/meta-data")
            .body(Full::new(Bytes::new()))
            .unwrap();
        let (status, _, body) = call(gateway, absolute).await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert_eq!(body, "unsupported request form\n");

        let upgrade = Request::builder()
            .method(http::Method::GET)
            .uri("/upgrade")
            .header("connection", "upgrade")
            .header("upgrade", "websocket")
            .body(Full::new(Bytes::new()))
            .unwrap();
        let (status, _, body) = call(gateway, upgrade).await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert_eq!(body, "unsupported request form\n");
        assert_eq!(upstream_hits.load(Ordering::SeqCst), 0);

        // Hyper parses the conflicting wire headers, then the forwarding
        // client re-encodes the decoded body using one framing mode.
        let mut socket = TcpStream::connect(gateway).await.unwrap();
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        socket
            .write_all(
                b"POST /smuggled HTTP/1.1\r\nHost: client.invalid\r\nContent-Length: 4\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n",
            )
            .await
            .unwrap();
        let mut response = Vec::new();
        tokio::time::timeout(Duration::from_secs(3), socket.read_to_end(&mut response))
            .await
            .expect("ambiguous framing response timed out")
            .unwrap();
        let response_head = String::from_utf8_lossy(&response);
        assert!(response_head.starts_with("HTTP/1.1 200"), "{response_head}");
        assert_eq!(upstream_hits.load(Ordering::SeqCst), 1);
        let observed = forwarded_framing.lock().await;
        assert!(!observed[0].0, "Content-Length must not accompany re-encoded chunking");
        assert_eq!(observed[0].1.as_deref(), Some("chunked"));
        assert!(observed[0].2.is_empty());
        drop(observed);

        let mut conflicting_lengths = TcpStream::connect(gateway).await.unwrap();
        conflicting_lengths
            .write_all(
                b"POST /conflicting-lengths HTTP/1.1\r\nHost: client.invalid\r\nContent-Length: 0\r\nContent-Length: 1\r\nConnection: close\r\n\r\nx",
            )
            .await
            .unwrap();
        let mut response = Vec::new();
        tokio::time::timeout(
            Duration::from_secs(3),
            conflicting_lengths.read_to_end(&mut response),
        )
        .await
        .expect("conflicting Content-Length response timed out")
        .unwrap();
        let response_head = String::from_utf8_lossy(&response);
        assert!(response_head.starts_with("HTTP/1.1 400"), "{response_head}");
        assert_eq!(upstream_hits.load(Ordering::SeqCst), 1);

        let (status, _, body) = call(
            gateway,
            request(http::Method::GET, "/after-negative-requests", b""),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(body, "upstream-ok");
        assert_eq!(upstream_hits.load(Ordering::SeqCst), 2);
        upstream_task.abort();
    })
    .await
    .expect("HTTP security negative test timed out");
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

#[tokio::test]
async fn http_09_client_cancellation_releases_stream_and_preserves_other_requests() {
    tokio::time::timeout(Duration::from_secs(30), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (progress_tx, _) = watch::channel(BodyProgress::default());
        tokio::spawn(serve_progress_upstream(upstream, progress_tx));
        // A one-slot event queue is deliberately left unread. Forwarder event
        // reporting must not stop stream cleanup or admission of later requests.
        let mut service =
            start_gateway_with_lifecycle(upstream_address, format!("{upstream_address}"), 1).await;

        let (mut sender, driver) = client_sender(service.address).await;
        let response = sender
            .send_request(request(http::Method::GET, "/slow-response", b""))
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let (_, mut body) = response.into_parts();
        let prefix = read_verified_prefix(&mut body, STREAM_CHUNK_BYTES, TEST_BODY_SEED).await;
        let task_state = tokio::time::timeout(
            Duration::from_secs(3),
            service.http_tasks.wait_for_upstream_http_tasks(1),
        )
        .await
        .expect("upstream HTTP driver was not observed");
        assert_eq!(task_state.yamux_streams, 1);
        let forwarding = tokio::time::timeout(
            Duration::from_secs(3),
            service.forwarder_tasks.wait_for_active(1),
        )
        .await
        .expect("Agent forwarding task was not observed");
        assert_eq!(forwarding.active_stream_tasks, 1);

        driver.abort();
        assert!(driver.await.unwrap_err().is_cancelled());
        drop(body);
        drop(sender);
        tokio::time::timeout(Duration::from_secs(5), service.http_tasks.wait_quiescent())
            .await
            .expect("Gateway or upstream Hyper task survived client cancellation");
        tokio::time::timeout(Duration::from_secs(5), service.forwarder_tasks.wait_idle())
            .await
            .expect("Agent forwarding task survived client cancellation");
        tokio::time::timeout(
            Duration::from_secs(3),
            service.forwarder_tasks.wait_for_reported_completions(1),
        )
        .await
        .expect("cancelled forwarding result was not reported");
        assert_eq!(service.events.capacity(), 0);

        let mut controls = futures_util::stream::FuturesUnordered::new();
        for id in 0..10 {
            let address = service.address;
            controls.push(async move {
                let path = format!("/cancel-control/{id}");
                let (status, _, response) = call(
                    address,
                    Request::builder()
                        .method(http::Method::GET)
                        .uri(&path)
                        .body(Full::new(Bytes::new()))
                        .unwrap(),
                )
                .await;
                assert_eq!(status, StatusCode::OK);
                assert_eq!(response, path);
            });
        }
        use futures_util::StreamExt;
        while controls.next().await.is_some() {}
        tokio::time::timeout(
            Duration::from_secs(3),
            service.forwarder_tasks.wait_for_reported_completions(11),
        )
        .await
        .expect("control forwarding results were not reported");
        assert_eq!(
            service.events.capacity(),
            0,
            "the bounded completion-event queue should contain an unconsumed result"
        );
        let (status, _, response) = call(
            service.address,
            Request::builder()
                .method(http::Method::GET)
                .uri("/event-queue-still-progresses")
                .body(Full::new(Bytes::new()))
                .unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(response, "/event-queue-still-progresses");
        tokio::time::timeout(
            Duration::from_secs(3),
            service.forwarder_tasks.wait_for_reported_completions(12),
        )
        .await
        .expect("forwarding loop stopped reporting after its event queue filled");
        tokio::time::timeout(Duration::from_secs(5), service.http_tasks.wait_quiescent())
            .await
            .expect("control request Hyper tasks did not finish");
        tokio::time::timeout(Duration::from_secs(5), service.forwarder_tasks.wait_idle())
            .await
            .expect("control request forwarding tasks did not finish");
        service.stop_after_requests().await;
        eprintln!("HTTP-09 cancelled response after {prefix} bytes; 10 control requests passed");
    })
    .await
    .expect("HTTP-09 timed out");
}

#[tokio::test]
async fn http_10_client_cancellation_during_upload_releases_resources() {
    tokio::time::timeout(Duration::from_secs(30), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (first_chunk_tx, first_chunk_rx) = oneshot::channel();
        let (body_ended_tx, body_ended_rx) = oneshot::channel();
        tokio::spawn(serve_cancel_upload_upstream(
            upstream,
            first_chunk_tx,
            body_ended_tx,
        ));
        let mut service =
            start_gateway_with_lifecycle(upstream_address, format!("{upstream_address}"), 1).await;
        let (mut sender, driver) = streaming_client_sender(service.address).await;
        let (release_tx, release_rx) = oneshot::channel();
        let (generated_tx, mut generated_rx) = oneshot::channel();
        let request = Request::builder()
            .method(http::Method::POST)
            .uri("/cancel-upload")
            .header("content-length", LARGE_REQUEST_BYTES)
            .body(gated_pattern_body(
                LARGE_REQUEST_BYTES,
                TEST_BODY_SEED,
                release_rx,
                generated_tx,
            ))
            .unwrap();
        let send = tokio::spawn(async move { sender.send_request(request).await });

        tokio::time::timeout(Duration::from_secs(5), first_chunk_rx)
            .await
            .expect("upstream did not receive upload data")
            .unwrap();
        assert!(matches!(
            generated_rx.try_recv(),
            Err(oneshot::error::TryRecvError::Empty)
        ));
        let task_state = tokio::time::timeout(
            Duration::from_secs(3),
            service.http_tasks.wait_for_upstream_http_tasks(1),
        )
        .await
        .expect("upstream Hyper request task was not observed");
        assert_eq!(task_state.yamux_streams, 1);
        assert_eq!(
            tokio::time::timeout(
                Duration::from_secs(3),
                service.forwarder_tasks.wait_for_active(1)
            )
            .await
            .unwrap()
            .active_stream_tasks,
            1
        );

        driver.abort();
        assert!(driver.await.unwrap_err().is_cancelled());
        drop(release_tx);
        let send_result = tokio::time::timeout(Duration::from_secs(3), send)
            .await
            .expect("pending HTTP upload did not terminate after client disconnect")
            .expect("HTTP send task panicked");
        assert!(
            send_result.is_err(),
            "cancelled upload unexpectedly succeeded"
        );
        tokio::time::timeout(Duration::from_secs(5), body_ended_rx)
            .await
            .expect("upstream request reader did not observe client disconnect")
            .unwrap();
        tokio::time::timeout(Duration::from_secs(5), service.http_tasks.wait_quiescent())
            .await
            .expect("HTTP request processing tasks survived upload cancellation");
        tokio::time::timeout(Duration::from_secs(5), service.forwarder_tasks.wait_idle())
            .await
            .expect("Agent forwarding task survived upload cancellation");

        let (status, _, body) = call(
            service.address,
            Request::builder()
                .method(http::Method::GET)
                .uri("/after-upload-cancel")
                .body(Full::new(Bytes::new()))
                .unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(body, "/after-upload-cancel");
        service.stop_after_requests().await;
        eprintln!("HTTP-10 cancelled upload before the {LARGE_REQUEST_BYTES}-byte body completed");
    })
    .await
    .expect("HTTP-10 timed out");
}

#[tokio::test]
async fn http_11_upstream_disconnect_keeps_committed_status_and_reports_truncation() {
    tokio::time::timeout(Duration::from_secs(30), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (initial_written_tx, initial_written_rx) = oneshot::channel();
        let (close_tx, close_rx) = oneshot::channel();
        tokio::spawn(serve_partial_http_upstream(
            upstream,
            initial_written_tx,
            close_rx,
        ));
        let mut service =
            start_gateway_with_lifecycle(upstream_address, format!("{upstream_address}"), 8).await;
        let (mut sender, driver) = client_sender(service.address).await;
        let response = sender
            .send_request(request(http::Method::GET, "/truncated", b""))
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(response.headers()["content-length"], "1048576");
        let (_, mut body) = response.into_parts();
        let prefix = read_verified_prefix(&mut body, STREAM_CHUNK_BYTES, TEST_BODY_SEED).await;
        tokio::time::timeout(Duration::from_secs(3), initial_written_rx)
            .await
            .expect("upstream did not write the initial response fragment")
            .unwrap();
        close_tx.send(()).unwrap();

        let (received, body_error) = tokio::time::timeout(
            Duration::from_secs(5),
            drain_after_tunnel_failure(&mut body, prefix, TEST_BODY_SEED),
        )
        .await
        .expect("truncated upstream body remained pending");
        assert!(received < 1024 * 1024);
        assert!(
            body_error || received < 1024 * 1024,
            "truncated response was reported as a complete successful body"
        );
        drop(sender);
        let _client_connection_result = tokio::time::timeout(Duration::from_secs(3), driver)
            .await
            .expect("client HTTP connection task did not terminate")
            .unwrap();
        tokio::time::timeout(Duration::from_secs(5), service.http_tasks.wait_quiescent())
            .await
            .expect("Hyper tasks survived upstream disconnect");
        tokio::time::timeout(Duration::from_secs(5), service.forwarder_tasks.wait_idle())
            .await
            .expect("Agent forwarding task survived upstream disconnect");

        let (status, _, response) = call(
            service.address,
            Request::builder()
                .method(http::Method::GET)
                .uri("/after-upstream-disconnect")
                .body(Full::new(Bytes::new()))
                .unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(response, "/after-upstream-disconnect");
        service.stop_after_requests().await;
        eprintln!("HTTP-11 kept committed 200 status and observed {received} of 1048576 bytes");
    })
    .await
    .expect("HTTP-11 timed out");
}

#[tokio::test]
async fn http_12_physical_tunnel_loss_terminates_http_streams_and_rejects_new_requests() {
    tokio::time::timeout(Duration::from_secs(35), async {
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream.local_addr().unwrap();
        let (progress_tx, _) = watch::channel(BodyProgress::default());
        tokio::spawn(serve_progress_upstream(upstream, progress_tx));
        let mut service = start_gateway_with_tunnel_proxy(
            upstream_address,
            format!("{upstream_address}"),
            8,
        )
        .await;

        let (mut sender_a, driver_a) = client_sender(service.address).await;
        let response_a = sender_a
            .send_request(request(http::Method::GET, "/slow-response", b""))
            .await
            .unwrap();
        assert_eq!(response_a.status(), StatusCode::OK);
        let (_, mut body_a) = response_a.into_parts();
        let prefix_a = read_verified_prefix(&mut body_a, STREAM_CHUNK_BYTES, TEST_BODY_SEED).await;

        let (mut sender_b, driver_b) = client_sender(service.address).await;
        let response_b = sender_b
            .send_request(request(http::Method::GET, "/slow-response", b""))
            .await
            .unwrap();
        assert_eq!(response_b.status(), StatusCode::OK);
        let (_, mut body_b) = response_b.into_parts();
        let prefix_b = read_verified_prefix(&mut body_b, STREAM_CHUNK_BYTES, TEST_BODY_SEED).await;

        tokio::time::timeout(
            Duration::from_secs(4),
            service.http_tasks.wait_for_upstream_http_tasks(2),
        )
        .await
        .expect("both upstream Hyper tasks were not observed");
        tokio::time::timeout(
            Duration::from_secs(4),
            service.http_tasks.wait_for_yamux_streams(2),
        )
        .await
        .expect("both active Yamux streams were not observed");
        tokio::time::timeout(Duration::from_secs(4), service.forwarder_tasks.wait_for_active(2))
            .await
            .expect("both Agent forwarding tasks were not observed");

        service
            .tunnel_proxy
            .take()
            .expect("HTTP-12 tunnel proxy missing")
            .abort_and_wait()
            .await;
        let ((received_a, error_a), (received_b, error_b)) = tokio::time::timeout(
            Duration::from_secs(8),
            async {
                tokio::join!(
                    drain_after_tunnel_failure(&mut body_a, prefix_a, TEST_BODY_SEED),
                    drain_after_tunnel_failure(&mut body_b, prefix_b, TEST_BODY_SEED),
                )
            },
        )
        .await
        .expect("HTTP bodies remained pending after physical tunnel loss");
        assert!(received_a < LARGE_RESPONSE_BYTES);
        assert!(received_b < LARGE_RESPONSE_BYTES);
        assert!(error_a || received_a < LARGE_RESPONSE_BYTES);
        assert!(error_b || received_b < LARGE_RESPONSE_BYTES);
        drop(sender_a);
        drop(sender_b);
        let _ = tokio::time::timeout(Duration::from_secs(3), driver_a)
            .await
            .expect("first client Hyper task did not terminate")
            .unwrap();
        let _ = tokio::time::timeout(Duration::from_secs(3), driver_b)
            .await
            .expect("second client Hyper task did not terminate")
            .unwrap();

        let (agent_session, gateway_session) = service.session_observers.as_mut().unwrap();
        for observer in [agent_session, gateway_session] {
            tokio::time::timeout(Duration::from_secs(4), observer.wait_terminated())
                .await
                .expect("Yamux session driver did not terminate after tunnel loss");
        }
        if let Some((agent, gateway)) = &mut service.ws_pumps {
            tokio::time::timeout(Duration::from_secs(4), agent.clone().wait_terminated())
                .await
                .expect("Agent WebSocket pumps did not terminate");
            tokio::time::timeout(Duration::from_secs(4), gateway.clone().wait_terminated())
                .await
                .expect("Gateway WebSocket pumps did not terminate");
        }
        tokio::time::timeout(Duration::from_secs(4), service.forwarder_tasks.wait_stopped())
            .await
            .expect("Agent forwarding loop did not terminate after session loss");
        tokio::time::timeout(Duration::from_secs(4), service.http_tasks.wait_quiescent())
            .await
            .expect("HTTP/Hyper tasks or Yamux stream permits remained after tunnel loss");

        let (status, _, body) = tokio::time::timeout(
            Duration::from_secs(2),
            call(
                service.address,
                Request::builder()
                    .method(http::Method::GET)
                    .uri("/after-tunnel-loss")
                    .body(Full::new(Bytes::new()))
                    .unwrap(),
            ),
        )
        .await
        .expect("request to terminated tunnel did not fail promptly");
        assert_eq!(status, StatusCode::BAD_GATEWAY);
        assert_eq!(body, "gateway tunnel unavailable\n");
        service.stop_after_requests().await;
        eprintln!(
            "HTTP-12 terminated streams after {} and {} buffered bytes; subsequent request returned 502",
            received_a, received_b
        );
    })
    .await
    .expect("HTTP-12 timed out");
}

#[tokio::test]
async fn route_01_through_route_06_registry_selects_isolated_authenticated_tunnels() {
    tokio::time::timeout(Duration::from_secs(45), async {
        let installation_a = Uuid::from_u128(0x11111111111141118111111111111111);
        let installation_b = Uuid::from_u128(0x22222222222242228222222222222222);
        let installation_c = Uuid::from_u128(0x33333333333343338333333333333333);

        let upstream_a = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_b = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_a_address = upstream_a.local_addr().unwrap();
        let upstream_b_address = upstream_b.local_addr().unwrap();
        let dead_upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let dead_upstream_address = dead_upstream.local_addr().unwrap();
        drop(dead_upstream);
        let hits_a = Arc::new(AtomicUsize::new(0));
        let hits_b = Arc::new(AtomicUsize::new(0));
        let (stream_gate_tx, stream_gate_rx) = oneshot::channel();
        let (stream_complete_tx, mut stream_complete_rx) = oneshot::channel();
        let (_cancel_gate_tx, cancel_gate_rx) = oneshot::channel();
        let (cancel_complete_tx, mut cancel_complete_rx) = oneshot::channel();
        let (_loss_gate_tx, loss_gate_rx) = oneshot::channel();
        let (loss_complete_tx, mut loss_complete_rx) = oneshot::channel();
        let (upload_first_tx, upload_first_rx) = oneshot::channel();
        let stream_states = HashMap::from([
            ("/stream".to_owned(), (stream_gate_rx, stream_complete_tx)),
            (
                "/stream-cancel".to_owned(),
                (cancel_gate_rx, cancel_complete_tx),
            ),
            ("/stream-loss".to_owned(), (loss_gate_rx, loss_complete_tx)),
        ]);
        let upstream_a_task = tokio::spawn(serve_routing_upstream(
            upstream_a,
            "upstream-a",
            hits_a.clone(),
            stream_states,
            Some(upload_first_tx),
        ));
        let upstream_b_task = tokio::spawn(serve_routing_upstream(
            upstream_b,
            "upstream-b",
            hits_b.clone(),
            HashMap::new(),
            None,
        ));

        let authenticated =
            authenticated_route_sessions(&[installation_a, installation_b, installation_c]).await;
        let registry = Arc::new(ActiveTunnelRegistry::with_capacity(3).unwrap());
        let mut handles = Vec::<ActiveTunnelHandle>::new();
        let mut gateway_observers = Vec::new();
        let mut agent_observers = Vec::new();
        let mut forwarder_tasks = Vec::new();
        let mut tunnel_proxies = Vec::new();
        for (index, (gateway, agent, tunnel_proxy)) in authenticated.into_iter().enumerate() {
            gateway_observers.push(gateway.observer());
            agent_observers.push(agent.observer());
            handles.push(registry.publish(gateway).await.unwrap());
            tunnel_proxies.push(Some(tunnel_proxy));
            let upstream = match index {
                0 => upstream_a_address,
                1 => upstream_b_address,
                _ => dead_upstream_address,
            };
            let (events_tx, _events_rx) = mpsc::channel(8);
            forwarder_tasks.push(tokio::spawn(
                TcpForwarder::new(upstream).serve(agent, events_tx),
            ));
        }

        let gateway_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway_address = gateway_listener.local_addr().unwrap();
        let gateway = HttpGateway::new("fixed-upstream.invalid").unwrap();
        let gateway_registry = registry.clone();
        let gateway_task = tokio::spawn(async move {
            gateway
                .serve_with_registry(gateway_listener, gateway_registry)
                .await
                .unwrap()
        });
        let id_a = installation_a.hyphenated().to_string();
        let id_b = installation_b.hyphenated().to_string();
        let id_c = installation_c.hyphenated().to_string();

        // ROUTE-01: A selects only its own Agent and fixed upstream.
        let (status, headers, body) =
            call(gateway_address, routed_request("/route-a", Some(&id_a))).await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(headers["x-selector-forwarded"], "false");
        assert_eq!(body, "upstream-a:/route-a");
        assert_eq!(hits_a.load(Ordering::SeqCst), 1);
        assert_eq!(hits_b.load(Ordering::SeqCst), 0);

        // ROUTE-02: B selects only its own Agent and fixed upstream.
        let (status, headers, body) =
            call(gateway_address, routed_request("/route-b", Some(&id_b))).await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(headers["x-selector-forwarded"], "false");
        assert_eq!(body, "upstream-b:/route-b");
        assert_eq!(hits_a.load(Ordering::SeqCst), 1);
        assert_eq!(hits_b.load(Ordering::SeqCst), 1);

        // The prototype selector is explicit, strict and never treated as auth.
        let (status, _, body) =
            call(gateway_address, routed_request("/missing-selector", None)).await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert_eq!(body, "installation selector required\n");
        let (status, _, body) = call(
            gateway_address,
            routed_request("/malformed-selector", Some("not-a-uuid")),
        )
        .await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert_eq!(body, "invalid installation selector\n");
        let mut duplicated = routed_request("/duplicate-selector", Some(&id_a));
        duplicated.headers_mut().append(
            PROTOTYPE_INSTALLATION_SELECTOR_HEADER,
            id_b.parse().unwrap(),
        );
        let (status, _, body) = call(gateway_address, duplicated).await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert_eq!(body, "invalid installation selector\n");

        // Runtime fixed-upstream failure is sanitized and cannot fall back.
        let (status, _, body) = call(
            gateway_address,
            routed_request("/unavailable-upstream", Some(&id_c)),
        )
        .await;
        assert_eq!(status, StatusCode::BAD_GATEWAY);
        assert_eq!(body, "upstream connection failed\n");
        assert!(!String::from_utf8_lossy(&body).contains(&dead_upstream_address.to_string()));
        assert_eq!(hits_a.load(Ordering::SeqCst), 1);
        assert_eq!(hits_b.load(Ordering::SeqCst), 1);

        // ROUTE-03: unknown IDs fail closed without selecting either Agent.
        let unknown = "99999999-9999-4999-8999-999999999999";
        let (status, _, body) =
            call(gateway_address, routed_request("/unknown", Some(unknown))).await;
        assert_eq!(status, StatusCode::NOT_FOUND);
        assert_eq!(body, "installation tunnel not found\n");
        assert_eq!(hits_a.load(Ordering::SeqCst), 1);
        assert_eq!(hits_b.load(Ordering::SeqCst), 1);

        // ROUTE-04: simultaneous A/B requests retain installation isolation.
        let mut requests = futures_util::stream::FuturesUnordered::new();
        for (installation, label, path) in [
            (&id_a, "upstream-a", "/parallel-a"),
            (&id_b, "upstream-b", "/parallel-b"),
            (&id_a, "upstream-a", "/parallel-a-2"),
            (&id_b, "upstream-b", "/parallel-b-2"),
        ] {
            let installation = installation.clone();
            let label = label.to_owned();
            let path = path.to_owned();
            requests.push(async move {
                let (status, _, body) =
                    call(gateway_address, routed_request(&path, Some(&installation))).await;
                assert_eq!(status, StatusCode::CREATED);
                assert_eq!(body, format!("{label}:{path}"));
            });
        }
        while requests.next().await.is_some() {}
        assert_eq!(hits_a.load(Ordering::SeqCst), 3);
        assert_eq!(hits_b.load(Ordering::SeqCst), 3);

        // Runtime per-session admission exhaustion returns 503; it does not
        // block another installation, and dropping the held streams recovers A.
        let mut held_streams = Vec::with_capacity(MAX_CONCURRENT_STREAMS);
        for _ in 0..MAX_CONCURRENT_STREAMS {
            held_streams.push(handles[0].open_stream().await.unwrap());
        }
        let (status, _, body) = call(
            gateway_address,
            routed_request("/capacity-exhausted", Some(&id_a)),
        )
        .await;
        assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
        assert_eq!(body, "installation stream capacity exhausted\n");
        assert!(!String::from_utf8_lossy(&body).contains("fingerprint"));
        let (status, _, body) = call(
            gateway_address,
            routed_request("/while-a-full", Some(&id_b)),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(body, "upstream-b:/while-a-full");
        drop(held_streams);
        let (status, _, body) = call(
            gateway_address,
            routed_request("/capacity-recovered", Some(&id_a)),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(body, "upstream-a:/capacity-recovered");

        // Registry-selected request bodies are forwarded incrementally.
        let (mut upload_sender, upload_driver) = streaming_client_sender(gateway_address).await;
        let (upload_gate_tx, upload_gate_rx) = oneshot::channel();
        let (upload_generated_tx, mut upload_generated_rx) = oneshot::channel();
        let upload = Request::builder()
            .method(http::Method::POST)
            .uri("/upload")
            .header("content-length", 2 * 1024 * 1024)
            .header(PROTOTYPE_INSTALLATION_SELECTOR_HEADER, &id_a)
            .body(gated_pattern_body(
                2 * 1024 * 1024,
                TEST_BODY_SEED,
                upload_gate_rx,
                upload_generated_tx,
            ))
            .unwrap();
        let upload_task = tokio::spawn(async move { upload_sender.send_request(upload).await });
        tokio::time::timeout(Duration::from_secs(5), upload_first_rx)
            .await
            .expect("Agent upstream did not receive an initial request chunk")
            .unwrap();
        assert!(matches!(
            upload_generated_rx.try_recv(),
            Err(oneshot::error::TryRecvError::Empty)
        ));
        upload_gate_tx.send(()).unwrap();
        let upload_response = tokio::time::timeout(Duration::from_secs(10), upload_task)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        assert_eq!(upload_response.status(), StatusCode::ACCEPTED);
        assert_eq!(
            upload_response.headers()["x-received-bytes"],
            (2 * 1024 * 1024).to_string()
        );
        assert_eq!(
            upload_response
                .into_body()
                .collect()
                .await
                .unwrap()
                .to_bytes(),
            "verified:2097152"
        );
        tokio::time::timeout(Duration::from_secs(2), upload_generated_rx)
            .await
            .unwrap()
            .unwrap();
        tokio::time::timeout(Duration::from_secs(3), upload_driver)
            .await
            .unwrap()
            .unwrap()
            .unwrap();

        // ROUTE-06: stream an exact 2 MiB response; the gate proves incremental delivery.
        let (mut sender, driver) = client_sender(gateway_address).await;
        let response = sender
            .send_request(routed_request("/stream", Some(&id_a)))
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(
            response.headers()["content-length"],
            (2 * 1024 * 1024).to_string()
        );
        let (_, mut body) = response.into_parts();
        let mut received =
            read_verified_prefix(&mut body, STREAM_CHUNK_BYTES, TEST_BODY_SEED).await;
        assert!(matches!(
            stream_complete_rx.try_recv(),
            Err(oneshot::error::TryRecvError::Empty)
        ));
        stream_gate_tx.send(()).unwrap();
        while let Some(frame) = body.frame().await {
            let data = frame.unwrap().into_data().unwrap();
            verify_pattern(&data, received, TEST_BODY_SEED);
            received += data.len();
        }
        assert_eq!(received, 2 * 1024 * 1024);
        drop(sender);
        tokio::time::timeout(Duration::from_secs(3), driver)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        assert_eq!(hits_a.load(Ordering::SeqCst), 6);
        assert_eq!(hits_b.load(Ordering::SeqCst), 4);

        // A client cancellation while the response is gated drops the active
        // HTTP/Yamux stream; A can immediately accept a later request.
        let (mut cancel_sender, cancel_driver) = client_sender(gateway_address).await;
        let cancel_response = cancel_sender
            .send_request(routed_request("/stream-cancel", Some(&id_a)))
            .await
            .unwrap();
        assert_eq!(cancel_response.status(), StatusCode::OK);
        let (_, mut cancel_body) = cancel_response.into_parts();
        let prefix =
            read_verified_prefix(&mut cancel_body, STREAM_CHUNK_BYTES, TEST_BODY_SEED).await;
        assert!(matches!(
            cancel_complete_rx.try_recv(),
            Err(oneshot::error::TryRecvError::Empty)
        ));
        drop(cancel_body);
        drop(cancel_sender);
        let _ = tokio::time::timeout(Duration::from_secs(3), cancel_driver)
            .await
            .expect("cancelled HTTP client driver remained active");
        assert!(
            tokio::time::timeout(Duration::from_secs(3), cancel_complete_rx)
                .await
                .expect("upstream response producer did not observe cancellation")
                .is_err()
        );
        let (status, _, body) = call(
            gateway_address,
            routed_request("/after-response-cancel", Some(&id_a)),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(body, "upstream-a:/after-response-cancel");
        eprintln!("registry response cancellation stopped after {prefix} verified bytes");

        // Abrupt physical disconnect (TCP proxy closes both sockets) during a
        // separate response is distinct from the preceding client cancellation.
        let (mut loss_sender, loss_driver) = client_sender(gateway_address).await;
        let loss_response = loss_sender
            .send_request(routed_request("/stream-loss", Some(&id_a)))
            .await
            .unwrap();
        assert_eq!(loss_response.status(), StatusCode::OK);
        let (_, mut loss_body) = loss_response.into_parts();
        let mut loss_received =
            read_verified_prefix(&mut loss_body, STREAM_CHUNK_BYTES, TEST_BODY_SEED).await;
        assert!(matches!(
            loss_complete_rx.try_recv(),
            Err(oneshot::error::TryRecvError::Empty)
        ));
        tunnel_proxies[0]
            .take()
            .expect("A tunnel proxy")
            .abort_and_wait()
            .await;
        let (drained, body_error) = tokio::time::timeout(
            Duration::from_secs(5),
            drain_after_tunnel_failure(&mut loss_body, loss_received, TEST_BODY_SEED),
        )
        .await
        .expect("HTTP response did not reflect physical tunnel loss");
        loss_received = drained;
        assert!(body_error || loss_received < 2 * 1024 * 1024);
        drop(loss_sender);
        let _ = tokio::time::timeout(Duration::from_secs(3), loss_driver)
            .await
            .expect("client driver remained active after physical loss");
        tokio::time::timeout(
            Duration::from_secs(3),
            gateway_observers[0].wait_terminated(),
        )
        .await
        .expect("Gateway Yamux driver did not terminate after physical loss");
        tokio::time::timeout(Duration::from_secs(3), agent_observers[0].wait_terminated())
            .await
            .expect("Agent Yamux driver did not terminate after physical loss");
        let (status, _, body) =
            call(gateway_address, routed_request("/after-loss", Some(&id_a))).await;
        assert_eq!(status, StatusCode::NOT_FOUND);
        assert_eq!(body, "installation tunnel not found\n");
        let (status, _, body) = call(
            gateway_address,
            routed_request("/b-after-a-loss", Some(&id_b)),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(body, "upstream-b:/b-after-a-loss");
        eprintln!("physical tunnel loss truncated A response at {loss_received} bytes");

        // ROUTE-05: removing A prevents future use of its old route; B remains live.
        let removed_manually = registry.remove(&handles[0]).await;
        if !removed_manually {
            assert!(registry.lookup(installation_a).await.is_none());
        }
        assert!(registry.lookup(installation_a).await.is_none());
        let (status, _, body) = call(
            gateway_address,
            routed_request("/after-remove-a", Some(&id_a)),
        )
        .await;
        assert_eq!(status, StatusCode::NOT_FOUND);
        assert_eq!(body, "installation tunnel not found\n");
        assert_eq!(hits_a.load(Ordering::SeqCst), 9);
        let (status, _, body) = call(
            gateway_address,
            routed_request("/after-remove-b", Some(&id_b)),
        )
        .await;
        assert_eq!(status, StatusCode::CREATED);
        assert_eq!(body, "upstream-b:/after-remove-b");
        assert_eq!(hits_b.load(Ordering::SeqCst), 6);

        assert!(registry.remove(&handles[1]).await);
        assert!(registry.remove(&handles[2]).await);
        for observer in &mut gateway_observers {
            tokio::time::timeout(Duration::from_secs(3), observer.wait_terminated())
                .await
                .expect("Gateway Yamux driver did not terminate after route cleanup");
        }
        for observer in &mut agent_observers {
            tokio::time::timeout(Duration::from_secs(3), observer.wait_terminated())
                .await
                .expect("Agent Yamux driver did not terminate after route cleanup");
        }
        for task in forwarder_tasks {
            tokio::time::timeout(Duration::from_secs(3), task)
                .await
                .expect("Agent forwarder did not terminate after route cleanup")
                .unwrap();
        }
        for proxy in tunnel_proxies.into_iter().flatten() {
            proxy.abort_and_wait().await;
        }
        gateway_task.abort();
        let _ = gateway_task.await;
        upstream_a_task.abort();
        upstream_b_task.abort();
    })
    .await
    .expect("ROUTE-01 through ROUTE-06 timed out");
}
