#[allow(dead_code)]
mod common;

use bytes::Bytes;
use common::abortable_tcp_proxy::{AbortableTcpProxy, SilentProxyMode, SilentTcpProxy};
use external_gateway_transport_prototype::{
    active_tunnel_registry::ActiveTunnelRegistry,
    authenticated_registration::register_gateway_connection,
    certificate_identity::CertificateFingerprint,
    http_gateway::{HttpGateway, HttpTaskObserver, PROTOTYPE_INSTALLATION_SELECTOR_HEADER},
    installation_registry::{InstallationRegistry, InstallationRegistryEntryConfig},
    reconnect_supervisor::{AgentReconnectSupervisor, RetryPolicy},
    tls::{agent_client_config, trusted_roots, AgentMtlsAcceptor},
    ws_stream::{HeartbeatConfig, WsTaskObserver},
    yamux_session::YamuxSessionObserver,
};
use http::{Method, Request, StatusCode};
use http_body_util::{BodyExt, Full, StreamBody};
use hyper::body::{Frame, Incoming};
use hyper_util::rt::TokioIo;
use rcgen::{
    BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use rustls::pki_types::CertificateDer;
use std::{
    convert::Infallible,
    net::SocketAddr,
    sync::{
        atomic::{AtomicUsize, Ordering},
        Arc,
    },
    time::Duration,
};
use tokio::{
    net::TcpListener,
    sync::{mpsc, watch},
    task::JoinHandle,
    time::timeout,
};
use uuid::Uuid;

const INSTALLATION_A: Uuid = Uuid::from_u128(0x11111111111141118111111111111111);
const INSTALLATION_B: Uuid = Uuid::from_u128(0x22222222222242228222222222222222);
const TENANT: Uuid = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);

#[derive(Clone)]
struct AgentIdentity {
    connector: tokio_rustls::TlsConnector,
}

#[derive(Clone)]
struct GatewayIdentity {
    acceptor: Arc<AgentMtlsAcceptor>,
    authorization: Arc<InstallationRegistry>,
}

fn identities(installations: &[Uuid]) -> (GatewayIdentity, Vec<AgentIdentity>) {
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
    gateway_params
        .extended_key_usages
        .push(ExtendedKeyUsagePurpose::ServerAuth);
    let gateway_key = KeyPair::generate().unwrap();
    let gateway_cert = gateway_params.signed_by(&gateway_key, &issuer).unwrap();
    let ca_der: CertificateDer<'static> = ca.der().clone();
    let acceptor = Arc::new(
        AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap(),
    );

    let mut entries = Vec::new();
    let mut agents = Vec::new();
    for (index, installation) in installations.iter().copied().enumerate() {
        let mut params =
            CertificateParams::new(vec![format!("http-recovery-agent-{index}")]).unwrap();
        params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let key = KeyPair::generate().unwrap();
        let cert = params.signed_by(&key, &issuer).unwrap();
        let fingerprint = CertificateFingerprint::from_der(cert.der().as_ref());
        entries.push(InstallationRegistryEntryConfig::new(
            installation.to_string(),
            vec![TENANT.to_string()],
            true,
            vec![fingerprint.to_hex()],
        ));
        agents.push(AgentIdentity {
            connector: tokio_rustls::TlsConnector::from(
                agent_client_config(
                    trusted_roots([ca_der.clone()]).unwrap(),
                    vec![cert.der().clone()],
                    key.into(),
                )
                .unwrap(),
            ),
        });
    }
    (
        GatewayIdentity {
            acceptor,
            authorization: Arc::new(InstallationRegistry::new(entries).unwrap()),
        },
        agents,
    )
}

struct GatewayRuntime {
    address: SocketAddr,
    registry: Arc<ActiveTunnelRegistry>,
    task: JoinHandle<()>,
    sessions: mpsc::Receiver<GatewaySessionObservers>,
}

struct GatewaySessionObservers {
    installation: Uuid,
    yamux: YamuxSessionObserver,
    websocket: WsTaskObserver,
}

async fn start_transport(
    address: SocketAddr,
    identity: GatewayIdentity,
    capacity: usize,
) -> GatewayRuntime {
    start_transport_with_heartbeat(address, identity, capacity, HeartbeatConfig::default()).await
}

async fn start_transport_with_heartbeat(
    address: SocketAddr,
    identity: GatewayIdentity,
    capacity: usize,
    heartbeat: HeartbeatConfig,
) -> GatewayRuntime {
    let listener = TcpListener::bind(address).await.unwrap();
    let address = listener.local_addr().unwrap();
    let registry = Arc::new(ActiveTunnelRegistry::with_capacity(capacity).unwrap());
    let task_registry = registry.clone();
    let (session_tx, sessions) = mpsc::channel(8);
    let task = tokio::spawn(async move {
        loop {
            let (tcp, _) = listener.accept().await.unwrap();
            let identity = identity.clone();
            let registry = task_registry.clone();
            let session_tx = session_tx.clone();
            tokio::spawn(async move {
                let Ok(registered) =
                    register_gateway_connection(tcp, &identity.acceptor, &identity.authorization)
                        .await
                else {
                    return;
                };
                let session = registered
                    .into_authorized_yamux_session_with_heartbeat(heartbeat)
                    .expect("test heartbeat configuration is valid");
                let _ = session_tx.try_send(GatewaySessionObservers {
                    installation: session.installation().installation_id().as_uuid(),
                    yamux: session.observer(),
                    websocket: session.websocket_observer(),
                });
                let _ = registry.publish(session).await;
            });
        }
    });
    GatewayRuntime {
        address,
        registry,
        task,
        sessions,
    }
}

struct HttpIngress {
    address: SocketAddr,
    task: JoinHandle<()>,
    observer: HttpTaskObserver,
}

async fn start_ingress(registry: Arc<ActiveTunnelRegistry>) -> HttpIngress {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let gateway = HttpGateway::new("fixed-upstream.invalid").unwrap();
    let observer = gateway.task_observer();
    let task = tokio::spawn(async move {
        gateway
            .serve_with_registry(listener, registry)
            .await
            .unwrap()
    });
    HttpIngress {
        address,
        task,
        observer,
    }
}

async fn stop_ingress(ingress: HttpIngress) {
    let mut observer = ingress.observer;
    timeout(Duration::from_secs(3), observer.wait_quiescent())
        .await
        .expect("HTTP Gateway left active connection, request or Yamux tasks");
    stop_task(ingress.task).await;
}

async fn stop_task(task: JoinHandle<()>) {
    task.abort();
    let _ = timeout(Duration::from_secs(2), task).await;
}

async fn agent_supervisor(
    address: SocketAddr,
    upstream: SocketAddr,
    identity: AgentIdentity,
    installation: Uuid,
) -> (watch::Sender<bool>, JoinHandle<anyhow::Result<()>>) {
    agent_supervisor_with_heartbeat(
        address,
        upstream,
        identity,
        installation,
        HeartbeatConfig::default(),
    )
    .await
}

async fn agent_supervisor_with_heartbeat(
    address: SocketAddr,
    upstream: SocketAddr,
    identity: AgentIdentity,
    installation: Uuid,
    heartbeat: HeartbeatConfig,
) -> (watch::Sender<bool>, JoinHandle<anyhow::Result<()>>) {
    let supervisor = AgentReconnectSupervisor {
        gateway: address,
        gateway_hostname: "localhost".into(),
        websocket_uri: "wss://localhost/http-recovery".into(),
        installation_id: installation,
        upstream,
        connector: identity.connector,
        retry: RetryPolicy {
            initial: Duration::from_millis(30),
            maximum: Duration::from_millis(60),
            stable_session: Duration::from_secs(30),
            jitter_fraction: 0.0,
        },
    };
    let (shutdown, mut rx) = watch::channel(false);
    let task = tokio::spawn(async move { supervisor.run_with_heartbeat(&mut rx, heartbeat).await });
    (shutdown, task)
}

async fn observed_agent_supervisor(
    address: SocketAddr,
    upstream: SocketAddr,
    identity: AgentIdentity,
    installation: Uuid,
    heartbeat: HeartbeatConfig,
) -> (
    watch::Sender<bool>,
    JoinHandle<anyhow::Result<()>>,
    mpsc::Receiver<
        external_gateway_transport_prototype::reconnect_supervisor::SupervisorSessionObservers,
    >,
) {
    let supervisor = AgentReconnectSupervisor {
        gateway: address,
        gateway_hostname: "localhost".into(),
        websocket_uri: "wss://localhost/http-recovery".into(),
        installation_id: installation,
        upstream,
        connector: identity.connector,
        retry: RetryPolicy {
            initial: Duration::from_millis(30),
            maximum: Duration::from_millis(60),
            stable_session: Duration::from_secs(30),
            jitter_fraction: 0.0,
        },
    };
    let (shutdown, mut rx) = watch::channel(false);
    let (sessions_tx, sessions_rx) = mpsc::channel(4);
    let task = tokio::spawn(async move {
        supervisor
            .run_observed_with_heartbeat(&mut rx, sessions_tx, heartbeat)
            .await
    });
    (shutdown, task, sessions_rx)
}

async fn next_gateway_observer(
    sessions: &mut mpsc::Receiver<GatewaySessionObservers>,
    installation: Uuid,
) -> GatewaySessionObservers {
    timeout(Duration::from_secs(5), async {
        loop {
            let observed = sessions
                .recv()
                .await
                .expect("Gateway observer channel closed");
            if observed.installation == installation {
                return observed;
            }
        }
    })
    .await
    .expect("Gateway did not publish lifecycle observers for installation")
}

async fn wait_published(registry: &ActiveTunnelRegistry, installation: Uuid) {
    timeout(Duration::from_secs(8), async {
        loop {
            if registry.lookup(installation).await.is_some() {
                return;
            }
            tokio::task::yield_now().await;
        }
    })
    .await
    .expect("authenticated session was not published");
}

async fn wait_removed(registry: &ActiveTunnelRegistry, installation: Uuid) {
    timeout(Duration::from_secs(5), async {
        loop {
            if registry.lookup(installation).await.is_none() {
                return;
            }
            tokio::task::yield_now().await;
        }
    })
    .await
    .expect("terminated authenticated session was not automatically removed");
}

async fn stop_registry_sessions(registry: &ActiveTunnelRegistry, installations: &[Uuid]) {
    for installation in installations {
        if let Some(handle) = registry.lookup(*installation).await {
            assert!(registry.remove(&handle).await);
        }
    }
}

async fn http_request(
    address: SocketAddr,
    installation: Uuid,
    method: Method,
    payload: Bytes,
) -> (StatusCode, Bytes) {
    let socket = tokio::net::TcpStream::connect(address).await.unwrap();
    let (mut sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(socket))
        .await
        .unwrap();
    let client_task = tokio::spawn(async move {
        let _ = connection.await;
    });
    let request = Request::builder()
        .method(method)
        .uri("/payload")
        .header(
            PROTOTYPE_INSTALLATION_SELECTOR_HEADER,
            installation.to_string(),
        )
        .body(Full::new(payload))
        .unwrap();
    let response = timeout(Duration::from_secs(8), sender.send_request(request))
        .await
        .unwrap()
        .unwrap();
    let status = response.status();
    let body = response.into_body().collect().await.unwrap().to_bytes();
    drop(sender);
    timeout(Duration::from_secs(2), client_task)
        .await
        .expect("HTTP client connection task did not terminate")
        .unwrap();
    (status, body)
}

async fn start_streaming_request(
    address: SocketAddr,
    installation: Uuid,
) -> (Incoming, JoinHandle<()>) {
    let socket = tokio::net::TcpStream::connect(address).await.unwrap();
    let (mut sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(socket))
        .await
        .unwrap();
    let client_task = tokio::spawn(async move {
        let _ = connection.await;
    });
    let request = Request::builder()
        .method(Method::GET)
        .uri("/stream")
        .header(
            PROTOTYPE_INSTALLATION_SELECTOR_HEADER,
            installation.to_string(),
        )
        .body(Full::new(Bytes::new()))
        .unwrap();
    let response = timeout(Duration::from_secs(5), sender.send_request(request))
        .await
        .unwrap()
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    drop(sender);
    (response.into_body(), client_task)
}

async fn upstream(
    listener: TcpListener,
    label: &'static [u8],
    stream_gate: Option<tokio::sync::oneshot::Receiver<()>>,
    stream_hits: Arc<AtomicUsize>,
) {
    let stream_gate = Arc::new(tokio::sync::Mutex::new(stream_gate));
    loop {
        let (socket, _) = listener.accept().await.unwrap();
        let label = label.to_vec();
        let stream_gate = stream_gate.clone();
        let stream_hits = stream_hits.clone();
        tokio::spawn(async move {
            let io = TokioIo::new(socket);
            let service = hyper::service::service_fn(move |request: Request<Incoming>| {
                let label = label.clone();
                let stream_gate = stream_gate.clone();
                let stream_hits = stream_hits.clone();
                async move {
                    let method = request.method().clone();
                    let path = request.uri().path().to_owned();
                    let body = request.into_body().collect().await.unwrap().to_bytes();
                    if path == "/stream" {
                        stream_hits.fetch_add(1, Ordering::SeqCst);
                        let gate = stream_gate.lock().await.take().unwrap();
                        let chunks = futures_util::stream::unfold(
                            (0usize, Some(gate)),
                            |(offset, mut gate)| async move {
                                if offset == 16 * 1024 {
                                    if let Some(gate) = gate.take() {
                                        let _ = gate.await;
                                    }
                                }
                                if offset >= 32 * 1024 {
                                    return None;
                                }
                                let next = offset + 16 * 1024;
                                Some((
                                    Ok::<_, Infallible>(Frame::data(Bytes::from(vec![
                                        0x6b;
                                        16 * 1024
                                    ]))),
                                    (next, gate),
                                ))
                            },
                        );
                        let response = hyper::Response::builder()
                            .header(http::header::CONTENT_LENGTH, "32768")
                            .body(
                                StreamBody::new(chunks)
                                    .map_err(|never: Infallible| match never {})
                                    .boxed_unsync(),
                            )
                            .unwrap();
                        return Ok::<_, Infallible>(response);
                    }
                    let response = if method == Method::POST {
                        body
                    } else {
                        Bytes::from(label)
                    };
                    Ok::<_, Infallible>(hyper::Response::new(
                        Full::new(response)
                            .map_err(|never: Infallible| match never {})
                            .boxed_unsync(),
                    ))
                }
            });
            let _ = hyper::server::conn::http1::Builder::new()
                .serve_connection(io, service)
                .await;
        });
    }
}

#[tokio::test]
async fn http_recovery_01_to_03_supervised_registry_routing_and_gateway_restart() {
    timeout(Duration::from_secs(50), async {
        let upstream_a = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_b = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_a_address = upstream_a.local_addr().unwrap();
        let upstream_b_address = upstream_b.local_addr().unwrap();
        let (release_stream, stream_gate) = tokio::sync::oneshot::channel();
        let interrupted_stream_hits = Arc::new(AtomicUsize::new(0));
        tokio::spawn(upstream(
            upstream_a,
            b"upstream-A",
            Some(stream_gate),
            interrupted_stream_hits.clone(),
        ));
        tokio::spawn(upstream(
            upstream_b,
            b"upstream-B",
            None,
            Arc::new(AtomicUsize::new(0)),
        ));

        let (identity, agents) = identities(&[INSTALLATION_A, INSTALLATION_B]);
        let gateway_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway_address = gateway_listener.local_addr().unwrap();
        drop(gateway_listener);
        let gateway = start_transport(gateway_address, identity.clone(), 2).await;
        let proxy_listener_a = Arc::new(TcpListener::bind("127.0.0.1:0").await.unwrap());
        let proxy_listener_b = Arc::new(TcpListener::bind("127.0.0.1:0").await.unwrap());
        let proxy_address_a = proxy_listener_a.local_addr().unwrap();
        let proxy_address_b = proxy_listener_b.local_addr().unwrap();
        let mut proxy_a = Some(AbortableTcpProxy::start_on(
            proxy_listener_a.clone(),
            gateway.address,
        ));
        let mut proxy_b = Some(AbortableTcpProxy::start_on(
            proxy_listener_b.clone(),
            gateway.address,
        ));
        let (shutdown_a, task_a) = agent_supervisor(
            proxy_address_a,
            upstream_a_address,
            agents[0].clone(),
            INSTALLATION_A,
        )
        .await;
        let (shutdown_b, task_b) = agent_supervisor(
            proxy_address_b,
            upstream_b_address,
            agents[1].clone(),
            INSTALLATION_B,
        )
        .await;
        wait_published(&gateway.registry, INSTALLATION_A).await;
        wait_published(&gateway.registry, INSTALLATION_B).await;
        let ingress = start_ingress(gateway.registry.clone()).await;
        let post_a = Bytes::from_static(b"A\0POST\xff");
        let post_b = Bytes::from_static(b"B\0POST\xfe");
        assert_eq!(
            http_request(ingress.address, INSTALLATION_A, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"upstream-A"))
        );
        assert_eq!(
            http_request(ingress.address, INSTALLATION_B, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"upstream-B"))
        );
        assert_eq!(
            http_request(
                ingress.address,
                INSTALLATION_A,
                Method::POST,
                post_a.clone()
            )
            .await,
            (StatusCode::OK, post_a)
        );
        assert_eq!(
            http_request(
                ingress.address,
                INSTALLATION_B,
                Method::POST,
                post_b.clone()
            )
            .await,
            (StatusCode::OK, post_b)
        );

        let socket = tokio::net::TcpStream::connect(ingress.address)
            .await
            .unwrap();
        let (mut sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(socket))
            .await
            .unwrap();
        let http_client_task = tokio::spawn(async move {
            let _ = connection.await;
        });
        let stream_request = Request::builder()
            .method(Method::GET)
            .uri("/stream")
            .header(
                PROTOTYPE_INSTALLATION_SELECTOR_HEADER,
                INSTALLATION_A.to_string(),
            )
            .body(Full::new(Bytes::new()))
            .unwrap();
        let response = timeout(Duration::from_secs(8), sender.send_request(stream_request))
            .await
            .unwrap()
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let mut interrupted_body = response.into_body();
        let first_frame = timeout(Duration::from_secs(4), interrupted_body.frame())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        let prefix = first_frame.into_data().unwrap();
        assert!(!prefix.is_empty() && prefix.len() < 32 * 1024);
        assert!(prefix.iter().all(|byte| *byte == 0x6b));

        // Physical loss removes both active sessions automatically; B is restored first and
        // then remains independently routable while A is being republished.
        proxy_a.take().unwrap().abort_and_wait().await;
        let interrupted_result = timeout(Duration::from_secs(5), interrupted_body.collect())
            .await
            .unwrap();
        assert!(
            interrupted_result.is_err(),
            "interrupted streaming response was reported complete"
        );
        drop(sender);
        timeout(Duration::from_secs(2), http_client_task)
            .await
            .expect("interrupted HTTP client connection task did not terminate")
            .unwrap();
        let _ = release_stream.send(());
        timeout(Duration::from_secs(8), async {
            while gateway.registry.lookup(INSTALLATION_A).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .expect("installation A was not automatically removed");
        assert_eq!(
            http_request(ingress.address, INSTALLATION_A, Method::GET, Bytes::new())
                .await
                .0,
            StatusCode::NOT_FOUND
        );
        assert_eq!(
            http_request(ingress.address, INSTALLATION_B, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"upstream-B"))
        );
        proxy_a = Some(AbortableTcpProxy::start_on(
            proxy_listener_a.clone(),
            gateway.address,
        ));
        wait_published(&gateway.registry, INSTALLATION_A).await;
        assert_eq!(
            http_request(ingress.address, INSTALLATION_A, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"upstream-A"))
        );
        assert_eq!(
            http_request(
                ingress.address,
                INSTALLATION_A,
                Method::POST,
                Bytes::from_static(b"not-replayed")
            )
            .await,
            (StatusCode::OK, Bytes::from_static(b"not-replayed"))
        );
        assert_eq!(
            http_request(
                ingress.address,
                INSTALLATION_B,
                Method::POST,
                Bytes::from_static(b"still-B")
            )
            .await,
            (StatusCode::OK, Bytes::from_static(b"still-B"))
        );
        assert_eq!(interrupted_stream_hits.load(Ordering::SeqCst), 1);

        // A Gateway restart replaces its transport listener and registry. The running
        // HTTP Gateway captured the old Arc<Registry>, so ingress is restarted to bind
        // the replacement registry. The Agent supervisors and selector endpoints persist.
        stop_ingress(ingress).await;
        stop_task(gateway.task).await;
        let old_registry = gateway.registry;
        stop_registry_sessions(&old_registry, &[INSTALLATION_A, INSTALLATION_B]).await;
        wait_removed(&old_registry, INSTALLATION_A).await;
        wait_removed(&old_registry, INSTALLATION_B).await;
        drop(old_registry);
        let restarted = start_transport(gateway_address, identity, 2).await;
        let ingress = start_ingress(restarted.registry.clone()).await;
        proxy_a.take().unwrap().abort_and_wait().await;
        proxy_b.take().unwrap().abort_and_wait().await;
        proxy_a = Some(AbortableTcpProxy::start_on(
            proxy_listener_a.clone(),
            restarted.address,
        ));
        proxy_b = Some(AbortableTcpProxy::start_on(
            proxy_listener_b.clone(),
            restarted.address,
        ));
        wait_published(&restarted.registry, INSTALLATION_A).await;
        wait_published(&restarted.registry, INSTALLATION_B).await;
        assert_eq!(
            http_request(ingress.address, INSTALLATION_A, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"upstream-A"))
        );
        assert_eq!(
            http_request(ingress.address, INSTALLATION_B, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"upstream-B"))
        );
        shutdown_a.send(true).unwrap();
        shutdown_b.send(true).unwrap();
        timeout(Duration::from_secs(3), task_a)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        timeout(Duration::from_secs(3), task_b)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        wait_removed(&restarted.registry, INSTALLATION_A).await;
        wait_removed(&restarted.registry, INSTALLATION_B).await;
        stop_ingress(ingress).await;
        stop_task(restarted.task).await;
        proxy_a.take().unwrap().abort_and_wait().await;
        proxy_b.take().unwrap().abort_and_wait().await;
    })
    .await
    .expect("HTTP recovery scenarios timed out");
}

#[tokio::test]
async fn http_recovery_02_gateway_restart_retries_while_endpoint_is_unavailable() {
    timeout(Duration::from_secs(25), async {
        let upstream_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream_listener.local_addr().unwrap();
        tokio::spawn(upstream(
            upstream_listener,
            b"restarted-upstream",
            None,
            Arc::new(AtomicUsize::new(0)),
        ));
        let (identity, mut agents) = identities(&[INSTALLATION_A]);

        let reservation = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway_address = reservation.local_addr().unwrap();
        drop(reservation);
        let gateway = start_transport(gateway_address, identity.clone(), 1).await;
        let (shutdown, agent_task) = agent_supervisor(
            gateway.address,
            upstream_address,
            agents.pop().unwrap(),
            INSTALLATION_A,
        )
        .await;
        wait_published(&gateway.registry, INSTALLATION_A).await;
        let ingress = start_ingress(gateway.registry.clone()).await;
        assert_eq!(
            http_request(ingress.address, INSTALLATION_A, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"restarted-upstream"))
        );

        stop_ingress(ingress).await;
        stop_task(gateway.task).await;
        let old_registry = gateway.registry;
        stop_registry_sessions(&old_registry, &[INSTALLATION_A]).await;
        wait_removed(&old_registry, INSTALLATION_A).await;
        drop(old_registry);

        // Hold the exact transport endpoint while accepting and closing two real
        // Agent connection attempts. This observes retry activity during downtime.
        let unavailable = TcpListener::bind(gateway_address).await.unwrap();
        for _ in 0..2 {
            let (attempt, _) = timeout(Duration::from_secs(5), unavailable.accept())
                .await
                .expect("Agent did not retry while Gateway was unavailable")
                .unwrap();
            drop(attempt);
        }
        drop(unavailable);

        let restarted = start_transport(gateway_address, identity, 1).await;
        let ingress = start_ingress(restarted.registry.clone()).await;
        wait_published(&restarted.registry, INSTALLATION_A).await;
        let payload = Bytes::from_static(b"after-gateway-restart\0\xff");
        assert_eq!(
            http_request(
                ingress.address,
                INSTALLATION_A,
                Method::POST,
                payload.clone()
            )
            .await,
            (StatusCode::OK, payload)
        );

        shutdown.send(true).unwrap();
        timeout(Duration::from_secs(3), agent_task)
            .await
            .expect("Agent supervisor failed to terminate")
            .unwrap()
            .unwrap();
        wait_removed(&restarted.registry, INSTALLATION_A).await;
        stop_ingress(ingress).await;
        stop_task(restarted.task).await;
        drop(restarted.registry);
    })
    .await
    .expect("HTTP-RECOVERY-02 timed out");
}

#[tokio::test]
async fn heartbeat_03_05_06_silent_blackhole_shutdown_and_installation_isolation() {
    timeout(Duration::from_secs(35), async {
        let heartbeat = HeartbeatConfig {
            interval: Duration::from_millis(120),
            pong_timeout: Duration::from_millis(80),
        };
        let upstream_a = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_b = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_a_address = upstream_a.local_addr().unwrap();
        let upstream_b_address = upstream_b.local_addr().unwrap();
        let (release_stream, stream_gate) = tokio::sync::oneshot::channel();
        let upstream_a_task = tokio::spawn(upstream(
            upstream_a,
            b"heartbeat-A",
            Some(stream_gate),
            Arc::new(AtomicUsize::new(0)),
        ));
        let upstream_b_task = tokio::spawn(upstream(
            upstream_b,
            b"heartbeat-B",
            None,
            Arc::new(AtomicUsize::new(0)),
        ));

        let (identity, mut agents) = identities(&[INSTALLATION_A, INSTALLATION_B]);
        let reservation = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway_address = reservation.local_addr().unwrap();
        drop(reservation);
        let mut gateway =
            start_transport_with_heartbeat(gateway_address, identity, 2, heartbeat).await;

        let proxy_listener_a = Arc::new(TcpListener::bind("127.0.0.1:0").await.unwrap());
        let proxy_listener_b = Arc::new(TcpListener::bind("127.0.0.1:0").await.unwrap());
        let proxy_address_a = proxy_listener_a.local_addr().unwrap();
        let proxy_address_b = proxy_listener_b.local_addr().unwrap();
        let mut silent_proxy = SilentTcpProxy::start_on(proxy_listener_a.clone(), gateway.address);
        let mut proxy_b = Some(AbortableTcpProxy::start_on(
            proxy_listener_b.clone(),
            gateway.address,
        ));
        let (shutdown_a, task_a, mut agent_sessions_a) = observed_agent_supervisor(
            proxy_address_a,
            upstream_a_address,
            agents.remove(0),
            INSTALLATION_A,
            heartbeat,
        )
        .await;
        let (shutdown_b, task_b, mut agent_sessions_b) = observed_agent_supervisor(
            proxy_address_b,
            upstream_b_address,
            agents.remove(0),
            INSTALLATION_B,
            heartbeat,
        )
        .await;
        silent_proxy.wait_connected().await;
        wait_published(&gateway.registry, INSTALLATION_A).await;
        wait_published(&gateway.registry, INSTALLATION_B).await;

        let mut first_gateway_observer = timeout(Duration::from_secs(3), gateway.sessions.recv())
            .await
            .unwrap()
            .unwrap();
        let mut second_gateway_observer = timeout(Duration::from_secs(3), gateway.sessions.recv())
            .await
            .unwrap()
            .unwrap();
        let (mut gateway_a, mut gateway_b) =
            if first_gateway_observer.installation == INSTALLATION_A {
                (first_gateway_observer, second_gateway_observer)
            } else {
                std::mem::swap(&mut first_gateway_observer, &mut second_gateway_observer);
                (first_gateway_observer, second_gateway_observer)
            };
        assert_eq!(gateway_a.installation, INSTALLATION_A);
        assert_eq!(gateway_b.installation, INSTALLATION_B);
        let mut agent_a = timeout(Duration::from_secs(3), agent_sessions_a.recv())
            .await
            .unwrap()
            .unwrap();
        let mut agent_b = timeout(Duration::from_secs(3), agent_sessions_b.recv())
            .await
            .unwrap()
            .unwrap();

        // HEARTBEAT-01: both installed endpoints remain live while application-idle.
        let (stats_a, stats_b) = tokio::join!(
            agent_a.websocket.wait_for_heartbeats(2, 2),
            agent_b.websocket.wait_for_heartbeats(2, 2),
        );
        assert!(stats_a.pings_sent >= 2 && stats_a.matching_pongs_received >= 2);
        assert!(stats_b.pings_sent >= 2 && stats_b.matching_pongs_received >= 2);
        let ingress = start_ingress(gateway.registry.clone()).await;
        assert_eq!(
            http_request(ingress.address, INSTALLATION_A, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"heartbeat-A"))
        );
        assert_eq!(
            http_request(ingress.address, INSTALLATION_B, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"heartbeat-B"))
        );

        // HEARTBEAT-03: both directions are blackholed while the proxy retains both
        // accepted TCP sockets. Liveness, not a physical disconnect, ends the session.
        silent_proxy.set_mode(SilentProxyMode::Blackhole).await;
        assert!(silent_proxy.physical_sockets_open());
        let blackhole_started = tokio::time::Instant::now();
        timeout(Duration::from_secs(3), async {
            while gateway.registry.lookup(INSTALLATION_A).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .expect("blackholed installation A was not automatically cleaned up");
        assert!(
            blackhole_started.elapsed()
                <= heartbeat.interval + heartbeat.pong_timeout + Duration::from_millis(500)
        );
        assert!(gateway.registry.lookup(INSTALLATION_B).await.is_some());
        assert_eq!(
            http_request(
                ingress.address,
                INSTALLATION_B,
                Method::POST,
                Bytes::from_static(b"B-survives\0\xfe")
            )
            .await,
            (StatusCode::OK, Bytes::from_static(b"B-survives\0\xfe"))
        );
        timeout(Duration::from_secs(3), async {
            tokio::join!(
                agent_a.yamux.wait_terminated(),
                agent_a.websocket.clone().wait_terminated(),
                agent_a.forwarding.wait_stopped(),
                gateway_a.yamux.wait_terminated(),
                gateway_a.websocket.clone().wait_terminated(),
            );
        })
        .await
        .expect("failed Agent/Gateway heartbeat tasks did not terminate");
        assert!(silent_proxy.physical_sockets_open());
        silent_proxy.stop().await;

        // The existing supervisor reconnects through the same installation selector.
        let mut replacement_proxy_a = Some(AbortableTcpProxy::start_on(
            proxy_listener_a.clone(),
            gateway.address,
        ));
        wait_published(&gateway.registry, INSTALLATION_A).await;
        let mut replacement_gateway_a =
            next_gateway_observer(&mut gateway.sessions, INSTALLATION_A).await;
        agent_a = timeout(Duration::from_secs(3), agent_sessions_a.recv())
            .await
            .unwrap()
            .unwrap();
        assert_eq!(
            http_request(
                ingress.address,
                INSTALLATION_A,
                Method::POST,
                Bytes::from_static(b"A-restored\0\xff")
            )
            .await,
            (StatusCode::OK, Bytes::from_static(b"A-restored\0\xff"))
        );
        assert_eq!(
            http_request(ingress.address, INSTALLATION_B, Method::GET, Bytes::new()).await,
            (StatusCode::OK, Bytes::from_static(b"heartbeat-B"))
        );

        // HEARTBEAT-05: shutdown during an owned HTTP forwarding task cancels all
        // forwarding, Yamux, WebSocket and client work without leaving pumps detached.
        let (mut active_body, client_task) =
            start_streaming_request(ingress.address, INSTALLATION_A).await;
        let first_frame = timeout(Duration::from_secs(3), active_body.frame())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        assert!(!first_frame.into_data().unwrap().is_empty());
        agent_a.forwarding.wait_for_active(1).await;
        shutdown_a.send(true).unwrap();
        timeout(Duration::from_secs(3), task_a)
            .await
            .expect("Agent supervisor shutdown timed out")
            .unwrap()
            .unwrap();
        assert!(timeout(Duration::from_secs(3), active_body.collect())
            .await
            .unwrap()
            .is_err());
        timeout(Duration::from_secs(3), client_task)
            .await
            .expect("HTTP client task did not terminate after supervisor shutdown")
            .unwrap();
        timeout(Duration::from_secs(3), async {
            tokio::join!(
                agent_a.yamux.wait_terminated(),
                agent_a.websocket.clone().wait_terminated(),
                agent_a.forwarding.wait_stopped(),
                replacement_gateway_a.yamux.wait_terminated(),
                replacement_gateway_a.websocket.clone().wait_terminated(),
            );
        })
        .await
        .expect("shutdown left owned Agent/Gateway work active");
        wait_removed(&gateway.registry, INSTALLATION_A).await;

        shutdown_b.send(true).unwrap();
        timeout(Duration::from_secs(3), task_b)
            .await
            .expect("healthy installation B supervisor did not stop")
            .unwrap()
            .unwrap();
        timeout(Duration::from_secs(3), async {
            tokio::join!(
                agent_b.yamux.wait_terminated(),
                agent_b.websocket.clone().wait_terminated(),
                agent_b.forwarding.wait_stopped(),
                gateway_b.yamux.wait_terminated(),
                gateway_b.websocket.clone().wait_terminated(),
            );
        })
        .await
        .expect("installation B shutdown left owned work active");
        wait_removed(&gateway.registry, INSTALLATION_B).await;

        let _ = release_stream.send(());
        stop_ingress(ingress).await;
        stop_task(gateway.task).await;
        replacement_proxy_a.take().unwrap().abort_and_wait().await;
        proxy_b.take().unwrap().abort_and_wait().await;
        stop_task(upstream_a_task).await;
        stop_task(upstream_b_task).await;
    })
    .await
    .expect("HEARTBEAT-03/05/06 timed out");
}

#[tokio::test]
async fn heartbeat_04_each_one_way_silent_loss_times_out_and_recovers() {
    timeout(Duration::from_secs(30), async {
        let heartbeat = HeartbeatConfig {
            interval: Duration::from_millis(120),
            pong_timeout: Duration::from_millis(80),
        };
        for mode in [
            SilentProxyMode::BlockAgentToGateway,
            SilentProxyMode::BlockGatewayToAgent,
        ] {
            let upstream_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let upstream_address = upstream_listener.local_addr().unwrap();
            let upstream_task = tokio::spawn(upstream(
                upstream_listener,
                b"one-way-recovered",
                None,
                Arc::new(AtomicUsize::new(0)),
            ));
            let (identity, mut agents) = identities(&[INSTALLATION_A]);
            let reservation = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let gateway_address = reservation.local_addr().unwrap();
            drop(reservation);
            let mut gateway =
                start_transport_with_heartbeat(gateway_address, identity, 1, heartbeat).await;
            let proxy_listener = Arc::new(TcpListener::bind("127.0.0.1:0").await.unwrap());
            let proxy_address = proxy_listener.local_addr().unwrap();
            let mut silent_proxy =
                SilentTcpProxy::start_on(proxy_listener.clone(), gateway.address);
            let (shutdown, agent_task, mut agent_sessions) = observed_agent_supervisor(
                proxy_address,
                upstream_address,
                agents.remove(0),
                INSTALLATION_A,
                heartbeat,
            )
            .await;
            silent_proxy.wait_connected().await;
            wait_published(&gateway.registry, INSTALLATION_A).await;
            let mut gateway_session = timeout(Duration::from_secs(3), gateway.sessions.recv())
                .await
                .unwrap()
                .unwrap();
            let mut agent_session = timeout(Duration::from_secs(3), agent_sessions.recv())
                .await
                .unwrap()
                .unwrap();
            let ingress = start_ingress(gateway.registry.clone()).await;
            assert_eq!(
                http_request(ingress.address, INSTALLATION_A, Method::GET, Bytes::new()).await,
                (StatusCode::OK, Bytes::from_static(b"one-way-recovered"))
            );

            silent_proxy.set_mode(mode).await;
            assert!(silent_proxy.physical_sockets_open());
            let started = tokio::time::Instant::now();
            wait_removed(&gateway.registry, INSTALLATION_A).await;
            assert!(
                started.elapsed()
                    <= heartbeat.interval + heartbeat.pong_timeout + Duration::from_millis(500)
            );
            timeout(Duration::from_secs(3), async {
                tokio::join!(
                    agent_session.yamux.wait_terminated(),
                    agent_session.websocket.clone().wait_terminated(),
                    agent_session.forwarding.wait_stopped(),
                    gateway_session.yamux.wait_terminated(),
                    gateway_session.websocket.clone().wait_terminated(),
                );
            })
            .await
            .expect("one-way loss did not terminate both transport owners");
            silent_proxy.stop().await;

            let mut replacement_proxy = Some(AbortableTcpProxy::start_on(
                proxy_listener.clone(),
                gateway.address,
            ));
            wait_published(&gateway.registry, INSTALLATION_A).await;
            let mut replacement_gateway =
                next_gateway_observer(&mut gateway.sessions, INSTALLATION_A).await;
            agent_session = timeout(Duration::from_secs(3), agent_sessions.recv())
                .await
                .unwrap()
                .unwrap();
            assert_eq!(
                http_request(
                    ingress.address,
                    INSTALLATION_A,
                    Method::POST,
                    Bytes::from_static(b"one-way\0payload\xff"),
                )
                .await,
                (StatusCode::OK, Bytes::from_static(b"one-way\0payload\xff"))
            );

            shutdown.send(true).unwrap();
            timeout(Duration::from_secs(3), agent_task)
                .await
                .unwrap()
                .unwrap()
                .unwrap();
            timeout(Duration::from_secs(3), async {
                tokio::join!(
                    agent_session.yamux.wait_terminated(),
                    agent_session.websocket.clone().wait_terminated(),
                    agent_session.forwarding.wait_stopped(),
                    replacement_gateway.yamux.wait_terminated(),
                    replacement_gateway.websocket.clone().wait_terminated(),
                );
            })
            .await
            .expect("reconnected one-way test session did not stop cleanly");
            wait_removed(&gateway.registry, INSTALLATION_A).await;
            stop_ingress(ingress).await;
            stop_task(gateway.task).await;
            replacement_proxy.take().unwrap().abort_and_wait().await;
            stop_task(upstream_task).await;
        }
    })
    .await
    .expect("HEARTBEAT-04 timed out");
}
