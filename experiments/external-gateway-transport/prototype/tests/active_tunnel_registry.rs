use external_gateway_transport_prototype::{
    active_tunnel_registry::{ActiveTunnelRegistry, ActiveTunnelRegistryError},
    authenticated_registration::{register_agent_connection, register_gateway_connection},
    certificate_identity::CertificateFingerprint,
    installation_registry::{InstallationRegistry, InstallationRegistryEntryConfig},
    tls::{agent_client_config, trusted_roots, AgentMtlsAcceptor},
    ws_stream::{WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::YamuxSession,
};
use futures_util::io::{AsyncReadExt, AsyncWriteExt};
use rcgen::{
    BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use rustls::pki_types::CertificateDer;
use std::time::Duration;
use tokio::{net::TcpListener, time::timeout};
use uuid::Uuid;
use yamux::Mode;

const INSTALLATION: Uuid = Uuid::from_u128(0x11111111111141118111111111111111);
const TENANT: Uuid = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
const INSTALLATION_B: Uuid = Uuid::from_u128(0x22222222222242228222222222222222);
const TENANT_B: Uuid = Uuid::from_u128(0xbbbbbbbbbbbb4bbb8bbbbbbbbbbbbbbb);

#[tokio::test]
async fn active_tunnel_01_publishes_authenticated_session() {
    timeout(Duration::from_secs(10), async {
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

        let mut agent_params = CertificateParams::new(vec!["agent-test".into()]).unwrap();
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
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (tcp, _) = listener.accept().await.unwrap();
            register_gateway_connection(tcp, &acceptor, &authorization)
                .await
                .unwrap()
                .into_authorized_yamux_session()
        });
        let agent_ws = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/agent-tunnel",
            INSTALLATION,
        )
        .await
        .unwrap();
        let session = gateway_task.await.unwrap();
        let registry = ActiveTunnelRegistry::new();
        assert!(registry
            .lookup(Uuid::from_u128(0x99999999999949999999999999999999))
            .await
            .is_none());
        let handle = registry.publish(session).await.unwrap();

        assert_eq!(
            handle.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(handle.certificate_fingerprint(), fingerprint);
        let looked_up = registry.lookup(INSTALLATION).await.unwrap();
        assert_eq!(
            looked_up
                .installation()
                .tenant_ids()
                .iter()
                .map(|id| id.as_uuid())
                .collect::<Vec<_>>(),
            vec![TENANT]
        );
        assert_eq!(looked_up.certificate_fingerprint(), fingerprint);
        drop(handle);
        drop(registry);
        drop(agent_ws);
    })
    .await
    .expect("ACTIVE-TUNNEL-01 timed out");
}

#[tokio::test]
async fn active_tunnel_02_rejects_duplicate_without_changing_original_handle() {
    timeout(Duration::from_secs(12), async {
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
        let mut agent_params = CertificateParams::new(vec!["agent-test".into()]).unwrap();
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
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let mut sessions = Vec::new();
            for _ in 0..2 {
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
        let agent_ws_a = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/agent-a",
            INSTALLATION,
        )
        .await
        .unwrap();
        let agent_ws_b = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/agent-b",
            INSTALLATION,
        )
        .await
        .unwrap();
        let mut sessions = gateway_task.await.unwrap().into_iter();
        let first = sessions.next().unwrap();
        let second = sessions.next().unwrap();
        let mut rejected_gateway_observer = second.observer();
        let rejected_agent = YamuxSession::new(
            WsByteStream::new(agent_ws_b, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut rejected_agent_observer = rejected_agent.observer();
        let mut original_agent = YamuxSession::new(
            WsByteStream::new(agent_ws_a, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );

        let registry = ActiveTunnelRegistry::new();
        let original = registry.publish(first).await.unwrap();
        let error = match registry.publish(second).await {
            Ok(_) => panic!("duplicate publication unexpectedly succeeded"),
            Err(error) => error,
        };
        assert_eq!(error, ActiveTunnelRegistryError::DuplicateInstallation);
        assert_eq!(
            original.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(original.certificate_fingerprint(), fingerprint);
        let original = registry.lookup(INSTALLATION).await.unwrap();
        assert_eq!(
            original.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(original.certificate_fingerprint(), fingerprint);
        let mut gateway_stream = original.open_stream().await.unwrap();
        let payload = b"duplicate-reject\0\xff";
        gateway_stream.write_all(payload).await.unwrap();
        let mut agent_stream = timeout(Duration::from_secs(3), original_agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut received = vec![0; payload.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        assert_eq!(received, payload);
        let reply = b"original-ok\0\x91";
        agent_stream.write_all(reply).await.unwrap();
        let mut returned = vec![0; reply.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, reply);
        gateway_stream.close().await.unwrap();
        agent_stream.close().await.unwrap();
        drop((gateway_stream, agent_stream));
        timeout(
            Duration::from_secs(3),
            rejected_gateway_observer.wait_terminated(),
        )
        .await
        .expect("rejected Gateway Yamux driver did not terminate");
        timeout(
            Duration::from_secs(3),
            rejected_agent_observer.wait_terminated(),
        )
        .await
        .expect("rejected Agent Yamux driver did not terminate");
        drop(original);
        drop(registry);
        drop(original_agent);
        drop(rejected_agent);
    })
    .await
    .expect("ACTIVE-TUNNEL-02 timed out");
}

#[tokio::test]
async fn active_tunnel_03_enforces_registry_capacity() {
    timeout(Duration::from_secs(15), async {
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
        let make_agent = |name: &str| {
            let mut params = CertificateParams::new(vec![name.into()]).unwrap();
            params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ClientAuth);
            let key = KeyPair::generate().unwrap();
            (params.signed_by(&key, &issuer).unwrap(), key)
        };
        let (agent_cert_a, agent_key_a) = make_agent("agent-capacity-a");
        let (agent_cert_b, agent_key_b) = make_agent("agent-capacity-b");
        let fingerprint_a = CertificateFingerprint::from_der(agent_cert_a.der().as_ref());
        let fingerprint_b = CertificateFingerprint::from_der(agent_cert_b.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();

        let authorization = InstallationRegistry::new(vec![
            InstallationRegistryEntryConfig::new(
                INSTALLATION.to_string(),
                vec![TENANT.to_string()],
                true,
                vec![fingerprint_a.to_hex()],
            ),
            InstallationRegistryEntryConfig::new(
                INSTALLATION_B.to_string(),
                vec![TENANT_B.to_string()],
                true,
                vec![fingerprint_b.to_hex()],
            ),
        ])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector_a = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der.clone()]).unwrap(),
                vec![agent_cert_a.der().clone()],
                agent_key_a.into(),
            )
            .unwrap(),
        );
        let connector_b = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert_b.der().clone()],
                agent_key_b.into(),
            )
            .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let mut sessions = Vec::new();
            for _ in 0..2 {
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
        let agent_ws_a = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_a,
            "localhost",
            "wss://localhost/agent-capacity-a",
            INSTALLATION,
        )
        .await
        .unwrap();
        let agent_ws_b = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_b,
            "localhost",
            "wss://localhost/agent-capacity-b",
            INSTALLATION_B,
        )
        .await
        .unwrap();
        let mut sessions = gateway_task.await.unwrap().into_iter();
        let first = sessions.next().unwrap();
        let second = sessions.next().unwrap();
        let mut rejected_gateway_observer = second.observer();
        let rejected_agent = YamuxSession::new(
            WsByteStream::new(agent_ws_b, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut rejected_agent_observer = rejected_agent.observer();
        let mut original_agent = YamuxSession::new(
            WsByteStream::new(agent_ws_a, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );

        let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();
        let original = registry.publish(first).await.unwrap();
        let error = match registry.publish(second).await {
            Ok(_) => panic!("publication beyond registry capacity unexpectedly succeeded"),
            Err(error) => error,
        };
        assert_eq!(error, ActiveTunnelRegistryError::CapacityExceeded);
        assert_eq!(
            original.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(original.certificate_fingerprint(), fingerprint_a);
        let original = registry.lookup(INSTALLATION).await.unwrap();
        assert!(registry.lookup(INSTALLATION_B).await.is_none());
        assert_eq!(
            original.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(original.certificate_fingerprint(), fingerprint_a);
        let mut gateway_stream = original.open_stream().await.unwrap();
        let payload = b"capacity-reject\0\xfe";
        gateway_stream.write_all(payload).await.unwrap();
        let mut agent_stream = timeout(Duration::from_secs(3), original_agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut received = vec![0; payload.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        assert_eq!(received, payload);
        let reply = b"capacity-ok\0\x92";
        agent_stream.write_all(reply).await.unwrap();
        let mut returned = vec![0; reply.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, reply);
        gateway_stream.close().await.unwrap();
        agent_stream.close().await.unwrap();
        drop((gateway_stream, agent_stream));
        timeout(
            Duration::from_secs(3),
            rejected_gateway_observer.wait_terminated(),
        )
        .await
        .expect("rejected Gateway Yamux driver did not terminate");
        timeout(
            Duration::from_secs(3),
            rejected_agent_observer.wait_terminated(),
        )
        .await
        .expect("rejected Agent Yamux driver did not terminate");

        drop(original);
        drop(registry);
        drop(original_agent);
        drop(rejected_agent);
    })
    .await
    .expect("ACTIVE-TUNNEL-03 timed out");
}

#[tokio::test]
async fn active_tunnel_04_published_handle_exchanges_binary_stream_data() {
    timeout(Duration::from_secs(15), async {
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
        let mut agent_params = CertificateParams::new(vec!["agent-data-test".into()]).unwrap();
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
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (tcp, _) = listener.accept().await.unwrap();
            register_gateway_connection(tcp, &acceptor, &authorization)
                .await
                .unwrap()
                .into_authorized_yamux_session()
        });
        let agent_ws = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/agent-data",
            INSTALLATION,
        )
        .await
        .unwrap();
        let session = gateway_task.await.unwrap();
        let mut agent = YamuxSession::new(
            WsByteStream::new(agent_ws, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_observer = agent.observer();
        let registry = ActiveTunnelRegistry::new();
        let handle = registry.publish(session).await.unwrap();

        let mut gateway_stream = handle.open_stream().await.unwrap();
        let outbound = b"published\0gateway\xffpayload";
        gateway_stream.write_all(outbound).await.unwrap();
        let mut agent_stream = timeout(Duration::from_secs(3), agent.accept_stream())
            .await
            .expect("Agent stream acceptance timed out")
            .unwrap();
        let mut received = vec![0; outbound.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        assert_eq!(received, outbound);
        let response = b"agent\x00reply\x81";
        agent_stream.write_all(response).await.unwrap();
        let mut returned = vec![0; response.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, response);
        gateway_stream.close().await.unwrap();
        drop(gateway_stream);
        drop(agent_stream);

        let cloned = handle.clone();
        assert_eq!(
            cloned.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        let mut gateway_stream = cloned.open_stream().await.unwrap();
        let outbound = b"clone\0stream\xfe";
        gateway_stream.write_all(outbound).await.unwrap();
        let mut agent_stream = timeout(Duration::from_secs(3), agent.accept_stream())
            .await
            .expect("Agent did not accept cloned-handle stream")
            .unwrap();
        let mut received = vec![0; outbound.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        assert_eq!(received, outbound);
        let response = b"clone\x00reply\x90";
        agent_stream.write_all(response).await.unwrap();
        let mut returned = vec![0; response.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, response);
        gateway_stream.close().await.unwrap();
        agent_stream.close().await.unwrap();
        drop(gateway_stream);
        drop(agent_stream);

        drop(cloned);
        drop(handle);
        drop(registry);
        drop(agent);
        timeout(Duration::from_secs(3), agent_observer.wait_terminated())
            .await
            .expect("Agent Yamux driver did not terminate after registry release");
    })
    .await
    .expect("ACTIVE-TUNNEL-04 timed out");
}

#[tokio::test]
async fn active_tunnel_05_lookup_is_installation_scoped_and_transport_isolated() {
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
        let make_agent = |name: &str| {
            let mut params = CertificateParams::new(vec![name.into()]).unwrap();
            params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ClientAuth);
            let key = KeyPair::generate().unwrap();
            (params.signed_by(&key, &issuer).unwrap(), key)
        };
        let (cert_a, key_a) = make_agent("agent-lookup-a");
        let (cert_b, key_b) = make_agent("agent-lookup-b");
        let fingerprint_a = CertificateFingerprint::from_der(cert_a.der().as_ref());
        let fingerprint_b = CertificateFingerprint::from_der(cert_b.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = InstallationRegistry::new(vec![
            InstallationRegistryEntryConfig::new(
                INSTALLATION.to_string(),
                vec![TENANT.to_string()],
                true,
                vec![fingerprint_a.to_hex()],
            ),
            InstallationRegistryEntryConfig::new(
                INSTALLATION_B.to_string(),
                vec![TENANT_B.to_string()],
                true,
                vec![fingerprint_b.to_hex()],
            ),
        ])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector_a = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der.clone()]).unwrap(),
                vec![cert_a.der().clone()],
                key_a.into(),
            )
            .unwrap(),
        );
        let connector_b = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![cert_b.der().clone()],
                key_b.into(),
            )
            .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let mut sessions = Vec::new();
            for _ in 0..2 {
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
        let agent_ws_a = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_a,
            "localhost",
            "wss://localhost/lookup-a",
            INSTALLATION,
        )
        .await
        .unwrap();
        let agent_ws_b = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_b,
            "localhost",
            "wss://localhost/lookup-b",
            INSTALLATION_B,
        )
        .await
        .unwrap();
        let sessions = gateway_task.await.unwrap();
        let mut sessions = sessions.into_iter();
        let session_a = sessions.next().unwrap();
        let session_b = sessions.next().unwrap();
        let mut agent_a = YamuxSession::new(
            WsByteStream::new(agent_ws_a, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_b = YamuxSession::new(
            WsByteStream::new(agent_ws_b, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut observer_a = agent_a.observer();
        let mut observer_b = agent_b.observer();

        let registry = ActiveTunnelRegistry::new();
        registry.publish(session_a).await.unwrap();
        registry.publish(session_b).await.unwrap();
        let unknown = Uuid::from_u128(0x99999999999949999999999999999999);
        assert!(registry.lookup(unknown).await.is_none());
        let handle_a = registry.lookup(INSTALLATION).await.unwrap();
        let handle_b = registry.lookup(INSTALLATION_B).await.unwrap();
        assert_eq!(
            handle_a.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(
            handle_a
                .installation()
                .tenant_ids()
                .iter()
                .map(|id| id.as_uuid())
                .collect::<Vec<_>>(),
            vec![TENANT]
        );
        assert_eq!(handle_a.certificate_fingerprint(), fingerprint_a);
        assert_eq!(
            handle_b.installation().installation_id().as_uuid(),
            INSTALLATION_B
        );
        assert_eq!(
            handle_b
                .installation()
                .tenant_ids()
                .iter()
                .map(|id| id.as_uuid())
                .collect::<Vec<_>>(),
            vec![TENANT_B]
        );
        assert_eq!(handle_b.certificate_fingerprint(), fingerprint_b);

        let mut stream_a = handle_a.open_stream().await.unwrap();
        let mut stream_b = handle_b.open_stream().await.unwrap();
        let payload_a = b"only-A\0\xff";
        let payload_b = b"only-B\0\x81";
        stream_a.write_all(payload_a).await.unwrap();
        stream_b.write_all(payload_b).await.unwrap();
        let mut peer_a = timeout(Duration::from_secs(3), agent_a.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut peer_b = timeout(Duration::from_secs(3), agent_b.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut received_a = vec![0; payload_a.len()];
        let mut received_b = vec![0; payload_b.len()];
        peer_a.read_exact(&mut received_a).await.unwrap();
        peer_b.read_exact(&mut received_b).await.unwrap();
        assert_eq!(received_a, payload_a);
        assert_eq!(received_b, payload_b);
        let response_a = b"reply-A\0\x90";
        let response_b = b"reply-B\0\xfe";
        peer_a.write_all(response_a).await.unwrap();
        peer_b.write_all(response_b).await.unwrap();
        let mut returned_a = vec![0; response_a.len()];
        let mut returned_b = vec![0; response_b.len()];
        stream_a.read_exact(&mut returned_a).await.unwrap();
        stream_b.read_exact(&mut returned_b).await.unwrap();
        assert_eq!(returned_a, response_a);
        assert_eq!(returned_b, response_b);
        stream_a.close().await.unwrap();
        stream_b.close().await.unwrap();
        peer_a.close().await.unwrap();
        peer_b.close().await.unwrap();
        drop((stream_a, stream_b, peer_a, peer_b, handle_a, handle_b));
        drop(registry);
        drop(agent_a);
        drop(agent_b);
        timeout(Duration::from_secs(3), async {
            tokio::join!(observer_a.wait_terminated(), observer_b.wait_terminated());
        })
        .await
        .expect("independent Agent Yamux drivers did not terminate");
    })
    .await
    .expect("ACTIVE-TUNNEL-05 timed out");
}

#[tokio::test]
async fn active_tunnel_06_removal_invalidates_handles_and_releases_transport() {
    timeout(Duration::from_secs(15), async {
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
        let mut agent_params = CertificateParams::new(vec!["agent-remove-test".into()]).unwrap();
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
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (tcp, _) = listener.accept().await.unwrap();
            register_gateway_connection(tcp, &acceptor, &authorization)
                .await
                .unwrap()
                .into_authorized_yamux_session()
        });
        let agent_ws = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/remove",
            INSTALLATION,
        )
        .await
        .unwrap();
        let gateway = gateway_task.await.unwrap();
        let mut gateway_observer = gateway.observer();
        let mut agent = YamuxSession::new(
            WsByteStream::new(agent_ws, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_observer = agent.observer();
        let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();
        let handle = registry.publish(gateway).await.unwrap();
        let cloned = handle.clone();
        let looked_up = registry.lookup(INSTALLATION).await.unwrap();

        let mut stream = handle.open_stream().await.unwrap();
        stream.write_all(b"before-remove\0\xff").await.unwrap();
        let mut peer = timeout(Duration::from_secs(3), agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut data = vec![0; b"before-remove\0\xff".len()];
        peer.read_exact(&mut data).await.unwrap();
        assert_eq!(data, b"before-remove\0\xff");
        stream.close().await.unwrap();
        peer.close().await.unwrap();
        drop((stream, peer));

        assert!(registry.remove(&handle).await);
        assert!(registry.lookup(INSTALLATION).await.is_none());
        for retained in [&handle, &cloned, &looked_up] {
            let result = retained.open_stream().await;
            assert!(matches!(
                result,
                Err(ActiveTunnelRegistryError::TunnelInactive
                    | ActiveTunnelRegistryError::TunnelUnavailable)
            ));
        }
        assert!(!registry.remove(&handle).await);
        timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
            .await
            .expect("removed Gateway Yamux driver did not terminate");
        timeout(Duration::from_secs(3), agent_observer.wait_terminated())
            .await
            .expect("removed Agent Yamux driver did not terminate");

        // Retain all weak handles until after driver termination was observed.
        drop((handle, cloned, looked_up));
        drop(registry);
        drop(agent);
    })
    .await
    .expect("ACTIVE-TUNNEL-06 timed out");
}

#[tokio::test]
async fn active_tunnel_07_republication_is_protected_from_stale_handles() {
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
        let mut agent_params = CertificateParams::new(vec!["agent-republish".into()]).unwrap();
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
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let (session_tx, mut session_rx) = tokio::sync::mpsc::channel(2);
        let gateway_task = tokio::spawn(async move {
            for _ in 0..2 {
                let (tcp, _) = listener.accept().await.unwrap();
                let session = register_gateway_connection(tcp, &acceptor, &authorization)
                    .await
                    .unwrap()
                    .into_authorized_yamux_session();
                session_tx.send(session).await.unwrap();
            }
        });

        let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();
        let agent_ws_a = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/republish-a",
            INSTALLATION,
        )
        .await
        .unwrap();
        let first_session = session_rx.recv().await.unwrap();
        let mut first_gateway_observer = first_session.observer();
        let first_agent = YamuxSession::new(
            WsByteStream::new(agent_ws_a, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut first_agent_observer = first_agent.observer();
        let h1 = registry.publish(first_session).await.unwrap();
        let h1_clone = h1.clone();
        assert!(registry.remove(&h1).await);
        assert!(registry.lookup(INSTALLATION).await.is_none());
        timeout(
            Duration::from_secs(3),
            first_gateway_observer.wait_terminated(),
        )
        .await
        .expect("first Gateway Yamux driver did not terminate");
        timeout(
            Duration::from_secs(3),
            first_agent_observer.wait_terminated(),
        )
        .await
        .expect("first Agent Yamux driver did not terminate");

        let agent_ws_b = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/republish-b",
            INSTALLATION,
        )
        .await
        .unwrap();
        let second_session = session_rx.recv().await.unwrap();
        let mut second_gateway_observer = second_session.observer();
        let mut second_agent = YamuxSession::new(
            WsByteStream::new(agent_ws_b, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut second_agent_observer = second_agent.observer();
        let h2 = registry.publish(second_session).await.unwrap();
        assert_eq!(registry.capacity(), 1);
        assert!(!registry.remove(&h1).await);
        assert!(!registry.remove(&h1_clone).await);
        let current = registry.lookup(INSTALLATION).await.unwrap();
        assert_eq!(current.certificate_fingerprint(), fingerprint);
        for stale in [&h1, &h1_clone] {
            assert!(matches!(
                stale.open_stream().await,
                Err(ActiveTunnelRegistryError::TunnelInactive
                    | ActiveTunnelRegistryError::TunnelUnavailable)
            ));
        }

        let mut stream = h2.open_stream().await.unwrap();
        let payload = b"new-session-only\0\xff";
        stream.write_all(payload).await.unwrap();
        let mut peer = timeout(Duration::from_secs(3), second_agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut received = vec![0; payload.len()];
        peer.read_exact(&mut received).await.unwrap();
        assert_eq!(received, payload);
        let reply = b"new-agent\0reply\x81";
        peer.write_all(reply).await.unwrap();
        let mut returned = vec![0; reply.len()];
        stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, reply);
        stream.close().await.unwrap();
        peer.close().await.unwrap();
        drop((stream, peer));
        assert!(registry.remove(&h2).await);
        timeout(
            Duration::from_secs(3),
            second_gateway_observer.wait_terminated(),
        )
        .await
        .expect("second Gateway Yamux driver did not terminate");
        timeout(
            Duration::from_secs(3),
            second_agent_observer.wait_terminated(),
        )
        .await
        .expect("second Agent Yamux driver did not terminate");
        drop((
            h1,
            h1_clone,
            h2,
            current,
            registry,
            first_agent,
            second_agent,
        ));
        timeout(Duration::from_secs(3), gateway_task)
            .await
            .unwrap()
            .unwrap();
    })
    .await
    .expect("ACTIVE-TUNNEL-07 timed out");
}

#[tokio::test]
async fn active_tunnel_08_concurrent_duplicate_publication_has_one_winner() {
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
        let mut agent_params = CertificateParams::new(vec!["agent-concurrent".into()]).unwrap();
        agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        agent_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let agent_key = KeyPair::generate().unwrap();
        let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
        let fingerprint = CertificateFingerprint::from_der(agent_cert.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT.to_string()],
            true,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let mut sessions = Vec::new();
            for _ in 0..2 {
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
        let agent_ws_a = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/concurrent-a",
            INSTALLATION,
        )
        .await
        .unwrap();
        let agent_ws_b = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/concurrent-b",
            INSTALLATION,
        )
        .await
        .unwrap();
        let mut sessions = gateway_task.await.unwrap().into_iter();
        let session_a = sessions.next().unwrap();
        let session_b = sessions.next().unwrap();
        let gateway_observer_a = session_a.observer();
        let gateway_observer_b = session_b.observer();
        let mut agent_a = YamuxSession::new(
            WsByteStream::new(agent_ws_a, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_b = YamuxSession::new(
            WsByteStream::new(agent_ws_b, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let agent_observer_a = agent_a.observer();
        let agent_observer_b = agent_b.observer();

        let registry = std::sync::Arc::new(ActiveTunnelRegistry::with_capacity(2).unwrap());
        let barrier = std::sync::Arc::new(tokio::sync::Barrier::new(3));
        let registry_a = registry.clone();
        let barrier_a = barrier.clone();
        let publish_a = tokio::spawn(async move {
            barrier_a.wait().await;
            registry_a.publish(session_a).await
        });
        let registry_b = registry.clone();
        let barrier_b = barrier.clone();
        let publish_b = tokio::spawn(async move {
            barrier_b.wait().await;
            registry_b.publish(session_b).await
        });
        barrier.wait().await;
        let result_a = publish_a.await.unwrap();
        let result_b = publish_b.await.unwrap();
        let (winner, winner_index, mut rejected_gateway_observer, mut rejected_agent_observer) =
            match (result_a, result_b) {
                (Ok(handle), Err(ActiveTunnelRegistryError::DuplicateInstallation)) => (
                    handle,
                    0,
                    gateway_observer_b.clone(),
                    agent_observer_b.clone(),
                ),
                (Err(ActiveTunnelRegistryError::DuplicateInstallation), Ok(handle)) => (
                    handle,
                    1,
                    gateway_observer_a.clone(),
                    agent_observer_a.clone(),
                ),
                _ => panic!("expected exactly one publication winner and one duplicate rejection"),
            };
        let looked_up = registry.lookup(INSTALLATION).await.unwrap();
        assert_eq!(
            looked_up.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(looked_up.certificate_fingerprint(), fingerprint);

        let mut stream = winner.open_stream().await.unwrap();
        let payload = b"concurrent-winner\0\xff";
        stream.write_all(payload).await.unwrap();
        let mut peer = if winner_index == 0 {
            timeout(Duration::from_secs(3), agent_a.accept_stream())
                .await
                .unwrap()
                .unwrap()
        } else {
            timeout(Duration::from_secs(3), agent_b.accept_stream())
                .await
                .unwrap()
                .unwrap()
        };
        let mut received = vec![0; payload.len()];
        peer.read_exact(&mut received).await.unwrap();
        assert_eq!(received, payload);
        let reply = b"winning-agent\0\x81";
        peer.write_all(reply).await.unwrap();
        let mut returned = vec![0; reply.len()];
        stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, reply);
        stream.close().await.unwrap();
        peer.close().await.unwrap();
        drop((stream, peer));

        timeout(
            Duration::from_secs(3),
            rejected_gateway_observer.wait_terminated(),
        )
        .await
        .expect("rejected Gateway Yamux driver did not terminate");
        timeout(
            Duration::from_secs(3),
            rejected_agent_observer.wait_terminated(),
        )
        .await
        .expect("rejected Agent Yamux driver did not terminate");
        assert!(registry.remove(&winner).await);
        let (mut winning_gateway_observer, mut winning_agent_observer) = if winner_index == 0 {
            (gateway_observer_a, agent_observer_a)
        } else {
            (gateway_observer_b, agent_observer_b)
        };
        timeout(
            Duration::from_secs(3),
            winning_gateway_observer.wait_terminated(),
        )
        .await
        .expect("winning Gateway Yamux driver did not terminate after removal");
        timeout(
            Duration::from_secs(3),
            winning_agent_observer.wait_terminated(),
        )
        .await
        .expect("winning Agent Yamux driver did not terminate after removal");
        drop((winner, looked_up, registry, agent_a, agent_b));
    })
    .await
    .expect("ACTIVE-TUNNEL-08 timed out");
}

#[tokio::test]
async fn active_tunnel_09_concurrent_publication_enforces_capacity() {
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
        let make_agent = |name: &str| {
            let mut params = CertificateParams::new(vec![name.into()]).unwrap();
            params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ClientAuth);
            let key = KeyPair::generate().unwrap();
            (params.signed_by(&key, &issuer).unwrap(), key)
        };
        let (cert_a, key_a) = make_agent("agent-capacity-race-a");
        let (cert_b, key_b) = make_agent("agent-capacity-race-b");
        let fingerprint_a = CertificateFingerprint::from_der(cert_a.der().as_ref());
        let fingerprint_b = CertificateFingerprint::from_der(cert_b.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = InstallationRegistry::new(vec![
            InstallationRegistryEntryConfig::new(
                INSTALLATION.to_string(),
                vec![TENANT.to_string()],
                true,
                vec![fingerprint_a.to_hex()],
            ),
            InstallationRegistryEntryConfig::new(
                INSTALLATION_B.to_string(),
                vec![TENANT_B.to_string()],
                true,
                vec![fingerprint_b.to_hex()],
            ),
        ])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector_a = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der.clone()]).unwrap(),
                vec![cert_a.der().clone()],
                key_a.into(),
            )
            .unwrap(),
        );
        let connector_b = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![cert_b.der().clone()],
                key_b.into(),
            )
            .unwrap(),
        );
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let mut sessions = Vec::new();
            for _ in 0..2 {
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
        let agent_ws_a = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_a,
            "localhost",
            "wss://localhost/capacity-race-a",
            INSTALLATION,
        )
        .await
        .unwrap();
        let agent_ws_b = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_b,
            "localhost",
            "wss://localhost/capacity-race-b",
            INSTALLATION_B,
        )
        .await
        .unwrap();
        let mut sessions = gateway_task.await.unwrap().into_iter();
        let session_a = sessions.next().unwrap();
        let session_b = sessions.next().unwrap();
        let gateway_observer_a = session_a.observer();
        let gateway_observer_b = session_b.observer();
        let mut agent_a = YamuxSession::new(
            WsByteStream::new(agent_ws_a, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_b = YamuxSession::new(
            WsByteStream::new(agent_ws_b, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let agent_observer_a = agent_a.observer();
        let agent_observer_b = agent_b.observer();

        let registry = std::sync::Arc::new(ActiveTunnelRegistry::with_capacity(1).unwrap());
        let barrier = std::sync::Arc::new(tokio::sync::Barrier::new(3));
        let registry_a = registry.clone();
        let barrier_a = barrier.clone();
        let publish_a = tokio::spawn(async move {
            barrier_a.wait().await;
            registry_a.publish(session_a).await
        });
        let registry_b = registry.clone();
        let barrier_b = barrier.clone();
        let publish_b = tokio::spawn(async move {
            barrier_b.wait().await;
            registry_b.publish(session_b).await
        });
        barrier.wait().await;
        let result_a = publish_a.await.unwrap();
        let result_b = publish_b.await.unwrap();
        let (
            winner,
            winner_index,
            winner_id,
            winner_fingerprint,
            loser_id,
            mut rejected_gateway,
            mut rejected_agent,
        ) = match (result_a, result_b) {
            (Ok(handle), Err(ActiveTunnelRegistryError::CapacityExceeded)) => (
                handle,
                0,
                INSTALLATION,
                fingerprint_a,
                INSTALLATION_B,
                gateway_observer_b.clone(),
                agent_observer_b.clone(),
            ),
            (Err(ActiveTunnelRegistryError::CapacityExceeded), Ok(handle)) => (
                handle,
                1,
                INSTALLATION_B,
                fingerprint_b,
                INSTALLATION,
                gateway_observer_a.clone(),
                agent_observer_a.clone(),
            ),
            _ => panic!("expected exactly one publication winner and one capacity rejection"),
        };
        let looked_up = registry.lookup(winner_id).await.unwrap();
        assert_eq!(
            looked_up.installation().installation_id().as_uuid(),
            winner_id
        );
        assert_eq!(looked_up.certificate_fingerprint(), winner_fingerprint);
        assert!(registry.lookup(loser_id).await.is_none());

        let mut stream = winner.open_stream().await.unwrap();
        let payload = b"capacity-race-winner\0\xff";
        stream.write_all(payload).await.unwrap();
        let mut peer = if winner_index == 0 {
            timeout(Duration::from_secs(3), agent_a.accept_stream())
                .await
                .unwrap()
                .unwrap()
        } else {
            timeout(Duration::from_secs(3), agent_b.accept_stream())
                .await
                .unwrap()
                .unwrap()
        };
        let mut received = vec![0; payload.len()];
        peer.read_exact(&mut received).await.unwrap();
        assert_eq!(received, payload);
        let reply = b"capacity-race-reply\0\x92";
        peer.write_all(reply).await.unwrap();
        let mut returned = vec![0; reply.len()];
        stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, reply);
        stream.close().await.unwrap();
        peer.close().await.unwrap();
        drop((stream, peer));

        timeout(Duration::from_secs(3), rejected_gateway.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), rejected_agent.wait_terminated())
            .await
            .unwrap();
        assert!(registry.remove(&winner).await);
        let (mut winning_gateway, mut winning_agent) = if winner_index == 0 {
            (gateway_observer_a, agent_observer_a)
        } else {
            (gateway_observer_b, agent_observer_b)
        };
        timeout(Duration::from_secs(3), winning_gateway.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), winning_agent.wait_terminated())
            .await
            .unwrap();
        drop((winner, looked_up, registry, agent_a, agent_b));
    })
    .await
    .expect("ACTIVE-TUNNEL-09 timed out");
}

#[tokio::test]
async fn active_tunnel_10a_concurrent_open_and_removal_lifecycle() {
    timeout(Duration::from_secs(18), async {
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
        let mut agent_params = CertificateParams::new(vec!["agent-lifecycle".into()]).unwrap();
        agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        agent_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let agent_key = KeyPair::generate().unwrap();
        let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
        let fingerprint = CertificateFingerprint::from_der(agent_cert.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT.to_string()],
            true,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (tcp, _) = listener.accept().await.unwrap();
            register_gateway_connection(tcp, &acceptor, &authorization)
                .await
                .unwrap()
                .into_authorized_yamux_session()
        });
        let agent_ws = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/lifecycle",
            INSTALLATION,
        )
        .await
        .unwrap();
        let gateway = gateway_task.await.unwrap();
        let mut gateway_observer = gateway.observer();
        let agent = YamuxSession::new(
            WsByteStream::new(agent_ws, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_observer = agent.observer();
        let registry = std::sync::Arc::new(ActiveTunnelRegistry::new());
        let handle = registry.publish(gateway).await.unwrap();
        let clone = handle.clone();
        let looked_up = registry.lookup(INSTALLATION).await.unwrap();
        let barrier = std::sync::Arc::new(tokio::sync::Barrier::new(4));
        let open_a = {
            let h = handle.clone();
            let b = barrier.clone();
            tokio::spawn(async move {
                b.wait().await;
                h.open_stream().await
            })
        };
        let open_b = {
            let h = clone.clone();
            let b = barrier.clone();
            tokio::spawn(async move {
                b.wait().await;
                h.open_stream().await
            })
        };
        let remove = {
            let r = registry.clone();
            let h = looked_up.clone();
            let b = barrier.clone();
            tokio::spawn(async move {
                b.wait().await;
                r.remove(&h).await
            })
        };
        barrier.wait().await;
        assert!(timeout(Duration::from_secs(2), remove)
            .await
            .unwrap()
            .unwrap());
        assert!(registry.lookup(INSTALLATION).await.is_none());
        let result_a = timeout(Duration::from_secs(6), open_a)
            .await
            .unwrap()
            .unwrap();
        let result_b = timeout(Duration::from_secs(6), open_b)
            .await
            .unwrap()
            .unwrap();
        for result in [result_a, result_b] {
            if let Ok(stream) = result {
                drop(stream);
            } else {
                assert!(matches!(
                    result,
                    Err(ActiveTunnelRegistryError::TunnelInactive
                        | ActiveTunnelRegistryError::TunnelUnavailable
                        | ActiveTunnelRegistryError::StreamOpenFailed(_)
                        | ActiveTunnelRegistryError::StreamOpenTimeout)
                ));
            }
        }
        for retained in [&handle, &clone, &looked_up] {
            assert!(matches!(
                retained.open_stream().await,
                Err(ActiveTunnelRegistryError::TunnelInactive
                    | ActiveTunnelRegistryError::TunnelUnavailable)
            ));
        }
        timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), agent_observer.wait_terminated())
            .await
            .unwrap();
        drop((handle, clone, looked_up, registry, agent));
    })
    .await
    .expect("ACTIVE-TUNNEL-10A timed out");
}

async fn assert_reconnect_payload(
    handle: &external_gateway_transport_prototype::active_tunnel_registry::ActiveTunnelHandle,
    agent: &mut YamuxSession,
    request: &[u8],
    response: &[u8],
) {
    let mut stream = handle.open_stream().await.unwrap();
    stream.write_all(request).await.unwrap();
    let mut remote = timeout(Duration::from_secs(3), agent.accept_stream())
        .await
        .unwrap()
        .unwrap();
    let mut received = vec![0; request.len()];
    remote.read_exact(&mut received).await.unwrap();
    assert_eq!(received, request);
    remote.write_all(response).await.unwrap();
    let mut returned = vec![0; response.len()];
    stream.read_exact(&mut returned).await.unwrap();
    assert_eq!(returned, response);
    stream.close().await.unwrap();
    remote.close().await.unwrap();
}

#[tokio::test]
async fn reconnect_01_to_03_physical_loss_cleanup_capacity_and_republication() {
    use common::abortable_tcp_proxy::AbortableTcpProxy;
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
        let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();

        let establish = |acceptor: &std::sync::Arc<AgentMtlsAcceptor>,
                         connector: &tokio_rustls::TlsConnector,
                         path: &'static str| {
            let acceptor = acceptor.clone();
            let connector = (*connector).clone();
            let authorization = authorization.clone();
            let registry = &registry;
            async move {
                let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
                let target = listener.local_addr().unwrap();
                let (proxy_addr, proxy) = AbortableTcpProxy::start(target).await;
                let gateway_task = tokio::spawn(async move {
                    let (tcp, _) = listener.accept().await.unwrap();
                    register_gateway_connection(tcp, &acceptor, &authorization)
                        .await
                        .unwrap()
                        .into_authorized_yamux_session()
                });
                let ws = register_agent_connection(
                    tokio::net::TcpStream::connect(proxy_addr).await.unwrap(),
                    &connector,
                    "localhost",
                    path,
                    INSTALLATION,
                )
                .await
                .unwrap();
                let gateway = gateway_task.await.unwrap();
                let gateway_observer = gateway.observer();
                let agent =
                    YamuxSession::new(WsByteStream::new(ws, DEFAULT_BUFFER_CAPACITY), Mode::Client);
                let agent_observer = agent.observer();
                let handle = registry.publish(gateway).await.unwrap();
                (handle, agent, gateway_observer, agent_observer, proxy)
            }
        };

        let (old, mut old_agent, mut old_gateway_observer, mut old_agent_observer, old_proxy) =
            establish(&acceptor, &connector, "wss://localhost/reconnect-old").await;
        let old_clone = old.clone();
        let mut first = old.open_stream().await.unwrap();
        first.write_all(b"before-loss\0\xff").await.unwrap();
        let mut peer = timeout(Duration::from_secs(3), old_agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut bytes = [0; 13];
        peer.read_exact(&mut bytes).await.unwrap();
        assert_eq!(&bytes, b"before-loss\0\xff");
        old_proxy.abort_and_wait().await;
        timeout(
            Duration::from_secs(3),
            old_gateway_observer.wait_terminated(),
        )
        .await
        .unwrap();
        timeout(Duration::from_secs(3), old_agent_observer.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), async {
            while registry.lookup(INSTALLATION).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .expect("automatic cleanup did not remove the disconnected entry");
        assert!(registry.lookup(INSTALLATION).await.is_none());
        drop((first, peer, old_agent));

        let (new, mut new_agent, mut new_gateway_observer, mut new_agent_observer, _proxy) =
            establish(&acceptor, &connector, "wss://localhost/reconnect-new").await;
        for stale in [&old, &old_clone] {
            assert!(matches!(
                stale.open_stream().await,
                Err(ActiveTunnelRegistryError::TunnelInactive
                    | ActiveTunnelRegistryError::TunnelUnavailable)
            ));
            assert!(!registry.remove(stale).await);
        }
        let current = registry.lookup(INSTALLATION).await.unwrap();
        assert_eq!(
            current.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        let mut stream = current.open_stream().await.unwrap();
        stream.write_all(b"reconnected\0\x80\xfe").await.unwrap();
        let mut remote = timeout(Duration::from_secs(3), new_agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut request = [0; 14];
        remote.read_exact(&mut request).await.unwrap();
        assert_eq!(&request, b"reconnected\0\x80\xfe");
        remote.write_all(b"reply\0\xff\x01").await.unwrap();
        let mut response = [0; 8];
        stream.read_exact(&mut response).await.unwrap();
        assert_eq!(&response, b"reply\0\xff\x01");
        stream.close().await.unwrap();
        remote.close().await.unwrap();
        assert!(registry.remove(&new).await);
        timeout(
            Duration::from_secs(3),
            new_gateway_observer.wait_terminated(),
        )
        .await
        .unwrap();
        timeout(Duration::from_secs(3), new_agent_observer.wait_terminated())
            .await
            .unwrap();
    })
    .await
    .expect("RECONNECT-01–03 acceptance timed out");
}

#[tokio::test]
async fn reconnect_06_failure_of_one_installation_preserves_the_other() {
    use common::abortable_tcp_proxy::AbortableTcpProxy;
    timeout(Duration::from_secs(30), async {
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
        let make_agent = |name: &str| {
            let mut params = CertificateParams::new(vec![name.into()]).unwrap();
            params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ClientAuth);
            let key = KeyPair::generate().unwrap();
            (params.signed_by(&key, &issuer).unwrap(), key)
        };
        let (cert_a, key_a) = make_agent("reconnect-agent-a");
        let (cert_b, key_b) = make_agent("reconnect-agent-b");
        let fingerprint_a = CertificateFingerprint::from_der(cert_a.der().as_ref());
        let fingerprint_b = CertificateFingerprint::from_der(cert_b.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = std::sync::Arc::new(
            InstallationRegistry::new(vec![
                InstallationRegistryEntryConfig::new(
                    INSTALLATION.to_string(),
                    vec![TENANT.to_string()],
                    true,
                    vec![fingerprint_a.to_hex()],
                ),
                InstallationRegistryEntryConfig::new(
                    INSTALLATION_B.to_string(),
                    vec![TENANT_B.to_string()],
                    true,
                    vec![fingerprint_b.to_hex()],
                ),
            ])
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
        let connector_a = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der.clone()]).unwrap(),
                vec![cert_a.der().clone()],
                key_a.into(),
            )
            .unwrap(),
        );
        let connector_b = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![cert_b.der().clone()],
                key_b.into(),
            )
            .unwrap(),
        );
        let registry = std::sync::Arc::new(ActiveTunnelRegistry::with_capacity(2).unwrap());

        let establish = |registry: &std::sync::Arc<ActiveTunnelRegistry>,
                         connector: &tokio_rustls::TlsConnector,
                         installation: Uuid,
                         path: &'static str| {
            let registry = registry.clone();
            let acceptor = acceptor.clone();
            let authorization = authorization.clone();
            let connector = (*connector).clone();
            async move {
                let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
                let target = listener.local_addr().unwrap();
                let (proxy_addr, proxy) = AbortableTcpProxy::start(target).await;
                let gateway_task = tokio::spawn(async move {
                    let (tcp, _) = listener.accept().await.unwrap();
                    register_gateway_connection(tcp, &acceptor, &authorization)
                        .await
                        .unwrap()
                        .into_authorized_yamux_session()
                });
                let ws = register_agent_connection(
                    tokio::net::TcpStream::connect(proxy_addr).await.unwrap(),
                    &connector,
                    "localhost",
                    path,
                    installation,
                )
                .await
                .unwrap();
                let gateway = gateway_task.await.unwrap();
                let gateway_observer = gateway.observer();
                let agent =
                    YamuxSession::new(WsByteStream::new(ws, DEFAULT_BUFFER_CAPACITY), Mode::Client);
                let agent_observer = agent.observer();
                let handle = registry.publish(gateway).await.unwrap();
                (handle, agent, gateway_observer, agent_observer, proxy)
            }
        };

        let (handle_b, mut agent_b, mut gateway_b_observer, mut agent_b_observer, proxy_b) =
            establish(
                &registry,
                &connector_b,
                INSTALLATION_B,
                "wss://localhost/reconnect-06-b",
            )
            .await;
        let (old_a, mut agent_a, mut gateway_a_observer, mut agent_a_observer, proxy_a) =
            establish(
                &registry,
                &connector_a,
                INSTALLATION,
                "wss://localhost/reconnect-06-a-old",
            )
            .await;
        assert_eq!(registry.capacity(), 2);
        assert_eq!(
            registry
                .lookup(INSTALLATION_B)
                .await
                .unwrap()
                .certificate_fingerprint(),
            fingerprint_b
        );
        assert_reconnect_payload(
            &handle_b,
            &mut agent_b,
            b"B-before-A-loss\0\x81\xfe",
            b"B-before-A-loss-reply\0\x90\xfd",
        )
        .await;
        assert_reconnect_payload(
            &old_a,
            &mut agent_a,
            b"A-before-loss\0\x80",
            b"A-before-loss-reply\0\xff",
        )
        .await;

        proxy_a.abort_and_wait().await;
        timeout(Duration::from_secs(3), gateway_a_observer.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), agent_a_observer.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), async {
            while registry.lookup(INSTALLATION).await.is_some() {
                tokio::task::yield_now().await;
            }
        })
        .await
        .expect("automatic cleanup did not remove installation A");
        assert!(registry.lookup(INSTALLATION).await.is_none());
        let current_b = registry.lookup(INSTALLATION_B).await.unwrap();
        assert_eq!(current_b.certificate_fingerprint(), fingerprint_b);
        assert_reconnect_payload(
            &handle_b,
            &mut agent_b,
            b"B-after-A-cleanup\0\x82\xfc",
            b"B-after-A-cleanup-reply\0\x91\xfb",
        )
        .await;

        let (
            new_a,
            mut new_agent_a,
            mut new_gateway_a_observer,
            mut new_agent_a_observer,
            proxy_new_a,
        ) = establish(
            &registry,
            &connector_a,
            INSTALLATION,
            "wss://localhost/reconnect-06-a-new",
        )
        .await;
        let current_b = registry.lookup(INSTALLATION_B).await.unwrap();
        assert_eq!(current_b.certificate_fingerprint(), fingerprint_b);
        assert_eq!(
            registry
                .lookup(INSTALLATION)
                .await
                .unwrap()
                .certificate_fingerprint(),
            fingerprint_a
        );
        assert_reconnect_payload(
            &handle_b,
            &mut agent_b,
            b"B-after-A-republish\0\x83\xfb",
            b"B-after-A-republish-reply\0\x92\xfa",
        )
        .await;
        assert_reconnect_payload(
            &new_a,
            &mut new_agent_a,
            b"A-after-republish\0\x84\xfa",
            b"A-after-republish-reply\0\x93\xf9",
        )
        .await;

        assert!(registry.remove(&new_a).await);
        assert!(registry.remove(&handle_b).await);
        proxy_new_a.abort_and_wait().await;
        proxy_b.abort_and_wait().await;
        timeout(
            Duration::from_secs(3),
            new_gateway_a_observer.wait_terminated(),
        )
        .await
        .unwrap();
        timeout(
            Duration::from_secs(3),
            new_agent_a_observer.wait_terminated(),
        )
        .await
        .unwrap();
        timeout(Duration::from_secs(3), gateway_b_observer.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), agent_b_observer.wait_terminated())
            .await
            .unwrap();
    })
    .await
    .expect("RECONNECT-06 installation isolation acceptance timed out");
}

#[tokio::test]
async fn active_tunnel_11c_cancel_pending_yamux_open_recovers_entry_and_permit() {
    use futures_util::future::poll_fn;
    use std::{future::Future, task::Poll};

    timeout(Duration::from_secs(15), async {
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
        let mut agent_params = CertificateParams::new(vec!["agent-cancel".into()]).unwrap();
        agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        agent_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let agent_key = KeyPair::generate().unwrap();
        let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
        let fingerprint = CertificateFingerprint::from_der(agent_cert.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT.to_string()],
            true,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (tcp, _) = listener.accept().await.unwrap();
            register_gateway_connection(tcp, &acceptor, &authorization)
                .await
                .unwrap()
                .into_authorized_yamux_session()
        });
        let agent_ws = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/cancel-open",
            INSTALLATION,
        )
        .await
        .unwrap();
        let gateway = gateway_task.await.unwrap();
        let mut gateway_observer = gateway.observer();
        let mut agent = YamuxSession::new(
            WsByteStream::new(agent_ws, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_observer = agent.observer();
        let registry = ActiveTunnelRegistry::new();
        let handle = registry.publish(gateway).await.unwrap();

        // The entry mutex is initially uncontended. Polling this future once
        // reaches the Yamux reply wait after permit acquisition and enqueue.
        let mut pending_open = Box::pin(handle.open_stream());
        let completed = poll_fn(|cx| match pending_open.as_mut().poll(cx) {
            Poll::Pending => Poll::Ready(false),
            Poll::Ready(result) => {
                drop(result);
                Poll::Ready(true)
            }
        })
        .await;
        assert!(
            !completed,
            "Yamux open unexpectedly completed on its first poll"
        );
        drop(pending_open);

        // All existing application slots must still be obtainable; the
        // cancelled command's permit must have been released by RAII.
        let mut all_slots = Vec::new();
        for _ in 0..external_gateway_transport_prototype::yamux_session::MAX_CONCURRENT_STREAMS {
            all_slots.push(handle.open_stream().await.unwrap());
        }
        assert!(matches!(
            handle.open_stream().await,
            Err(ActiveTunnelRegistryError::StreamOpenFailed(
                "application stream limit reached"
            ))
        ));
        drop(all_slots);

        let mut local = handle.open_stream().await.unwrap();
        local.write_all(b"after-cancel\0\xfe").await.unwrap();
        let mut remote = timeout(Duration::from_secs(3), agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut received = [0; 14];
        remote.read_exact(&mut received).await.unwrap();
        assert_eq!(&received, b"after-cancel\0\xfe");
        local.close().await.unwrap();
        remote.close().await.unwrap();
        drop((local, remote));
        assert!(registry.remove(&handle).await);
        timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
            .await
            .unwrap();
        timeout(Duration::from_secs(3), agent_observer.wait_terminated())
            .await
            .unwrap();
        drop((handle, registry, agent));
    })
    .await
    .expect("ACTIVE-TUNNEL-11C timed out");
}
mod common;
