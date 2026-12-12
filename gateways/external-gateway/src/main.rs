use anyhow::{ensure, Context, Result};
use gateway_transport_core::{
    active_tunnel_registry::ActiveTunnelRegistry,
    authenticated_registration::register_gateway_connection,
    http_gateway::HttpGateway,
    installation_registry::{InstallationRegistry, InstallationRegistryEntryConfig},
    tls::{load_certificate_chain, load_private_key, trusted_roots, AgentMtlsAcceptor},
};
use std::{
    collections::{HashMap, HashSet},
    io::Read,
    net::SocketAddr,
    path::Path,
    sync::Arc,
    time::Duration,
};
use tokio::{
    net::TcpListener,
    sync::{watch, Mutex, Semaphore},
    task::JoinSet,
    time::timeout,
};

const CONFIG_LIMIT: u64 = 64 * 1024;

fn config(
    path: &Path,
) -> Result<(
    HashMap<String, String>,
    Vec<InstallationRegistryEntryConfig>,
)> {
    let mut bytes = Vec::new();
    std::fs::File::open(path)?
        .take(CONFIG_LIMIT + 1)
        .read_to_end(&mut bytes)?;
    ensure!(
        bytes.len() as u64 <= CONFIG_LIMIT,
        "configuration exceeds 64 KiB"
    );
    let text = String::from_utf8(bytes)?;
    let mut values = HashMap::new();
    let mut installations = Vec::new();
    let mut registry_mode = None;
    for line in text
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
    {
        let (key, value) = line.split_once('=').context("expected key=value")?;
        if key.trim() == "installation" {
            let fields: Vec<_> = value.split('|').map(str::trim).collect();
            ensure!(
                fields.len() == 3 && fields.iter().all(|field| !field.is_empty()),
                "installation must be UUID|TENANT_UUID[,TENANT_UUID...]|FINGERPRINT[,FINGERPRINT...]"
            );
            installations.push(InstallationRegistryEntryConfig::new(
                fields[0],
                fields[1]
                    .split(',')
                    .map(|tenant| tenant.trim().to_owned())
                    .collect(),
                true,
                fields[2]
                    .split(',')
                    .map(|fingerprint| fingerprint.trim().to_owned())
                    .collect(),
            ));
            continue;
        }
        if key.trim() == "registry_mode" {
            ensure!(
                registry_mode.replace(value.trim().to_owned()).is_none(),
                "duplicate registry_mode"
            );
            ensure!(value.trim() == "explicit", "registry_mode must be explicit");
            continue;
        }
        ensure!(
            values
                .insert(key.trim().to_owned(), value.trim().to_owned())
                .is_none(),
            "duplicate configuration key"
        );
    }
    let allowed: HashSet<&str> = [
        "agent_listen",
        "http_listen",
        "max_handshakes",
        "server_cert",
        "server_key",
        "agent_ca",
        "installation",
        "registry_mode",
        "installation_id",
        "tenant_id",
        "authorized_fingerprints",
        "upstream_host",
    ]
    .into_iter()
    .collect();
    ensure!(
        values.keys().all(|k| allowed.contains(k.as_str())),
        "unknown configuration key"
    );
    ensure!(
        installations.is_empty() || !values.contains_key("installation_id"),
        "do not mix installation entries and legacy installation_id settings"
    );
    ensure!(
        registry_mode.as_deref() != Some("explicit") || !values.contains_key("installation_id"),
        "explicit registry mode cannot be mixed with legacy installation settings"
    );
    if let Some(mode) = registry_mode {
        values.insert("registry_mode".to_owned(), mode);
    }
    Ok((values, installations))
}

fn required(c: &HashMap<String, String>, key: &str) -> Result<String> {
    c.get(key)
        .cloned()
        .with_context(|| format!("missing {key}"))
}

#[tokio::main]
async fn main() -> Result<()> {
    let path = std::env::args()
        .nth(1)
        .context("usage: external-gateway <config>")?;
    let (c, mut installations) = config(Path::new(&path))?;
    let agent_listen: SocketAddr = required(&c, "agent_listen")?.parse()?;
    let http_listen: SocketAddr = required(&c, "http_listen")?.parse()?;
    ensure!(
        http_listen.ip().is_loopback(),
        "HTTP listener must use loopback"
    );
    let admission: usize = c.get("max_handshakes").map_or(Ok(64), |v| v.parse())?;
    ensure!(
        admission > 0 && admission <= 1024,
        "max_handshakes must be 1..=1024"
    );
    let acceptor = Arc::new(AgentMtlsAcceptor::new(
        load_certificate_chain(required(&c, "server_cert")?)?,
        load_private_key(required(&c, "server_key")?)?,
        trusted_roots(load_certificate_chain(required(&c, "agent_ca")?)?)?,
    )?);
    if installations.is_empty() && c.get("registry_mode").map(String::as_str) != Some("explicit") {
        installations.push(InstallationRegistryEntryConfig::new(
            required(&c, "installation_id")?,
            vec![required(&c, "tenant_id")?],
            true,
            required(&c, "authorized_fingerprints")?
                .split(',')
                .map(|s| s.trim().to_owned())
                .collect(),
        ));
    }
    let installation_count = installations.len();
    let auth = Arc::new(InstallationRegistry::new(installations)?);
    let tunnels = Arc::new(ActiveTunnelRegistry::new());
    let published = Arc::new(Mutex::new(Vec::new()));
    let listener = TcpListener::bind(agent_listen).await?;
    let http_listener = TcpListener::bind(http_listen).await?;
    let (shutdown_tx, shutdown_rx) = watch::channel(false);
    eprintln!(
        "event=gateway_started agent_listener={} http_listener={} installations={installation_count}",
        listener.local_addr()?,
        http_listener.local_addr()?
    );
    let http = tokio::spawn(
        HttpGateway::new(required(&c, "upstream_host")?)?.serve_with_registry_until(
            http_listener,
            tunnels.clone(),
            shutdown_rx.clone(),
        ),
    );
    let permits = Arc::new(Semaphore::new(admission));
    let mut tasks = JoinSet::new();
    let shutdown = async {
        tokio::select! { _ = tokio::signal::ctrl_c() => {}, _ = wait_sigterm() => {} }
    };
    tokio::pin!(shutdown);
    loop {
        tokio::select! {
            _ = &mut shutdown => break,
            result = tasks.join_next(), if !tasks.is_empty() => { let _ = result; },
            accepted = listener.accept(), if tasks.len() < admission => {
                let (socket, peer) = accepted?;
                let permit = permits.clone().acquire_owned().await?;
                let (acceptor, auth, tunnels, published) = (acceptor.clone(), auth.clone(), tunnels.clone(), published.clone());
                tasks.spawn(async move {
                    let _permit = permit;
                    match timeout(Duration::from_secs(20), async {
                        let registered = register_gateway_connection(socket, &acceptor, &auth).await?;
                        let session = registered.into_authorized_yamux_session();
                        let handle = tunnels.publish(session).await.map_err(|e| anyhow::anyhow!("tunnel publication failed: {e:?}"))?;
                        published.lock().await.push(handle);
                        Ok::<(), anyhow::Error>(())
                    }).await {
                        Ok(Ok(())) => eprintln!("event=tunnel_published peer={peer}"),
                        Ok(Err(e)) => eprintln!("event=agent_rejected peer={peer} reason={e}"),
                        Err(_) => eprintln!("event=handshake_timeout peer={peer}"),
                    }
                });
            }
            _ = listener.accept() => { eprintln!("event=connection_rejected reason=admission_full"); }
        }
    }
    drop(listener);
    let _ = shutdown_tx.send(true);
    tasks.abort_all();
    while tasks.join_next().await.is_some() {}
    let handles = std::mem::take(&mut *published.lock().await);
    for handle in &handles {
        tunnels.remove(handle).await;
    }
    drop(handles);
    if timeout(Duration::from_secs(5), http).await.is_err() {
        eprintln!("event=shutdown_http_forced_abort");
    }
    eprintln!("event=shutdown_complete");
    Ok(())
}

#[cfg(unix)]
async fn wait_sigterm() {
    use tokio::signal::unix::{signal, SignalKind};
    if let Ok(mut stream) = signal(SignalKind::terminate()) {
        let _ = stream.recv().await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn installation_entries_reuse_registry_identity_and_fingerprint_validation() {
        let fp_a = "a".repeat(64);
        let fp_b = "b".repeat(64);
        let one = InstallationRegistryEntryConfig::new(
            "11111111-1111-4111-8111-111111111111",
            vec!["22222222-2222-4222-8222-222222222222".into()],
            true,
            vec![fp_a.clone()],
        );
        let two = InstallationRegistryEntryConfig::new(
            "33333333-3333-4333-8333-333333333333",
            vec!["44444444-4444-4444-8444-444444444444".into()],
            true,
            vec![fp_b],
        );
        assert!(InstallationRegistry::new(vec![one.clone(), two]).is_ok());
        let duplicate_id = InstallationRegistryEntryConfig::new(
            one.installation_id.clone(),
            vec!["55555555-5555-4555-8555-555555555555".into()],
            true,
            vec!["c".repeat(64)],
        );
        assert!(InstallationRegistry::new(vec![one.clone(), duplicate_id]).is_err());
        let duplicate_fp = InstallationRegistryEntryConfig::new(
            "66666666-6666-4666-8666-666666666666",
            vec!["77777777-7777-4777-8777-777777777777".into()],
            true,
            vec![fp_a],
        );
        assert!(InstallationRegistry::new(vec![one, duplicate_fp]).is_err());
    }

    #[test]
    fn config_accepts_repeated_installation_entries_and_rejects_unknown_keys() {
        let path = std::env::temp_dir().join(format!("gateway-config-{}.conf", std::process::id()));
        std::fs::write(&path, "agent_listen=127.0.0.1:1\ninstallation=11111111-1111-4111-8111-111111111111|22222222-2222-4222-8222-222222222222|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\ninstallation=33333333-3333-4333-8333-333333333333|44444444-4444-4444-8444-444444444444|bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n").unwrap();
        let (_, entries) = config(&path).unwrap();
        assert_eq!(entries.len(), 2);
        std::fs::write(&path, "unknown=value\n").unwrap();
        assert!(config(&path).is_err());
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn explicit_empty_registry_does_not_fall_back_to_legacy_identity() {
        let path = std::env::temp_dir().join(format!(
            "gateway-explicit-config-{}.conf",
            std::process::id()
        ));
        std::fs::write(&path, "registry_mode=explicit\n").unwrap();
        let (values, entries) = config(&path).unwrap();
        assert_eq!(
            values.get("registry_mode").map(String::as_str),
            Some("explicit")
        );
        assert!(entries.is_empty());
        std::fs::write(&path, "registry_mode=explicit\ninstallation=11111111-1111-4111-8111-111111111111|22222222-2222-4222-8222-222222222222,33333333-3333-4333-8333-333333333333|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n").unwrap();
        let (_, entries) = config(&path).unwrap();
        assert_eq!(entries[0].tenant_ids.len(), 2);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn checked_in_example_uses_valid_explicit_multi_tenant_registry() {
        let path = std::env::temp_dir().join(format!(
            "gateway-example-config-{}.conf",
            std::process::id()
        ));
        std::fs::write(&path, include_str!("../example.conf")).unwrap();
        let (values, entries) = config(&path).unwrap();
        assert_eq!(
            values.get("registry_mode").map(String::as_str),
            Some("explicit")
        );
        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].tenant_ids.len(), 2);
        assert!(InstallationRegistry::new(entries).is_ok());
        let _ = std::fs::remove_file(path);
    }
}
#[cfg(not(unix))]
async fn wait_sigterm() {
    std::future::pending::<()>().await
}
