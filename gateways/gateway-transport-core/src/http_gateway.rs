//! Loopback-only HTTP/1.1 Gateway endpoint over Gateway-initiated Yamux streams.

use crate::{
    active_tunnel_registry::{ActiveTunnelRegistry, ActiveTunnelRegistryError},
    yamux_session::{ManagedStream, YamuxSession},
};
use bytes::Bytes;
use http::{header, HeaderMap, HeaderName, HeaderValue, Request, Response, StatusCode};
use http_body_util::{combinators::UnsyncBoxBody, BodyExt, Full, StreamBody};
use hyper::{body::Incoming, service::service_fn};
use hyper_util::rt::TokioIo;
use std::{collections::HashSet, convert::Infallible, error::Error, sync::Arc, time::Duration};
use tokio::{
    net::TcpListener,
    sync::{mpsc, oneshot, watch, Semaphore},
    task::{JoinHandle, JoinSet},
    time::timeout,
};
use tokio_util::compat::FuturesAsyncReadCompatExt;
use uuid::Uuid;

pub const MAX_HTTP_CLIENT_CONNECTIONS: usize = 64;
pub const MAX_PENDING_HTTP_STREAMS: usize = 32;
pub const YAMUX_OPEN_TIMEOUT: Duration = Duration::from_secs(5);
pub const UPSTREAM_RESPONSE_HEADERS_TIMEOUT: Duration = Duration::from_secs(10);
/// Experimental route selector, accepted only by the loopback registry listener.
pub const PROTOTYPE_INSTALLATION_SELECTOR_HEADER: &str = "x-experimental-installation-id";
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
    #[cfg(test)]
    pub(crate) async fn wait_for_gateway_connections(&mut self, min_count: usize) -> HttpTaskState {
        self.wait_for(|state| state.gateway_connections >= min_count)
            .await
    }

    #[cfg(test)]
    pub(crate) async fn wait_for_gateway_connection_count(
        &mut self,
        count: usize,
    ) -> HttpTaskState {
        self.wait_for(|state| state.gateway_connections == count)
            .await
    }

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

#[cfg(test)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub(crate) struct AdmissionTestState {
    pub acquired: usize,
    pub waiting: usize,
}

#[cfg(test)]
#[derive(Clone)]
pub(crate) struct AdmissionTestProbe(watch::Sender<AdmissionTestState>);

#[cfg(test)]
pub(crate) struct AdmissionTestObserver(watch::Receiver<AdmissionTestState>);

#[cfg(test)]
impl AdmissionTestProbe {
    pub(crate) fn new() -> (Self, AdmissionTestObserver) {
        let (state, observer) = watch::channel(AdmissionTestState::default());
        (Self(state), AdmissionTestObserver(observer))
    }

    fn begin_wait(&self) -> AdmissionWaitingGuard {
        self.0.send_modify(|state| state.waiting += 1);
        AdmissionWaitingGuard {
            probe: self.clone(),
            waiting: true,
        }
    }
}

#[cfg(test)]
impl AdmissionTestObserver {
    pub(crate) async fn wait_for(&mut self, acquired: usize, waiting: usize) {
        loop {
            let state = *self.0.borrow_and_update();
            if state.acquired == acquired && state.waiting == waiting {
                return;
            }
            self.0.changed().await.expect("admission probe closed");
        }
    }
}

#[cfg(test)]
struct AdmissionWaitingGuard {
    probe: AdmissionTestProbe,
    waiting: bool,
}

#[cfg(test)]
impl AdmissionWaitingGuard {
    fn acquired(mut self) -> AdmissionAcquiredGuard {
        self.probe.0.send_modify(|state| {
            state.waiting -= 1;
            state.acquired += 1;
        });
        self.waiting = false;
        AdmissionAcquiredGuard {
            probe: self.probe.clone(),
        }
    }
}

#[cfg(test)]
impl Drop for AdmissionWaitingGuard {
    fn drop(&mut self) {
        if self.waiting {
            self.probe.0.send_modify(|state| state.waiting -= 1);
        }
    }
}

#[cfg(test)]
struct AdmissionAcquiredGuard {
    probe: AdmissionTestProbe,
}

#[cfg(test)]
impl Drop for AdmissionAcquiredGuard {
    fn drop(&mut self) {
        self.probe.0.send_modify(|state| state.acquired -= 1);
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
enum StreamBroker {
    Session(mpsc::Sender<StreamRequest>),
    Registry {
        registry: Arc<ActiveTunnelRegistry>,
        pending_streams: Arc<Semaphore>,
        #[cfg(test)]
        admission_probe: Option<AdmissionTestProbe>,
    },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum StreamOpenError {
    MissingInstallationSelector,
    MalformedInstallationSelector,
    UnknownInstallation,
    TunnelUnavailable,
    GatewaySessionUnavailable,
    StreamCapacityExhausted,
    StreamOpenTimeout,
}

impl StreamBroker {
    fn is_registry_routed(&self) -> bool {
        matches!(self, Self::Registry { .. })
    }

    async fn open(
        &self,
        request: &mut Request<Incoming>,
    ) -> Result<ManagedStream, StreamOpenError> {
        match self {
            Self::Session(sender) => {
                let (reply, response) = oneshot::channel();
                sender
                    .send(StreamRequest(reply))
                    .await
                    .map_err(|_| StreamOpenError::GatewaySessionUnavailable)?;
                response
                    .await
                    .map_err(|_| StreamOpenError::GatewaySessionUnavailable)?
                    .map_err(|_| StreamOpenError::GatewaySessionUnavailable)
            }
            Self::Registry {
                registry,
                pending_streams,
                #[cfg(test)]
                admission_probe,
            } => {
                let installation = parse_installation_selector(request.headers_mut())?;
                #[cfg(test)]
                let waiting = admission_probe.as_ref().map(AdmissionTestProbe::begin_wait);
                let _pending = pending_streams
                    .clone()
                    .acquire_owned()
                    .await
                    .map_err(|_| StreamOpenError::StreamCapacityExhausted)?;
                #[cfg(test)]
                let _admitted = waiting.map(AdmissionWaitingGuard::acquired);
                let handle = registry
                    .lookup(installation)
                    .await
                    .ok_or(StreamOpenError::UnknownInstallation)?;
                handle.open_stream().await.map_err(map_registry_open_error)
            }
        }
    }
}

fn parse_installation_selector(headers: &mut HeaderMap) -> Result<Uuid, StreamOpenError> {
    let name = HeaderName::from_static(PROTOTYPE_INSTALLATION_SELECTOR_HEADER);
    let values = headers.get_all(&name);
    let mut values = values.iter();
    let Some(value) = values.next() else {
        return Err(StreamOpenError::MissingInstallationSelector);
    };
    if values.next().is_some() {
        return Err(StreamOpenError::MalformedInstallationSelector);
    }
    let value = value
        .to_str()
        .map_err(|_| StreamOpenError::MalformedInstallationSelector)?;
    let installation =
        Uuid::parse_str(value).map_err(|_| StreamOpenError::MalformedInstallationSelector)?;
    if value != installation.hyphenated().to_string() {
        return Err(StreamOpenError::MalformedInstallationSelector);
    }
    headers.remove(name);
    Ok(installation)
}

fn map_registry_open_error(error: ActiveTunnelRegistryError) -> StreamOpenError {
    match error {
        ActiveTunnelRegistryError::StreamOpenTimeout => StreamOpenError::StreamOpenTimeout,
        ActiveTunnelRegistryError::StreamOpenFailed(
            "application stream limit reached" | "native Yamux hard limit reached",
        ) => StreamOpenError::StreamCapacityExhausted,
        ActiveTunnelRegistryError::TunnelUnavailable
        | ActiveTunnelRegistryError::TunnelInactive
        | ActiveTunnelRegistryError::StreamOpenFailed(_)
        | ActiveTunnelRegistryError::InvalidCapacity
        | ActiveTunnelRegistryError::CapacityExceeded
        | ActiveTunnelRegistryError::DuplicateInstallation
        | ActiveTunnelRegistryError::EntryTokenExhausted => StreamOpenError::TunnelUnavailable,
    }
}

fn stream_open_error_response(error: StreamOpenError) -> Response<GatewayBody> {
    match error {
        StreamOpenError::MissingInstallationSelector => {
            error_response(StatusCode::BAD_REQUEST, b"installation selector required\n")
        }
        StreamOpenError::MalformedInstallationSelector => {
            error_response(StatusCode::BAD_REQUEST, b"invalid installation selector\n")
        }
        StreamOpenError::UnknownInstallation => {
            error_response(StatusCode::NOT_FOUND, b"installation tunnel not found\n")
        }
        StreamOpenError::TunnelUnavailable => error_response(
            StatusCode::BAD_GATEWAY,
            b"installation tunnel unavailable\n",
        ),
        StreamOpenError::GatewaySessionUnavailable => {
            error_response(StatusCode::BAD_GATEWAY, b"gateway tunnel unavailable\n")
        }
        StreamOpenError::StreamCapacityExhausted => error_response(
            StatusCode::SERVICE_UNAVAILABLE,
            b"installation stream capacity exhausted\n",
        ),
        StreamOpenError::StreamOpenTimeout => error_response(
            StatusCode::GATEWAY_TIMEOUT,
            b"installation stream open timed out\n",
        ),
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
        self.serve_with_source(listener, TunnelSource::Session(session))
            .await
    }

    /// Serve HTTP through installation-selected handles in the active registry.
    /// The selector is an experimental route hint, not end-user authorization.
    pub async fn serve_with_registry(
        self,
        listener: TcpListener,
        registry: Arc<ActiveTunnelRegistry>,
    ) -> std::io::Result<()> {
        self.serve_with_source(
            listener,
            TunnelSource::Registry {
                registry,
                #[cfg(test)]
                admission_probe: None,
            },
        )
        .await
    }

    /// Serves registry-routed HTTP until the owner signals shutdown. Stops
    /// accepting, drains active connections for up to two seconds, then aborts
    /// and joins any remaining bounded per-connection tasks.
    pub async fn serve_with_registry_until(
        self,
        listener: TcpListener,
        registry: Arc<ActiveTunnelRegistry>,
        mut shutdown: watch::Receiver<bool>,
    ) -> std::io::Result<()> {
        self.serve_with_source_until(
            listener,
            TunnelSource::Registry {
                registry,
                #[cfg(test)]
                admission_probe: None,
            },
            Some(&mut shutdown),
        )
        .await
    }

    #[cfg(test)]
    pub(crate) async fn serve_with_registry_observed(
        self,
        listener: TcpListener,
        registry: Arc<ActiveTunnelRegistry>,
        admission_probe: AdmissionTestProbe,
    ) -> std::io::Result<()> {
        self.serve_with_source(
            listener,
            TunnelSource::Registry {
                registry,
                admission_probe: Some(admission_probe),
            },
        )
        .await
    }

    async fn serve_with_source(
        self,
        listener: TcpListener,
        source: TunnelSource,
    ) -> std::io::Result<()> {
        self.serve_with_source_until(listener, source, None).await
    }

    async fn serve_with_source_until(
        self,
        listener: TcpListener,
        source: TunnelSource,
        shutdown: Option<&mut watch::Receiver<bool>>,
    ) -> std::io::Result<()> {
        let address = listener.local_addr()?;
        if !address.ip().is_loopback() {
            return Err(std::io::Error::new(
                std::io::ErrorKind::PermissionDenied,
                "experimental HTTP Gateway must bind to loopback",
            ));
        }

        let (stream_tx, mut stream_rx) = mpsc::channel::<StreamRequest>(MAX_PENDING_HTTP_STREAMS);
        let (broker, session) = match source {
            TunnelSource::Session(session) => (StreamBroker::Session(stream_tx), Some(session)),
            TunnelSource::Registry {
                registry,
                #[cfg(test)]
                admission_probe,
            } => {
                drop(stream_tx);
                (
                    StreamBroker::Registry {
                        registry,
                        pending_streams: Arc::new(Semaphore::new(MAX_PENDING_HTTP_STREAMS)),
                        #[cfg(test)]
                        admission_probe,
                    },
                    None,
                )
            }
        };
        let upstream_host = Arc::new(self.upstream_host);
        let task_state = self.task_state;
        let mut clients = JoinSet::new();

        let mut shutdown = shutdown;
        loop {
            tokio::select! {
                changed = async { match shutdown.as_mut() { Some(rx) => rx.changed().await, None => std::future::pending().await } } => {
                    let stopping = shutdown.as_mut().is_some_and(|rx| *rx.borrow_and_update());
                    if changed.is_err() || stopping { break; }
                }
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
                request = stream_rx.recv(), if session.is_some() => match request {
                    Some(StreamRequest(reply)) => {
                        // This await only submits/creates one local logical stream;
                        // HTTP body I/O and the Hyper connection run in client tasks.
                        let result = timeout(
                            YAMUX_OPEN_TIMEOUT,
                            session.as_ref().expect("session broker owns a session").open_stream(),
                        )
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
        let drained = timeout(Duration::from_secs(2), async {
            while clients.join_next().await.is_some() {}
        })
        .await;
        if drained.is_err() {
            clients.abort_all();
            while clients.join_next().await.is_some() {}
        }
        Ok(())
    }
}

enum TunnelSource {
    Session(YamuxSession),
    Registry {
        registry: Arc<ActiveTunnelRegistry>,
        #[cfg(test)]
        admission_probe: Option<AdmissionTestProbe>,
    },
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

    let registry_routed = broker.is_registry_routed();
    let stream = match timeout(YAMUX_OPEN_TIMEOUT, broker.open(&mut request)).await {
        Ok(Ok(stream)) => stream,
        Ok(Err(error)) => return Ok(stream_open_error_response(error)),
        Err(_) if registry_routed => {
            return Ok(stream_open_error_response(
                StreamOpenError::StreamOpenTimeout,
            ));
        }
        Err(_) => {
            return Ok(stream_open_error_response(
                StreamOpenError::GatewaySessionUnavailable,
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

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn registry_http_shutdown_stops_idle_and_active_listener_tasks() {
        for active in [false, true] {
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let address = listener.local_addr().unwrap();
            let (stop_tx, stop_rx) = watch::channel(false);
            let registry = Arc::new(ActiveTunnelRegistry::new());
            let task = tokio::spawn(async move {
                HttpGateway::new("localhost:8080")
                    .unwrap()
                    .serve_with_registry_until(listener, registry, stop_rx)
                    .await
            });
            if active {
                let mut client = tokio::net::TcpStream::connect(address).await.unwrap();
                tokio::io::AsyncWriteExt::write_all(
                    &mut client,
                    b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n",
                )
                .await
                .unwrap();
                tokio::time::sleep(Duration::from_millis(25)).await;
            }
            stop_tx.send(true).unwrap();
            timeout(Duration::from_secs(3), task)
                .await
                .expect("HTTP server did not stop")
                .unwrap()
                .unwrap();
            let rebound = TcpListener::bind(address).await.unwrap();
            drop(rebound);
        }
    }

    #[test]
    fn prototype_selector_requires_one_canonical_uuid_and_is_removed() {
        let name = HeaderName::from_static(PROTOTYPE_INSTALLATION_SELECTOR_HEADER);
        let installation = Uuid::from_u128(0x11111111111141118111111111111111);
        let mut headers = HeaderMap::new();
        headers.insert(
            name.clone(),
            installation.hyphenated().to_string().parse().unwrap(),
        );
        assert_eq!(parse_installation_selector(&mut headers), Ok(installation));
        assert!(!headers.contains_key(&name));

        assert_eq!(
            parse_installation_selector(&mut HeaderMap::new()),
            Err(StreamOpenError::MissingInstallationSelector)
        );

        let mut malformed = HeaderMap::new();
        malformed.insert(name.clone(), "NOT-A-UUID".parse().unwrap());
        assert_eq!(
            parse_installation_selector(&mut malformed),
            Err(StreamOpenError::MalformedInstallationSelector)
        );

        let mut duplicate = HeaderMap::new();
        duplicate.append(name.clone(), installation.to_string().parse().unwrap());
        duplicate.append(name, Uuid::new_v4().to_string().parse().unwrap());
        assert_eq!(
            parse_installation_selector(&mut duplicate),
            Err(StreamOpenError::MalformedInstallationSelector)
        );
    }

    #[test]
    fn registry_open_failures_map_to_specific_safe_categories() {
        assert_eq!(
            map_registry_open_error(ActiveTunnelRegistryError::StreamOpenTimeout),
            StreamOpenError::StreamOpenTimeout
        );
        assert_eq!(
            map_registry_open_error(ActiveTunnelRegistryError::TunnelInactive),
            StreamOpenError::TunnelUnavailable
        );
        assert_eq!(
            map_registry_open_error(ActiveTunnelRegistryError::StreamOpenFailed(
                "application stream limit reached"
            )),
            StreamOpenError::StreamCapacityExhausted
        );
        assert_eq!(
            map_registry_open_error(ActiveTunnelRegistryError::StreamOpenFailed(
                "native Yamux hard limit reached"
            )),
            StreamOpenError::StreamCapacityExhausted
        );
    }

    #[tokio::test]
    async fn registry_route_errors_have_stable_sanitized_http_responses() {
        let cases = [
            (
                StreamOpenError::MissingInstallationSelector,
                StatusCode::BAD_REQUEST,
                "installation selector required\n",
            ),
            (
                StreamOpenError::MalformedInstallationSelector,
                StatusCode::BAD_REQUEST,
                "invalid installation selector\n",
            ),
            (
                StreamOpenError::UnknownInstallation,
                StatusCode::NOT_FOUND,
                "installation tunnel not found\n",
            ),
            (
                StreamOpenError::TunnelUnavailable,
                StatusCode::BAD_GATEWAY,
                "installation tunnel unavailable\n",
            ),
            (
                StreamOpenError::StreamCapacityExhausted,
                StatusCode::SERVICE_UNAVAILABLE,
                "installation stream capacity exhausted\n",
            ),
            (
                StreamOpenError::StreamOpenTimeout,
                StatusCode::GATEWAY_TIMEOUT,
                "installation stream open timed out\n",
            ),
            (
                StreamOpenError::GatewaySessionUnavailable,
                StatusCode::BAD_GATEWAY,
                "gateway tunnel unavailable\n",
            ),
        ];
        for (error, status, expected_body) in cases {
            let response = stream_open_error_response(error);
            assert_eq!(response.status(), status);
            let body = response.into_body().collect().await.unwrap().to_bytes();
            assert_eq!(body, expected_body);
        }
    }
}
