use bytes::Bytes;
use external_gateway_transport_prototype::{
    forwarding::{ForwardResult, TcpForwarder},
    http_gateway::HttpGateway,
    ws_stream::{websocket_config, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::YamuxSession,
};
use http::{Request, StatusCode};
use http_body_util::{BodyExt, Full};
use hyper::{body::Incoming, service::service_fn};
use hyper_util::rt::TokioIo;
use std::{net::SocketAddr, time::Duration};
use tokio::{
    net::{TcpListener, TcpStream},
    sync::mpsc,
};
use tokio_tungstenite::{accept_async_with_config, connect_async_with_config};
use yamux::Mode;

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
