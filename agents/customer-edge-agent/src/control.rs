use std::{
    collections::HashMap,
    sync::Arc,
    time::{Duration, Instant},
};

use anyhow::{Context, Result};
use base64::Engine;
use futures_util::{SinkExt, StreamExt};
use rustls::{
    pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer},
    ClientConfig, RootCertStore,
};
use serde::Deserialize;
use serde_json::{json, Value};
use tokio::{
    process::Child,
    time::{interval, sleep, timeout, MissedTickBehavior},
};
use tokio_tungstenite::{
    connect_async_tls_with_config,
    tungstenite::{client::IntoClientRequest, Message},
    Connector,
};
use uuid::Uuid;
use zeroize::{Zeroize, Zeroizing};

use crate::{
    config::Config,
    identity::IdentityBundle,
    lease::Lease,
    observability::{self, Event},
    publisher,
    reconcile::{self, Assignment, CommandJournal},
};

pub const PROTOCOL_VERSION: &str = "1.0";

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct MediaCapability {
    #[serde(rename = "type")]
    pub(crate) message_type: String,
    pub(crate) protocol_version: String,
    pub(crate) session_epoch: u64,
    pub(crate) camera_id: Uuid,
    pub(crate) assignment_generation: u64,
    pub(crate) credential_generation: u64,
    pub(crate) credential_id: Uuid,
    pub(crate) username: String,
    pub(crate) password: String,
    pub(crate) canonical_path: String,
    pub(crate) lease_expires_at: String,
    pub(crate) renew_after_seconds: u64,
}

impl std::fmt::Debug for MediaCapability {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("MediaCapability")
            .field("camera_id", &self.camera_id)
            .field("assignment_generation", &self.assignment_generation)
            .field("credential_generation", &self.credential_generation)
            .field("credential_id", &self.credential_id)
            .field("canonical_path", &self.canonical_path)
            .field("lease_expires_at", &self.lease_expires_at)
            .field("password", &"<redacted>")
            .finish()
    }
}

impl Drop for MediaCapability {
    fn drop(&mut self) {
        self.username.zeroize();
        self.password.zeroize();
    }
}

struct ActivePublisher {
    child: Child,
    capability: MediaCapability,
    lease: Lease,
}

struct Runtime {
    epoch: u64,
    assignments: HashMap<Uuid, Assignment>,
    generations_seen: HashMap<Uuid, u64>,
    publishers: HashMap<Uuid, ActivePublisher>,
    pending_capabilities: HashMap<Uuid, Instant>,
    command_camera: HashMap<Uuid, (Uuid, u64)>,
    journal: CommandJournal,
}

pub async fn run(config: Config) -> Result<()> {
    tokio::fs::create_dir_all(&config.state_dir)
        .await
        .context("create protected agent state directory")?;
    let mut identity = crate::storage::identity_from_systemd()?;
    crate::storage::load_persisted_certificate(&config.state_dir, &mut identity)?;
    let mut backoff = Duration::from_secs(1);
    loop {
        let outcome = connect_and_run(&config, &mut identity).await;
        match outcome {
            Ok(true) => return Ok(()),
            Ok(false) => backoff = Duration::from_secs(1),
            Err(_) => eprintln!("control session ended; local publishers were stopped"),
        }
        let jitter = Duration::from_millis(
            (std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .subsec_millis()
                % 501) as u64,
        );
        tokio::select! {
            _ = sleep(backoff + jitter) => {},
            signal = tokio::signal::ctrl_c() => { signal.context("wait for shutdown signal")?; return Ok(()); },
        }
        backoff = backoff.saturating_mul(2).min(Duration::from_secs(30));
    }
}

async fn connect_and_run(config: &Config, identity: &mut IdentityBundle) -> Result<bool> {
    let tls = client_tls(config, identity)?;
    let request = config
        .control_url
        .as_str()
        .into_client_request()
        .context("control URL is invalid")?;
    let (mut websocket, _) = timeout(
        Duration::from_secs(20),
        connect_async_tls_with_config(request, None, false, Some(Connector::Rustls(Arc::new(tls)))),
    )
    .await
    .context("mTLS control connection timed out")?
    .context("mTLS control connection failed")?;
    let first = websocket
        .next()
        .await
        .context("Agent Manager closed before session establishment")??;
    let session: Value =
        serde_json::from_str(first.to_text()?).context("SESSION_ESTABLISHED is malformed")?;
    anyhow::ensure!(field_text(&session, "type")? == "SESSION_ESTABLISHED"
        && field_text(&session, "protocolVersion")? == PROTOCOL_VERSION
        && field_text(&session, "agentId")? == identity.agent_id,
        "Agent Manager session identity or protocol version did not match the installed certificate");
    let epoch = field_u64(&session, "sessionEpoch")?;
    identity.tenant_id = field_text(&session, "tenantId")?.to_owned();
    observability::event(Event::ControlConnected, None);
    let mut runtime = Runtime {
        epoch,
        assignments: HashMap::new(),
        generations_seen: HashMap::new(),
        publishers: HashMap::new(),
        pending_capabilities: HashMap::new(),
        command_camera: HashMap::new(),
        journal: CommandJournal::load(&config.state_dir)?,
    };
    let (mut sink, mut stream) = websocket.split();
    let mut heartbeat = interval(Duration::from_secs(20));
    heartbeat.set_missed_tick_behavior(MissedTickBehavior::Delay);
    let mut maintenance = interval(Duration::from_millis(500));
    maintenance.set_missed_tick_behavior(MissedTickBehavior::Delay);
    let mut certificate_renewal = tokio::time::interval_at(
        tokio::time::Instant::now() + Duration::from_secs(60),
        Duration::from_secs(60),
    );
    certificate_renewal.set_missed_tick_behavior(MissedTickBehavior::Delay);
    let mut renewal_requested = false;
    loop {
        tokio::select! {
            frame = stream.next() => match frame {
                Some(Ok(Message::Text(text))) => {
                    let mut text = text.to_string();
                    let message: Value = serde_json::from_str(&text).context("control frame is malformed JSON")?;
                    text.zeroize();
                    handle_message(config, identity, &mut runtime, &mut sink, message).await?;
                }
                Some(Ok(Message::Ping(payload))) => sink.send(Message::Pong(payload)).await?,
                Some(Ok(Message::Close(_))) | None => break,
                Some(Ok(_)) => return Err(anyhow::anyhow!("unsupported control frame")),
                Some(Err(_)) => break,
            },
            _ = heartbeat.tick() => send(&mut sink, json!({"protocolVersion": PROTOCOL_VERSION, "type":"HEARTBEAT", "sessionEpoch":runtime.epoch})).await?,
            _ = maintenance.tick() => maintain(config, &mut runtime, &mut sink).await?,
            _ = certificate_renewal.tick() => {
                let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs();
                if !renewal_requested && certificate_renewal_due(&identity.certificate_expires_at, now)? {
                    send(&mut sink, json!({"protocolVersion": PROTOCOL_VERSION, "type":"CERTIFICATE_RENEW", "sessionEpoch":runtime.epoch})).await?;
                    renewal_requested = true;
                }
            }
            signal = tokio::signal::ctrl_c() => {
                signal.context("wait for graceful shutdown signal")?;
                stop_all(config, &mut runtime, &mut sink).await;
                observability::event(Event::ControlDisconnected, None);
                return Ok(true);
            }
        }
    }
    stop_all(config, &mut runtime, &mut sink).await;
    observability::event(Event::ControlDisconnected, None);
    Ok(false)
}

async fn handle_message<S>(
    config: &Config,
    identity: &mut IdentityBundle,
    runtime: &mut Runtime,
    sink: &mut S,
    mut message: Value,
) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    anyhow::ensure!(
        field_text(&message, "protocolVersion")? == PROTOCOL_VERSION,
        "unsupported Agent Manager protocol version"
    );
    if let Some(epoch) = message.get("sessionEpoch").and_then(Value::as_u64) {
        anyhow::ensure!(epoch == runtime.epoch, "stale control session epoch");
    }
    match field_text(&message, "type")? {
        "HEARTBEAT_ACK"
        | "COMMAND_ACKNOWLEDGED"
        | "PUBLICATION_STATE_ACK"
        | "MEDIA_CAPABILITY_REVOKED" => {}
        "DESIRED_STATE_SYNC" => {
            let items: Vec<Assignment> = serde_json::from_value(
                message
                    .get("assignments")
                    .cloned()
                    .context("desired-state assignments are missing")?,
            )?;
            runtime.assignments =
                reconcile::reconcile_snapshot(items, &mut runtime.generations_seen)?;
            let current: Vec<_> = runtime
                .assignments
                .values()
                .filter(|assignment| assignment.wants_publication())
                .cloned()
                .collect();
            let to_stop: Vec<_> = runtime
                .publishers
                .keys()
                .filter(|camera| {
                    !current.iter().any(|assignment| {
                        assignment.camera_id == **camera
                            && runtime.publishers.get(camera).is_some_and(|publisher| {
                                publisher.capability.assignment_generation == assignment.generation
                            })
                    })
                })
                .copied()
                .collect();
            for camera in to_stop {
                stop_camera(config, runtime, sink, camera, "STOPPED").await?;
            }
            for assignment in current {
                request_capability(runtime, sink, &assignment, false).await?;
            }
        }
        "COMMAND" => execute_command(config, runtime, sink, &message).await?,
        "MEDIA_CAPABILITY" => {
            let mut username = take_secret(&mut message, "username")?;
            let mut password = take_secret(&mut message, "password")?;
            message["username"] = json!("");
            message["password"] = json!("");
            let mut capability: MediaCapability = serde_json::from_value(message)?;
            capability.username = std::mem::take(&mut username);
            capability.password = std::mem::take(&mut password);
            anyhow::ensure!(
                capability.message_type == "MEDIA_CAPABILITY"
                    && capability.protocol_version == PROTOCOL_VERSION
                    && capability.session_epoch == runtime.epoch,
                "media capability is bound to another control session"
            );
            let Some(assignment) = runtime.assignments.get(&capability.camera_id).cloned() else {
                return Ok(());
            };
            if !assignment.wants_publication()
                || assignment.generation != capability.assignment_generation
            {
                return Ok(());
            }
            let lease =
                Lease::from_server(&capability.lease_expires_at, capability.renew_after_seconds)?;
            if let Some(old) = runtime.publishers.get(&capability.camera_id) {
                if old.capability.credential_id == capability.credential_id {
                    let publisher = runtime.publishers.get_mut(&capability.camera_id).unwrap();
                    publisher.capability = capability;
                    publisher.lease = lease;
                    return Ok(());
                }
            }
            stop_camera(config, runtime, sink, assignment.camera_id, "STOPPED").await?;
            let Some(source) = config.cameras.get(&assignment.camera_id) else {
                send_publication(
                    runtime,
                    sink,
                    assignment.camera_id,
                    assignment.generation,
                    capability.credential_id,
                    "FAILED",
                )
                .await?;
                return Ok(());
            };
            match publisher::start(config, source, &capability).await {
                Ok(child) => {
                    let credential_id = capability.credential_id;
                    runtime.publishers.insert(
                        assignment.camera_id,
                        ActivePublisher {
                            child,
                            capability,
                            lease,
                        },
                    );
                    observability::event(Event::PublisherStarted, Some(assignment.camera_id));
                    send_publication(
                        runtime,
                        sink,
                        assignment.camera_id,
                        assignment.generation,
                        credential_id,
                        "PUBLISHING",
                    )
                    .await?;
                    if let Some((command_id, command_generation)) = runtime
                        .command_camera
                        .iter()
                        .find_map(|(command, (camera, generation))| {
                            (*camera == assignment.camera_id).then_some((*command, *generation))
                        })
                    {
                        ack(
                            runtime,
                            sink,
                            command_id,
                            command_generation,
                            "RUNNING",
                            None,
                        )
                        .await?;
                    }
                }
                Err(_) => {
                    observability::event(Event::PublisherFailed, Some(assignment.camera_id));
                    let credential_id = capability.credential_id;
                    drop(capability);
                    send_publication(
                        runtime,
                        sink,
                        assignment.camera_id,
                        assignment.generation,
                        credential_id,
                        "FAILED",
                    )
                    .await?;
                    runtime.pending_capabilities.insert(
                        assignment.camera_id,
                        Instant::now() + Duration::from_secs(5),
                    );
                }
            }
        }
        "MEDIA_CAPABILITY_PENDING" => {
            let camera = field_uuid(&message, "cameraId")?;
            let seconds = message
                .get("retryAfterSeconds")
                .and_then(Value::as_u64)
                .unwrap_or(2)
                .clamp(1, 10);
            runtime
                .pending_capabilities
                .insert(camera, Instant::now() + Duration::from_secs(seconds));
        }
        "CERTIFICATE_RENEWED" => {
            let new_certificate = field_text(&message, "certificatePem")?.to_owned();
            let private = Zeroizing::new(
                base64::engine::general_purpose::STANDARD
                    .decode(&identity.pkcs8_base64)
                    .context("decode local key for renewed certificate validation")?,
            );
            let expected_spki = crate::identity::public_key_spki(&private)?;
            crate::enrollment::verify_certificate_key(&new_certificate, &expected_spki)?;
            identity.certificate_pem = new_certificate;
            identity.certificate_serial = field_text(&message, "serialNumber")?.to_owned();
            identity.certificate_fingerprint = field_text(&message, "fingerprint")?.to_owned();
            identity.certificate_expires_at = field_text(&message, "expiresAt")?.to_owned();
            crate::storage::persist_certificate(&config.state_dir, identity)?;
            observability::event(Event::CertificateRenewed, None);
            return Err(anyhow::anyhow!(
                "certificate renewed; reconnect with replacement certificate"
            ));
        }
        other => anyhow::bail!("unsupported server control message type {other}"),
    }
    Ok(())
}

async fn execute_command<S>(
    config: &Config,
    runtime: &mut Runtime,
    sink: &mut S,
    message: &Value,
) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let command_id = field_uuid(message, "commandId")?;
    let camera_id = field_uuid(message, "cameraId")?;
    let generation = field_u64(message, "generation")?;
    let expires_at = field_text(message, "expiresAt")?;
    if crate::lease::parse_rfc3339_epoch(expires_at)?
        <= std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_secs()
    {
        return ack(
            runtime,
            sink,
            command_id,
            generation,
            "REJECTED",
            Some("EXPIRED_COMMAND"),
        )
        .await;
    }
    if let Some(previous) = runtime.journal.last_state(command_id).map(str::to_owned) {
        return ack(runtime, sink, command_id, generation, &previous, None).await;
    }
    if runtime
        .generations_seen
        .get(&camera_id)
        .is_some_and(|seen| generation < *seen)
    {
        return ack(
            runtime,
            sink,
            command_id,
            generation,
            "REJECTED",
            Some("STALE_GENERATION"),
        )
        .await;
    }
    let action = field_text(message, "action")?;
    match action {
        "START" if !config.cameras.contains_key(&camera_id) => {
            ack(
                runtime,
                sink,
                command_id,
                generation,
                "REJECTED",
                Some("LOCAL_SOURCE_NOT_CONFIGURED"),
            )
            .await
        }
        "START" => {
            let assignment = Assignment {
                camera_id,
                desired_state: "RUNNING".into(),
                generation,
                assigned: true,
            };
            runtime.generations_seen.insert(camera_id, generation);
            runtime.assignments.insert(camera_id, assignment.clone());
            runtime
                .command_camera
                .insert(command_id, (camera_id, generation));
            if config.cameras.contains_key(&camera_id) {
                request_capability(runtime, sink, &assignment, false).await?;
            }
            ack(runtime, sink, command_id, generation, "ACCEPTED", None).await
        }
        "STOP" | "UNASSIGN" => {
            let assigned = action == "STOP";
            let assignment = Assignment {
                camera_id,
                desired_state: "STOPPED".into(),
                generation,
                assigned,
            };
            runtime.generations_seen.insert(camera_id, generation);
            runtime.assignments.insert(camera_id, assignment);
            stop_camera(config, runtime, sink, camera_id, "STOPPED").await?;
            ack(runtime, sink, command_id, generation, "ACCEPTED", None).await?;
            ack(runtime, sink, command_id, generation, "COMPLETED", None).await
        }
        _ => {
            ack(
                runtime,
                sink,
                command_id,
                generation,
                "REJECTED",
                Some("UNKNOWN_ACTION"),
            )
            .await
        }
    }
}

async fn maintain<S>(config: &Config, runtime: &mut Runtime, sink: &mut S) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let now = Instant::now();
    let expired: Vec<_> = runtime
        .publishers
        .iter()
        .filter_map(|(camera, publisher)| (now >= publisher.lease.expires_at).then_some(*camera))
        .collect();
    for camera in expired {
        observability::event(Event::LeaseExpired, Some(camera));
        stop_camera(config, runtime, sink, camera, "STOPPED").await?;
    }
    let renewal: Vec<_> = runtime
        .publishers
        .iter()
        .filter_map(|(camera, publisher)| {
            (now >= publisher.lease.renew_at).then_some((
                *camera,
                publisher.capability.assignment_generation,
                publisher.capability.credential_generation,
            ))
        })
        .collect();
    for (camera, generation, credential_generation) in renewal {
        send(sink, json!({"protocolVersion": PROTOCOL_VERSION, "type":"MEDIA_LEASE_RENEW", "sessionEpoch":runtime.epoch,
            "cameraId":camera, "assignmentGeneration":generation, "credentialGeneration":credential_generation})).await?;
        if let Some(publisher) = runtime.publishers.get_mut(&camera) {
            publisher.lease.renew_at = now + Duration::from_secs(5);
        }
    }
    let retries: Vec<_> = runtime
        .pending_capabilities
        .iter()
        .filter_map(|(camera, deadline)| (now >= *deadline).then_some(*camera))
        .collect();
    for camera in retries {
        runtime.pending_capabilities.remove(&camera);
        if let Some(assignment) = runtime
            .assignments
            .get(&camera)
            .filter(|assignment| assignment.wants_publication())
            .cloned()
        {
            request_capability(
                runtime,
                sink,
                &assignment,
                runtime.publishers.contains_key(&camera),
            )
            .await?;
        }
    }
    let failed: Vec<_> = runtime
        .publishers
        .iter_mut()
        .filter_map(|(camera, publisher)| match publisher.child.try_wait() {
            Ok(Some(_)) => Some((
                *camera,
                publisher.capability.assignment_generation,
                publisher.capability.credential_id,
            )),
            _ => None,
        })
        .collect();
    for (camera, generation, credential) in failed {
        runtime.publishers.remove(&camera);
        observability::event(Event::PublisherFailed, Some(camera));
        send_publication(runtime, sink, camera, generation, credential, "FAILED").await?;
        runtime
            .pending_capabilities
            .insert(camera, now + Duration::from_secs(2));
    }
    Ok(())
}

async fn request_capability<S>(
    runtime: &mut Runtime,
    sink: &mut S,
    assignment: &Assignment,
    renewal: bool,
) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let mut message = json!({"protocolVersion": PROTOCOL_VERSION,
        "type": if renewal { "MEDIA_LEASE_RENEW" } else { "MEDIA_CAPABILITY_REQUEST" },
        "sessionEpoch": runtime.epoch, "cameraId": assignment.camera_id, "assignmentGeneration": assignment.generation});
    if renewal {
        if let Some(publisher) = runtime.publishers.get(&assignment.camera_id) {
            message["credentialGeneration"] = json!(publisher.capability.credential_generation);
        }
    }
    send(sink, message).await
}

async fn stop_camera<S>(
    config: &Config,
    runtime: &mut Runtime,
    sink: &mut S,
    camera: Uuid,
    state: &str,
) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    runtime.pending_capabilities.remove(&camera);
    if let Some(mut publisher) = runtime.publishers.remove(&camera) {
        let generation = publisher.capability.assignment_generation;
        let credential_id = publisher.capability.credential_id;
        let credential_generation = publisher.capability.credential_generation;
        publisher::stop(&mut publisher.child).await?;
        observability::event(Event::PublisherStopped, Some(camera));
        send(
            sink,
            json!({"protocolVersion": PROTOCOL_VERSION, "type":"MEDIA_CAPABILITY_REVOKE",
                "sessionEpoch":runtime.epoch, "cameraId":camera, "assignmentGeneration":generation,
                "credentialGeneration":credential_generation}),
        )
        .await?;
        send_publication(runtime, sink, camera, generation, credential_id, state).await?;
    }
    if let Some((command, generation)) =
        runtime
            .command_camera
            .iter()
            .find_map(|(command, (assigned, generation))| {
                (*assigned == camera).then_some((*command, *generation))
            })
    {
        ack(runtime, sink, command, generation, "COMPLETED", None).await?;
        runtime.command_camera.remove(&command);
    }
    let _ = config;
    Ok(())
}

async fn stop_all<S>(config: &Config, runtime: &mut Runtime, sink: &mut S)
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    let cameras: Vec<_> = runtime.publishers.keys().copied().collect();
    for camera in cameras {
        let _ = stop_camera(config, runtime, sink, camera, "STOPPED").await;
    }
}

async fn send_publication<S>(
    runtime: &Runtime,
    sink: &mut S,
    camera_id: Uuid,
    generation: u64,
    credential_id: Uuid,
    state: &str,
) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    send(sink, json!({"protocolVersion": PROTOCOL_VERSION, "type":"PUBLICATION_STATE", "sessionEpoch":runtime.epoch,
        "cameraId":camera_id, "assignmentGeneration":generation, "credentialId":credential_id, "state":state})).await
}

async fn ack<S>(
    runtime: &mut Runtime,
    sink: &mut S,
    command_id: Uuid,
    generation: u64,
    state: &str,
    error: Option<&str>,
) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    runtime.journal.record(command_id, state)?;
    let mut message = json!({"protocolVersion": PROTOCOL_VERSION, "type":"COMMAND_ACK", "sessionEpoch":runtime.epoch,
        "commandId":command_id, "generation":generation, "state":state});
    if let Some(error) = error {
        message["errorCode"] = json!(error);
    }
    send(sink, message).await
}

async fn send<S>(sink: &mut S, value: Value) -> Result<()>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::error::Error + Send + Sync + 'static,
{
    timeout(
        Duration::from_secs(1),
        sink.send(Message::Text(value.to_string().into())),
    )
    .await
    .context("control frame send timed out")?
    .context("write Agent Manager control frame")
}

fn client_tls(config: &Config, identity: &IdentityBundle) -> Result<ClientConfig> {
    let mut roots = RootCertStore::empty();
    let ca_file =
        std::fs::File::open(&config.server_ca_file).context("open Agent Manager server CA")?;
    for cert in rustls_pemfile::certs(&mut std::io::BufReader::new(ca_file)) {
        roots
            .add(cert.context("parse Agent Manager server CA")?)
            .context("add Agent Manager server CA")?;
    }
    anyhow::ensure!(!roots.is_empty(), "Agent Manager CA bundle is empty");
    let mut reader = std::io::BufReader::new(identity.certificate_pem.as_bytes());
    let certificates: Vec<CertificateDer<'static>> = rustls_pemfile::certs(&mut reader)
        .collect::<std::result::Result<_, _>>()
        .context("parse installed Agent Manager certificate")?;
    anyhow::ensure!(
        !certificates.is_empty(),
        "Agent Manager client certificate bundle is empty"
    );
    let private = base64::engine::general_purpose::STANDARD
        .decode(&identity.pkcs8_base64)
        .context("decode local Ed25519 key")?;
    let key = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(private));
    let mut tls = ClientConfig::builder_with_provider(Arc::new(
        rustls::crypto::aws_lc_rs::default_provider(),
    ))
    .with_protocol_versions(rustls::DEFAULT_VERSIONS)
    .context("configure supported TLS protocol versions")?
    .with_root_certificates(roots)
    .with_client_auth_cert(certificates, key)
    .context("Agent Manager certificate does not match its local private key")?;
    tls.alpn_protocols = vec![b"http/1.1".to_vec()];
    Ok(tls)
}

fn field_text<'a>(value: &'a Value, field: &str) -> Result<&'a str> {
    value
        .get(field)
        .and_then(Value::as_str)
        .with_context(|| format!("control frame is missing string field {field}"))
}

fn certificate_renewal_due(expires_at: &str, now_epoch: u64) -> Result<bool> {
    Ok(crate::lease::parse_rfc3339_epoch(expires_at)? <= now_epoch.saturating_add(6 * 60 * 60))
}

fn field_u64(value: &Value, field: &str) -> Result<u64> {
    value
        .get(field)
        .and_then(Value::as_u64)
        .with_context(|| format!("control frame is missing integer field {field}"))
}

fn field_uuid(value: &Value, field: &str) -> Result<Uuid> {
    field_text(value, field)?
        .parse()
        .with_context(|| format!("control frame field {field} is not a UUID"))
}

fn take_secret(value: &mut Value, field: &str) -> Result<String> {
    match value.get_mut(field) {
        Some(Value::String(secret)) => Ok(std::mem::take(secret)),
        _ => anyhow::bail!("control capability is missing required secret field"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn protocol_constants_and_secret_debug_are_safe() {
        assert_eq!(PROTOCOL_VERSION, "1.0");
        let message = MediaCapability {
            message_type: "MEDIA_CAPABILITY".into(),
            protocol_version: "1.0".into(),
            session_epoch: 1,
            camera_id: Uuid::new_v4(),
            assignment_generation: 2,
            credential_generation: 3,
            credential_id: Uuid::new_v4(),
            username: "pub-user-secret".into(),
            password: "pub-password-secret".into(),
            canonical_path: "tenant/camera".into(),
            lease_expires_at: "2026-12-23T00:00:00Z".into(),
            renew_after_seconds: 30,
        };
        let debug = format!("{message:?}");
        assert!(!debug.contains("pub-user-secret"));
        assert!(!debug.contains("pub-password-secret"));
    }

    #[test]
    fn java_agent_manager_wire_fixtures_deserialize_with_real_field_names() {
        let established: Value = serde_json::from_str(r#"{"protocolVersion":"1.0","type":"SESSION_ESTABLISHED","agentId":"b3a06f42-8a9d-4f91-a75d-13d638d035e1","tenantId":"278717d0-a625-41b3-aebd-29fba8cbb15e","sessionEpoch":9}"#).unwrap();
        assert_eq!(
            field_text(&established, "type").unwrap(),
            "SESSION_ESTABLISHED"
        );
        assert_eq!(field_u64(&established, "sessionEpoch").unwrap(), 9);

        let snapshot: Value = serde_json::from_str(r#"{"protocolVersion":"1.0","type":"DESIRED_STATE_SYNC","sessionEpoch":9,"assignments":[{"cameraId":"ce58bfe6-d1e2-4b12-a400-cc802b4d318d","desiredState":"RUNNING","generation":3,"assigned":true,"updatedAt":"2026-12-23T12:00:00Z"}]}"#).unwrap();
        let assignments: Vec<Assignment> =
            serde_json::from_value(snapshot["assignments"].clone()).unwrap();
        assert!(assignments[0].wants_publication());
        assert_eq!(assignments[0].generation, 3);

        let command: Value = serde_json::from_str(r#"{"protocolVersion":"1.0","type":"COMMAND","sessionEpoch":9,"commandId":"8bfca9d3-3241-40fe-991c-f6e6c1f4bc1c","cameraId":"ce58bfe6-d1e2-4b12-a400-cc802b4d318d","generation":3,"action":"START","expiresAt":"2026-12-23T12:05:00Z"}"#).unwrap();
        assert_eq!(field_text(&command, "action").unwrap(), "START");
        assert_eq!(
            field_uuid(&command, "commandId").unwrap().to_string(),
            "8bfca9d3-3241-40fe-991c-f6e6c1f4bc1c"
        );

        let capability: MediaCapability = serde_json::from_str(r#"{"protocolVersion":"1.0","type":"MEDIA_CAPABILITY","sessionEpoch":9,"cameraId":"ce58bfe6-d1e2-4b12-a400-cc802b4d318d","assignmentGeneration":3,"credentialGeneration":1,"credentialId":"68f8599f-fd84-41fb-bf46-0a28db1ae1d7","username":"synthetic-user","password":"synthetic-pass","canonicalPath":"278717d0-a625-41b3-aebd-29fba8cbb15e/ce58bfe6-d1e2-4b12-a400-cc802b4d318d","leaseExpiresAt":"2026-12-23T12:01:30Z","renewAfterSeconds":30}"#).unwrap();
        assert_eq!(capability.message_type, "MEDIA_CAPABILITY");
        assert_eq!(capability.renew_after_seconds, 30);
        assert_eq!(capability.canonical_path.split('/').count(), 2);
    }

    #[test]
    fn certificate_is_renewed_before_expiry_with_safety_margin() {
        assert!(certificate_renewal_due("2030-01-01T05:00:00Z", 1_893_456_000).unwrap());
        assert!(!certificate_renewal_due("2030-01-01T07:00:00Z", 1_893_456_000).unwrap());
    }
}
