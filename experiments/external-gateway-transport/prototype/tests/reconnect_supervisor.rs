use external_gateway_transport_prototype::{
    active_tunnel_registry::ActiveTunnelRegistry,
    authenticated_registration::register_gateway_connection,
    certificate_identity::CertificateFingerprint,
    installation_registry::{InstallationRegistry, InstallationRegistryEntryConfig},
    reconnect_supervisor::{AgentReconnectSupervisor, RetryPolicy, SupervisorSessionObservers},
    tls::{agent_client_config, trusted_roots, AgentMtlsAcceptor},
};
use futures_util::{
    io::{AsyncReadExt, AsyncWriteExt},
    FutureExt,
};
use rcgen::{
    BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use rustls::pki_types::CertificateDer;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::{mpsc, watch};
use tokio::{net::TcpListener, time::timeout};
use uuid::Uuid;
#[allow(dead_code)] // This scenario uses start_on; other suites exercise start.
mod common;
use common::abortable_tcp_proxy::AbortableTcpProxy;

const INSTALLATION: Uuid = Uuid::from_u128(0x11111111111141118111111111111111);
const TENANT: Uuid = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);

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
