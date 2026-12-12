use anyhow::{ensure, Context, Result};
use gateway_transport_core::{
    reconnect_supervisor::{AgentReconnectSupervisor, RetryPolicy},
    tls::agent_client_config_from_pem,
    ws_stream::HeartbeatConfig,
};
use std::{
    collections::{HashMap, HashSet},
    io::Read,
    net::SocketAddr,
    path::Path,
    time::Duration,
};
use tokio::sync::watch;
use tokio_rustls::TlsConnector;
use uuid::Uuid;

const CONFIG_LIMIT: u64 = 64 * 1024;
fn load(path: &Path) -> Result<HashMap<String, String>> {
    let mut bytes = Vec::new();
    std::fs::File::open(path)?
        .take(CONFIG_LIMIT + 1)
        .read_to_end(&mut bytes)?;
    ensure!(
        bytes.len() as u64 <= CONFIG_LIMIT,
        "configuration exceeds 64 KiB"
    );
    let source = String::from_utf8(bytes)?;
    let mut map = HashMap::new();
    for line in source
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
    {
        let (k, v) = line.split_once('=').context("expected key=value")?;
        ensure!(
            map.insert(k.trim().to_owned(), v.trim().to_owned())
                .is_none(),
            "duplicate configuration key"
        );
    }
    let allowed: HashSet<&str> = [
        "gateway_wss",
        "gateway_hostname",
        "gateway_socket",
        "installation_id",
        "upstream",
        "gateway_ca",
        "agent_cert",
        "agent_key",
        "retry_initial_ms",
        "retry_max_ms",
        "stable_session_ms",
        "heartbeat_interval_ms",
        "pong_timeout_ms",
    ]
    .into_iter()
    .collect();
    ensure!(
        map.keys().all(|k| allowed.contains(k.as_str())),
        "unknown configuration key"
    );
    Ok(map)
}
fn get(c: &HashMap<String, String>, key: &str) -> Result<String> {
    c.get(key)
        .cloned()
        .with_context(|| format!("missing {key}"))
}

#[tokio::main]
async fn main() -> Result<()> {
    let path = std::env::args()
        .nth(1)
        .context("usage: gateway-agent <config>")?;
    let c = load(Path::new(&path))?;
    let ws = get(&c, "gateway_wss")?;
    let host = get(&c, "gateway_hostname")?;
    let gateway: SocketAddr = get(&c, "gateway_socket")?.parse()?;
    let installation: Uuid = get(&c, "installation_id")?.parse()?;
    let upstream: SocketAddr = get(&c, "upstream")?.parse()?;
    let connector = TlsConnector::from(agent_client_config_from_pem(
        get(&c, "gateway_ca")?,
        get(&c, "agent_cert")?,
        get(&c, "agent_key")?,
    )?);
    let retry = RetryPolicy {
        initial: Duration::from_millis(c.get("retry_initial_ms").map_or(Ok(500), |v| v.parse())?),
        maximum: Duration::from_millis(c.get("retry_max_ms").map_or(Ok(30_000), |v| v.parse())?),
        stable_session: Duration::from_millis(
            c.get("stable_session_ms")
                .map_or(Ok(30_000), |v| v.parse())?,
        ),
        jitter_fraction: 0.2,
    };
    let heartbeat = HeartbeatConfig {
        interval: Duration::from_millis(
            c.get("heartbeat_interval_ms")
                .map_or(Ok(15_000), |v| v.parse())?,
        ),
        pong_timeout: Duration::from_millis(
            c.get("pong_timeout_ms").map_or(Ok(10_000), |v| v.parse())?,
        ),
    };
    let supervisor = AgentReconnectSupervisor {
        gateway,
        gateway_hostname: host,
        websocket_uri: ws,
        installation_id: installation,
        upstream,
        connector,
        retry,
    };
    supervisor.validate()?;
    heartbeat
        .validate()
        .map_err(|e| anyhow::anyhow!("invalid heartbeat configuration: {e:?}"))?;
    eprintln!(
        "event=agent_started gateway={} installation={} upstream={}",
        gateway, installation, upstream
    );
    let (shutdown_tx, mut shutdown_rx) = watch::channel(false);
    let task = tokio::spawn(async move {
        supervisor
            .run_with_heartbeat(&mut shutdown_rx, heartbeat)
            .await
    });
    tokio::select! { _ = tokio::signal::ctrl_c() => {}, _ = wait_sigterm() => {} }
    let _ = shutdown_tx.send(true);
    tokio::time::timeout(Duration::from_secs(5), task).await??
}

#[cfg(unix)]
async fn wait_sigterm() {
    use tokio::signal::unix::{signal, SignalKind};
    if let Ok(mut stream) = signal(SignalKind::terminate()) {
        let _ = stream.recv().await;
    }
}
#[cfg(not(unix))]
async fn wait_sigterm() {
    std::future::pending::<()>().await
}
