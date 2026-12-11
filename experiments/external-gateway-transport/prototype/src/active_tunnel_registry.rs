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
    entries: Mutex<HashMap<InstallationId, ActiveTunnelEntry>>,
    next_entry_token: AtomicU64,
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
            entries: Mutex::new(HashMap::with_capacity(capacity)),
            next_entry_token: AtomicU64::new(1),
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
        let state = Arc::new(ActiveTunnelState::new(session));
        let handle = ActiveTunnelHandle {
            state: Arc::downgrade(&state),
            installation,
            fingerprint,
        };
        entries.insert(installation_id, ActiveTunnelEntry { token, state });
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
    use std::{future::Future, task::Poll, time::Duration};
    use tokio::{net::TcpListener, time::timeout};
    use uuid::Uuid;
    use yamux::Mode;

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
