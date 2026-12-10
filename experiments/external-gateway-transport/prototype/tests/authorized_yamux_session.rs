use external_gateway_transport_prototype::{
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
async fn auth_yamux_01_registered_mtls_connection_becomes_authorized_yamux_session() {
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

        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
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
            let registered = register_gateway_connection(tcp, &acceptor, &registry)
                .await
                .unwrap();
            registered.into_authorized_yamux_session()
        });
        let tcp = tokio::net::TcpStream::connect(addr).await.unwrap();
        let agent_ws = register_agent_connection(
            tcp,
            &connector,
            "localhost",
            "wss://localhost/agent-tunnel",
            INSTALLATION,
        )
        .await
        .unwrap();
        let authorized = gateway_task.await.unwrap();
        assert_eq!(
            authorized.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(
            authorized
                .installation()
                .tenant_ids()
                .iter()
                .map(|t| t.as_uuid())
                .collect::<Vec<_>>(),
            vec![TENANT]
        );
        assert_eq!(authorized.certificate_fingerprint(), fingerprint);

        let gateway = authorized;
        let mut agent = YamuxSession::new(
            WsByteStream::new(agent_ws, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut gateway_observer = gateway.observer();
        let mut agent_observer = agent.observer();
        let mut gateway_stream = gateway.open_stream().await.unwrap();
        let outbound = b"gateway-to-agent\0\xff";
        gateway_stream.write_all(outbound).await.unwrap();
        let mut agent_stream = agent.accept_stream().await.unwrap();
        let mut received = vec![0; outbound.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        assert_eq!(received, outbound);
        let response = b"agent-to-gateway\x00\x81";
        agent_stream.write_all(response).await.unwrap();
        let mut returned = vec![0; response.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, response);

        gateway_stream.close().await.unwrap();
        drop(gateway_stream);
        drop(agent_stream);
        drop(agent);
        drop(gateway);
        gateway_observer.wait_terminated().await;
        agent_observer.wait_terminated().await;
    })
    .await
    .expect("AUTH-YAMUX-01 timed out");
}

#[tokio::test]
async fn auth_yamux_03_installation_context_stays_bound_to_its_transport() {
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
        let ca_der: CertificateDer<'static> = ca.der().clone();

        let make_agent = |name: &str| {
            let mut params = CertificateParams::new(vec![name.into()]).unwrap();
            params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ClientAuth);
            let key = KeyPair::generate().unwrap();
            (params.signed_by(&key, &issuer).unwrap(), key)
        };
        let (agent_cert_a, agent_key_a) = make_agent("agent-a");
        let (agent_cert_b, agent_key_b) = make_agent("agent-b");
        let fingerprint_a = CertificateFingerprint::from_der(agent_cert_a.der().as_ref());
        let fingerprint_b = CertificateFingerprint::from_der(agent_cert_b.der().as_ref());
        assert_ne!(fingerprint_a, fingerprint_b);

        let registry = InstallationRegistry::new(vec![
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
                let registered = register_gateway_connection(tcp, &acceptor, &registry)
                    .await
                    .unwrap();
                sessions.push(registered.into_authorized_yamux_session());
            }
            sessions
        });
        let agent_ws_a = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_a,
            "localhost",
            "wss://localhost/agent-a",
            INSTALLATION,
        )
        .await
        .unwrap();
        let agent_ws_b = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector_b,
            "localhost",
            "wss://localhost/agent-b",
            INSTALLATION_B,
        )
        .await
        .unwrap();
        let mut gateway_sessions = gateway_task.await.unwrap().into_iter();
        let gateway_a = gateway_sessions.next().unwrap();
        let gateway_b = gateway_sessions.next().unwrap();
        assert_eq!(
            gateway_a.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(
            gateway_a
                .installation()
                .tenant_ids()
                .iter()
                .map(|id| id.as_uuid())
                .collect::<Vec<_>>(),
            vec![TENANT]
        );
        assert_eq!(gateway_a.certificate_fingerprint(), fingerprint_a);
        assert_eq!(
            gateway_b.installation().installation_id().as_uuid(),
            INSTALLATION_B
        );
        assert_eq!(
            gateway_b
                .installation()
                .tenant_ids()
                .iter()
                .map(|id| id.as_uuid())
                .collect::<Vec<_>>(),
            vec![TENANT_B]
        );
        assert_eq!(gateway_b.certificate_fingerprint(), fingerprint_b);

        let mut agent_a = YamuxSession::new(
            WsByteStream::new(agent_ws_a, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut agent_b = YamuxSession::new(
            WsByteStream::new(agent_ws_b, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        );
        let mut gateway_a_observer = gateway_a.observer();
        let mut gateway_b_observer = gateway_b.observer();
        let mut agent_a_observer = agent_a.observer();
        let mut agent_b_observer = agent_b.observer();

        let mut stream_a = gateway_a.open_stream().await.unwrap();
        let payload_a = b"installation-A\0\xff";
        stream_a.write_all(payload_a).await.unwrap();
        let mut agent_stream_a = agent_a.accept_stream().await.unwrap();
        let mut received_a = vec![0; payload_a.len()];
        agent_stream_a.read_exact(&mut received_a).await.unwrap();
        assert_eq!(received_a, payload_a);
        assert!(timeout(Duration::from_millis(100), agent_b.accept_stream())
            .await
            .is_err());
        agent_stream_a.write_all(b"response-A\x81").await.unwrap();
        let mut response_a = vec![0; b"response-A\x81".len()];
        stream_a.read_exact(&mut response_a).await.unwrap();
        assert_eq!(response_a, b"response-A\x81");
        stream_a.close().await.unwrap();
        drop(stream_a);
        drop(agent_stream_a);
        drop(gateway_a);
        drop(agent_a);
        gateway_a_observer.wait_terminated().await;
        agent_a_observer.wait_terminated().await;

        let mut stream_b = gateway_b.open_stream().await.unwrap();
        let payload_b = b"installation-B\x00\x7f";
        stream_b.write_all(payload_b).await.unwrap();
        let mut agent_stream_b = agent_b.accept_stream().await.unwrap();
        let mut received_b = vec![0; payload_b.len()];
        agent_stream_b.read_exact(&mut received_b).await.unwrap();
        assert_eq!(received_b, payload_b);
        agent_stream_b.write_all(b"response-B\x82").await.unwrap();
        let mut response_b = vec![0; b"response-B\x82".len()];
        stream_b.read_exact(&mut response_b).await.unwrap();
        assert_eq!(response_b, b"response-B\x82");
        stream_b.close().await.unwrap();
        drop(stream_b);
        drop(agent_stream_b);
        drop(gateway_b);
        drop(agent_b);
        gateway_b_observer.wait_terminated().await;
        agent_b_observer.wait_terminated().await;
    })
    .await
    .expect("AUTH-YAMUX-03 timed out");
}

#[tokio::test]
async fn auth_yamux_04_preserves_stream_limit_and_lifecycle() {
    use external_gateway_transport_prototype::yamux_session::MAX_CONCURRENT_STREAMS;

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
        let mut server_params = CertificateParams::new(vec!["localhost".into()]).unwrap();
        server_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        server_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ServerAuth);
        let server_key = KeyPair::generate().unwrap();
        let server_cert = server_params.signed_by(&server_key, &issuer).unwrap();
        let mut client_params = CertificateParams::new(vec!["agent-limit".into()]).unwrap();
        client_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        client_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let client_key = KeyPair::generate().unwrap();
        let client_cert = client_params.signed_by(&client_key, &issuer).unwrap();
        let fingerprint = CertificateFingerprint::from_der(client_cert.der().as_ref());
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT.to_string()],
            true,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![server_cert.der().clone(), ca_der.clone()],
            server_key.into(),
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(
                trusted_roots([ca_der]).unwrap(),
                vec![client_cert.der().clone()],
                client_key.into(),
            )
            .unwrap(),
        );
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let server = tokio::spawn(async move {
            let (tcp, _) = listener.accept().await.unwrap();
            register_gateway_connection(tcp, &acceptor, &registry)
                .await
                .unwrap()
                .into_authorized_yamux_session()
        });
        let agent_ws = register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            "wss://localhost/agent-limit",
            INSTALLATION,
        )
        .await
        .unwrap();
        let gateway = server.await.unwrap();
        assert_eq!(
            gateway.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(gateway.certificate_fingerprint(), fingerprint);

        let agent_transport = WsByteStream::new(agent_ws, DEFAULT_BUFFER_CAPACITY);
        let agent_transport_observer = agent_transport.task_observer();
        let mut agent = YamuxSession::new(agent_transport, Mode::Client);
        let mut gateway_observer = gateway.observer();
        let mut agent_observer = agent.observer();
        let mut local = Vec::with_capacity(MAX_CONCURRENT_STREAMS);
        let mut remote = Vec::with_capacity(MAX_CONCURRENT_STREAMS);
        for _ in 0..MAX_CONCURRENT_STREAMS {
            let mut stream = gateway.open_stream().await.unwrap();
            stream.write_all(b"x").await.unwrap();
            let mut peer = agent.accept_stream().await.unwrap();
            let mut byte = [0];
            peer.read_exact(&mut byte).await.unwrap();
            assert_eq!(byte, *b"x");
            local.push(stream);
            remote.push(peer);
        }
        assert_eq!(gateway.available_stream_permits(), 0);
        assert!(matches!(
            gateway.open_stream().await,
            Err("application stream limit reached")
        ));
        assert_eq!(
            gateway.installation().installation_id().as_uuid(),
            INSTALLATION
        );
        assert_eq!(gateway.certificate_fingerprint(), fingerprint);

        remote[1].write_all(b"still-active").await.unwrap();
        let mut active = [0; 12];
        local[1].read_exact(&mut active).await.unwrap();
        assert_eq!(&active, b"still-active");

        local[0].close().await.unwrap();
        let mut eof = [0; 1];
        assert_eq!(remote[0].read(&mut eof).await.unwrap(), 0);
        drop(local.remove(0));
        drop(remote.remove(0));
        assert_eq!(gateway.available_stream_permits(), 1);
        let mut replacement = gateway.open_stream().await.unwrap();
        replacement.write_all(b"replacement\0\xff").await.unwrap();
        let mut replacement_remote = agent.accept_stream().await.unwrap();
        let mut bytes = [0; 13];
        replacement_remote.read_exact(&mut bytes).await.unwrap();
        assert_eq!(&bytes, b"replacement\0\xff");

        replacement.close().await.unwrap();
        drop(replacement);
        drop(replacement_remote);
        drop(local);
        drop(remote);
        drop(gateway);
        drop(agent);
        gateway_observer.wait_terminated().await;
        agent_observer.wait_terminated().await;
        tokio::time::timeout(
            Duration::from_secs(2),
            agent_transport_observer.wait_terminated(),
        )
        .await
        .unwrap();
    })
    .await
    .expect("AUTH-YAMUX-04 timed out");
}
