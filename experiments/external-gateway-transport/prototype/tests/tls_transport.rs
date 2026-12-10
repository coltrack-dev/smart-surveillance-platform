use bytes::Bytes;
use external_gateway_transport_prototype::{
    forwarding::TcpForwarder,
    http_gateway::HttpGateway,
    tls::{
        accept_server_tls, agent_client_config, agent_mtls_server_config_from_pem,
        connect_verified, load_certificate_chain, load_private_key, server_auth_client_config,
        server_only_config_from_pem, trusted_roots, verified_peer_certificates,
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
    sync::mpsc,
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
    test_identity_with_usage(hostname, expired, ExtendedKeyUsagePurpose::ServerAuth)
}

fn client_test_identity() -> TestIdentityFiles {
    test_identity_with_usage("agent-test", false, ExtendedKeyUsagePurpose::ClientAuth)
}

fn test_identity_with_usage(
    hostname: &str,
    expired: bool,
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
    let ca_certificate = ca_params.self_signed(&ca_key).unwrap();
    let issuer = Issuer::new(ca_params, ca_key);

    let mut server_params = CertificateParams::new(vec![hostname.to_owned()]).unwrap();
    server_params.use_authority_key_identifier_extension = true;
    server_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
    server_params.extended_key_usages.push(usage);
    if expired {
        server_params.not_before = rcgen::date_time_ymd(1999, 1, 1);
        server_params.not_after = rcgen::date_time_ymd(2000, 1, 1);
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
        leaf: server_certificate.der().clone(),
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
    Vec<CertificateDer<'static>>,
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
        let chain = verified_peer_certificates(&tls)?.to_vec();
        let version = tls.get_ref().1.protocol_version().unwrap();
        let websocket = accept_async_with_config(tls, Some(websocket_config()))
            .await
            .unwrap();
        Ok::<_, anyhow::Error>((
            WsByteStream::new(websocket, DEFAULT_BUFFER_CAPACITY),
            chain,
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
    let (gateway_ws, peer_chain, version) = server_ws.await.unwrap().unwrap();
    (
        YamuxSession::new(gateway_ws, Mode::Server),
        YamuxSession::new(
            WsByteStream::new(websocket, DEFAULT_BUFFER_CAPACITY),
            Mode::Client,
        ),
        peer_chain,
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
    let (gateway, mut agent, peer_chain, negotiated) =
        mtls_wss_pair(server_identity, client_identity, connector).await;
    assert_eq!(negotiated, expected_version);
    assert_eq!(peer_chain.first(), Some(&client_identity.leaf));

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

async fn rejected_mtls_connection(server_identity: &TestIdentityFiles, connector: TlsConnector) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let acceptor = TlsAcceptor::from(
        agent_mtls_server_config_from_pem(
            &server_identity.certificate_path,
            &server_identity.private_key_path,
            &server_identity.root_path,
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
    })
    .await
    .expect("TLS-04 rejection timed out");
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
        let (gateway_session, agent_session, peer_chain, _) = mtls_wss_pair(
            &identity,
            &agent_identity,
            agent_connector(&identity, &agent_identity),
        )
        .await;
        assert_eq!(peer_chain.first(), Some(&agent_identity.leaf));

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
