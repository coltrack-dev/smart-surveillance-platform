use bytes::Bytes;
use external_gateway_transport_prototype::{
    certificate_identity::{AuthenticatedAgentIdentity, CertificateFingerprint},
    forwarding::TcpForwarder,
    http_gateway::HttpGateway,
    installation_registry::{
        AuthorizationError, InstallationRegistry, InstallationRegistryEntryConfig,
    },
    tls::{
        accept_server_tls, agent_client_config, agent_mtls_server_config_from_pem,
        connect_verified, load_certificate_chain, load_private_key, server_auth_client_config,
        server_only_config_from_pem, trusted_roots, MAX_TLS_MATERIAL_FILE_BYTES,
        TLS_HANDSHAKE_TIMEOUT,
    },
    ws_stream::{websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::YamuxSession,
};
use futures_util::io::{AsyncReadExt as FuturesReadExt, AsyncWriteExt as FuturesWriteExt};
use http::Request;
use http_body_util::{BodyExt, Full};
use hyper_util::rt::TokioIo;
use rcgen::{
    BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
    KeyUsagePurpose,
};
use rustls::pki_types::CertificateDer;
use std::{
    fs::{self, OpenOptions},
    io::Write,
    path::PathBuf,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc,
    },
    time::Duration,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    sync::{mpsc, oneshot},
    time::timeout,
};
use tokio_rustls::{TlsAcceptor, TlsConnector};
use tokio_tungstenite::{
    accept_async_with_config, client_async_with_config, tungstenite::client::IntoClientRequest,
};
use yamux::Mode;

static TEMP_ID: AtomicU64 = AtomicU64::new(0);
const TEST_TIMEOUT: Duration = Duration::from_secs(8);

struct TestIdentityFiles {
    directory: PathBuf,
    root: CertificateDer<'static>,
    root_key_pem: String,
    leaf: CertificateDer<'static>,
    certificate_path: PathBuf,
    private_key_path: PathBuf,
    root_path: PathBuf,
}

impl Drop for TestIdentityFiles {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.directory);
    }
}

fn test_identity(hostname: &str) -> TestIdentityFiles {
    test_identity_with_expiry(hostname, false)
}

fn expired_test_identity(hostname: &str) -> TestIdentityFiles {
    test_identity_with_expiry(hostname, true)
}

fn test_identity_with_expiry(hostname: &str, expired: bool) -> TestIdentityFiles {
    test_identity_with_validity(
        hostname,
        expired,
        false,
        ExtendedKeyUsagePurpose::ServerAuth,
    )
}

fn client_test_identity() -> TestIdentityFiles {
    test_identity_with_validity(
        "agent-test",
        false,
        false,
        ExtendedKeyUsagePurpose::ClientAuth,
    )
}

fn client_identity_with_validity(expired: bool, not_yet_valid: bool) -> TestIdentityFiles {
    test_identity_with_validity(
        "agent-test",
        expired,
        not_yet_valid,
        ExtendedKeyUsagePurpose::ClientAuth,
    )
}

fn test_identity_with_usage(hostname: &str, usage: ExtendedKeyUsagePurpose) -> TestIdentityFiles {
    test_identity_with_validity(hostname, false, false, usage)
}

fn test_identity_with_validity(
    hostname: &str,
    expired: bool,
    not_yet_valid: bool,
    usage: ExtendedKeyUsagePurpose,
) -> TestIdentityFiles {
    let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
    ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    ca_params.key_usages = vec![
        KeyUsagePurpose::DigitalSignature,
        KeyUsagePurpose::KeyCertSign,
        KeyUsagePurpose::CrlSign,
    ];
    let ca_key = KeyPair::generate().unwrap();
    let root_key_pem = ca_key.serialize_pem();
    let ca_certificate = ca_params.self_signed(&ca_key).unwrap();
    let issuer = Issuer::new(ca_params, ca_key);

    let mut server_params = CertificateParams::new(vec![hostname.to_owned()]).unwrap();
    server_params.use_authority_key_identifier_extension = true;
    server_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    server_params.extended_key_usages.push(usage);
    if expired {
        server_params.not_before = rcgen::date_time_ymd(1999, 1, 1);
        server_params.not_after = rcgen::date_time_ymd(2000, 1, 1);
    } else if not_yet_valid {
        server_params.not_before = rcgen::date_time_ymd(2099, 1, 1);
        server_params.not_after = rcgen::date_time_ymd(2100, 1, 1);
    }
    let server_key = KeyPair::generate().unwrap();
    let server_certificate = server_params.signed_by(&server_key, &issuer).unwrap();

    let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
    let directory = std::env::temp_dir().join(format!("gateway-tls-{}-{id}", std::process::id()));
    fs::create_dir(&directory).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o700)).unwrap();
    }

    let certificate_path = directory.join("server-chain.pem");
    let private_key_path = directory.join("server-key.pem");
    let root_path = directory.join("root.pem");
    fs::write(
        &certificate_path,
        format!("{}{}", server_certificate.pem(), ca_certificate.pem()),
    )
    .unwrap();
    fs::write(&root_path, ca_certificate.pem()).unwrap();
    let mut key_options = OpenOptions::new();
    key_options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        key_options.mode(0o600);
    }
    let mut key_file = key_options.open(&private_key_path).unwrap();
    key_file
        .write_all(server_key.serialize_pem().as_bytes())
        .unwrap();

    TestIdentityFiles {
        directory,
        root: ca_certificate.der().clone(),
        root_key_pem,
        leaf: server_certificate.der().clone(),
        certificate_path,
        private_key_path,
        root_path,
    }
}

fn client_identity_signed_by(
    issuer_identity: &TestIdentityFiles,
    usage: ExtendedKeyUsagePurpose,
) -> TestIdentityFiles {
    let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
    ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    ca_params.key_usages = vec![
        KeyUsagePurpose::DigitalSignature,
        KeyUsagePurpose::KeyCertSign,
        KeyUsagePurpose::CrlSign,
    ];
    let issuer_key = KeyPair::from_pem(&issuer_identity.root_key_pem).unwrap();
    let issuer = Issuer::new(ca_params, issuer_key);

    let mut leaf_params = CertificateParams::new(vec!["agent-test".to_owned()]).unwrap();
    leaf_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    leaf_params.extended_key_usages.push(usage);
    leaf_params.use_authority_key_identifier_extension = true;
    let leaf_key = KeyPair::generate().unwrap();
    let leaf = leaf_params.signed_by(&leaf_key, &issuer).unwrap();

    let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
    let directory = std::env::temp_dir().join(format!("gateway-tls-{}-{id}", std::process::id()));
    fs::create_dir(&directory).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o700)).unwrap();
    }
    let certificate_path = directory.join("client-chain.pem");
    let private_key_path = directory.join("client-key.pem");
    let root_path = directory.join("root.pem");
    let root_pem = fs::read_to_string(&issuer_identity.root_path).unwrap();
    fs::write(&certificate_path, format!("{}{}", leaf.pem(), root_pem)).unwrap();
    fs::write(&root_path, root_pem).unwrap();
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut key_file = options.open(&private_key_path).unwrap();
    key_file
        .write_all(leaf_key.serialize_pem().as_bytes())
        .unwrap();

    TestIdentityFiles {
        directory,
        root: issuer_identity.root.clone(),
        root_key_pem: issuer_identity.root_key_pem.clone(),
        leaf: leaf.der().clone(),
        certificate_path,
        private_key_path,
        root_path,
    }
}

fn incomplete_client_identity() -> TestIdentityFiles {
    let mut root_params = CertificateParams::new(Vec::<String>::new()).unwrap();
    root_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    root_params.key_usages = vec![
        KeyUsagePurpose::DigitalSignature,
        KeyUsagePurpose::KeyCertSign,
    ];
    let root_key = KeyPair::generate().unwrap();
    let root_key_pem = root_key.serialize_pem();
    let root_certificate = root_params.self_signed(&root_key).unwrap();
    let root_issuer = Issuer::new(root_params, root_key);

    let mut intermediate_params = CertificateParams::new(Vec::<String>::new()).unwrap();
    intermediate_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    intermediate_params.key_usages = vec![
        KeyUsagePurpose::DigitalSignature,
        KeyUsagePurpose::KeyCertSign,
    ];
    intermediate_params.use_authority_key_identifier_extension = true;
    let intermediate_key = KeyPair::generate().unwrap();
    let _intermediate_certificate = intermediate_params
        .signed_by(&intermediate_key, &root_issuer)
        .unwrap();
    let intermediate_issuer = Issuer::new(intermediate_params, intermediate_key);

    let mut leaf_params = CertificateParams::new(vec!["agent-test".to_owned()]).unwrap();
    leaf_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    leaf_params
        .extended_key_usages
        .push(ExtendedKeyUsagePurpose::ClientAuth);
    leaf_params.use_authority_key_identifier_extension = true;
    let leaf_key = KeyPair::generate().unwrap();
    let leaf_certificate = leaf_params
        .signed_by(&leaf_key, &intermediate_issuer)
        .unwrap();

    let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
    let directory = std::env::temp_dir().join(format!("gateway-tls-{}-{id}", std::process::id()));
    fs::create_dir(&directory).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o700)).unwrap();
    }
    let certificate_path = directory.join("incomplete-client-chain.pem");
    let private_key_path = directory.join("client-key.pem");
    let root_path = directory.join("root.pem");
    fs::write(&certificate_path, leaf_certificate.pem()).unwrap();
    fs::write(&root_path, root_certificate.pem()).unwrap();
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut key_file = options.open(&private_key_path).unwrap();
    key_file
        .write_all(leaf_key.serialize_pem().as_bytes())
        .unwrap();

    TestIdentityFiles {
        directory,
        root: root_certificate.der().clone(),
        root_key_pem,
        leaf: leaf_certificate.der().clone(),
        certificate_path,
        private_key_path,
        root_path,
    }
}

fn client_connector(root: CertificateDer<'static>) -> TlsConnector {
    let roots = trusted_roots([root]).unwrap();
    TlsConnector::from(server_auth_client_config(roots).unwrap())
}

fn server_acceptor(identity: &TestIdentityFiles) -> TlsAcceptor {
    let config =
        server_only_config_from_pem(&identity.certificate_path, &identity.private_key_path)
            .unwrap();
    TlsAcceptor::from(config)
}

fn tls12_server_acceptor(identity: &TestIdentityFiles) -> TlsAcceptor {
    let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let config = rustls::ServerConfig::builder_with_provider(provider)
        .with_protocol_versions(&[&rustls::version::TLS12])
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(
            load_certificate_chain(&identity.certificate_path).unwrap(),
            load_private_key(&identity.private_key_path).unwrap(),
        )
        .unwrap();
    TlsAcceptor::from(Arc::new(config))
}

async fn raw_tls_server(listener: TcpListener, acceptor: TlsAcceptor) {
    let (socket, _) = listener.accept().await.unwrap();
    let mut tls = accept_server_tls(&acceptor, socket).await.unwrap();
    let mut byte = [0; 1];
    tls.read_exact(&mut byte).await.unwrap();
    tls.write_all(&byte).await.unwrap();
}

async fn wss_pair(identity: &TestIdentityFiles) -> (YamuxSession, YamuxSession) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let acceptor = server_acceptor(identity);
    let server_ws = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        let tls = accept_server_tls(&acceptor, socket).await.unwrap();
        let websocket = accept_async_with_config(tls, Some(websocket_config()))
            .await
            .unwrap();
        WsByteStream::new(websocket, DEFAULT_BUFFER_CAPACITY)
    });

    let connector = client_connector(identity.root.clone());
    let socket = TcpStream::connect(address).await.unwrap();
    let tls = connect_verified(&connector, "localhost", socket)
        .await
        .unwrap();
    let request = "wss://localhost/tunnel".into_client_request().unwrap();
    let (websocket, response) = client_async_with_config(request, tls, Some(websocket_config()))
        .await
        .unwrap();
    assert_eq!(response.status(), http::StatusCode::SWITCHING_PROTOCOLS);
    let agent_ws = WsByteStream::new(websocket, DEFAULT_BUFFER_CAPACITY);
    let gateway_ws = server_ws.await.unwrap();

    (
        YamuxSession::new(gateway_ws, Mode::Server),
        YamuxSession::new(agent_ws, Mode::Client),
    )
}

async fn mtls_wss_pair(
    server_identity: &TestIdentityFiles,
    client_identity: &TestIdentityFiles,
    connector: TlsConnector,
) -> (
    YamuxSession,
    YamuxSession,
    AuthenticatedAgentIdentity,
    rustls::ProtocolVersion,
) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let acceptor = TlsAcceptor::from(
        agent_mtls_server_config_from_pem(
            &server_identity.certificate_path,
            &server_identity.private_key_path,
            &client_identity.root_path,
        )
        .unwrap(),
    );
    let server_ws = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        let tls = accept_server_tls(&acceptor, socket).await?;
        let identity = AuthenticatedAgentIdentity::from_mtls_server_stream(&tls)?;
        let version = tls.get_ref().1.protocol_version().unwrap();
        let websocket = accept_async_with_config(tls, Some(websocket_config()))
            .await
            .unwrap();
        Ok::<_, anyhow::Error>((
            WsByteStream::new(websocket, DEFAULT_BUFFER_CAPACITY),
            identity,
            version,
        ))
    });

    let socket = TcpStream::connect(address).await.unwrap();
    let tls = connect_verified(&connector, "localhost", socket)
        .await
        .unwrap();
    let request = "wss://localhost/agent-tunnel"
        .into_client_request()
        .unwrap();
    let (websocket, response) = client_async_with_config(request, tls, Some(websocket_config()))
        .await
        .unwrap();
    assert_eq!(response.status(), http::StatusCode::SWITCHING_PROTOCOLS);
    let (gateway_ws, identity, version) = server_ws.await.unwrap().unwrap();
    (
        YamuxSession::new(gateway_ws, Mode::Server),
        YamuxSession::new(
            WsByteStream::new(websocket, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        ),
        identity,
        version,
    )
}

fn agent_connector(
    server_identity: &TestIdentityFiles,
    client_identity: &TestIdentityFiles,
) -> TlsConnector {
    TlsConnector::from(
        agent_client_config(
            trusted_roots([server_identity.root.clone()]).unwrap(),
            load_certificate_chain(&client_identity.certificate_path).unwrap(),
            load_private_key(&client_identity.private_key_path).unwrap(),
        )
        .unwrap(),
    )
}

fn agent_tls12_connector(
    server_identity: &TestIdentityFiles,
    client_identity: &TestIdentityFiles,
) -> TlsConnector {
    let provider = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let config = rustls::ClientConfig::builder_with_provider(provider)
        .with_protocol_versions(&[&rustls::version::TLS12])
        .unwrap()
        .with_root_certificates(trusted_roots([server_identity.root.clone()]).unwrap())
        .with_client_auth_cert(
            load_certificate_chain(&client_identity.certificate_path).unwrap(),
            load_private_key(&client_identity.private_key_path).unwrap(),
        )
        .unwrap();
    TlsConnector::from(Arc::new(config))
}

#[tokio::test]
async fn tls_01_trusted_server_handshake_checks_hostname_and_accepts_no_client_cert() {
    timeout(TEST_TIMEOUT, async {
        let identity = test_identity("localhost");
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server = tokio::spawn(raw_tls_server(listener, server_acceptor(&identity)));

        let connector = client_connector(identity.root.clone());
        let socket = TcpStream::connect(address).await.unwrap();
        let mut tls = connect_verified(&connector, "localhost", socket)
            .await
            .unwrap();
        assert_eq!(
            tls.get_ref().1.protocol_version(),
            Some(rustls::ProtocolVersion::TLSv1_3)
        );
        assert_eq!(
            tls.get_ref().1.alpn_protocol(),
            Some(b"http/1.1".as_slice())
        );
        tls.write_all(&[0xA5]).await.unwrap();
        let mut echoed = [0];
        tls.read_exact(&mut echoed).await.unwrap();
        assert_eq!(echoed, [0xA5]);
        timeout(TEST_TIMEOUT, server).await.unwrap().unwrap();
    })
    .await
    .expect("TLS-01 timed out");
}

#[tokio::test]
async fn tls_01_tls12_minimum_version_is_supported() {
    timeout(TEST_TIMEOUT, async {
        let identity = test_identity("localhost");
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server = tokio::spawn(raw_tls_server(listener, tls12_server_acceptor(&identity)));

        let connector = client_connector(identity.root.clone());
        let socket = TcpStream::connect(address).await.unwrap();
        let mut tls = connect_verified(&connector, "localhost", socket)
            .await
            .unwrap();
        assert_eq!(
            tls.get_ref().1.protocol_version(),
            Some(rustls::ProtocolVersion::TLSv1_2)
        );
        tls.write_all(&[0x3C]).await.unwrap();
        let mut echoed = [0];
        tls.read_exact(&mut echoed).await.unwrap();
        assert_eq!(echoed, [0x3C]);
        timeout(TEST_TIMEOUT, server).await.unwrap().unwrap();
    })
    .await
    .expect("TLS 1.2 handshake timed out");
}

async fn assert_mtls_yamux_exchange(
    server_identity: &TestIdentityFiles,
    client_identity: &TestIdentityFiles,
    connector: TlsConnector,
    expected_version: rustls::ProtocolVersion,
) {
    let (gateway, mut agent, identity, negotiated) =
        mtls_wss_pair(server_identity, client_identity, connector).await;
    assert_eq!(negotiated, expected_version);
    assert_eq!(
        identity.fingerprint(),
        CertificateFingerprint::from_der(client_identity.leaf.as_ref())
    );
    assert_ne!(
        identity.fingerprint(),
        CertificateFingerprint::from_der(client_identity.root.as_ref())
    );

    let mut outbound = gateway.open_stream().await.unwrap();
    outbound
        .write_all(b"mtls-yamux-request\0\xff")
        .await
        .unwrap();
    outbound.flush().await.unwrap();
    let mut inbound = agent.accept_stream().await.unwrap();
    let mut request = vec![0; b"mtls-yamux-request\0\xff".len()];
    inbound.read_exact(&mut request).await.unwrap();
    assert_eq!(&request, b"mtls-yamux-request\0\xff");
    inbound.write_all(b"mtls-yamux-response").await.unwrap();
    inbound.flush().await.unwrap();
    let mut response = vec![0; b"mtls-yamux-response".len()];
    outbound.read_exact(&mut response).await.unwrap();
    assert_eq!(&response, b"mtls-yamux-response");
}

#[tokio::test]
async fn tls_02_trusted_mutual_tls_accepts_tls13_and_tls12_and_exposes_peer_chain() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let client_identity = client_test_identity();
        assert_mtls_yamux_exchange(
            &server_identity,
            &client_identity,
            agent_connector(&server_identity, &client_identity),
            rustls::ProtocolVersion::TLSv1_3,
        )
        .await;
        assert_mtls_yamux_exchange(
            &server_identity,
            &client_identity,
            agent_tls12_connector(&server_identity, &client_identity),
            rustls::ProtocolVersion::TLSv1_2,
        )
        .await;
    })
    .await
    .expect("TLS-02 mTLS handshakes or Yamux exchange timed out");
}

#[test]
fn cert_id_02_distinct_certificates_have_distinct_fingerprints() {
    let first = client_test_identity();
    let second = client_test_identity();
    assert_ne!(
        CertificateFingerprint::from_der(first.leaf.as_ref()),
        CertificateFingerprint::from_der(second.leaf.as_ref())
    );
}

#[test]
fn cert_id_03_reissued_certificate_with_same_key_has_new_fingerprint() {
    let key = KeyPair::generate().unwrap();
    let first_params = CertificateParams::new(vec!["agent-one".to_owned()]).unwrap();
    let first = first_params.self_signed(&key).unwrap();
    let second_params = CertificateParams::new(vec!["agent-two".to_owned()]).unwrap();
    let second = second_params.self_signed(&key).unwrap();
    assert_ne!(
        CertificateFingerprint::from_der(first.der().as_ref()),
        CertificateFingerprint::from_der(second.der().as_ref())
    );
}

#[tokio::test]
async fn registry_01_authenticated_certificate_resolves_trusted_installation_and_tenant() {
    timeout(TEST_TIMEOUT, async {
        let server = test_identity("localhost");
        let client = client_test_identity();
        let (_gateway, _agent, authenticated_identity, _) =
            mtls_wss_pair(&server, &client, agent_connector(&server, &client)).await;
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            "11111111-1111-4111-8111-111111111111",
            vec!["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".to_owned()],
            true,
            vec![authenticated_identity.fingerprint().to_hex()],
        )])
        .unwrap();

        let context = registry.authorize(&authenticated_identity).unwrap();
        assert_eq!(
            context.installation_id().to_string(),
            "11111111-1111-4111-8111-111111111111"
        );
        assert_eq!(context.tenant_ids().len(), 1);
        assert_eq!(
            context.tenant_ids()[0].to_string(),
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        );
    })
    .await
    .expect("REGISTRY-01 timed out");
}

#[tokio::test]
async fn registry_02_unknown_authenticated_fingerprint_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server = test_identity("localhost");
        let client = client_test_identity();
        let (_gateway, _agent, authenticated_identity, _) =
            mtls_wss_pair(&server, &client, agent_connector(&server, &client)).await;
        let unrelated = client_test_identity();
        let unrelated_fingerprint = CertificateFingerprint::from_der(unrelated.leaf.as_ref());
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            "11111111-1111-4111-8111-111111111111",
            vec!["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".to_owned()],
            true,
            vec![unrelated_fingerprint.to_hex()],
        )])
        .unwrap();

        assert_eq!(
            registry.authorize(&authenticated_identity),
            Err(AuthorizationError::AgentNotAuthorized)
        );
    })
    .await
    .expect("REGISTRY-02 timed out");
}

#[tokio::test]
async fn registry_03_disabled_installation_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server = test_identity("localhost");
        let client = client_test_identity();
        let (_gateway, _agent, authenticated_identity, _) =
            mtls_wss_pair(&server, &client, agent_connector(&server, &client)).await;
        let registry = InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
            "11111111-1111-4111-8111-111111111111",
            vec!["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".to_owned()],
            false,
            vec![authenticated_identity.fingerprint().to_hex()],
        )])
        .unwrap();

        assert_eq!(
            registry.authorize(&authenticated_identity),
            Err(AuthorizationError::AgentNotAuthorized)
        );
    })
    .await
    .expect("REGISTRY-03 timed out");
}

#[tokio::test]
async fn registry_07_authenticated_installations_resolve_to_isolated_tenants() {
    timeout(TEST_TIMEOUT, async {
        let server_a = test_identity("localhost");
        let client_a = client_test_identity();
        let (_gateway_a, _agent_a, identity_a, _) =
            mtls_wss_pair(&server_a, &client_a, agent_connector(&server_a, &client_a)).await;
        let server_b = test_identity("localhost");
        let client_b = client_test_identity();
        let (_gateway_b, _agent_b, identity_b, _) =
            mtls_wss_pair(&server_b, &client_b, agent_connector(&server_b, &client_b)).await;
        let registry = InstallationRegistry::new(vec![
            InstallationRegistryEntryConfig::new(
                "11111111-1111-4111-8111-111111111111",
                vec!["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".to_owned()],
                true,
                vec![identity_a.fingerprint().to_hex()],
            ),
            InstallationRegistryEntryConfig::new(
                "22222222-2222-4222-8222-222222222222",
                vec!["bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb".to_owned()],
                true,
                vec![identity_b.fingerprint().to_hex()],
            ),
        ])
        .unwrap();

        let context_a = registry.authorize(&identity_a).unwrap();
        let context_b = registry.authorize(&identity_b).unwrap();
        assert_ne!(context_a.installation_id(), context_b.installation_id());
        assert_eq!(context_a.tenant_ids().len(), 1);
        assert_eq!(context_b.tenant_ids().len(), 1);
        assert_ne!(context_a.tenant_ids()[0], context_b.tenant_ids()[0]);
    })
    .await
    .expect("REGISTRY-07 timed out");
}

#[tokio::test]
async fn cert_id_05_server_only_tls_cannot_construct_authenticated_agent_identity() {
    timeout(TEST_TIMEOUT, async {
        let identity = test_identity("localhost");
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let acceptor = server_acceptor(&identity);
        let server = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            let tls = accept_server_tls(&acceptor, socket).await?;
            AuthenticatedAgentIdentity::from_mtls_server_stream(&tls)
        });
        let socket = TcpStream::connect(address).await.unwrap();
        let tls = connect_verified(
            &client_connector(identity.root.clone()),
            "localhost",
            socket,
        )
        .await
        .unwrap();
        drop(tls);
        let result = timeout(TEST_TIMEOUT, server).await.unwrap().unwrap();
        assert!(
            result.is_err(),
            "server-only TLS produced an Agent identity"
        );
    })
    .await
    .expect("CERT-ID-05 server-only identity rejection timed out");
}

async fn rejected_mtls_connection(server_identity: &TestIdentityFiles, connector: TlsConnector) {
    rejected_mtls_connection_with_client_ca(server_identity, &server_identity.root_path, connector)
        .await;
}

async fn rejected_mtls_connection_with_client_ca(
    server_identity: &TestIdentityFiles,
    client_ca_path: &std::path::Path,
    connector: TlsConnector,
) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let acceptor = TlsAcceptor::from(
        agent_mtls_server_config_from_pem(
            &server_identity.certificate_path,
            &server_identity.private_key_path,
            client_ca_path,
        )
        .unwrap(),
    );
    let server = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        let tls = accept_server_tls(&acceptor, socket).await?;
        let websocket = accept_async_with_config(tls, Some(websocket_config())).await?;
        Ok::<_, anyhow::Error>(websocket)
    });

    let socket = TcpStream::connect(address).await.unwrap();
    let client_result = connect_verified(&connector, "localhost", socket).await;
    if let Ok(tls) = client_result {
        let request = "wss://localhost/agent-tunnel"
            .into_client_request()
            .unwrap();
        assert!(
            client_async_with_config(request, tls, Some(websocket_config()))
                .await
                .is_err()
        );
    }
    let server_result = timeout(TEST_TIMEOUT, server).await.unwrap().unwrap();
    assert!(
        server_result.is_err(),
        "mTLS endpoint accepted an unauthenticated client"
    );
}

#[tokio::test]
async fn tls_03_missing_client_certificate_is_rejected_before_wss_or_yamux() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let no_certificate =
            server_auth_client_config(trusted_roots([server_identity.root.clone()]).unwrap())
                .unwrap();
        rejected_mtls_connection(&server_identity, TlsConnector::from(no_certificate)).await;
    })
    .await
    .expect("TLS-03 rejection timed out");
}

#[tokio::test]
async fn tls_04_untrusted_client_certificate_is_rejected_before_wss_or_yamux() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let unrelated_client = client_test_identity();
        let connector = agent_connector(&server_identity, &unrelated_client);
        rejected_mtls_connection(&server_identity, connector).await;

        // A failed client must not affect a later, valid authenticated session.
        let trusted_client = client_test_identity();
        assert_mtls_yamux_exchange(
            &server_identity,
            &trusted_client,
            agent_connector(&server_identity, &trusted_client),
            rustls::ProtocolVersion::TLSv1_3,
        )
        .await;
    })
    .await
    .expect("TLS-04 rejection timed out");
}

#[tokio::test]
async fn tls_11_expired_client_certificate_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let expired_client = client_identity_with_validity(true, false);
        let connector = agent_connector(&server_identity, &expired_client);
        rejected_mtls_connection_with_client_ca(
            &server_identity,
            &expired_client.root_path,
            connector,
        )
        .await;
    })
    .await
    .expect("expired client certificate rejection timed out");
}

#[tokio::test]
async fn tls_12_not_yet_valid_client_certificate_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let future_client = client_identity_with_validity(false, true);
        let connector = agent_connector(&server_identity, &future_client);
        rejected_mtls_connection_with_client_ca(
            &server_identity,
            &future_client.root_path,
            connector,
        )
        .await;
    })
    .await
    .expect("not-yet-valid client certificate rejection timed out");
}

#[tokio::test]
async fn tls_13_client_certificate_with_server_only_eku_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let wrong_eku = test_identity_with_usage("agent-test", ExtendedKeyUsagePurpose::ServerAuth);
        let connector = agent_connector(&server_identity, &wrong_eku);
        rejected_mtls_connection_with_client_ca(&server_identity, &wrong_eku.root_path, connector)
            .await;
    })
    .await
    .expect("incompatible client EKU rejection timed out");
}

#[tokio::test]
async fn tls_14_server_certificate_with_client_only_eku_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let wrong_eku_server =
            test_identity_with_usage("localhost", ExtendedKeyUsagePurpose::ClientAuth);
        let trusted_root = wrong_eku_server.root.clone();
        let result = tls_client_result(wrong_eku_server, trusted_root, "localhost").await;
        assert!(
            result.is_err(),
            "server certificate with client-only EKU was accepted"
        );
    })
    .await
    .expect("incompatible server EKU rejection timed out");
}

#[tokio::test]
async fn tls_15_incomplete_client_certificate_chain_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let incomplete_client = incomplete_client_identity();
        let connector = agent_connector(&server_identity, &incomplete_client);
        rejected_mtls_connection_with_client_ca(
            &server_identity,
            &incomplete_client.root_path,
            connector,
        )
        .await;
    })
    .await
    .expect("incomplete certificate chain rejection timed out");
}

#[tokio::test]
async fn tls_16_certificate_private_key_mismatch_is_rejected_at_configuration() {
    let identity = test_identity("localhost");
    let other_identity = test_identity("other");
    let client_config = agent_client_config(
        trusted_roots([identity.root.clone()]).unwrap(),
        load_certificate_chain(&identity.certificate_path).unwrap(),
        load_private_key(&other_identity.private_key_path).unwrap(),
    );
    assert!(client_config.is_err(), "mismatched Agent key was accepted");

    let server_config = external_gateway_transport_prototype::tls::server_only_config(
        load_certificate_chain(&identity.certificate_path).unwrap(),
        load_private_key(&other_identity.private_key_path).unwrap(),
    );
    assert!(
        server_config.is_err(),
        "mismatched Gateway key was accepted"
    );
}

#[tokio::test]
async fn tls_17_client_certificate_trusted_only_by_wrong_endpoint_ca_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let agent_ca_identity = client_test_identity();
        // The peer chain is valid under the Gateway server CA, but the Agent
        // endpoint is configured with a distinct Agent CA trust store.
        let client_certificate =
            client_identity_signed_by(&server_identity, ExtendedKeyUsagePurpose::ClientAuth);
        let connector = agent_connector(&server_identity, &client_certificate);
        rejected_mtls_connection_with_client_ca(
            &server_identity,
            &agent_ca_identity.root_path,
            connector,
        )
        .await;
    })
    .await
    .expect("wrong-endpoint trust rejection timed out");
}

#[cfg(unix)]
#[tokio::test]
async fn tls_key_loader_rejects_symlink_and_oversized_material() {
    use std::os::unix::fs::{symlink, PermissionsExt};

    let identity = test_identity("localhost");
    let symlink_path = identity.directory.join("key-link.pem");
    symlink(&identity.private_key_path, &symlink_path).unwrap();
    assert!(load_private_key(&symlink_path).is_err());

    let oversized_path = identity.directory.join("oversized-key.pem");
    fs::write(&oversized_path, b"x").unwrap();
    fs::set_permissions(&oversized_path, fs::Permissions::from_mode(0o600)).unwrap();
    OpenOptions::new()
        .write(true)
        .open(&oversized_path)
        .unwrap()
        .set_len(MAX_TLS_MATERIAL_FILE_BYTES + 1)
        .unwrap();
    assert!(load_private_key(&oversized_path).is_err());
}

#[tokio::test]
async fn tls_idle_peer_handshake_times_out_and_server_task_terminates() {
    timeout(TLS_HANDSHAKE_TIMEOUT + Duration::from_secs(2), async {
        let identity = test_identity("localhost");
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let acceptor = server_acceptor(&identity);
        let (accepted_tx, accepted_rx) = oneshot::channel();
        let server_task = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            let _ = accepted_tx.send(());
            accept_server_tls(&acceptor, socket).await
        });
        let idle_peer = TcpStream::connect(address).await.unwrap();
        accepted_rx.await.unwrap();
        let result = timeout(TLS_HANDSHAKE_TIMEOUT + Duration::from_secs(1), server_task)
            .await
            .expect("TLS handshake task remained pending past its timeout")
            .unwrap();
        let error = result.expect_err("idle TCP peer unexpectedly completed TLS");
        assert!(error.to_string().contains("timed out"));
        drop(idle_peer);
    })
    .await
    .expect("idle TLS peer acceptance timed out");
}

#[test]
fn tls_mtls_configs_disable_resumption_and_early_data() {
    let server_identity = test_identity("localhost");
    let client_identity = client_test_identity();
    let server_config = agent_mtls_server_config_from_pem(
        &server_identity.certificate_path,
        &server_identity.private_key_path,
        &client_identity.root_path,
    )
    .unwrap();
    assert!(!server_config.session_storage.can_cache());
    assert_eq!(server_config.send_tls13_tickets, 0);
    assert_eq!(server_config.max_tls13_tickets, 0);
    assert_eq!(server_config.max_early_data_size, 0);
    assert!(!server_config.send_half_rtt_data);

    let client_config = agent_client_config(
        trusted_roots([server_identity.root.clone()]).unwrap(),
        load_certificate_chain(&client_identity.certificate_path).unwrap(),
        load_private_key(&client_identity.private_key_path).unwrap(),
    )
    .unwrap();
    assert!(!client_config.enable_early_data);
}

#[cfg(unix)]
#[tokio::test]
async fn tls_private_key_loader_rejects_group_or_world_readable_files() {
    use std::os::unix::fs::PermissionsExt;

    let identity = test_identity("localhost");
    fs::set_permissions(
        &identity.private_key_path,
        fs::Permissions::from_mode(0o644),
    )
    .unwrap();
    assert!(load_private_key(&identity.private_key_path).is_err());
}

#[tokio::test]
async fn tls_wss_yamux_reverse_request_response_succeeds() {
    timeout(TEST_TIMEOUT, async {
        let identity = test_identity("localhost");
        let (gateway, mut agent) = wss_pair(&identity).await;
        let mut gateway_stream = gateway.open_stream().await.unwrap();
        let request = b"verified-wss-yamux-request\0\xff";
        gateway_stream.write_all(request).await.unwrap();
        gateway_stream.flush().await.unwrap();

        let mut agent_stream = agent.accept_stream().await.unwrap();
        let mut received = vec![0; request.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        assert_eq!(received, request);

        let response = b"verified-wss-yamux-response";
        agent_stream.write_all(response).await.unwrap();
        agent_stream.flush().await.unwrap();
        let mut returned = vec![0; response.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, response);
    })
    .await
    .expect("WSS Yamux exchange timed out");
}

#[tokio::test]
async fn tls_http_forwarding_uses_the_encrypted_wss_yamux_tunnel() {
    timeout(TEST_TIMEOUT, async {
        let identity = test_identity("localhost");
        let agent_identity = client_test_identity();
        let (gateway_session, agent_session, identity, _) = mtls_wss_pair(
            &identity,
            &agent_identity,
            agent_connector(&identity, &agent_identity),
        )
        .await;
        assert_eq!(
            identity.fingerprint(),
            CertificateFingerprint::from_der(agent_identity.leaf.as_ref())
        );

        let upstream_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let upstream_address = upstream_listener.local_addr().unwrap();
        let upstream = tokio::spawn(async move {
            for (path, body) in [
                (
                    "/tls-probe?source=wss",
                    b"mtls-http-response-one".as_slice(),
                ),
                (
                    "/tls-probe?source=wss-two",
                    b"mtls-http-response-two".as_slice(),
                ),
            ] {
                let (mut socket, _) = upstream_listener.accept().await.unwrap();
                let mut request = Vec::new();
                let mut byte = [0; 1];
                while request.len() < 8192 && !request.ends_with(b"\r\n\r\n") {
                    socket.read_exact(&mut byte).await.unwrap();
                    request.push(byte[0]);
                }
                let request_text = String::from_utf8(request).unwrap().to_ascii_lowercase();
                assert!(request_text.starts_with(&format!("get {path} ")));
                assert!(request_text.contains(&format!("host: {upstream_address}")));
                let response = format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    body.len()
                );
                socket.write_all(response.as_bytes()).await.unwrap();
                socket.write_all(body).await.unwrap();
            }
        });

        let (events_tx, _events_rx) = mpsc::channel(4);
        let forwarding =
            tokio::spawn(TcpForwarder::new(upstream_address).serve(agent_session, events_tx));
        let gateway_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway_address = gateway_listener.local_addr().unwrap();
        let gateway = HttpGateway::new(upstream_address.to_string()).unwrap();
        let gateway_task = tokio::spawn(async move {
            gateway
                .serve(gateway_listener, gateway_session)
                .await
                .unwrap();
        });

        let socket = TcpStream::connect(gateway_address).await.unwrap();
        let (mut sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(socket))
            .await
            .unwrap();
        let client_task = tokio::spawn(connection);
        for (path, expected) in [
            ("/tls-probe?source=wss", "mtls-http-response-one"),
            ("/tls-probe?source=wss-two", "mtls-http-response-two"),
        ] {
            let request = Request::builder()
                .uri(path)
                .body(Full::new(Bytes::new()))
                .unwrap();
            let response = sender.send_request(request).await.unwrap();
            assert_eq!(response.status(), http::StatusCode::OK);
            assert_eq!(
                response.into_body().collect().await.unwrap().to_bytes(),
                expected
            );
        }
        timeout(TEST_TIMEOUT, upstream).await.unwrap().unwrap();
        drop(sender);
        gateway_task.abort();
        client_task.abort();
        forwarding.abort();
    })
    .await
    .expect("HTTP forwarding over WSS timed out");
}

async fn tls_client_result(
    server_identity: TestIdentityFiles,
    trusted_root: CertificateDer<'static>,
    hostname: &'static str,
) -> anyhow::Result<()> {
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let address = listener.local_addr()?;
    let acceptor = server_acceptor(&server_identity);
    let server = tokio::spawn(async move {
        let (socket, _) = listener.accept().await.unwrap();
        accept_server_tls(&acceptor, socket).await
    });
    let connector = client_connector(trusted_root);
    let socket = TcpStream::connect(address).await?;
    let result = connect_verified(&connector, hostname, socket)
        .await
        .map(|_| ());
    let _ = timeout(TEST_TIMEOUT, server).await;
    result
}

#[tokio::test]
async fn tls_05_untrusted_server_certificate_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("localhost");
        let unrelated_root = test_identity("unrelated-root");
        let result =
            tls_client_result(server_identity, unrelated_root.root.clone(), "localhost").await;
        assert!(result.is_err(), "untrusted server certificate was accepted");
    })
    .await
    .expect("TLS-05 timed out");
}

#[tokio::test]
async fn tls_06_hostname_mismatch_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = test_identity("not-localhost.invalid");
        let trusted_root = server_identity.root.clone();
        let result = tls_client_result(server_identity, trusted_root, "localhost").await;
        assert!(result.is_err(), "hostname mismatch was accepted");
    })
    .await
    .expect("TLS-06 timed out");
}

#[tokio::test]
async fn tls_07_expired_server_certificate_is_rejected() {
    timeout(TEST_TIMEOUT, async {
        let server_identity = expired_test_identity("localhost");
        let trusted_root = server_identity.root.clone();
        let result = tls_client_result(server_identity, trusted_root, "localhost").await;
        assert!(result.is_err(), "expired server certificate was accepted");
    })
    .await
    .expect("TLS-07 timed out");
}

#[tokio::test]
async fn tls_08_plaintext_is_rejected_by_tls_only_listener() {
    timeout(TEST_TIMEOUT, async {
        let identity = test_identity("localhost");
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let acceptor = server_acceptor(&identity);
        let server = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            accept_server_tls(&acceptor, socket).await
        });

        let mut plaintext = TcpStream::connect(address).await.unwrap();
        plaintext
            .write_all(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            .await
            .unwrap();
        plaintext.shutdown().await.unwrap();
        let result = timeout(TEST_TIMEOUT, server).await.unwrap().unwrap();
        assert!(result.is_err(), "TLS listener accepted plaintext HTTP");
    })
    .await
    .expect("TLS-08 timed out");
}
