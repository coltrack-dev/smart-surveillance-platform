//! Typed foundation for Gateway ownership of active authorized tunnels.
//!
//! The immutable `InstallationRegistry` answers whether a certificate may
//! register. This separate, mutable registry will own each admitted
//! `AuthorizedGatewayYamuxSession`. Admission derives the installation key
//! from that session, transfers its ownership, and fails closed on duplicates.
//! A rejected session is dropped by the caller/failed admission path, closing
//! its Yamux command channel and allowing its driver to terminate.
//!
//! Handles will be weak references to private entry state, so cloning a handle
//! cannot retain the session. Per-entry async state coordinates stream
//! admission and irreversible invalidation; the global registry mutex remains
//! limited to map operations. Removal compares the private entry-state identity.
//! This registry is routing state, never end-user authorization. Lookup does
//! not authorize a user and cannot guarantee future transport availability.

use crate::{
    authenticated_registration::AuthorizedGatewayYamuxSession,
    installation_registry::InstallationId,
};
use std::{
    collections::HashMap,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Weak,
    },
};
use tokio::sync::Mutex;
use tokio::time::{timeout, Duration};

#[cfg(test)]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum CleanupTestOutcome {
    RegistryWeakUnavailable,
    EntryWeakUnavailable,
    EntryIdentityMismatch,
    EntryRemoved,
}

#[cfg(test)]
struct CleanupTestGate {
    reached: Arc<tokio::sync::Barrier>,
    release: Arc<tokio::sync::Barrier>,
    outcome: tokio::sync::mpsc::UnboundedSender<CleanupTestOutcome>,
    task: tokio::sync::mpsc::UnboundedSender<tokio::task::JoinHandle<()>>,
}

/// Provisional hard limit for active tunnels held by one Gateway process.
pub const MAX_ACTIVE_TUNNEL_REGISTRY_CAPACITY: usize = 1_024;
/// Upper bound for admission to a Gateway Yamux session.
pub const ACTIVE_TUNNEL_STREAM_OPEN_TIMEOUT: Duration = Duration::from_secs(5);

/// Capacity/configuration and duplicate-admission errors for the registry.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ActiveTunnelRegistryError {
    InvalidCapacity,
    CapacityExceeded,
    DuplicateInstallation,
    EntryTokenExhausted,
    TunnelUnavailable,
    TunnelInactive,
    StreamOpenTimeout,
    StreamOpenFailed(&'static str),
}

/// Read-only capability for a published session. It does not own the session.
#[derive(Clone)]
pub struct ActiveTunnelHandle {
    #[allow(dead_code)] // Future handle operations upgrade this weak capability.
    state: Weak<ActiveTunnelState>,
    installation: crate::installation_registry::AuthorizedInstallationContext,
    fingerprint: crate::certificate_identity::CertificateFingerprint,
}

impl ActiveTunnelHandle {
    /// Returns the immutable identity bound to the authorized session.
    pub fn installation(&self) -> &crate::installation_registry::AuthorizedInstallationContext {
        &self.installation
    }

    /// Returns the peer certificate fingerprint bound during mTLS.
    pub fn certificate_fingerprint(&self) -> crate::certificate_identity::CertificateFingerprint {
        self.fingerprint
    }

    /// Opens one bounded Yamux stream without exposing the underlying session.
    /// The per-entry lock linearizes admission with invalidation and is
    /// released before the caller can perform payload I/O on the returned stream.
    pub async fn open_stream(
        &self,
    ) -> Result<crate::yamux_session::ManagedStream, ActiveTunnelRegistryError> {
        let state = self
            .state
            .upgrade()
            .ok_or(ActiveTunnelRegistryError::TunnelUnavailable)?;
        open_stream_with_timeout(&state, ACTIVE_TUNNEL_STREAM_OPEN_TIMEOUT).await
    }
}

async fn open_stream_with_timeout(
    state: &ActiveTunnelState,
    budget: Duration,
) -> Result<crate::yamux_session::ManagedStream, ActiveTunnelRegistryError> {
    match timeout(budget, async {
        let session = state.session.lock().await;
        if state.invalidated.load(Ordering::Acquire) {
            return Err(ActiveTunnelRegistryError::TunnelInactive);
        }
        let session = session
            .as_ref()
            .ok_or(ActiveTunnelRegistryError::TunnelInactive)?;
        session
            .open_stream()
            .await
            .map_err(ActiveTunnelRegistryError::StreamOpenFailed)
    })
    .await
    {
        Ok(result) => result,
        Err(_) => Err(ActiveTunnelRegistryError::StreamOpenTimeout),
    }
}

/// Registry-owned session state. `None` is terminal invalidation and cannot be
/// reversed. Future open operations and invalidation serialize on this mutex;
/// the registry map mutex is never held while this lock is awaited.
struct ActiveTunnelState {
    installation: Option<crate::installation_registry::AuthorizedInstallationContext>,
    fingerprint: Option<crate::certificate_identity::CertificateFingerprint>,
    invalidated: std::sync::atomic::AtomicBool,
    session: Mutex<Option<AuthorizedGatewayYamuxSession>>,
}

impl ActiveTunnelState {
    fn new(session: AuthorizedGatewayYamuxSession) -> Self {
        Self {
            installation: Some(session.installation().clone()),
            fingerprint: Some(session.certificate_fingerprint()),
            invalidated: std::sync::atomic::AtomicBool::new(false),
            session: Mutex::new(Some(session)),
        }
    }

    fn invalidate(&self) {
        self.invalidated.store(true, Ordering::Release);
    }
}

/// Private map value. Stale-handle removal currently checks the Arc state
/// identity; the numeric token is reserved and does not fence generations or
/// imply automatic reconnect/replacement.
struct ActiveTunnelEntry {
    #[allow(dead_code)] // Reserved for future lifecycle diagnostics/fencing.
    token: u64,
    #[allow(dead_code)] // The map retains exclusive owning reachability.
    state: Arc<ActiveTunnelState>,
}

/// Bounded in-memory registry foundation. Operational methods are intentionally
/// added in the subsequent implementation task, once admission/cleanup behavior
/// can be delivered and validated as a complete API.
pub struct ActiveTunnelRegistry {
    capacity: usize,
    entries: Arc<Mutex<HashMap<InstallationId, ActiveTunnelEntry>>>,
    next_entry_token: AtomicU64,
    #[cfg(test)]
    cleanup_test_gate: std::sync::Mutex<Option<Arc<CleanupTestGate>>>,
}

impl ActiveTunnelRegistry {
    /// Construct an empty registry under the provisional process-wide ceiling.
    pub fn new() -> Self {
        Self::with_capacity(MAX_ACTIVE_TUNNEL_REGISTRY_CAPACITY)
            .expect("the default active tunnel registry capacity is valid")
    }

    /// Construct with a deployment/test bound no greater than the hard ceiling.
    pub fn with_capacity(capacity: usize) -> Result<Self, ActiveTunnelRegistryError> {
        if capacity == 0 || capacity > MAX_ACTIVE_TUNNEL_REGISTRY_CAPACITY {
            return Err(ActiveTunnelRegistryError::InvalidCapacity);
        }
        Ok(Self {
            capacity,
            entries: Arc::new(Mutex::new(HashMap::with_capacity(capacity))),
            next_entry_token: AtomicU64::new(1),
            #[cfg(test)]
            cleanup_test_gate: std::sync::Mutex::new(None),
        })
    }

    /// Exposes the configured bound without exposing registry contents.
    pub fn capacity(&self) -> usize {
        self.capacity
    }

    /// Returns a restricted handle for a currently published installation.
    /// This is route lookup only: it is not end-user authorization and does not
    /// guarantee that the underlying transport will remain available.
    pub async fn lookup(&self, installation_id: uuid::Uuid) -> Option<ActiveTunnelHandle> {
        let entries = self.entries.lock().await;
        entries.iter().find_map(|(id, entry)| {
            if id.as_uuid() != installation_id {
                return None;
            }
            Some(ActiveTunnelHandle {
                state: Arc::downgrade(&entry.state),
                installation: entry
                    .state
                    .installation
                    .clone()
                    .expect("published entry has trusted installation context"),
                fingerprint: entry
                    .state
                    .fingerprint
                    .expect("published entry has authenticated certificate fingerprint"),
            })
        })
    }

    /// Removes the exact published entry represented by `handle` and
    /// irreversibly invalidates all handles to it. The registry checks both
    /// installation identity and private entry identity; callers cannot forge
    /// the latter because it is derived from the handle's Weak pointer.
    ///
    /// Removal linearizes while holding the map mutex when the entry is marked
    /// invalid and removed. Earlier stream opens may finish; opens that have
    /// not passed the per-entry validity check fail. Dropping the removed map
    /// owner after unlocking releases the session when in-flight opens finish.
    pub async fn remove(&self, handle: &ActiveTunnelHandle) -> bool {
        let mut entries = self.entries.lock().await;
        let installation_id = handle.installation.installation_id();
        let Some(handle_state) = handle.state.upgrade() else {
            return false;
        };
        let Some(removed) = remove_matching_entry(&mut entries, installation_id, &handle_state)
        else {
            return false;
        };
        drop(entries);
        drop(removed);
        true
    }

    /// Publishes an authorized session by transferring its ownership to this
    /// registry. Identity is always derived from the trusted session context.
    /// The critical section contains no await, so admission is atomic and
    /// cancellation while waiting for the mutex leaves no partial entry.
    pub async fn publish(
        &self,
        session: AuthorizedGatewayYamuxSession,
    ) -> Result<ActiveTunnelHandle, ActiveTunnelRegistryError> {
        let installation_id = session.installation().installation_id();
        let mut entries = self.entries.lock().await;

        let error = if entries.contains_key(&installation_id) {
            Some(ActiveTunnelRegistryError::DuplicateInstallation)
        } else if entries.len() >= self.capacity {
            Some(ActiveTunnelRegistryError::CapacityExceeded)
        } else {
            None
        };

        if let Some(error) = error {
            drop(entries);
            // Dropping the session after releasing the registry lock allows
            // its Yamux command channel/driver resources to wind down freely.
            drop(session);
            return Err(error);
        }

        let token = match self.allocate_entry_token() {
            Some(token) => token,
            None => {
                drop(entries);
                drop(session);
                return Err(ActiveTunnelRegistryError::EntryTokenExhausted);
            }
        };
        let installation = session.installation().clone();
        let fingerprint = session.certificate_fingerprint();
        let mut observer = session.observer();
        let state = Arc::new(ActiveTunnelState::new(session));
        let handle = ActiveTunnelHandle {
            state: Arc::downgrade(&state),
            installation,
            fingerprint,
        };
        entries.insert(installation_id, ActiveTunnelEntry { token, state });
        let registry_entries = Arc::downgrade(&self.entries);
        let entry_state = Arc::downgrade(&entries.get(&installation_id).unwrap().state);
        #[cfg(test)]
        let cleanup_test_gate = self.cleanup_test_gate.lock().unwrap().clone();
        #[cfg(test)]
        let cleanup_task_observer = cleanup_test_gate.clone();
        let cleanup_task = tokio::spawn(async move {
            observer.wait_terminated().await;
            #[cfg(test)]
            if let Some(gate) = &cleanup_test_gate {
                gate.reached.wait().await;
                gate.release.wait().await;
            }
            #[cfg(test)]
            let mut cleanup_test_outcome = CleanupTestOutcome::RegistryWeakUnavailable;
            if let Some(entries) = registry_entries.upgrade() {
                #[cfg(test)]
                {
                    cleanup_test_outcome = CleanupTestOutcome::EntryWeakUnavailable;
                }
                if let Some(entry_state) = entry_state.upgrade() {
                    #[cfg(test)]
                    {
                        cleanup_test_outcome = CleanupTestOutcome::EntryIdentityMismatch;
                    }
                    let mut entries = entries.lock().await;
                    if let Some(removed) =
                        remove_matching_entry(&mut entries, installation_id, &entry_state)
                    {
                        drop(entries);
                        drop(removed);
                        #[cfg(test)]
                        {
                            cleanup_test_outcome = CleanupTestOutcome::EntryRemoved;
                        }
                    }
                }
            }
            #[cfg(test)]
            if let Some(gate) = cleanup_test_gate {
                let _ = gate.outcome.send(cleanup_test_outcome);
            }
        });
        #[cfg(test)]
        if let Some(gate) = cleanup_task_observer {
            let _ = gate.task.send(cleanup_task);
        }
        #[cfg(not(test))]
        drop(cleanup_task);
        Ok(handle)
    }

    fn allocate_entry_token(&self) -> Option<u64> {
        self.next_entry_token
            .try_update(Ordering::Relaxed, Ordering::Relaxed, |current| {
                current.checked_add(1)
            })
            .ok()
    }
}

/// Synchronous map transition used by removal. Caller holds only the global
/// map mutex; this never takes the per-entry async mutex.
fn remove_matching_entry(
    entries: &mut HashMap<InstallationId, ActiveTunnelEntry>,
    installation_id: InstallationId,
    expected: &Arc<ActiveTunnelState>,
) -> Option<ActiveTunnelEntry> {
    let entry = entries.get(&installation_id)?;
    if !Arc::ptr_eq(&entry.state, expected) {
        return None;
    }
    entry.state.invalidate();
    entries.remove(&installation_id)
}

impl Default for ActiveTunnelRegistry {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use futures_util::future::poll_fn;
    use futures_util::io::{AsyncReadExt, AsyncWriteExt};
    use rcgen::{
        BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, Issuer, KeyPair,
        KeyUsagePurpose,
    };
    use rustls::pki_types::CertificateDer;
    use std::{future::Future, sync::Arc, task::Poll, time::Duration};
    use tokio::{net::TcpListener, sync::mpsc, time::timeout};
    use uuid::Uuid;
    use yamux::Mode;

    mod abortable_tcp_proxy {
        include!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/common/abortable_tcp_proxy.rs"
        ));
    }

    struct AuthenticatedSessionFactory {
        installation: Uuid,
        acceptor: Arc<crate::tls::AgentMtlsAcceptor>,
        authorization: Arc<crate::installation_registry::InstallationRegistry>,
        connector: tokio_rustls::TlsConnector,
        fingerprint: crate::certificate_identity::CertificateFingerprint,
    }

    impl AuthenticatedSessionFactory {
        fn new(installation: Uuid, tenant: Uuid, agent_name: &str) -> Self {
            let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
            ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
            ca_params.key_usages = vec![
                KeyUsagePurpose::DigitalSignature,
                KeyUsagePurpose::KeyCertSign,
            ];
            let ca_key = KeyPair::generate().unwrap();
            let ca = ca_params.self_signed(&ca_key).unwrap();
            let issuer = Issuer::new(ca_params, ca_key);
            let mut gateway_params = CertificateParams::new(vec!["localhost".into()]).unwrap();
            gateway_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            gateway_params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ServerAuth);
            let gateway_key = KeyPair::generate().unwrap();
            let gateway_cert = gateway_params.signed_by(&gateway_key, &issuer).unwrap();
            let mut agent_params = CertificateParams::new(vec![agent_name.into()]).unwrap();
            agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            agent_params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ClientAuth);
            let agent_key = KeyPair::generate().unwrap();
            let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
            let fingerprint = crate::certificate_identity::CertificateFingerprint::from_der(
                agent_cert.der().as_ref(),
            );
            let ca_der: CertificateDer<'static> = ca.der().clone();
            let authorization = Arc::new(
                crate::installation_registry::InstallationRegistry::new(vec![
                    crate::installation_registry::InstallationRegistryEntryConfig::new(
                        installation.to_string(),
                        vec![tenant.to_string()],
                        true,
                        vec![fingerprint.to_hex()],
                    ),
                ])
                .unwrap(),
            );
            let acceptor = Arc::new(
                crate::tls::AgentMtlsAcceptor::new(
                    vec![gateway_cert.der().clone(), ca_der.clone()],
                    gateway_key.into(),
                    crate::tls::trusted_roots([ca_der.clone()]).unwrap(),
                )
                .unwrap(),
            );
            let connector = tokio_rustls::TlsConnector::from(
                crate::tls::agent_client_config(
                    crate::tls::trusted_roots([ca_der]).unwrap(),
                    vec![agent_cert.der().clone()],
                    agent_key.into(),
                )
                .unwrap(),
            );
            Self {
                installation,
                acceptor,
                authorization,
                connector,
                fingerprint,
            }
        }

        async fn connect(
            &self,
            registration_path: &str,
        ) -> (
            AuthorizedGatewayYamuxSession,
            crate::yamux_session::YamuxSession,
            crate::yamux_session::YamuxSessionObserver,
            crate::yamux_session::YamuxSessionObserver,
            abortable_tcp_proxy::AbortableTcpProxy,
        ) {
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let target = listener.local_addr().unwrap();
            let (proxy_addr, proxy) = abortable_tcp_proxy::AbortableTcpProxy::start(target).await;
            let acceptor = self.acceptor.clone();
            let authorization = self.authorization.clone();
            let gateway_task = tokio::spawn(async move {
                let (tcp, _) = listener.accept().await.unwrap();
                crate::authenticated_registration::register_gateway_connection(
                    tcp,
                    &acceptor,
                    &authorization,
                )
                .await
                .unwrap()
                .into_authorized_yamux_session()
            });
            let agent_ws = crate::authenticated_registration::register_agent_connection(
                tokio::net::TcpStream::connect(proxy_addr).await.unwrap(),
                &self.connector,
                "localhost",
                registration_path,
                self.installation,
            )
            .await
            .unwrap();
            let gateway = gateway_task.await.unwrap();
            let gateway_observer = gateway.observer();
            let agent = crate::yamux_session::YamuxSession::new(
                crate::ws_stream::WsByteStream::new(
                    agent_ws,
                    crate::ws_stream::DEFAULT_BUFFER_CAPACITY,
                ),
                Mode::Client,
            );
            let agent_observer = agent.observer();
            (gateway, agent, gateway_observer, agent_observer, proxy)
        }
    }

    fn cleanup_test_gate() -> (
        Arc<CleanupTestGate>,
        mpsc::UnboundedReceiver<CleanupTestOutcome>,
        mpsc::UnboundedReceiver<tokio::task::JoinHandle<()>>,
    ) {
        let (outcome, receiver) = mpsc::unbounded_channel();
        let (task, task_receiver) = mpsc::unbounded_channel();
        (
            Arc::new(CleanupTestGate {
                reached: Arc::new(tokio::sync::Barrier::new(2)),
                release: Arc::new(tokio::sync::Barrier::new(2)),
                outcome,
                task,
            }),
            receiver,
            task_receiver,
        )
    }

    async fn exchange_exact_payload(
        handle: &ActiveTunnelHandle,
        agent: &mut crate::yamux_session::YamuxSession,
        request: &[u8],
        response: &[u8],
    ) {
        let mut stream = handle.open_stream().await.unwrap();
        stream.write_all(request).await.unwrap();
        let mut remote = timeout(Duration::from_secs(3), agent.accept_stream())
            .await
            .unwrap()
            .unwrap();
        let mut received = vec![0; request.len()];
        remote.read_exact(&mut received).await.unwrap();
        assert_eq!(received, request);
        remote.write_all(response).await.unwrap();
        let mut returned = vec![0; response.len()];
        stream.read_exact(&mut returned).await.unwrap();
        assert_eq!(returned, response);
        stream.close().await.unwrap();
        remote.close().await.unwrap();
    }

    #[tokio::test]
    async fn reconnect_04_delayed_cleanup_cannot_remove_republished_session() {
        timeout(Duration::from_secs(45), async {
            let installation = Uuid::from_u128(0x11111111111141118111111111111111);
            let tenant = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
            let factory =
                AuthenticatedSessionFactory::new(installation, tenant, "agent-reconnect-04");
            let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();

            let (gate_1, mut outcome_1, mut cleanup_tasks_1) = cleanup_test_gate();
            *registry.cleanup_test_gate.lock().unwrap() = Some(gate_1.clone());
            let (authorized_1, _agent_1, mut gateway_observer_1, mut agent_observer_1, proxy_1) =
                factory.connect("wss://localhost/reconnect-04-a1").await;
            let handle_1 = registry.publish(authorized_1).await.unwrap();
            let original_handle_1 = handle_1.clone();
            let cleanup_task_1 = timeout(Duration::from_secs(3), cleanup_tasks_1.recv())
                .await
                .expect("A1 cleanup task handle was not recorded")
                .expect("A1 cleanup task was not spawned");
            assert_eq!(handle_1.certificate_fingerprint(), factory.fingerprint);

            proxy_1.abort_and_wait().await;
            timeout(Duration::from_secs(3), gateway_observer_1.wait_terminated())
                .await
                .expect("A1 Gateway Yamux driver did not terminate");
            timeout(Duration::from_secs(3), agent_observer_1.wait_terminated())
                .await
                .expect("A1 Agent Yamux driver did not terminate");
            timeout(Duration::from_secs(3), gate_1.reached.wait())
                .await
                .expect("A1 automatic cleanup did not reach the suspension gate");

            assert!(registry.remove(&original_handle_1).await);
            assert!(registry.lookup(installation).await.is_none());
            *registry.cleanup_test_gate.lock().unwrap() = None;
            let (authorized_2, mut agent_2, mut gateway_observer_2, mut agent_observer_2, proxy_2) =
                factory.connect("wss://localhost/reconnect-04-a2").await;
            let handle_2 = registry.publish(authorized_2).await.unwrap();
            assert_eq!(handle_2.certificate_fingerprint(), factory.fingerprint);

            gate_1.release.wait().await;
            timeout(Duration::from_secs(3), cleanup_task_1)
                .await
                .expect("A1 automatic cleanup task did not finish")
                .expect("A1 automatic cleanup task panicked");
            let outcome = timeout(Duration::from_secs(3), outcome_1.recv())
                .await
                .expect("A1 automatic cleanup task did not complete")
                .expect("A1 automatic cleanup task did not report its outcome");
            assert_eq!(outcome, CleanupTestOutcome::EntryWeakUnavailable);
            assert!(matches!(
                original_handle_1.open_stream().await,
                Err(ActiveTunnelRegistryError::TunnelUnavailable)
            ));
            let current_2 = registry.lookup(installation).await.unwrap();
            assert_eq!(current_2.certificate_fingerprint(), factory.fingerprint);
            exchange_exact_payload(
                &current_2,
                &mut agent_2,
                b"reconnect-04-a2-request\0\x80\xff",
                b"reconnect-04-a2-reply\0\x81\xfe",
            )
            .await;
            assert!(registry.remove(&handle_2).await);
            proxy_2.abort_and_wait().await;
            timeout(Duration::from_secs(3), gateway_observer_2.wait_terminated())
                .await
                .expect("A2 Gateway Yamux driver did not terminate");
            timeout(Duration::from_secs(3), agent_observer_2.wait_terminated())
                .await
                .expect("A2 Agent Yamux driver did not terminate");

            let (gate_3, mut outcome_3, mut cleanup_tasks_3) = cleanup_test_gate();
            *registry.cleanup_test_gate.lock().unwrap() = Some(gate_3.clone());
            let (authorized_3, _agent_3, mut gateway_observer_3, mut agent_observer_3, proxy_3) =
                factory.connect("wss://localhost/reconnect-04-a3").await;
            let handle_3 = registry.publish(authorized_3).await.unwrap();
            let retained_state_3 = handle_3.state.upgrade().unwrap();
            let cleanup_task_3 = timeout(Duration::from_secs(3), cleanup_tasks_3.recv())
                .await
                .expect("A3 cleanup task handle was not recorded")
                .expect("A3 cleanup task was not spawned");
            proxy_3.abort_and_wait().await;
            timeout(Duration::from_secs(3), gateway_observer_3.wait_terminated())
                .await
                .expect("A3 Gateway Yamux driver did not terminate");
            timeout(Duration::from_secs(3), agent_observer_3.wait_terminated())
                .await
                .expect("A3 Agent Yamux driver did not terminate");
            timeout(Duration::from_secs(3), gate_3.reached.wait())
                .await
                .expect("A3 automatic cleanup did not reach the suspension gate");

            assert!(registry.remove(&handle_3).await);
            *registry.cleanup_test_gate.lock().unwrap() = None;
            let (authorized_4, mut agent_4, mut gateway_observer_4, mut agent_observer_4, proxy_4) =
                factory.connect("wss://localhost/reconnect-04-a4").await;
            let handle_4 = registry.publish(authorized_4).await.unwrap();
            assert_eq!(handle_4.certificate_fingerprint(), factory.fingerprint);

            gate_3.release.wait().await;
            timeout(Duration::from_secs(3), cleanup_task_3)
                .await
                .expect("A3 automatic cleanup task did not finish")
                .expect("A3 automatic cleanup task panicked");
            let outcome = timeout(Duration::from_secs(3), outcome_3.recv())
                .await
                .expect("A3 automatic cleanup task did not complete")
                .expect("A3 automatic cleanup task did not report its outcome");
            assert_eq!(outcome, CleanupTestOutcome::EntryIdentityMismatch);
            assert!(matches!(
                handle_3.open_stream().await,
                Err(ActiveTunnelRegistryError::TunnelInactive)
            ));
            let current_4 = registry.lookup(installation).await.unwrap();
            assert_eq!(current_4.certificate_fingerprint(), factory.fingerprint);
            exchange_exact_payload(
                &current_4,
                &mut agent_4,
                b"reconnect-04-a4-request\0\x82\xfd",
                b"reconnect-04-a4-reply\0\x83\xfc",
            )
            .await;
            drop(retained_state_3);
            assert!(registry.remove(&handle_4).await);
            proxy_4.abort_and_wait().await;
            timeout(Duration::from_secs(3), gateway_observer_4.wait_terminated())
                .await
                .expect("A4 Gateway Yamux driver did not terminate");
            timeout(Duration::from_secs(3), agent_observer_4.wait_terminated())
                .await
                .expect("A4 Agent Yamux driver did not terminate");
        })
        .await
        .expect("RECONNECT-04 delayed-cleanup fencing acceptance timed out");
    }

    async fn authenticated_pair(
        installation: Uuid,
        tenant: Uuid,
        agent_name: &str,
        registration_path: &str,
    ) -> (
        AuthorizedGatewayYamuxSession,
        crate::yamux_session::YamuxSession,
        crate::yamux_session::YamuxSessionObserver,
        crate::yamux_session::YamuxSessionObserver,
    ) {
        let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
        ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        ca_params.key_usages = vec![
            KeyUsagePurpose::DigitalSignature,
            KeyUsagePurpose::KeyCertSign,
        ];
        let ca_key = KeyPair::generate().unwrap();
        let ca = ca_params.self_signed(&ca_key).unwrap();
        let issuer = Issuer::new(ca_params, ca_key);
        let mut gateway_params = CertificateParams::new(vec!["localhost".into()]).unwrap();
        gateway_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        gateway_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ServerAuth);
        let gateway_key = KeyPair::generate().unwrap();
        let gateway_cert = gateway_params.signed_by(&gateway_key, &issuer).unwrap();
        let mut agent_params = CertificateParams::new(vec![agent_name.into()]).unwrap();
        agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        agent_params
            .extended_key_usages
            .push(ExtendedKeyUsagePurpose::ClientAuth);
        let agent_key = KeyPair::generate().unwrap();
        let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
        let fingerprint = crate::certificate_identity::CertificateFingerprint::from_der(
            agent_cert.der().as_ref(),
        );
        let ca_der: CertificateDer<'static> = ca.der().clone();
        let authorization = crate::installation_registry::InstallationRegistry::new(vec![
            crate::installation_registry::InstallationRegistryEntryConfig::new(
                installation.to_string(),
                vec![tenant.to_string()],
                true,
                vec![fingerprint.to_hex()],
            ),
        ])
        .unwrap();
        let acceptor = crate::tls::AgentMtlsAcceptor::new(
            vec![gateway_cert.der().clone(), ca_der.clone()],
            gateway_key.into(),
            crate::tls::trusted_roots([ca_der.clone()]).unwrap(),
        )
        .unwrap();
        let connector = tokio_rustls::TlsConnector::from(
            crate::tls::agent_client_config(
                crate::tls::trusted_roots([ca_der]).unwrap(),
                vec![agent_cert.der().clone()],
                agent_key.into(),
            )
            .unwrap(),
        );
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let gateway_task = tokio::spawn(async move {
            let (tcp, _) = listener.accept().await.unwrap();
            crate::authenticated_registration::register_gateway_connection(
                tcp,
                &acceptor,
                &authorization,
            )
            .await
            .unwrap()
            .into_authorized_yamux_session()
        });
        let agent_ws = crate::authenticated_registration::register_agent_connection(
            tokio::net::TcpStream::connect(addr).await.unwrap(),
            &connector,
            "localhost",
            registration_path,
            installation,
        )
        .await
        .unwrap();
        let gateway = gateway_task.await.unwrap();
        let gateway_observer = gateway.observer();
        let agent = crate::yamux_session::YamuxSession::new(
            crate::ws_stream::WsByteStream::new(
                agent_ws,
                crate::ws_stream::DEFAULT_BUFFER_CAPACITY,
            ),
            Mode::Client,
        );
        let agent_observer = agent.observer();
        (gateway, agent, gateway_observer, agent_observer)
    }

    #[tokio::test]
    async fn registry_http_route_returns_504_when_authenticated_session_lock_is_held() {
        use bytes::Bytes;
        use http::{Request, StatusCode};
        use http_body_util::{BodyExt, Full};
        use hyper_util::rt::TokioIo;
        use std::sync::Arc;

        timeout(Duration::from_secs(12), async {
            let installation = Uuid::from_u128(0x11111111111141118111111111111111);
            let tenant = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
            let (authorized, agent, mut gateway_observer, mut agent_observer) = authenticated_pair(
                installation,
                tenant,
                "agent-http-timeout",
                "wss://localhost/http-timeout",
            )
            .await;
            let registry = Arc::new(ActiveTunnelRegistry::with_capacity(1).unwrap());
            let handle = registry.publish(authorized).await.unwrap();
            let state = handle.state.upgrade().unwrap();
            let held_session = state.session.lock().await;

            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let address = listener.local_addr().unwrap();
            let gateway = crate::http_gateway::HttpGateway::new("fixed-upstream.invalid").unwrap();
            let gateway_registry = registry.clone();
            let gateway_task = tokio::spawn(async move {
                gateway
                    .serve_with_registry(listener, gateway_registry)
                    .await
                    .unwrap()
            });
            let socket = tokio::net::TcpStream::connect(address).await.unwrap();
            let (mut sender, connection) =
                hyper::client::conn::http1::handshake(TokioIo::new(socket))
                    .await
                    .unwrap();
            let driver = tokio::spawn(connection);
            let request = Request::builder()
                .uri("/timeout")
                .header(
                    crate::http_gateway::PROTOTYPE_INSTALLATION_SELECTOR_HEADER,
                    installation.hyphenated().to_string(),
                )
                .body(Full::new(Bytes::new()))
                .unwrap();
            let response = timeout(Duration::from_secs(7), sender.send_request(request))
                .await
                .expect("HTTP stream-open timeout response did not arrive")
                .unwrap();
            assert_eq!(response.status(), StatusCode::GATEWAY_TIMEOUT);
            let body = response.into_body().collect().await.unwrap().to_bytes();
            assert_eq!(body, "installation stream open timed out\n");
            assert!(!String::from_utf8_lossy(&body).contains("fixed-upstream.invalid"));

            drop(held_session);
            assert!(registry.remove(&handle).await);
            drop(state);
            drop(agent);
            timeout(Duration::from_secs(2), gateway_observer.wait_terminated())
                .await
                .expect("Gateway Yamux driver did not terminate");
            timeout(Duration::from_secs(2), agent_observer.wait_terminated())
                .await
                .expect("Agent Yamux driver did not terminate");
            drop(sender);
            let _ = timeout(Duration::from_secs(2), driver).await;
            gateway_task.abort();
            let _ = gateway_task.await;
        })
        .await
        .expect("registry HTTP timeout acceptance scenario timed out");
    }

    #[tokio::test]
    async fn registry_http_admission_is_globally_bounded_and_cancellation_safe() {
        use crate::forwarding::TcpForwarder;
        use crate::http_gateway::{
            AdmissionTestProbe, HttpGateway, MAX_HTTP_CLIENT_CONNECTIONS, MAX_PENDING_HTTP_STREAMS,
            PROTOTYPE_INSTALLATION_SELECTOR_HEADER,
        };
        use bytes::Bytes;
        use http::{Request, Response, StatusCode};
        use http_body_util::{BodyExt, Full};
        use hyper::{body::Incoming, service::service_fn};
        use hyper_util::rt::TokioIo;
        use std::{convert::Infallible, sync::Arc};
        use tokio::{net::TcpStream, sync::mpsc, task::JoinHandle};

        async fn start_request(
            address: std::net::SocketAddr,
            installation: Option<String>,
        ) -> (
            JoinHandle<Result<Response<Incoming>, hyper::Error>>,
            JoinHandle<Result<(), hyper::Error>>,
        ) {
            let socket = TcpStream::connect(address).await.unwrap();
            let (mut sender, connection) =
                hyper::client::conn::http1::handshake(TokioIo::new(socket))
                    .await
                    .unwrap();
            let driver = tokio::spawn(connection);
            let mut builder = Request::builder().uri("/admission");
            if let Some(installation) = installation {
                builder = builder.header(PROTOTYPE_INSTALLATION_SELECTOR_HEADER, installation);
            }
            let request = builder.body(Full::new(Bytes::new())).unwrap();
            (
                tokio::spawn(async move { sender.send_request(request).await }),
                driver,
            )
        }

        timeout(Duration::from_secs(30), async {
            let installation = Uuid::from_u128(0x11111111111141118111111111111111);
            let installation_b = Uuid::from_u128(0x22222222222242228222222222222222);
            let tenant = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
            let (authorized, agent, mut gateway_observer, mut agent_observer) = authenticated_pair(
                installation,
                tenant,
                "agent-http-admission",
                "wss://localhost/http-admission",
            )
            .await;
            let registry = Arc::new(ActiveTunnelRegistry::with_capacity(2).unwrap());
            let handle = registry.publish(authorized).await.unwrap();
            let state = handle.state.upgrade().unwrap();
            let session_guard = state.session.lock().await;

            let tenant_b = Uuid::from_u128(0xbbbbbbbbbbbb4bbb8bbbbbbbbbbbbbbb);
            let (authorized_b, agent_b, mut gateway_observer_b, mut agent_observer_b) =
                authenticated_pair(
                    installation_b,
                    tenant_b,
                    "agent-http-admission-b",
                    "wss://localhost/http-admission-b",
                )
                .await;
            let handle_b = registry.publish(authorized_b).await.unwrap();

            let upstream = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let upstream_address = upstream.local_addr().unwrap();
            let upstream_task = tokio::spawn(async move {
                loop {
                    let (socket, _) = upstream.accept().await.unwrap();
                    tokio::spawn(async move {
                        let service = service_fn(|request: Request<Incoming>| async move {
                            let _ = request.into_body().collect().await;
                            Ok::<_, Infallible>(Response::new(Full::new(Bytes::from_static(b"ok"))))
                        });
                        let _ = hyper::server::conn::http1::Builder::new()
                            .serve_connection(TokioIo::new(socket), service)
                            .await;
                    });
                }
            });
            let (events_tx, _events_rx) = mpsc::channel(64);
            let forwarder_task =
                tokio::spawn(TcpForwarder::new(upstream_address).serve(agent, events_tx));
            let (events_tx_b, _events_rx_b) = mpsc::channel(64);
            let forwarder_task_b =
                tokio::spawn(TcpForwarder::new(upstream_address).serve(agent_b, events_tx_b));

            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let address = listener.local_addr().unwrap();
            let gateway = HttpGateway::new("fixed-upstream.invalid").unwrap();
            let mut http_observer = gateway.task_observer();
            let (probe, mut admission_observer) = AdmissionTestProbe::new();
            let gateway_registry = registry.clone();
            let gateway_task = tokio::spawn(async move {
                gateway
                    .serve_with_registry_observed(listener, gateway_registry, probe)
                    .await
                    .unwrap()
            });
            let selector = installation.hyphenated().to_string();
            let selector_b = installation_b.hyphenated().to_string();

            // B is independently live before A occupies the listener's
            // global admission permits.
            let (b_request, b_driver) = start_request(address, Some(selector_b.clone())).await;
            let b_response = timeout(Duration::from_secs(3), b_request)
                .await
                .unwrap()
                .unwrap()
                .unwrap();
            assert_eq!(b_response.status(), StatusCode::OK);
            assert_eq!(
                b_response.into_body().collect().await.unwrap().to_bytes(),
                "ok"
            );
            timeout(Duration::from_secs(3), b_driver)
                .await
                .unwrap()
                .unwrap()
                .unwrap();

            let mut requests = Vec::with_capacity(MAX_HTTP_CLIENT_CONNECTIONS);

            // Holding the actual authorized session lock suspends each stream
            // open after its global HTTP admission permit has been acquired.
            for _ in 0..MAX_PENDING_HTTP_STREAMS {
                requests.push(start_request(address, Some(selector.clone())).await);
            }
            timeout(
                Duration::from_secs(3),
                admission_observer.wait_for(MAX_PENDING_HTTP_STREAMS, 0),
            )
            .await
            .expect("the 32 global admission permits were not all acquired");

            let extra = start_request(address, Some(selector_b.clone())).await;
            timeout(
                Duration::from_secs(3),
                admission_observer.wait_for(MAX_PENDING_HTTP_STREAMS, 1),
            )
            .await
            .expect("the excess request did not wait for admission");
            assert!(
                !extra.0.is_finished(),
                "excess request bypassed full admission"
            );

            // Selector validation occurs before semaphore acquisition, so a
            // malformed request can receive 400 even while all permits are held.
            let (malformed, malformed_driver) = start_request(address, None).await;
            let response = timeout(Duration::from_secs(3), malformed)
                .await
                .expect("malformed-selector response timed out")
                .unwrap()
                .unwrap();
            assert_eq!(response.status(), StatusCode::BAD_REQUEST);
            assert_eq!(
                response.into_body().collect().await.unwrap().to_bytes(),
                "installation selector required\n"
            );
            timeout(Duration::from_secs(3), malformed_driver)
                .await
                .unwrap()
                .unwrap()
                .unwrap();
            timeout(
                Duration::from_secs(3),
                http_observer.wait_for_gateway_connection_count(MAX_PENDING_HTTP_STREAMS + 1),
            )
            .await
            .expect("malformed request connection did not close after its 400 response");

            // Fill all remaining HTTP connection slots with FIFO semaphore
            // waiters; the observer proves the 32+32 operation bound directly.
            for _ in 1..MAX_PENDING_HTTP_STREAMS {
                requests.push(start_request(address, Some(selector.clone())).await);
            }
            timeout(
                Duration::from_secs(3),
                admission_observer.wait_for(MAX_PENDING_HTTP_STREAMS, MAX_PENDING_HTTP_STREAMS),
            )
            .await
            .expect("expected 32 acquired permits and 32 queued opens");
            let state_at_bound = timeout(
                Duration::from_secs(3),
                http_observer.wait_for_gateway_connections(MAX_HTTP_CLIENT_CONNECTIONS),
            )
            .await
            .expect("HTTP connection limit was not reached");
            assert_eq!(
                state_at_bound.gateway_connections,
                MAX_HTTP_CLIENT_CONNECTIONS
            );

            // Cancel the client while an admitted open is suspended on A's
            // session lock. Dropping that HTTP handler releases its RAII permit
            // for the oldest queued request.
            requests[0].0.abort();
            requests[0].1.abort();
            let _ = (&mut requests[0].0).await;
            let _ = (&mut requests[0].1).await;
            // The queued B request was also subject to A's global permits.
            // Cancellation released a permit and allowed B through while A's
            // per-entry lock remained held.
            let b_response = timeout(Duration::from_secs(7), extra.0)
                .await
                .expect("queued B request did not receive recovered admission")
                .unwrap()
                .unwrap();
            assert_eq!(b_response.status(), StatusCode::OK);
            assert_eq!(
                b_response.into_body().collect().await.unwrap().to_bytes(),
                "ok"
            );
            timeout(Duration::from_secs(3), extra.1)
                .await
                .unwrap()
                .unwrap()
                .unwrap();
            timeout(
                Duration::from_secs(3),
                admission_observer.wait_for(MAX_PENDING_HTTP_STREAMS, MAX_PENDING_HTTP_STREAMS - 2),
            )
            .await
            .expect("cancellation and B completion did not recover queued HTTP admission");

            drop(session_guard);
            for (index, (request, driver)) in requests.into_iter().enumerate() {
                if index == 0 {
                    continue;
                }
                let response = timeout(Duration::from_secs(10), request)
                    .await
                    .expect("admitted request did not complete after releasing the session lock")
                    .unwrap()
                    .unwrap();
                assert_eq!(response.status(), StatusCode::OK);
                assert_eq!(
                    response.into_body().collect().await.unwrap().to_bytes(),
                    "ok"
                );
                timeout(Duration::from_secs(3), driver)
                    .await
                    .expect("HTTP client driver did not terminate")
                    .unwrap()
                    .unwrap();
            }
            timeout(Duration::from_secs(3), admission_observer.wait_for(0, 0))
                .await
                .expect("admission permits or waiters leaked after completion");

            let (subsequent, subsequent_driver) = start_request(address, Some(selector)).await;
            let response = timeout(Duration::from_secs(5), subsequent)
                .await
                .expect("capacity was not recovered for a subsequent request")
                .unwrap()
                .unwrap();
            assert_eq!(response.status(), StatusCode::OK);
            assert_eq!(
                response.into_body().collect().await.unwrap().to_bytes(),
                "ok"
            );
            timeout(Duration::from_secs(3), subsequent_driver)
                .await
                .unwrap()
                .unwrap()
                .unwrap();

            let (b_subsequent, b_subsequent_driver) =
                start_request(address, Some(selector_b)).await;
            let response = timeout(Duration::from_secs(5), b_subsequent)
                .await
                .unwrap()
                .unwrap()
                .unwrap();
            assert_eq!(response.status(), StatusCode::OK);
            assert_eq!(
                response.into_body().collect().await.unwrap().to_bytes(),
                "ok"
            );
            timeout(Duration::from_secs(3), b_subsequent_driver)
                .await
                .unwrap()
                .unwrap()
                .unwrap();

            assert!(registry.remove(&handle).await);
            assert!(registry.remove(&handle_b).await);
            drop(state);
            timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
                .await
                .expect("Gateway Yamux driver did not terminate");
            timeout(Duration::from_secs(3), agent_observer.wait_terminated())
                .await
                .expect("Agent Yamux driver did not terminate");
            timeout(Duration::from_secs(3), gateway_observer_b.wait_terminated())
                .await
                .expect("B Gateway Yamux driver did not terminate");
            timeout(Duration::from_secs(3), agent_observer_b.wait_terminated())
                .await
                .expect("B Agent Yamux driver did not terminate");
            timeout(Duration::from_secs(3), forwarder_task)
                .await
                .expect("Agent forwarder did not terminate")
                .unwrap();
            timeout(Duration::from_secs(3), forwarder_task_b)
                .await
                .expect("B Agent forwarder did not terminate")
                .unwrap();
            upstream_task.abort();
            gateway_task.abort();
            let _ = gateway_task.await;
        })
        .await
        .expect("deterministic HTTP admission acceptance scenario timed out");
    }

    #[tokio::test]
    async fn entry_lock_wait_consumes_stream_open_timeout_budget() {
        let state = ActiveTunnelState {
            installation: None,
            fingerprint: None,
            invalidated: std::sync::atomic::AtomicBool::new(false),
            session: Mutex::new(None),
        };
        let guard = state.session.lock().await;
        let result = open_stream_with_timeout(&state, Duration::from_millis(20)).await;
        assert!(matches!(
            result,
            Err(ActiveTunnelRegistryError::StreamOpenTimeout)
        ));
        drop(guard);

        // The mutex was released by cancellation, so the next operation can
        // acquire it and observe the terminal inactive state immediately.
        assert!(matches!(
            open_stream_with_timeout(&state, Duration::from_secs(1)).await,
            Err(ActiveTunnelRegistryError::TunnelInactive)
        ));
    }

    #[tokio::test]
    async fn removal_does_not_wait_for_entry_lock_and_pending_open_is_rejected() {
        let id: InstallationId = "11111111-1111-4111-8111-111111111111".parse().unwrap();
        let state = Arc::new(ActiveTunnelState {
            installation: None,
            fingerprint: None,
            invalidated: std::sync::atomic::AtomicBool::new(false),
            session: Mutex::new(None),
        });
        let mut entries = HashMap::new();
        entries.insert(
            id,
            ActiveTunnelEntry {
                token: 1,
                state: state.clone(),
            },
        );
        let guard = state.session.lock().await;
        let (pending_tx, pending_rx) = tokio::sync::oneshot::channel();
        let mut pending = Box::pin(open_stream_with_timeout(&state, Duration::from_secs(5)));
        let mut pending_tx = Some(pending_tx);
        futures_util::future::poll_fn(|cx| {
            if let Poll::Pending = pending.as_mut().poll(cx) {
                if let Some(tx) = pending_tx.take() {
                    let _ = tx.send(());
                }
                Poll::Ready(())
            } else {
                panic!("open should wait on the deliberately held entry mutex")
            }
        })
        .await;
        pending_rx.await.unwrap();

        let removed = remove_matching_entry(&mut entries, id, &state)
            .expect("removal must complete while entry mutex remains occupied");
        assert!(entries.is_empty());
        assert!(state.invalidated.load(Ordering::Acquire));
        drop(removed);
        drop(guard);
        assert!(matches!(
            pending.await,
            Err(ActiveTunnelRegistryError::TunnelInactive)
        ));
        assert!(matches!(
            open_stream_with_timeout(&state, Duration::from_secs(1)).await,
            Err(ActiveTunnelRegistryError::TunnelInactive)
        ));
    }

    #[tokio::test]
    async fn open_waiting_for_entry_mutex_can_be_cancelled_without_poisoning_session() {
        timeout(Duration::from_secs(12), async {
            let installation = Uuid::from_u128(0x11111111111141118111111111111111);
            let tenant = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
            let mut ca_params = CertificateParams::new(Vec::<String>::new()).unwrap();
            ca_params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
            ca_params.key_usages = vec![
                KeyUsagePurpose::DigitalSignature,
                KeyUsagePurpose::KeyCertSign,
            ];
            let ca_key = KeyPair::generate().unwrap();
            let ca = ca_params.self_signed(&ca_key).unwrap();
            let issuer = Issuer::new(ca_params, ca_key);
            let mut gateway_params = CertificateParams::new(vec!["localhost".into()]).unwrap();
            gateway_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            gateway_params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ServerAuth);
            let gateway_key = KeyPair::generate().unwrap();
            let gateway_cert = gateway_params.signed_by(&gateway_key, &issuer).unwrap();
            let mut agent_params = CertificateParams::new(vec!["agent-11b".into()]).unwrap();
            agent_params.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            agent_params
                .extended_key_usages
                .push(ExtendedKeyUsagePurpose::ClientAuth);
            let agent_key = KeyPair::generate().unwrap();
            let agent_cert = agent_params.signed_by(&agent_key, &issuer).unwrap();
            let fingerprint = crate::certificate_identity::CertificateFingerprint::from_der(
                agent_cert.der().as_ref(),
            );
            let ca_der: CertificateDer<'static> = ca.der().clone();
            let authorization = crate::installation_registry::InstallationRegistry::new(vec![
                crate::installation_registry::InstallationRegistryEntryConfig::new(
                    installation.to_string(),
                    vec![tenant.to_string()],
                    true,
                    vec![fingerprint.to_hex()],
                ),
            ])
            .unwrap();
            let acceptor = crate::tls::AgentMtlsAcceptor::new(
                vec![gateway_cert.der().clone(), ca_der.clone()],
                gateway_key.into(),
                crate::tls::trusted_roots([ca_der.clone()]).unwrap(),
            )
            .unwrap();
            let connector = tokio_rustls::TlsConnector::from(
                crate::tls::agent_client_config(
                    crate::tls::trusted_roots([ca_der]).unwrap(),
                    vec![agent_cert.der().clone()],
                    agent_key.into(),
                )
                .unwrap(),
            );
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let addr = listener.local_addr().unwrap();
            let gateway_task = tokio::spawn(async move {
                let (tcp, _) = listener.accept().await.unwrap();
                crate::authenticated_registration::register_gateway_connection(
                    tcp,
                    &acceptor,
                    &authorization,
                )
                .await
                .unwrap()
                .into_authorized_yamux_session()
            });
            let agent_ws = crate::authenticated_registration::register_agent_connection(
                tokio::net::TcpStream::connect(addr).await.unwrap(),
                &connector,
                "localhost",
                "wss://localhost/11b",
                installation,
            )
            .await
            .unwrap();
            let gateway = gateway_task.await.unwrap();
            let mut gateway_observer = gateway.observer();
            let mut agent = crate::yamux_session::YamuxSession::new(
                crate::ws_stream::WsByteStream::new(
                    agent_ws,
                    crate::ws_stream::DEFAULT_BUFFER_CAPACITY,
                ),
                Mode::Client,
            );
            let mut agent_observer = agent.observer();
            let registry = ActiveTunnelRegistry::new();
            let handle = registry.publish(gateway).await.unwrap();
            let state = handle.state.upgrade().unwrap();
            let entry_guard = state.session.lock().await;

            let mut pending_open = Box::pin(handle.open_stream());
            let pending = poll_fn(|cx| match pending_open.as_mut().poll(cx) {
                Poll::Pending => Poll::Ready(true),
                Poll::Ready(_) => Poll::Ready(false),
            })
            .await;
            assert!(pending, "open did not suspend while entry mutex was held");
            drop(pending_open);
            drop(entry_guard);
            drop(state);

            assert!(registry.lookup(installation).await.is_some());
            let mut local = handle.open_stream().await.unwrap();
            local.write_all(b"after-entry-cancel\0\xf1").await.unwrap();
            let mut remote = timeout(Duration::from_secs(3), agent.accept_stream())
                .await
                .unwrap()
                .unwrap();
            let payload = b"after-entry-cancel\0\xf1";
            let mut received = vec![0; payload.len()];
            remote.read_exact(&mut received).await.unwrap();
            assert_eq!(received, payload);
            let reply = b"entry-lock-recovered\0\xe2";
            remote.write_all(reply).await.unwrap();
            let mut returned = vec![0; reply.len()];
            local.read_exact(&mut returned).await.unwrap();
            assert_eq!(returned, reply);
            local.close().await.unwrap();
            remote.close().await.unwrap();
            drop((local, remote));
            assert!(registry.remove(&handle).await);
            timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
                .await
                .unwrap();
            timeout(Duration::from_secs(3), agent_observer.wait_terminated())
                .await
                .unwrap();
        })
        .await
        .expect("ACTIVE-TUNNEL-11B timed out");
    }

    #[tokio::test]
    async fn publish_waiting_for_global_mutex_can_be_cancelled_without_consuming_capacity() {
        timeout(Duration::from_secs(20), async {
            let installation = Uuid::from_u128(0x11111111111141118111111111111111);
            let tenant = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
            let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();
            let (
                cancelled_gateway,
                cancelled_agent,
                mut cancelled_gateway_observer,
                mut cancelled_agent_observer,
            ) = authenticated_pair(installation, tenant, "agent-11a", "wss://localhost/11a").await;
            let map_guard = registry.entries.lock().await;
            let mut pending_publish = Box::pin(registry.publish(cancelled_gateway));
            let suspended = poll_fn(|cx| match pending_publish.as_mut().poll(cx) {
                Poll::Pending => Poll::Ready(true),
                Poll::Ready(_) => Poll::Ready(false),
            })
            .await;
            assert!(
                suspended,
                "publish did not suspend on the held global registry mutex"
            );
            drop(pending_publish);
            drop(map_guard);

            assert!(registry.lookup(installation).await.is_none());
            timeout(
                Duration::from_secs(3),
                cancelled_gateway_observer.wait_terminated(),
            )
            .await
            .expect("cancelled Gateway Yamux driver did not terminate");
            timeout(
                Duration::from_secs(3),
                cancelled_agent_observer.wait_terminated(),
            )
            .await
            .expect("cancelled Agent Yamux driver did not terminate");
            drop(cancelled_agent);

            let (gateway, mut agent, mut gateway_observer, mut agent_observer) =
                authenticated_pair(installation, tenant, "agent-11a", "wss://localhost/11a").await;
            let handle = registry.publish(gateway).await.unwrap();
            assert!(registry.lookup(installation).await.is_some());

            let mut local = handle.open_stream().await.unwrap();
            let payload = b"publish-capacity-recovered\0\xf1\x00";
            local.write_all(payload).await.unwrap();
            let mut remote = timeout(Duration::from_secs(3), agent.accept_stream())
                .await
                .unwrap()
                .unwrap();
            let mut received = vec![0; payload.len()];
            remote.read_exact(&mut received).await.unwrap();
            assert_eq!(received, payload);
            let reply = b"publish-reply\0\xe2\x00";
            remote.write_all(reply).await.unwrap();
            let mut returned = vec![0; reply.len()];
            local.read_exact(&mut returned).await.unwrap();
            assert_eq!(returned, reply);
            local.close().await.unwrap();
            remote.close().await.unwrap();
            drop((local, remote));
            assert!(registry.remove(&handle).await);
            timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
                .await
                .expect("published Gateway Yamux driver did not terminate after removal");
            timeout(Duration::from_secs(3), agent_observer.wait_terminated())
                .await
                .expect("published Agent Yamux driver did not terminate after removal");
        })
        .await
        .expect("ACTIVE-TUNNEL-11A timed out");
    }

    #[tokio::test]
    async fn remove_waiting_for_global_mutex_can_be_cancelled_without_invalidating_entry() {
        timeout(Duration::from_secs(20), async {
            let installation = Uuid::from_u128(0x11111111111141118111111111111111);
            let tenant = Uuid::from_u128(0xaaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa);
            let registry = ActiveTunnelRegistry::with_capacity(1).unwrap();
            let (gateway, mut agent, mut gateway_observer, mut agent_observer) =
                authenticated_pair(installation, tenant, "agent-11d", "wss://localhost/11d").await;
            let handle = registry.publish(gateway).await.unwrap();

            let map_guard = registry.entries.lock().await;
            let mut pending_remove = Box::pin(registry.remove(&handle));
            let suspended = poll_fn(|cx| match pending_remove.as_mut().poll(cx) {
                Poll::Pending => Poll::Ready(true),
                Poll::Ready(_) => Poll::Ready(false),
            })
            .await;
            assert!(
                suspended,
                "remove did not suspend on the held global registry mutex"
            );
            drop(pending_remove);
            drop(map_guard);

            assert!(registry.lookup(installation).await.is_some());
            let mut local = handle.open_stream().await.unwrap();
            let payload = b"remove-cancelled\0\xf1\x00";
            local.write_all(payload).await.unwrap();
            let mut remote = timeout(Duration::from_secs(3), agent.accept_stream())
                .await
                .unwrap()
                .unwrap();
            let mut received = vec![0; payload.len()];
            remote.read_exact(&mut received).await.unwrap();
            assert_eq!(received, payload);
            let reply = b"remove-still-live\0\xe2\x00";
            remote.write_all(reply).await.unwrap();
            let mut returned = vec![0; reply.len()];
            local.read_exact(&mut returned).await.unwrap();
            assert_eq!(returned, reply);
            local.close().await.unwrap();
            remote.close().await.unwrap();
            drop((local, remote));

            assert!(registry.remove(&handle).await);
            assert!(registry.lookup(installation).await.is_none());
            assert!(matches!(
                handle.open_stream().await,
                Err(ActiveTunnelRegistryError::TunnelUnavailable)
            ));
            timeout(Duration::from_secs(3), gateway_observer.wait_terminated())
                .await
                .expect("Gateway Yamux driver did not terminate after removal");
            timeout(Duration::from_secs(3), agent_observer.wait_terminated())
                .await
                .expect("Agent Yamux driver did not terminate after removal");
            drop(agent);
        })
        .await
        .expect("ACTIVE-TUNNEL-11D timed out");
    }
}
