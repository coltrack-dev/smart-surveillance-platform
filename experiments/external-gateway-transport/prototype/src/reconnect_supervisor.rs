//! Sequential Agent connection supervisor for the demonstration tunnel.
use crate::{
    authenticated_registration::register_agent_connection,
    forwarding::{ForwardResult, TcpForwarder},
    ws_stream::{HeartbeatConfig, WsByteStream, DEFAULT_BUFFER_CAPACITY},
    yamux_session::YamuxSession,
};
use anyhow::{ensure, Result};
use std::{net::SocketAddr, time::Duration};
use tokio::{
    net::TcpStream,
    sync::mpsc,
    time::{sleep, timeout},
};
use tokio_rustls::TlsConnector;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use uuid::Uuid;
use yamux::Mode;

pub const TCP_CONNECT_TIMEOUT: Duration = Duration::from_secs(5);
pub const DEFAULT_STABLE_SESSION: Duration = Duration::from_secs(30);

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct RetryPolicy {
    pub initial: Duration,
    pub maximum: Duration,
    pub stable_session: Duration,
    pub jitter_fraction: f64,
}

impl Default for RetryPolicy {
    fn default() -> Self {
        Self {
            initial: Duration::from_millis(500),
            maximum: Duration::from_secs(30),
            stable_session: DEFAULT_STABLE_SESSION,
            jitter_fraction: 0.2,
        }
    }
}

impl RetryPolicy {
    /// Failed attempts have no active duration. Only time spent serving a
    /// registered Agent session can reset the retry exponent.
    fn retry_exponent(self, failures: u32, active_duration: Option<Duration>) -> u32 {
        if active_duration.is_some_and(|duration| duration >= self.stable_session) {
            0
        } else {
            failures
        }
    }

    pub fn validate(self) -> Result<Self> {
        ensure!(
            self.initial >= Duration::from_millis(1) && self.maximum >= self.initial,
            "retry delays must be at least 1 ms and maximum >= initial"
        );
        ensure!(
            !self.stable_session.is_zero(),
            "stable session threshold must be positive"
        );
        ensure!(
            self.jitter_fraction.is_finite() && (0.0..=1.0).contains(&self.jitter_fraction),
            "jitter fraction must be finite and within 0..=1"
        );
        Ok(self)
    }
    /// Deterministic policy calculation. `unit` is a normalized sample in [0, 1].
    /// Jitter spans base * (1 +/- jitter_fraction), capped at maximum; the
    /// existing 1 ms floor prevents zero-delay retries.
    pub fn delay(self, failures: u32, unit: f64) -> Duration {
        let exp = 2_f64.powi(failures.min(31) as i32);
        let base = (self.initial.as_secs_f64() * exp).min(self.maximum.as_secs_f64());
        let sample = unit.clamp(0.0, 1.0);
        Duration::from_secs_f64(
            (base * (1.0 - self.jitter_fraction + 2.0 * self.jitter_fraction * sample))
                .min(self.maximum.as_secs_f64())
                .max(0.001),
        )
    }
}

pub struct AgentReconnectSupervisor {
    pub gateway: SocketAddr,
    pub gateway_hostname: String,
    pub websocket_uri: String,
    pub installation_id: Uuid,
    pub upstream: SocketAddr,
    pub connector: TlsConnector,
    pub retry: RetryPolicy,
}

/// Internal signal for proving retry-state transitions in crate tests.
#[cfg(test)]
pub(crate) enum RetryTestEvent {
    Backoff(Duration),
}

/// Non-owning lifecycle observations for one Agent-side established session.
pub struct SupervisorSessionObservers {
    pub yamux: crate::yamux_session::YamuxSessionObserver,
    pub websocket: crate::ws_stream::WsTaskObserver,
    pub forwarding: crate::forwarding::ForwarderObserver,
}

impl AgentReconnectSupervisor {
    pub fn validate(&self) -> Result<()> {
        self.retry.validate()?;
        ensure!(
            !self.gateway_hostname.trim().is_empty(),
            "Gateway TLS hostname is required"
        );
        let request = self
            .websocket_uri
            .as_str()
            .into_client_request()
            .map_err(|error| anyhow::anyhow!("invalid WebSocket URI: {error}"))?;
        let uri = request.uri();
        ensure!(
            uri.scheme_str() == Some("wss"),
            "Agent transport requires a wss:// URI"
        );
        let authority = uri
            .authority()
            .ok_or_else(|| anyhow::anyhow!("WebSocket URI requires an authority"))?;
        ensure!(
            !authority.host().is_empty(),
            "WebSocket URI requires a host"
        );
        validate_authority_port(authority.as_str())?;
        Ok(())
    }

    /// Runs until shutdown is signalled. The receiver should be closed/sent by the owner.
    /// A connection's registration ACK precedes Yamux startup; Gateway publication is
    /// independently controlled by Gateway authorization and its duplicate-session registry.
    pub async fn run(self, mut shutdown: tokio::sync::watch::Receiver<bool>) -> Result<()> {
        self.run_with_heartbeat(&mut shutdown, HeartbeatConfig::default())
            .await
    }

    /// Runs with a validated WebSocket liveness policy.
    pub async fn run_with_heartbeat(
        self,
        shutdown: &mut tokio::sync::watch::Receiver<bool>,
        heartbeat: HeartbeatConfig,
    ) -> Result<()> {
        heartbeat
            .validate()
            .map_err(|error| anyhow::anyhow!("invalid heartbeat configuration: {error:?}"))?;
        self.run_inner(shutdown, None, heartbeat).await
    }

    /// Bounded, best-effort observations; these do not indicate Gateway publication.
    pub async fn run_observed(
        self,
        mut shutdown: tokio::sync::watch::Receiver<bool>,
        sessions: mpsc::Sender<SupervisorSessionObservers>,
    ) -> Result<()> {
        self.run_observed_with_heartbeat(&mut shutdown, sessions, HeartbeatConfig::default())
            .await
    }

    /// Runs with a heartbeat policy and bounded best-effort session observations.
    pub async fn run_observed_with_heartbeat(
        self,
        shutdown: &mut tokio::sync::watch::Receiver<bool>,
        sessions: mpsc::Sender<SupervisorSessionObservers>,
        heartbeat: HeartbeatConfig,
    ) -> Result<()> {
        heartbeat
            .validate()
            .map_err(|error| anyhow::anyhow!("invalid heartbeat configuration: {error:?}"))?;
        self.run_inner(shutdown, Some(sessions), heartbeat).await
    }

    async fn run_inner(
        self,
        shutdown: &mut tokio::sync::watch::Receiver<bool>,
        sessions: Option<mpsc::Sender<SupervisorSessionObservers>>,
        heartbeat: HeartbeatConfig,
    ) -> Result<()> {
        #[cfg(test)]
        {
            self.run_inner_with_test_events(shutdown, sessions, heartbeat, None)
                .await
        }
        #[cfg(not(test))]
        {
            self.run_inner_with_test_events(shutdown, sessions, heartbeat)
                .await
        }
    }

    #[cfg(test)]
    pub(crate) async fn run_for_test(
        self,
        mut shutdown: tokio::sync::watch::Receiver<bool>,
        events: tokio::sync::mpsc::UnboundedSender<RetryTestEvent>,
    ) -> Result<()> {
        self.run_inner_with_test_events(
            &mut shutdown,
            None,
            HeartbeatConfig::default(),
            Some(events),
        )
        .await
    }

    async fn run_inner_with_test_events(
        self,
        shutdown: &mut tokio::sync::watch::Receiver<bool>,
        sessions: Option<mpsc::Sender<SupervisorSessionObservers>>,
        heartbeat: HeartbeatConfig,
        #[cfg(test)] test_events: Option<tokio::sync::mpsc::UnboundedSender<RetryTestEvent>>,
    ) -> Result<()> {
        self.validate()?;
        let mut failures = 0u32;
        loop {
            if *shutdown.borrow() {
                return Ok(());
            }
            let outcome = self
                .connect_and_serve(shutdown, sessions.as_ref(), heartbeat)
                .await;
            if *shutdown.borrow() {
                return Ok(());
            }
            failures = self.retry.retry_exponent(failures, outcome.ok());
            let wait = self.retry.delay(failures, jitter_sample()?);
            failures = failures.saturating_add(1);
            #[cfg(test)]
            if let Some(events) = &test_events {
                let _ = events.send(RetryTestEvent::Backoff(wait));
            }
            tokio::select! { biased; _ = shutdown.changed() => return Ok(()), _ = sleep(wait) => {} }
        }
    }

    async fn connect_and_serve(
        &self,
        shutdown: &mut tokio::sync::watch::Receiver<bool>,
        sessions: Option<&mpsc::Sender<SupervisorSessionObservers>>,
        heartbeat: HeartbeatConfig,
    ) -> Result<Duration> {
        let tcp = tokio::select! { biased; _ = shutdown.changed() => anyhow::bail!("shutdown"), result = timeout(TCP_CONNECT_TIMEOUT, TcpStream::connect(self.gateway)) => result?? };
        let websocket = tokio::select! { biased; _ = shutdown.changed() => anyhow::bail!("shutdown"), result = register_agent_connection(tcp, &self.connector, &self.gateway_hostname, &self.websocket_uri, self.installation_id) => result? };
        let byte_stream =
            WsByteStream::new_with_heartbeat(websocket, DEFAULT_BUFFER_CAPACITY, heartbeat)
                .map_err(|error| anyhow::anyhow!("invalid heartbeat configuration: {error:?}"))?;
        let websocket_observer = byte_stream.task_observer();
        let session = YamuxSession::new(byte_stream, Mode::Client);
        let mut observer = session.observer();
        let (events, _rx) = mpsc::channel::<ForwardResult>(32);
        let forwarder = TcpForwarder::new(self.upstream);
        if let Some(sessions) = sessions {
            let _ = sessions.try_send(SupervisorSessionObservers {
                yamux: observer.clone(),
                websocket: websocket_observer.clone(),
                forwarding: forwarder.observer(),
            });
        }
        // This is Agent-side establishment, not evidence of Gateway publication.
        // Connection and authentication time, and subsequent teardown, are excluded.
        let mut active_duration = None;
        let started = tokio::time::Instant::now();
        {
            let stop = async {
                tokio::select! { biased;
                    _ = shutdown.changed() => {},
                    _ = observer.wait_terminated() => {},
                }
                active_duration = Some(started.elapsed());
            };
            forwarder.serve_until(session, events, stop).await;
        }
        let active_duration = active_duration.unwrap_or_else(|| started.elapsed());
        observer.wait_terminated().await;
        websocket_observer.wait_terminated().await;
        Ok(active_duration)
    }
}

fn validate_authority_port(authority: &str) -> Result<()> {
    let port = if authority.starts_with('[') {
        let closing = authority
            .find(']')
            .ok_or_else(|| anyhow::anyhow!("WebSocket URI has an invalid IPv6 host"))?;
        match &authority[closing + 1..] {
            "" => None,
            suffix if suffix.starts_with(':') => Some(&suffix[1..]),
            _ => anyhow::bail!("WebSocket URI has an invalid authority"),
        }
    } else {
        match authority.rsplit_once(':') {
            Some((host, port)) if !host.contains(':') => Some(port),
            Some(_) => anyhow::bail!("WebSocket URI has an invalid authority"),
            None => None,
        }
    };
    if let Some(port) = port {
        ensure!(
            !port.is_empty() && port.parse::<u16>().is_ok(),
            "WebSocket URI has an invalid port"
        );
    }
    Ok(())
}

/// Draw one independent retry-jitter sample from the AWS-LC system CSPRNG.
/// Entropy failure stops supervision instead of falling back to shared state.
fn jitter_sample() -> Result<f64> {
    let mut bytes = [0; 8];
    aws_lc_rs::rand::fill(&mut bytes)
        .map_err(|_| anyhow::anyhow!("secure retry jitter generation failed"))?;
    Ok(u64::from_ne_bytes(bytes) as f64 / u64::MAX as f64)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn shutdown_during_backoff_returns_before_retry_and_starts_no_second_attempt() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        drop(listener);
        let roots = crate::tls::trusted_roots([rcgen::generate_simple_self_signed(vec![
            "localhost".into(),
        ])
        .unwrap()
        .cert
        .der()
        .clone()])
        .unwrap();
        let connector = TlsConnector::from(crate::tls::server_auth_client_config(roots).unwrap());
        let (shutdown, rx) = tokio::sync::watch::channel(false);
        let (events_tx, mut events_rx) = tokio::sync::mpsc::unbounded_channel();
        let supervisor = AgentReconnectSupervisor {
            gateway: address,
            gateway_hostname: "localhost".into(),
            websocket_uri: "wss://localhost/test".into(),
            installation_id: Uuid::new_v4(),
            upstream: address,
            connector,
            retry: RetryPolicy {
                initial: Duration::from_secs(10),
                maximum: Duration::from_secs(10),
                stable_session: Duration::from_secs(30),
                jitter_fraction: 0.0,
            },
        };
        let task = tokio::spawn(supervisor.run_for_test(rx, events_tx));
        let delay = match tokio::time::timeout(Duration::from_secs(2), events_rx.recv())
            .await
            .unwrap()
            .unwrap()
        {
            RetryTestEvent::Backoff(delay) => delay,
        };
        assert_eq!(delay, Duration::from_secs(10));
        shutdown.send(true).unwrap();
        tokio::time::timeout(Duration::from_secs(1), task)
            .await
            .expect("shutdown waited for backoff")
            .unwrap()
            .unwrap();
        assert!(
            events_rx.try_recv().is_err(),
            "a subsequent connection attempt entered another backoff"
        );
    }
    #[test]
    fn failed_connection_attempt_does_not_reset_backoff() {
        let p = RetryPolicy::default();
        assert_eq!(p.retry_exponent(4, None), 4);
    }

    #[test]
    fn long_establishment_and_short_session_do_not_reset_backoff() {
        let p = RetryPolicy::default();
        let establishment = Duration::from_secs(60);
        let active = Duration::from_secs(1);
        assert!(establishment + active > p.stable_session);
        // The policy accepts only the active duration returned by connect_and_serve.
        assert_eq!(p.retry_exponent(4, Some(active)), 4);
    }

    #[test]
    fn repeated_short_sessions_increase_backoff() {
        let p = RetryPolicy::default();
        let mut failures = 0;
        for expected_ms in [500, 1000, 2000, 4000, 8000] {
            failures = p.retry_exponent(failures, Some(Duration::from_secs(1)));
            assert_eq!(p.delay(failures, 0.5), Duration::from_millis(expected_ms));
            failures += 1;
        }
    }

    #[test]
    fn stable_threshold_is_inclusive() {
        let p = RetryPolicy::default();
        assert_eq!(
            p.retry_exponent(5, Some(p.stable_session - Duration::from_nanos(1))),
            5
        );
        assert_eq!(p.retry_exponent(5, Some(p.stable_session)), 0);
        assert_eq!(
            p.retry_exponent(5, Some(p.stable_session + Duration::from_secs(1))),
            0
        );
        assert_eq!(
            p.delay(p.retry_exponent(5, Some(p.stable_session)), 0.5),
            p.initial
        );
    }

    #[test]
    fn jitter_bounds_and_final_maximum_hold_across_exponents() {
        let p = RetryPolicy::default();
        for failures in (0..=40).chain([u32::MAX]) {
            let base = p.delay(failures, 0.5);
            let lower = base.mul_f64(1.0 - p.jitter_fraction);
            let upper = base.mul_f64(1.0 + p.jitter_fraction).min(p.maximum);
            assert_eq!(p.delay(failures, 0.0), lower);
            assert_eq!(p.delay(failures, 1.0), upper);
            for sample in [0.0, 0.25, 0.5, 0.75, 1.0] {
                let delay = p.delay(failures, sample);
                assert!(delay >= lower && delay <= upper && delay <= p.maximum);
                assert!(!delay.is_zero());
            }
        }
    }

    #[test]
    fn retry_backoff_is_bounded_and_jittered() {
        let p = RetryPolicy::default();
        assert_eq!(p.delay(0, 0.5), Duration::from_millis(500));
        assert_eq!(p.delay(1, 0.5), Duration::from_secs(1));
        assert!(p.delay(20, 1.0) <= p.maximum);
        assert!(p.delay(2, 0.0) < p.delay(2, 1.0));
        assert!(p.validate().is_ok());
    }
    #[test]
    fn invalid_retry_configuration_is_rejected() {
        let mut p = RetryPolicy::default();
        p.maximum = Duration::from_millis(10);
        assert!(p.validate().is_err());
        let mut p = RetryPolicy::default();
        p.initial = Duration::from_micros(999);
        assert!(p.validate().is_err());
        let mut p = RetryPolicy::default();
        p.jitter_fraction = f64::NAN;
        assert!(p.validate().is_err());
    }

    #[test]
    fn validates_complete_websocket_uri_before_connecting() {
        let cert = rcgen::generate_simple_self_signed(vec!["localhost".into()]).unwrap();
        let roots = crate::tls::trusted_roots([cert.cert.der().clone()]).unwrap();
        let connector = TlsConnector::from(crate::tls::server_auth_client_config(roots).unwrap());
        let supervisor = |websocket_uri: &str| AgentReconnectSupervisor {
            gateway: "127.0.0.1:1".parse().unwrap(),
            gateway_hostname: "localhost".into(),
            websocket_uri: websocket_uri.into(),
            installation_id: Uuid::new_v4(),
            upstream: "127.0.0.1:2".parse().unwrap(),
            connector: connector.clone(),
            retry: RetryPolicy::default(),
        };
        assert!(supervisor("wss://localhost/path").validate().is_ok());
        for invalid in [
            "wss://",
            "wss://?query",
            "wss://localhost:bad/path",
            "https://localhost/path",
        ] {
            assert!(
                supervisor(invalid).validate().is_err(),
                "accepted {invalid}"
            );
        }
    }
}
