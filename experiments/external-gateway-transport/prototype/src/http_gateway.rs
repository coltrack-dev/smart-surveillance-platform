//! Loopback-only HTTP/1.1 Gateway endpoint over Gateway-initiated Yamux streams.

use crate::yamux_session::{ManagedStream, YamuxSession};
use bytes::Bytes;
use http::{header, HeaderMap, HeaderName, HeaderValue, Request, Response, StatusCode};
use http_body_util::{combinators::UnsyncBoxBody, BodyExt, Full, StreamBody};
use hyper::{body::Incoming, service::service_fn};
use hyper_util::rt::TokioIo;
use std::{collections::HashSet, convert::Infallible, error::Error, sync::Arc, time::Duration};
use tokio::{
    net::TcpListener,
    sync::{mpsc, oneshot, watch},
    task::{JoinHandle, JoinSet},
    time::timeout,
};
use tokio_util::compat::FuturesAsyncReadCompatExt;

pub const MAX_HTTP_CLIENT_CONNECTIONS: usize = 64;
pub const MAX_PENDING_HTTP_STREAMS: usize = 32;
pub const YAMUX_OPEN_TIMEOUT: Duration = Duration::from_secs(5);
pub const UPSTREAM_RESPONSE_HEADERS_TIMEOUT: Duration = Duration::from_secs(10);
type BoxError = Box<dyn Error + Send + Sync>;
type GatewayBody = UnsyncBoxBody<Bytes, BoxError>;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct HttpTaskState {
    pub gateway_connections: usize,
    pub upstream_http_tasks: usize,
    pub yamux_streams: usize,
}

#[derive(Clone)]
pub struct HttpTaskObserver(watch::Receiver<HttpTaskState>);

impl HttpTaskObserver {
    pub async fn wait_for_upstream_http_tasks(&mut self, min_count: usize) -> HttpTaskState {
        self.wait_for(|state| state.upstream_http_tasks >= min_count)
            .await
    }

    pub async fn wait_for_yamux_streams(&mut self, min_count: usize) -> HttpTaskState {
        self.wait_for(|state| state.yamux_streams >= min_count)
            .await
    }

    pub async fn wait_quiescent(&mut self) -> HttpTaskState {
        self.wait_for(|state| {
            state.gateway_connections == 0
                && state.upstream_http_tasks == 0
                && state.yamux_streams == 0
        })
        .await
    }

    async fn wait_for(&mut self, predicate: impl Fn(HttpTaskState) -> bool) -> HttpTaskState {
        loop {
            let state = *self.0.borrow_and_update();
            if predicate(state) {
                return state;
            }
            self.0.changed().await.expect("HTTP task observer closed");
        }
    }
}

#[derive(Clone, Copy)]
enum HttpTaskKind {
    GatewayConnection,
    UpstreamHttp,
    YamuxStream,
}

struct HttpTaskGuard {
    state: watch::Sender<HttpTaskState>,
    kind: HttpTaskKind,
}

impl HttpTaskGuard {
    fn new(state: watch::Sender<HttpTaskState>, kind: HttpTaskKind) -> Self {
        state.send_modify(|counts| adjust_http_task_count(counts, kind, true));
        Self { state, kind }
    }
}

impl Drop for HttpTaskGuard {
    fn drop(&mut self) {
        self.state
            .send_modify(|counts| adjust_http_task_count(counts, self.kind, false));
    }
}

fn adjust_http_task_count(state: &mut HttpTaskState, kind: HttpTaskKind, add: bool) {
    let count = match kind {
        HttpTaskKind::GatewayConnection => &mut state.gateway_connections,
        HttpTaskKind::UpstreamHttp => &mut state.upstream_http_tasks,
        HttpTaskKind::YamuxStream => &mut state.yamux_streams,
    };
    if add {
        *count += 1;
    } else {
        *count -= 1;
    }
}

struct StreamRequest(oneshot::Sender<Result<ManagedStream, &'static str>>);

#[derive(Clone)]
struct StreamBroker(mpsc::Sender<StreamRequest>);

impl StreamBroker {
    async fn open(&self) -> Result<ManagedStream, &'static str> {
        let (reply, response) = oneshot::channel();
        self.0
            .send(StreamRequest(reply))
            .await
            .map_err(|_| "Gateway session closed")?;
        response.await.map_err(|_| "Gateway session closed")?
    }
}

/// Owns the HTTP endpoint and multiplexes request stream creation through one
/// task which retains exclusive ownership of the non-Sync YamuxSession.
pub struct HttpGateway {
    upstream_host: HeaderValue,
    task_state: watch::Sender<HttpTaskState>,
}

impl HttpGateway {
    /// `upstream_host` is configured by the operator and replaces every client
    /// supplied Host header. It must be an HTTP authority, without a scheme.
    pub fn new(upstream_host: impl AsRef<str>) -> Result<Self, http::header::InvalidHeaderValue> {
        let (task_state, _) = watch::channel(HttpTaskState::default());
        Ok(Self {
            upstream_host: HeaderValue::from_str(upstream_host.as_ref())?,
            task_state,
        })
    }

    pub fn task_observer(&self) -> HttpTaskObserver {
        HttpTaskObserver(self.task_state.subscribe())
    }

    /// Serve HTTP only on a loopback listener. The session is retained by this
    /// task; client tasks request streams through a bounded broker.
    pub async fn serve(self, listener: TcpListener, session: YamuxSession) -> std::io::Result<()> {
        let address = listener.local_addr()?;
        if !address.ip().is_loopback() {
            return Err(std::io::Error::new(
                std::io::ErrorKind::PermissionDenied,
                "experimental HTTP Gateway must bind to loopback",
            ));
        }

        let (stream_tx, mut stream_rx) = mpsc::channel::<StreamRequest>(MAX_PENDING_HTTP_STREAMS);
        let broker = StreamBroker(stream_tx);
        let upstream_host = Arc::new(self.upstream_host);
        let task_state = self.task_state;
        let mut clients = JoinSet::new();

        loop {
            tokio::select! {
                accepted = listener.accept(), if clients.len() < MAX_HTTP_CLIENT_CONNECTIONS => {
                    let (socket, _) = accepted?;
                    let broker = broker.clone();
                    let upstream_host = upstream_host.clone();
                    let task_state = task_state.clone();
                    clients.spawn(async move {
                        let _connection_guard = HttpTaskGuard::new(task_state.clone(), HttpTaskKind::GatewayConnection);
                        let service = service_fn(move |request| {
                            proxy_request(request, broker.clone(), upstream_host.clone(), task_state.clone())
                        });
                        let connection = hyper::server::conn::http1::Builder::new()
                            .serve_connection(TokioIo::new(socket), service);
                        let _ = connection.await;
                    });
                }
                request = stream_rx.recv() => match request {
                    Some(StreamRequest(reply)) => {
                        // This await only submits/creates one local logical stream;
                        // HTTP body I/O and the Hyper connection run in client tasks.
                        let result = timeout(YAMUX_OPEN_TIMEOUT, session.open_stream())
                            .await
                            .map_err(|_| "Yamux stream open timed out")
                            .and_then(|result| result);
                        let _ = reply.send(result);
                    }
                    None => break,
                },
                _ = clients.join_next(), if !clients.is_empty() => {}
            }
        }
        while clients.join_next().await.is_some() {}
        Ok(())
    }
}

async fn proxy_request(
    mut request: Request<Incoming>,
    broker: StreamBroker,
    upstream_host: Arc<HeaderValue>,
    task_state: watch::Sender<HttpTaskState>,
) -> Result<Response<GatewayBody>, Infallible> {
    if reject_request(&request) {
        return Ok(error_response(
            StatusCode::BAD_REQUEST,
            b"unsupported request form\n",
        ));
    }

    let path_and_query = request
        .uri()
        .path_and_query()
        .map(|value| value.as_str())
        .unwrap_or("/");
    let uri = match path_and_query.parse() {
        Ok(uri) => uri,
        Err(_) => {
            return Ok(error_response(
                StatusCode::BAD_REQUEST,
                b"invalid request target\n",
            ))
        }
    };
    *request.uri_mut() = uri;
    *request.version_mut() = http::Version::HTTP_11;
    filter_hop_by_hop(request.headers_mut());
    request
        .headers_mut()
        .insert(header::HOST, upstream_host.as_ref().clone());

    let stream = match timeout(YAMUX_OPEN_TIMEOUT, broker.open()).await {
        Ok(Ok(stream)) => stream,
        Ok(Err(_)) | Err(_) => {
            return Ok(error_response(
                StatusCode::BAD_GATEWAY,
                b"gateway tunnel unavailable\n",
            ));
        }
    };
    match upstream_request(stream, request, task_state).await {
        Ok(response) => Ok(response),
        Err(()) => Ok(error_response(
            StatusCode::BAD_GATEWAY,
            b"upstream connection failed\n",
        )),
    }
}

fn reject_request(request: &Request<Incoming>) -> bool {
    if request.method() == http::Method::CONNECT
        || request.uri().scheme().is_some()
        || request.uri().authority().is_some()
    {
        return true;
    }
    if request.headers().contains_key(header::UPGRADE) {
        return true;
    }
    connection_tokens(request.headers()).contains("upgrade")
}

fn connection_tokens(headers: &HeaderMap) -> HashSet<String> {
    headers
        .get_all(header::CONNECTION)
        .iter()
        .filter_map(|value| value.to_str().ok())
        .flat_map(|value| value.split(','))
        .map(|value| value.trim().to_ascii_lowercase())
        .filter(|value| !value.is_empty())
        .collect()
}

fn filter_hop_by_hop(headers: &mut HeaderMap) {
    let mut remove = vec![
        header::CONNECTION,
        HeaderName::from_static("keep-alive"),
        header::PROXY_AUTHENTICATE,
        header::PROXY_AUTHORIZATION,
        header::TE,
        header::TRAILER,
        header::TRANSFER_ENCODING,
        header::UPGRADE,
    ];
    remove.extend(
        connection_tokens(headers)
            .iter()
            .filter_map(|name| HeaderName::from_bytes(name.as_bytes()).ok()),
    );
    for name in remove {
        headers.remove(name);
    }
}

async fn upstream_request(
    stream: ManagedStream,
    request: Request<Incoming>,
    task_state: watch::Sender<HttpTaskState>,
) -> Result<Response<GatewayBody>, ()> {
    let stream_guard = HttpTaskGuard::new(task_state.clone(), HttpTaskKind::YamuxStream);
    let io = TokioIo::new(stream.compat());
    let (mut sender, connection) = timeout(
        UPSTREAM_RESPONSE_HEADERS_TIMEOUT,
        hyper::client::conn::http1::handshake(io),
    )
    .await
    .map_err(|_| ())?
    .map_err(|_| ())?;
    let upstream_guard = HttpTaskGuard::new(task_state, HttpTaskKind::UpstreamHttp);
    let driver = DriverGuard(Some(tokio::spawn(async move {
        let _upstream_guard = upstream_guard;
        let _stream_guard = stream_guard;
        let _ = connection.await;
    })));
    let response = timeout(
        UPSTREAM_RESPONSE_HEADERS_TIMEOUT,
        sender.send_request(request),
    )
    .await
    .map_err(|_| ())?
    .map_err(|_| ())?;
    let (mut parts, body) = response.into_parts();
    filter_hop_by_hop(&mut parts.headers);
    let body = response_body(body, driver);
    Ok(Response::from_parts(parts, body))
}

struct DriverGuard(Option<JoinHandle<()>>);

impl DriverGuard {
    async fn finish(mut self) {
        if let Some(driver) = self.0.take() {
            let _ = driver.await;
        }
    }
}

impl Drop for DriverGuard {
    fn drop(&mut self) {
        if let Some(driver) = &self.0 {
            driver.abort();
        }
    }
}

fn response_body(body: Incoming, driver: DriverGuard) -> GatewayBody {
    let frames =
        futures_util::stream::unfold((body, Some(driver)), |(mut body, driver)| async move {
            match body.frame().await {
                Some(Ok(frame)) => Some((Ok(frame), (body, driver))),
                Some(Err(error)) => Some((Err(Box::new(error) as BoxError), (body, driver))),
                None => {
                    if let Some(driver) = driver {
                        driver.finish().await;
                    }
                    None
                }
            }
        });
    StreamBody::new(frames).boxed_unsync()
}

fn error_response(status: StatusCode, body: &'static [u8]) -> Response<GatewayBody> {
    let body = Full::new(Bytes::from_static(body))
        .map_err(|never: Infallible| match never {})
        .boxed_unsync();
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
        .body(body)
        .expect("valid static gateway error response")
}
