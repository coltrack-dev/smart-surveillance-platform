use external_gateway_transport_prototype::{
    active_tunnel_registry::ActiveTunnelRegistry,
    authenticated_registration::{register_gateway_connection, AuthenticatedRegistrationError},
    certificate_identity::CertificateFingerprint,
    installation_registry::{InstallationRegistry, InstallationRegistryEntryConfig},
    reconnect_supervisor::{AgentReconnectSupervisor, RetryPolicy, SupervisorSessionObservers},
    tls::{agent_client_config, trusted_roots, AgentMtlsAcceptor},
};
use futures_util::{
    io::{AsyncReadExt, AsyncWriteExt},
    FutureExt, StreamExt,
};
use rcgen::{
    BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use rustls::pki_types::CertificateDer;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::AsyncReadExt as TokioAsyncReadExt;
use tokio::sync::{mpsc, watch};
use tokio::{net::TcpListener, time::timeout};
use uuid::Uuid;
#[allow(dead_code)] // This scenario uses start_on; other suites exercise start.
mod common;
use common::abortable_tcp_proxy::AbortableTcpProxy;

const INSTALLATION: Uuid = Uuid::from_u128(0x11111111111141118111111111111111);
const TENANT: Uuid = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);

struct TlsFixture {
    acceptor: Arc<AgentMtlsAcceptor>,
    connector: tokio_rustls::TlsConnector,
    unauthorized_connector: tokio_rustls::TlsConnector,
    fingerprint: CertificateFingerprint,
    authorization: Arc<InstallationRegistry>,
}

fn tls_fixture() -> TlsFixture {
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
    let mut agent_params = CertificateParams::new(vec!["reconnect-agent".into()]).unwrap();
    agent_params
        .extended_key_usages
        .push(ExtendedKeyUsagePurpose::ClientAuth);
    let agent_key = KeyPair::generate().unwrap();
    let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
    let fingerprint = CertificateFingerprint::from_der(agent_cert.der().as_ref());
    let mut unauthorized_params = CertificateParams::new(vec!["unlisted-agent".into()]).unwrap();
    unauthorized_params
        .extended_key_usages
        .push(ExtendedKeyUsagePurpose::ClientAuth);
    let unauthorized_key = KeyPair::generate().unwrap();
    let unauthorized_cert = unauthorized_params
        .signed_by(&unauthorized_key, &issuer)
        .unwrap();
    let ca_der = ca.der().clone();
    TlsFixture {
        acceptor: Arc::new(
            AgentMtlsAcceptor::new(
                vec![gateway_cert.der().clone(), ca_der.clone()],
                gateway_key.into(),
                trusted_roots([ca_der.clone()]).unwrap(),
            )
            .unwrap(),
        ),
        connector: tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der.clone()]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        ),
        unauthorized_connector: tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der.clone()]).unwrap(),
                vec![unauthorized_cert.der().clone()],
                unauthorized_key.into(),
            )
            .unwrap(),
        ),
        fingerprint,
        authorization: Arc::new(
            InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
                INSTALLATION.to_string(),
                vec![TENANT.to_string()],
                true,
                vec![fingerprint.to_hex()],
            )])
            .unwrap(),
        ),
    }
}

fn supervisor(
    gateway: std::net::SocketAddr,
    connector: tokio_rustls::TlsConnector,
    retry: RetryPolicy,
) -> AgentReconnectSupervisor {
    AgentReconnectSupervisor {
        gateway,
        gateway_hostname: "localhost".into(),
        websocket_uri: "wss://localhost/supervisor".into(),
        installation_id: INSTALLATION,
        upstream: gateway,
        connector,
        retry,
    }
}

fn focused_retry_policy() -> RetryPolicy {
    RetryPolicy {
        initial: Duration::from_millis(30),
        maximum: Duration::from_millis(60),
        stable_session: Duration::from_secs(30),
        jitter_fraction: 0.0,
    }
}

#[derive(Clone, Copy)]
enum HandshakeStage {
    Tls,
    WebSocket,
    Registration,
}

async fn shutdown_during_handshake(stage: HandshakeStage) {
    let fixture = tls_fixture();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let supervisor = AgentReconnectSupervisor {
        gateway: address,
        gateway_hostname: "localhost".into(),
        websocket_uri: "wss://localhost/supervisor".into(),
        installation_id: INSTALLATION,
        upstream: address,
        connector: fixture.connector,
        retry: RetryPolicy::default(),
    };
    let (shutdown, shutdown_rx) = watch::channel(false);
    let (sessions_tx, mut sessions_rx) = mpsc::channel(2);
    let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();
    let task = tokio::spawn(supervisor.run_observed(shutdown_rx, sessions_tx));
    let (tcp, _) = timeout(Duration::from_secs(2), listener.accept())
        .await
        .expect("Agent did not connect")
        .unwrap();

    match stage {
        HandshakeStage::Tls => {
            let mut tcp = tcp;
            let mut hello = [0; 6];
            timeout(Duration::from_secs(2), tcp.read_exact(&mut hello))
                .await
                .expect("ClientHello was not observed")
                .unwrap();
            assert_eq!(hello[0], 0x16, "expected a TLS handshake record");
            shutdown.send(true).unwrap();
            timeout(Duration::from_secs(1), task)
                .await
                .expect("TLS handshake shutdown was unbounded")
                .unwrap()
                .unwrap();
            timeout(Duration::from_secs(1), async {
                let mut byte = [0];
                loop {
                    if tcp.read(&mut byte).await.unwrap() == 0 {
                        break;
                    }
                }
            })
            .await
            .expect("TCP transport did not close after TLS cancellation");
        }
        HandshakeStage::WebSocket => {
            let verified = timeout(Duration::from_secs(2), fixture.acceptor.accept(tcp))
                .await
                .expect("authenticated TLS did not complete")
                .unwrap();
            let (mut tls, _) = verified.into_parts();
            let mut request = Vec::new();
            timeout(Duration::from_secs(2), async {
                loop {
                    let mut byte = [0];
                    tls.read_exact(&mut byte).await.unwrap();
                    request.push(byte[0]);
                    if request.ends_with(b"\r\n\r\n") {
                        break;
                    }
                }
            })
            .await
            .expect("WebSocket upgrade request was not observed");
            assert!(request.starts_with(b"GET /supervisor "));
            shutdown.send(true).unwrap();
            timeout(Duration::from_secs(1), task)
                .await
                .expect("WebSocket upgrade shutdown was unbounded")
                .unwrap()
                .unwrap();
            let mut byte = [0];
            let closed = timeout(Duration::from_secs(1), tls.read(&mut byte))
                .await
                .expect("TLS transport did not close after upgrade cancellation");
            assert!(closed.map(|count| count == 0).unwrap_or(true));
        }
        HandshakeStage::Registration => {
            let verified = timeout(Duration::from_secs(2), fixture.acceptor.accept(tcp))
                .await
                .expect("authenticated TLS did not complete")
                .unwrap();
            let (tls, _) = verified.into_parts();
            let mut websocket = timeout(
                Duration::from_secs(2),
                tokio_tungstenite::accept_async_with_config(
                    tls,
                    Some(external_gateway_transport_prototype::ws_stream::websocket_config()),
                ),
            )
            .await
            .expect("WebSocket upgrade timed out")
            .unwrap();
            let frame = timeout(Duration::from_secs(2), websocket.next())
                .await
                .expect("registration request frame was not observed")
                .unwrap()
                .unwrap();
            assert!(matches!(
                frame,
                tokio_tungstenite::tungstenite::Message::Binary(_)
            ));
            shutdown.send(true).unwrap();
            timeout(Duration::from_secs(1), task)
                .await
                .expect("registration shutdown was unbounded")
                .unwrap()
                .unwrap();
            let closed = timeout(Duration::from_secs(1), websocket.next())
                .await
                .expect("WebSocket transport did not close after registration cancellation");
            assert!(matches!(
                closed,
                None | Some(Err(_)) | Some(Ok(tokio_tungstenite::tungstenite::Message::Close(_)))
            ));
        }
    }

    assert!(
        sessions_rx.try_recv().is_err(),
        "session was published before ACK"
    );
    assert!(registry.lookup(INSTALLATION).await.is_none());
    assert!(
        timeout(Duration::from_millis(650), listener.accept())
            .await
            .is_err(),
        "supervisor made another connection attempt after shutdown"
    );
}

#[tokio::test]
async fn shutdown_cancels_tls_handshake() {
    shutdown_during_handshake(HandshakeStage::Tls).await;
}

#[tokio::test]
async fn shutdown_cancels_websocket_upgrade() {
    shutdown_during_handshake(HandshakeStage::WebSocket).await;
}

#[tokio::test]
async fn shutdown_cancels_registration_waiting_for_ack() {
    shutdown_during_handshake(HandshakeStage::Registration).await;
}

#[tokio::test]
async fn supervisor_06_unauthorized_agent_is_rejected_before_publication() {
    timeout(Duration::from_secs(8), async {
        let fixture = tls_fixture();
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();
        let supervisor = supervisor(
            address,
            fixture.unauthorized_connector,
            focused_retry_policy(),
        );
        let (shutdown, shutdown_rx) = watch::channel(false);
        let (sessions_tx, mut sessions_rx) = mpsc::channel(2);
        let task = tokio::spawn(supervisor.run_observed(shutdown_rx, sessions_tx));
        let mut previous_rejection = None;

        for attempt in 0..3 {
            let (tcp, _) = timeout(Duration::from_secs(2), listener.accept())
                .await
                .expect("unauthorized Agent did not retry")
                .unwrap();
            let accepted_at = tokio::time::Instant::now();
            if let Some((rejected_at, expected)) = previous_rejection {
                let gap = accepted_at.duration_since(rejected_at);
                assert!(
                    gap >= expected && gap < expected + Duration::from_millis(250),
                    "retry gap after Gateway rejection {gap:?} was outside bounded policy around {expected:?}"
                );
            }
            let rejected = timeout(
                Duration::from_secs(2),
                register_gateway_connection(tcp, &fixture.acceptor, &fixture.authorization),
            )
            .await
            .expect("Gateway authentication decision timed out");
            assert!(
                matches!(rejected, Err(AuthenticatedRegistrationError::Unauthorized(_))),
                "valid CA certificate outside the installation registry was not rejected before registration"
            );
            assert!(registry.lookup(INSTALLATION).await.is_none());
            assert!(sessions_rx.try_recv().is_err());
            previous_rejection = Some((
                tokio::time::Instant::now(),
                Duration::from_millis(if attempt == 0 { 30 } else { 60 }),
            ));
        }

        shutdown.send(true).unwrap();
        timeout(Duration::from_secs(1), task)
            .await
            .expect("unauthorized Agent supervisor did not stop")
            .unwrap()
            .unwrap();
        assert!(sessions_rx.recv().await.is_none());
        assert!(registry.lookup(INSTALLATION).await.is_none());
        assert!(timeout(Duration::from_millis(200), listener.accept())
            .await
            .is_err());
    })
    .await
    .expect("SUPERVISOR-06 unauthorized Agent acceptance timed out");
}

#[tokio::test]
async fn supervisor_06_duplicate_active_installation_is_rejected() {
    timeout(Duration::from_secs(12), async {
        let fixture = tls_fixture();
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let registry = Arc::new(ActiveTunnelRegistry::with_capacity(1).unwrap());
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let mut first_config = supervisor(address, fixture.connector.clone(), focused_retry_policy());
        first_config.upstream = upstream.local_addr().unwrap();
        let (first_shutdown, first_shutdown_rx) = watch::channel(false);
        let (first_sessions_tx, mut first_sessions_rx) = mpsc::channel(2);
        let first_task = tokio::spawn(first_config.run_observed(first_shutdown_rx, first_sessions_tx));

        let (first_tcp, _) = timeout(Duration::from_secs(2), listener.accept())
            .await
            .expect("authorized Agent did not connect")
            .unwrap();
        let first_registered = timeout(
            Duration::from_secs(2),
            register_gateway_connection(
                first_tcp,
                &fixture.acceptor,
                &fixture.authorization,
            ),
        )
        .await
        .expect("first registration timed out")
        .unwrap();
        // The Gateway helper returns only after sending registration ACK. Publication is a
        // separate ownership decision and has not happened at this checkpoint.
        assert!(registry.lookup(INSTALLATION).await.is_none());
        let first_session = first_registered.into_authorized_yamux_session();
        let mut first_gateway_observer = first_session.observer();
        let first_handle = registry.publish(first_session).await.unwrap();
        assert_eq!(first_handle.certificate_fingerprint(), fixture.fingerprint);
        let first_agent_observer = timeout(Duration::from_secs(2), first_sessions_rx.recv())
            .await
            .unwrap()
            .unwrap();

        let (first_stream, mut first_upstream) = exchange(
            &first_handle,
            &upstream,
            b"original-before-duplicate\0\xff\x80",
            b"original-reply-before\0\xfe",
        )
        .await;

        let second_config = supervisor(
            address,
            fixture.connector.clone(),
            RetryPolicy {
                initial: Duration::from_millis(100),
                maximum: Duration::from_millis(100),
                stable_session: Duration::from_secs(30),
                jitter_fraction: 0.0,
            },
        );
        let (second_shutdown, second_shutdown_rx) = watch::channel(false);
        let (second_sessions_tx, mut second_sessions_rx) = mpsc::channel(4);
        let second_task = tokio::spawn(second_config.run_observed(second_shutdown_rx, second_sessions_tx));

        let mut duplicate_attempts = 0;
        for _ in 0..3 {
            let (second_tcp, _) = timeout(Duration::from_secs(2), listener.accept())
                .await
                .expect("second supervisor did not make a repeated connection attempt")
                .unwrap();
            let second_registered = timeout(
                Duration::from_secs(2),
                register_gateway_connection(
                    second_tcp,
                    &fixture.acceptor,
                    &fixture.authorization,
                ),
            )
            .await
            .expect("duplicate Agent registration timed out")
            .unwrap();
            // Receiving the Agent observer proves its registration ACK was accepted. The
            // registry still points at the original session until the explicit publish call.
            let rejected_agent_observer = timeout(Duration::from_secs(2), second_sessions_rx.recv())
                .await
                .unwrap()
                .unwrap();
            let existing = registry.lookup(INSTALLATION).await.unwrap();
            assert_eq!(existing.certificate_fingerprint(), fixture.fingerprint);
            let second_session = second_registered.into_authorized_yamux_session();
            let mut rejected_gateway_observer = second_session.observer();
            assert!(matches!(
                registry.publish(second_session).await,
                Err(external_gateway_transport_prototype::active_tunnel_registry::ActiveTunnelRegistryError::DuplicateInstallation)
            ));
            duplicate_attempts += 1;
            timeout(Duration::from_secs(2), rejected_gateway_observer.wait_terminated())
                .await
                .expect("rejected Gateway Yamux session did not terminate");
            timeout(Duration::from_secs(2), stopped(rejected_agent_observer))
                .await
                .expect("rejected duplicate session tasks did not terminate");
            assert_eq!(registry.lookup(INSTALLATION).await.unwrap().certificate_fingerprint(), fixture.fingerprint);
        }
        assert_eq!(duplicate_attempts, 3);

        // Stop the retrying duplicate supervisor before its next bounded retry delay expires.
        second_shutdown.send(true).unwrap();
        timeout(Duration::from_secs(3), second_task)
            .await
            .expect("second supervisor shutdown timed out")
            .unwrap()
            .unwrap();
        assert!(second_sessions_rx.recv().await.is_none());

        let (second_stream, mut second_upstream) = exchange(
            &first_handle,
            &upstream,
            b"original-after-duplicates\0\x81\xff",
            b"original-reply-after\0\x82\xfe",
        )
        .await;
        // Keep both successful original streams active while both owners shut down.
        first_shutdown.send(true).unwrap();
        timeout(Duration::from_secs(3), first_task)
            .await
            .expect("first supervisor shutdown timed out")
            .unwrap()
            .unwrap();
        timeout(Duration::from_secs(3), stopped(first_agent_observer))
            .await
            .expect("original Agent session tasks did not terminate");
        timeout(Duration::from_secs(3), first_gateway_observer.wait_terminated())
            .await
            .expect("original Gateway session did not terminate");

        let mut byte = [0];
        assert_eq!(first_upstream.read(&mut byte).await.unwrap(), 0);
        assert_eq!(second_upstream.read(&mut byte).await.unwrap(), 0);
        timeout(Duration::from_secs(2), async {
            while registry.lookup(INSTALLATION).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .expect("original registry entry was not released");
        assert!(first_sessions_rx.recv().await.is_none());
        assert!(timeout(Duration::from_millis(250), listener.accept())
            .await
            .is_err());
        drop((first_stream, second_stream));
    })
    .await
    .expect("SUPERVISOR-06 duplicate installation acceptance timed out");
}

async fn stopped(mut observers: SupervisorSessionObservers) {
    observers.yamux.wait_terminated().await;
    observers.websocket.wait_terminated().await;
    let state = observers.forwarding.wait_stopped().await;
    assert_eq!(state.active_stream_tasks, 0);
}

#[tokio::test]
async fn supervisor_01_and_03_authenticated_autonomous_reconnect() {
    timeout(Duration::from_secs(20), async {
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
        let mut agent_params = CertificateParams::new(vec!["reconnect-agent".into()]).unwrap();
        agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        agent_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let agent_key = KeyPair::generate().unwrap();
        let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
        let fingerprint = CertificateFingerprint::from_der(agent_cert.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = std::sync::Arc::new(
            InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
                INSTALLATION.to_string(),
                vec![TENANT.to_string()],
                true,
                vec![fingerprint.to_hex()],
            )])
            .unwrap(),
        );
        let acceptor = std::sync::Arc::new(
            AgentMtlsAcceptor::new(
                vec![gateway_cert.der().clone(), ca_der.clone()],
                gateway_key.into(),
                trusted_roots([ca_der.clone()]).unwrap(),
            )
            .unwrap(),
        );
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );

        let registry = Arc::new(ActiveTunnelRegistry::with_capacity(1).unwrap());
        let gateway = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let target = gateway.local_addr().unwrap();
        let proxy_listener = Arc::new(TcpListener::bind("127.0.0.1:0").await.unwrap());
        let proxy_address = proxy_listener.local_addr().unwrap();
        let first_proxy = AbortableTcpProxy::start_on(proxy_listener.clone(), target);
        let (published_tx, mut publications) = mpsc::channel(2);
        let (continue_tx, continue_rx) = tokio::sync::oneshot::channel();
        let gateway_registry = registry.clone();
        let gateway_task = tokio::spawn(async move {
            let mut gate = Some(continue_rx);
            for generation in 0..2 {
                if generation == 1 {
                    gate.take().unwrap().await.unwrap();
                }
                let (tcp, _) = gateway.accept().await.unwrap();
                // Each iteration independently runs mandatory mTLS and registry authorization.
                let registered = register_gateway_connection(tcp, &acceptor, &authorization)
                    .await
                    .unwrap();
                assert_eq!(registered.certificate_fingerprint(), fingerprint);
                assert_eq!(
                    registered.installation().installation_id().as_uuid(),
                    INSTALLATION
                );
                let session = registered.into_authorized_yamux_session();
                let observer = session.observer();
                let handle = gateway_registry.publish(session).await.unwrap();
                published_tx.send((handle, observer)).await.unwrap();
            }
            gateway
        });
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let supervisor = AgentReconnectSupervisor {
            gateway: proxy_address,
            gateway_hostname: "localhost".into(),
            websocket_uri: "wss://localhost/supervisor".into(),
            installation_id: INSTALLATION,
            upstream: upstream.local_addr().unwrap(),
            connector,
            retry: RetryPolicy::default(),
        };
        let (shutdown, shutdown_rx) = watch::channel(false);
        let (observations_tx, mut observations) = mpsc::channel(2);
        let supervisor_task = tokio::spawn(supervisor.run_observed(shutdown_rx, observations_tx));
        let (old, mut old_gateway) = publications.recv().await.unwrap();
        assert!(registry.lookup(INSTALLATION).await.is_some());
        let mut old_agent = observations.recv().await.unwrap();
        let (first_stream, mut first_upstream) = exchange(
            &old,
            &upstream,
            b"initial\0\xff\x80",
            b"initial-reply\0\xfe",
        )
        .await;
        assert_eq!(
            old_agent
                .forwarding
                .wait_for_active(1)
                .await
                .active_stream_tasks,
            1
        );
        first_proxy.abort_and_wait().await;
        timeout(Duration::from_secs(3), old_gateway.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), stopped(old_agent))
            .await
            .expect("old Agent tasks did not stop");
        timeout(Duration::from_secs(3), async {
            while registry.lookup(INSTALLATION).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .expect("automatic cleanup missing");
        assert!(registry.lookup(INSTALLATION).await.is_none());
        let mut byte = [0];
        assert_eq!(
            tokio::io::AsyncReadExt::read(&mut first_upstream, &mut byte)
                .await
                .unwrap(),
            0
        );
        drop((first_stream, first_upstream));
        // No replacement Agent is created by the test. Release only the Gateway and proxy.
        let second_proxy = AbortableTcpProxy::start_on(proxy_listener.clone(), target);
        continue_tx.send(()).unwrap();
        let (replacement, mut new_gateway) = publications.recv().await.unwrap();
        let mut new_agent = observations.recv().await.unwrap();
        assert!(old.open_stream().await.is_err());
        assert!(registry.lookup(INSTALLATION).await.is_some());
        let (second_stream, mut second_upstream) = exchange(
            &replacement,
            &upstream,
            b"replacement\0\x81\xff",
            b"reply\0\xfe\x82",
        )
        .await;
        assert_eq!(
            new_agent
                .forwarding
                .wait_for_active(1)
                .await
                .active_stream_tasks,
            1
        );
        // Keep forwarding active while shutting down the supervisor.
        shutdown.send(true).unwrap();
        timeout(Duration::from_secs(3), supervisor_task)
            .await
            .expect("supervisor shutdown timed out")
            .unwrap()
            .unwrap();
        timeout(Duration::from_secs(3), stopped(new_agent))
            .await
            .expect("replacement Agent tasks did not stop");
        timeout(Duration::from_secs(3), new_gateway.wait_terminated())
            .await
            .unwrap();
        assert_eq!(
            tokio::io::AsyncReadExt::read(&mut second_upstream, &mut byte)
                .await
                .unwrap(),
            0
        );
        timeout(Duration::from_secs(3), async {
            while registry.lookup(INSTALLATION).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .unwrap();
        assert!(observations.recv().await.is_none());
        let gateway = gateway_task.await.unwrap();
        assert!(proxy_listener.accept().now_or_never().is_none());
        second_proxy.abort_and_wait().await;
        drop((second_stream, second_upstream, gateway));
    })
    .await
    .expect("SUPERVISOR-01/03 acceptance timed out");
}

#[tokio::test]
async fn supervisor_02_gateway_initially_unavailable() {
    timeout(Duration::from_secs(20), async {
        // Reserve the configured address so refused connects are deterministically
        // observed, then release it before starting the Gateway on that same address.
        let reservation = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = reservation.local_addr().unwrap();
        let ca_params = {
            let mut p = CertificateParams::new(Vec::<String>::new()).unwrap();
            p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
            p.key_usages = vec![
                KeyUsagePurpose::DigitalSignature,
                KeyUsagePurpose::KeyCertSign,
            ];
            p
        };
        let ca_key = KeyPair::generate().unwrap();
        let ca = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let mut gp = CertificateParams::new(vec!["localhost".into()]).unwrap();
        gp.extended_key_usages
            .push(ExtendedKeyUsagePurpose::ServerAuth);
        let gk = KeyPair::generate().unwrap();
        let gc = gp.signed_by(&gk, &issuer).unwrap();
        let mut ap = CertificateParams::new(vec!["agent".into()]).unwrap();
        ap.extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let ak = KeyPair::generate().unwrap();
        let ac = ap.signed_by(&ak, &issuer).unwrap();
        let fingerprint = CertificateFingerprint::from_der(ac.der().as_ref());
        let ca_der = ca.der().clone();
        let auth = Arc::new(
            InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
                INSTALLATION.to_string(),
                vec![TENANT.to_string()],
                true,
                vec![fingerprint.to_hex()],
            )])
            .unwrap(),
        );
        let acceptor = Arc::new(
            AgentMtlsAcceptor::new(
                vec![gc.der().clone(), ca_der.clone()],
                gk.into(),
                trusted_roots([ca_der.clone()]).unwrap(),
            )
            .unwrap(),
        );
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![ac.der().clone()],
                ak.into(),
            )
            .unwrap(),
        );
        let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let registry = Arc::new(ActiveTunnelRegistry::with_capacity(1).unwrap());
        let supervisor = AgentReconnectSupervisor {
            gateway: address,
            gateway_hostname: "localhost".into(),
            websocket_uri: "wss://localhost/unavailable".into(),
            installation_id: INSTALLATION,
            upstream: upstream.local_addr().unwrap(),
            connector,
            retry: RetryPolicy::default(),
        };
        let (shutdown, shutdown_rx) = watch::channel(false);
        let (observe_tx, mut observe_rx) = mpsc::channel(2);
        let agent_task = tokio::spawn(supervisor.run_observed(shutdown_rx, observe_tx));
        // Accept and close one connection attempt; receipt proves Agent tried while
        // the Gateway was unavailable. The close guarantees retry without a sleep.
        let (attempt, _) = reservation.accept().await.unwrap();
        drop(attempt);
        drop(reservation);
        assert!(registry.lookup(INSTALLATION).await.is_none());
        let gateway = TcpListener::bind(address).await.unwrap();
        let (published_tx, mut published_rx) = mpsc::channel(1);
        let gr = registry.clone();
        let gateway_task = tokio::spawn(async move {
            let (tcp, _) = gateway.accept().await.unwrap();
            let registered = register_gateway_connection(tcp, &acceptor, &auth)
                .await
                .unwrap();
            assert_eq!(registered.certificate_fingerprint(), fingerprint);
            let session = registered.into_authorized_yamux_session();
            let observer = session.observer();
            let handle = gr.publish(session).await.unwrap();
            published_tx.send((handle, observer)).await.unwrap();
            gateway
        });
        let (handle, mut gateway_observer) = timeout(Duration::from_secs(8), published_rx.recv())
            .await
            .unwrap()
            .unwrap();
        assert!(registry.lookup(INSTALLATION).await.is_some());
        let agent_observers = timeout(Duration::from_secs(2), observe_rx.recv())
            .await
            .unwrap()
            .unwrap();
        let (_stream, mut tcp) = exchange(
            &handle,
            &upstream,
            b"available\0\xff\x91",
            b"gateway-ready\0\x80",
        )
        .await;
        shutdown.send(true).unwrap();
        timeout(Duration::from_secs(3), agent_task)
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        timeout(Duration::from_secs(3), stopped(agent_observers))
            .await
            .unwrap();
        timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
            .await
            .unwrap();
        let mut byte = [0];
        assert_eq!(
            tokio::io::AsyncReadExt::read(&mut tcp, &mut byte)
                .await
                .unwrap(),
            0
        );
        timeout(Duration::from_secs(3), async {
            while registry.lookup(INSTALLATION).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .unwrap();
        drop(gateway_task.await.unwrap());
    })
    .await
    .expect("SUPERVISOR-02 acceptance timed out");
}

async fn exchange(
    handle: &external_gateway_transport_prototype::active_tunnel_registry::ActiveTunnelHandle,
    upstream: &TcpListener,
    request: &[u8],
    response: &[u8],
) -> (
    external_gateway_transport_prototype::yamux_session::ManagedStream,
    tokio::net::TcpStream,
) {
    let mut stream = handle.open_stream().await.unwrap();
    stream.write_all(request).await.unwrap();
    let (mut tcp, _) = upstream.accept().await.unwrap();
    let mut received = vec![0; request.len()];
    tokio::io::AsyncReadExt::read_exact(&mut tcp, &mut received)
        .await
        .unwrap();
    assert_eq!(received, request);
    tokio::io::AsyncWriteExt::write_all(&mut tcp, response)
        .await
        .unwrap();
    let mut received = vec![0; response.len()];
    stream.read_exact(&mut received).await.unwrap();
    assert_eq!(received, response);
    (stream, tcp)
}
