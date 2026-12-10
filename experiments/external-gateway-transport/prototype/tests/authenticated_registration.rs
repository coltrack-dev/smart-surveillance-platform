use external_gateway_transport_prototype::{
    authenticated_registration::{
        register_agent_connection, register_gateway_connection, AuthenticatedRegistrationError,
    },
    certificate_identity::CertificateFingerprint,
    installation_registry::{InstallationRegistry, InstallationRegistryEntryConfig},
    tls::{agent_client_config, connect_verified, trusted_roots, AgentMtlsAcceptor},
};
use futures_util::{SinkExt, StreamExt};
use rcgen::{
    BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use rustls::pki_types::{CertificateDer, PrivateKeyDer};
use std::time::Duration;
use tokio::{net::TcpListener, time::timeout};
use tokio_tungstenite::tungstenite::Message;
use uuid::Uuid;

const TEST_TIMEOUT: Duration = Duration::from_secs(10);
const INSTALLATION: Uuid = Uuid::from_u128(0x11111111111141118111111111111111);
const INSTALLATION_B: Uuid = Uuid::from_u128(0x22222222222242228222222222222222);
const TENANT_A: Uuid = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
const TENANT_B: Uuid = Uuid::from_u128(0xbbbbbbbbbbbb4bbb8bbbbbbbbbbbbbbb);
const TENANT_C: Uuid = Uuid::from_u128(0xcccccccccccc4ccc8ccccccccccccccc);

struct Certificate {
    der: CertificateDer<'static>,
    key: PrivateKeyDer<'static>,
}

fn issue_certificate(
    issuer: &Issuer<'_, KeyPair>,
    names: Vec<String>,
    usage: ExtendedKeyUsagePurpose,
) -> Certificate {
    let mut params = CertificateParams::new(names).unwrap();
    params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    params.extended_key_usages.push(usage);
    params.use_authority_key_identifier_extension = true;
    let key = KeyPair::generate().unwrap();
    let certificate = params.signed_by(&key, issuer).unwrap();
    Certificate {
        der: certificate.der().clone(),
        key: key.into(),
    }
}

async fn assert_authorization_rejection(enabled: bool, register_agent: bool) -> String {
    timeout(TEST_TIMEOUT, async move {
        let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
        ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca_params.key_usages = vec![
            KeyUsagePurpose::DigitalSignature,
            KeyUsagePurpose::KeyCertSign,
            KeyUsagePurpose::CrlSign,
        ];
        let ca_key = KeyPair::generate().unwrap();
        let ca_cert = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let gateway = issue_certificate(
            &issuer,
            vec!["localhost".to_owned()],
            ExtendedKeyUsagePurpose::ServerAuth,
        );
        let agent = issue_certificate(
            &issuer,
            vec!["agent-test".to_owned()],
            ExtendedKeyUsagePurpose::ClientAuth,
        );
        let fingerprint = if register_agent {
            CertificateFingerprint::from_der(agent.der.as_ref())
        } else {
            // A separate, valid certificate proves that the submitted Agent is
            // trusted by mTLS but absent from the registry.
            let other_agent = issue_certificate(
                &issuer,
                vec!["other-agent".to_owned()],
                ExtendedKeyUsagePurpose::ClientAuth,
            );
            CertificateFingerprint::from_der(other_agent.der.as_ref())
        };
        let ca_der = ca_cert.der().clone();
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT_A.to_string()],
            enabled,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway.der, ca_der.clone()],
            gateway.key,
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(trusted_roots([ca_der]).unwrap(), vec![agent.der], agent.key)
                .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            register_gateway_connection(socket, &acceptor, &registry).await
        });
        let socket = tokio::net::TcpStream::connect(address).await.unwrap();
        let client_result = register_agent_connection(
            socket,
            &connector,
            "localhost",
            "wss://localhost/agent-tunnel",
            INSTALLATION,
        )
        .await;
        assert!(client_result.is_err(), "unauthorized client was registered");
        let gateway_result = gateway_task
            .await
            .expect("Gateway authorization task should terminate");
        let error = match gateway_result {
            Err(error @ AuthenticatedRegistrationError::Unauthorized(_)) => error,
            Err(error) => panic!("expected registry rejection after mTLS, got {error}"),
            Ok(_) => panic!("unauthorized registration returned an authorized context"),
        };
        error.to_string()
    })
    .await
    .expect("authorization rejection timed out")
}

#[tokio::test]
async fn auth_reg_04_installation_impersonation_is_rejected_after_authorization() {
    timeout(TEST_TIMEOUT, async {
        let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
        ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca_params.key_usages = vec![
            KeyUsagePurpose::DigitalSignature,
            KeyUsagePurpose::KeyCertSign,
            KeyUsagePurpose::CrlSign,
        ];
        let ca_key = KeyPair::generate().unwrap();
        let ca_cert = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let gateway = issue_certificate(&issuer, vec!["localhost".into()], ExtendedKeyUsagePurpose::ServerAuth);
        let agent = issue_certificate(&issuer, vec!["agent-test".into()], ExtendedKeyUsagePurpose::ClientAuth);
        let ca_der = ca_cert.der().clone();
        let fingerprint = CertificateFingerprint::from_der(agent.der.as_ref());
        let registry = InstallationRegistry::new(vec![
            InstallationRegistryEntryConfig::new(INSTALLATION.to_string(), vec![TENANT_A.to_string()], true, vec![fingerprint.to_hex()]),
            InstallationRegistryEntryConfig::new(INSTALLATION_B.to_string(), vec![TENANT_C.to_string()], true, vec![CertificateFingerprint::from_der(gateway.der.as_ref()).to_hex()]),
        ]).unwrap();
        let acceptor = AgentMtlsAcceptor::new(vec![gateway.der, ca_der.clone()], gateway.key, trusted_roots([ca_der.clone()]).unwrap()).unwrap();
        let connector = tokio_rustls::TlsConnector::from(agent_client_config(trusted_roots([ca_der]).unwrap(), vec![agent.der], agent.key).unwrap());

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            register_gateway_connection(socket, &acceptor, &registry).await
        });
        let socket = tokio::net::TcpStream::connect(address).await.unwrap();
        let agent_result = register_agent_connection(socket, &connector, "localhost", "wss://localhost/agent-tunnel", INSTALLATION_B).await;
        assert!(matches!(agent_result, Err(AuthenticatedRegistrationError::Registration(external_gateway_transport_prototype::registration_handshake::RegistrationHandshakeError::Rejected))), "Agent unexpectedly received successful ACK: {agent_result:?}");
        let gateway_result = gateway_task.await.expect("Gateway task should terminate");
        match gateway_result {
            Err(AuthenticatedRegistrationError::Registration(external_gateway_transport_prototype::registration_handshake::RegistrationHandshakeError::InstallationMismatch)) => {}
            Err(other) => panic!("expected installation UUID mismatch after TLS and registry authorization, got {other}"),
            Ok(_) => panic!("impersonated installation returned authorized connection"),
        }
    }).await.expect("AUTH-REG-04 timed out");
}

#[tokio::test]
async fn auth_reg_05_missing_client_certificate_is_rejected_by_gateway_mtls() {
    timeout(TEST_TIMEOUT, async {
        let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
        ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca_params.key_usages = vec![
            KeyUsagePurpose::DigitalSignature,
            KeyUsagePurpose::KeyCertSign,
            KeyUsagePurpose::CrlSign,
        ];
        let ca_key = KeyPair::generate().unwrap();
        let ca_cert = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let gateway = issue_certificate(
            &issuer,
            vec!["localhost".into()],
            ExtendedKeyUsagePurpose::ServerAuth,
        );
        let agent = issue_certificate(
            &issuer,
            vec!["agent-test".into()],
            ExtendedKeyUsagePurpose::ClientAuth,
        );
        let ca_der = ca_cert.der().clone();
        let fingerprint = CertificateFingerprint::from_der(agent.der.as_ref());
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT_A.to_string()],
            true,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway.der, ca_der.clone()],
            gateway.key,
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let config = rustls::ClientConfig::builder()
            .with_root_certificates(trusted_roots([ca_der]).unwrap())
            .with_no_client_auth();
        let connector = tokio_rustls::TlsConnector::from(std::sync::Arc::new(config));

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            register_gateway_connection(socket, &acceptor, &registry).await
        });
        let socket = tokio::net::TcpStream::connect(address).await.unwrap();
        let client_result = register_agent_connection(
            socket,
            &connector,
            "localhost",
            "wss://localhost/agent-tunnel",
            INSTALLATION,
        )
        .await;
        assert!(
            client_result.is_err(),
            "client without certificate completed registration"
        );
        let gateway_result = gateway_task
            .await
            .expect("Gateway mTLS task should terminate");
        match gateway_result {
            Err(AuthenticatedRegistrationError::Tls(_)) => {}
            Err(other) => panic!("expected Gateway-side mandatory mTLS rejection, got {other}"),
            Ok(_) => panic!("missing client certificate produced authorized registration"),
        }
    })
    .await
    .expect("AUTH-REG-05 timed out");
}

#[tokio::test]
async fn auth_reg_06_registered_websocket_preserves_application_transport() {
    timeout(TEST_TIMEOUT, async {
        let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
        ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca_params.key_usages = vec![
            KeyUsagePurpose::DigitalSignature,
            KeyUsagePurpose::KeyCertSign,
            KeyUsagePurpose::CrlSign,
        ];
        let ca_key = KeyPair::generate().unwrap();
        let ca_cert = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let gateway = issue_certificate(
            &issuer,
            vec!["localhost".into()],
            ExtendedKeyUsagePurpose::ServerAuth,
        );
        let agent = issue_certificate(
            &issuer,
            vec!["agent-test".into()],
            ExtendedKeyUsagePurpose::ClientAuth,
        );
        let ca_der = ca_cert.der().clone();
        let fingerprint = CertificateFingerprint::from_der(agent.der.as_ref());
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT_A.to_string(), TENANT_B.to_string()],
            true,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway.der, ca_der.clone()],
            gateway.key,
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(trusted_roots([ca_der]).unwrap(), vec![agent.der], agent.key)
                .unwrap(),
        );

        const AGENT_PAYLOAD: &[u8] = b"agent-app\0\xff\x10";
        const GATEWAY_PAYLOAD: &[u8] = b"gateway-app\xfe\0\x20";
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            let mut connection = register_gateway_connection(socket, &acceptor, &registry)
                .await
                .expect("mTLS authorization and registration should succeed");
            assert_eq!(
                connection.installation().installation_id().as_uuid(),
                INSTALLATION,
                "authorization context must stay bound to this Gateway socket"
            );
            assert_eq!(connection.certificate_fingerprint(), fingerprint);

            let first = connection
                .websocket_mut()
                .next()
                .await
                .expect("Agent application message should arrive")
                .expect("Agent WebSocket should remain open");
            assert_eq!(first, Message::Binary(AGENT_PAYLOAD.to_vec().into()));
            connection
                .websocket_mut()
                .send(Message::Binary(GATEWAY_PAYLOAD.to_vec().into()))
                .await
                .unwrap();

            let close = connection
                .websocket_mut()
                .next()
                .await
                .expect("Agent close frame should arrive")
                .expect("Agent close should be a valid WebSocket frame");
            assert!(matches!(close, Message::Close(_)));
        });

        let socket = tokio::net::TcpStream::connect(address).await.unwrap();
        let mut agent_ws = register_agent_connection(
            socket,
            &connector,
            "localhost",
            "wss://localhost/agent-tunnel",
            INSTALLATION,
        )
        .await
        .expect("successful ACK must complete registration");
        // Send immediately: register_agent_connection has consumed the ACK.
        agent_ws
            .send(Message::Binary(AGENT_PAYLOAD.to_vec().into()))
            .await
            .unwrap();
        let response = agent_ws
            .next()
            .await
            .expect("Gateway application response should arrive")
            .expect("Gateway WebSocket should remain open");
        assert_eq!(response, Message::Binary(GATEWAY_PAYLOAD.to_vec().into()));
        agent_ws.close(None).await.unwrap();
        timeout(TEST_TIMEOUT, gateway_task)
            .await
            .expect("Gateway transport task should finish after close")
            .expect("Gateway transport task should not panic");
    })
    .await
    .expect("AUTH-REG-06 timed out");
}

#[tokio::test]
async fn auth_reg_websocket_upgrade_times_out_for_authenticated_idle_peer() {
    timeout(TEST_TIMEOUT, async {
        let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
        ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca_params.key_usages = vec![
            KeyUsagePurpose::DigitalSignature,
            KeyUsagePurpose::KeyCertSign,
            KeyUsagePurpose::CrlSign,
        ];
        let ca_key = KeyPair::generate().unwrap();
        let ca_cert = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let gateway = issue_certificate(
            &issuer,
            vec!["localhost".into()],
            ExtendedKeyUsagePurpose::ServerAuth,
        );
        let agent = issue_certificate(
            &issuer,
            vec!["agent-test".into()],
            ExtendedKeyUsagePurpose::ClientAuth,
        );
        let ca_der = ca_cert.der().clone();
        let fingerprint = CertificateFingerprint::from_der(agent.der.as_ref());
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT_A.to_string()],
            true,
            vec![fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway.der, ca_der.clone()],
            gateway.key,
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(trusted_roots([ca_der]).unwrap(), vec![agent.der], agent.key)
                .unwrap(),
        );
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            register_gateway_connection(socket, &acceptor, &registry).await
        });
        let socket = tokio::net::TcpStream::connect(address).await.unwrap();
        let authenticated_tls = connect_verified(&connector, "localhost", socket)
            .await
            .expect("mTLS should succeed before the stalled WebSocket upgrade");
        let started = tokio::time::Instant::now();
        let gateway_result = tokio::time::timeout(TEST_TIMEOUT, gateway_task)
            .await
            .expect("Gateway upgrade task should obey its deadline")
            .expect("Gateway upgrade task should not panic");
        let elapsed = started.elapsed();
        drop(authenticated_tls);
        match gateway_result {
            Err(AuthenticatedRegistrationError::Tls(error)) => {
                assert!(error.to_string().contains("WebSocket upgrade timed out"));
            }
            Err(other) => panic!("expected bounded WebSocket upgrade timeout, got {other}"),
            Ok(_) => panic!("idle peer unexpectedly completed WebSocket registration"),
        }
        assert!(elapsed >= Duration::from_secs(4));
        assert!(elapsed < TEST_TIMEOUT);
    })
    .await
    .expect("WebSocket upgrade deadline test timed out");
}

#[tokio::test]
async fn auth_reg_02_unknown_trusted_certificate_is_rejected_before_websocket_upgrade() {
    let external_error = assert_authorization_rejection(true, false).await;
    assert_eq!(
        external_error,
        "authenticated registration failed: Unauthorized(AgentNotAuthorized)"
    );
}

#[tokio::test]
async fn auth_reg_03_disabled_installation_is_rejected_before_websocket_upgrade() {
    let external_error = assert_authorization_rejection(false, true).await;
    assert_eq!(
        external_error,
        "authenticated registration failed: Unauthorized(AgentNotAuthorized)"
    );
}

#[tokio::test]
async fn auth_reg_01_successful_authenticated_registration() {
    timeout(TEST_TIMEOUT, async {
        let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
        ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca_params.key_usages = vec![
            KeyUsagePurpose::DigitalSignature,
            KeyUsagePurpose::KeyCertSign,
            KeyUsagePurpose::CrlSign,
        ];
        let ca_key = KeyPair::generate().unwrap();
        let ca_cert = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let gateway = issue_certificate(
            &issuer,
            vec!["localhost".to_owned()],
            ExtendedKeyUsagePurpose::ServerAuth,
        );
        let agent = issue_certificate(
            &issuer,
            vec!["agent-test".to_owned()],
            ExtendedKeyUsagePurpose::ClientAuth,
        );
        let ca_der = ca_cert.der().clone();

        let agent_fingerprint = CertificateFingerprint::from_der(agent.der.as_ref());
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            INSTALLATION.to_string(),
            vec![TENANT_A.to_string(), TENANT_B.to_string()],
            true,
            vec![agent_fingerprint.to_hex()],
        )])
        .unwrap();
        let acceptor = AgentMtlsAcceptor::new(
            vec![gateway.der, ca_der.clone()],
            gateway.key,
            trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            agent_client_config(trusted_roots([ca_der]).unwrap(), vec![agent.der], agent.key)
                .unwrap(),
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            register_gateway_connection(socket, &acceptor, &registry).await
        });

        let socket = tokio::net::TcpStream::connect(address).await.unwrap();
        let agent_ws = register_agent_connection(
            socket,
            &connector,
            "localhost",
            "wss://localhost/agent-tunnel",
            INSTALLATION,
        )
        .await
        .expect("Agent should receive the registration acknowledgement");
        let gateway_connection = gateway_task
            .await
            .expect("Gateway registration task should terminate")
            .expect("trusted Agent should be registered");

        assert_eq!(
            gateway_connection
                .installation()
                .installation_id()
                .as_uuid(),
            INSTALLATION
        );
        assert_eq!(
            gateway_connection
                .installation()
                .tenant_ids()
                .iter()
                .map(|tenant| tenant.as_uuid())
                .collect::<Vec<_>>(),
            vec![TENANT_A, TENANT_B]
        );
        assert_eq!(
            gateway_connection.certificate_fingerprint(),
            agent_fingerprint
        );
        drop((agent_ws, gateway_connection));
    })
    .await
    .expect("AUTH-REG-01 timed out");
}
