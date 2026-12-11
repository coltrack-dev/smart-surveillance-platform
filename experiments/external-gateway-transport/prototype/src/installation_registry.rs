//! Immutable, bounded local registry for certificate-to-installation authorization.
//!
//! The prototype registry accepts canonical UUIDs and lowercase SHA-256
//! certificate fingerprints. Its 1,024-installation ceiling is a provisional
//! hard bound; a deployment may choose a smaller capacity at construction.

use crate::certificate_identity::{AuthenticatedAgentIdentity, CertificateFingerprint};
use std::{
    collections::{HashMap, HashSet},
    fmt,
    str::FromStr,
    sync::Arc,
};
use uuid::Uuid;

pub const MAX_INSTALLATION_REGISTRY_CAPACITY: usize = 1_024;
/// Bound the per-installation authorization data retained and validated at startup.
pub const MAX_TENANTS_PER_INSTALLATION: usize = 64;
pub const MAX_AUTHORIZED_FINGERPRINTS_PER_INSTALLATION: usize = 64;

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub struct InstallationId(Uuid);

impl InstallationId {
    pub fn as_uuid(&self) -> Uuid {
        self.0
    }
}

impl FromStr for InstallationId {
    type Err = RegistryBuildError;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        parse_canonical_uuid(value)
            .map(Self)
            .ok_or(RegistryBuildError::InvalidInstallationId)
    }
}

impl fmt::Display for InstallationId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.fmt(f)
    }
}

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub struct TenantId(Uuid);

impl TenantId {
    pub fn as_uuid(&self) -> Uuid {
        self.0
    }
}

impl FromStr for TenantId {
    type Err = RegistryBuildError;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        parse_canonical_uuid(value)
            .map(Self)
            .ok_or(RegistryBuildError::InvalidTenantId)
    }
}

impl fmt::Display for TenantId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.fmt(f)
    }
}

/// Untrusted, locally supplied representation parsed atomically at startup.
#[derive(Clone, Debug)]
pub struct InstallationRegistryEntryConfig {
    pub installation_id: String,
    /// The approved architecture permits an installation to own multiple
    /// tenants. Each remains ownership metadata, not end-user authorization.
    pub tenant_ids: Vec<String>,
    pub enabled: bool,
    pub authorized_fingerprints: Vec<String>,
}

impl InstallationRegistryEntryConfig {
    pub fn new(
        installation_id: impl Into<String>,
        tenant_ids: Vec<String>,
        enabled: bool,
        authorized_fingerprints: Vec<String>,
    ) -> Self {
        Self {
            installation_id: installation_id.into(),
            tenant_ids,
            enabled,
            authorized_fingerprints,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RegistryBuildError {
    InvalidCapacity,
    CapacityExceeded,
    InvalidInstallationId,
    InvalidTenantId,
    EmptyTenantSet,
    TooManyTenantIds,
    DuplicateInstallationId,
    DuplicateTenantId,
    EmptyFingerprintSet,
    TooManyAuthorizedFingerprints,
    InvalidFingerprint,
    DuplicateFingerprint,
}

impl fmt::Display for RegistryBuildError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "invalid installation registry configuration: {self:?}")
    }
}

impl std::error::Error for RegistryBuildError {}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum AuthorizationError {
    /// Deliberately covers both unknown identities and disabled installations.
    /// No installation or tenant details are exposed to the caller.
    AgentNotAuthorized,
}

impl fmt::Display for AuthorizationError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Agent is not authorized")
    }
}

impl std::error::Error for AuthorizationError {}

#[derive(Debug)]
struct InstallationRecord {
    installation_id: InstallationId,
    tenant_ids: Arc<[TenantId]>,
    enabled: bool,
}

/// An authorization result can only be created by successful registry lookup.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct AuthorizedInstallationContext {
    installation_id: InstallationId,
    tenant_ids: Arc<[TenantId]>,
}

impl AuthorizedInstallationContext {
    pub fn installation_id(&self) -> InstallationId {
        self.installation_id
    }

    pub fn tenant_ids(&self) -> &[TenantId] {
        &self.tenant_ids
    }
}

/// Immutable registry constructed only after every entry passes validation.
#[derive(Debug)]
pub struct InstallationRegistry {
    capacity: usize,
    installations: HashMap<InstallationId, InstallationRecord>,
    fingerprints: HashMap<CertificateFingerprint, InstallationId>,
}

impl InstallationRegistry {
    pub fn new(entries: Vec<InstallationRegistryEntryConfig>) -> Result<Self, RegistryBuildError> {
        Self::with_capacity(entries, MAX_INSTALLATION_REGISTRY_CAPACITY)
    }

    /// `capacity` may reduce the fixed provisional ceiling for a deployment or
    /// deterministic testing, but may not raise it.
    pub fn with_capacity(
        entries: Vec<InstallationRegistryEntryConfig>,
        capacity: usize,
    ) -> Result<Self, RegistryBuildError> {
        if capacity == 0 || capacity > MAX_INSTALLATION_REGISTRY_CAPACITY {
            return Err(RegistryBuildError::InvalidCapacity);
        }
        if entries.len() > capacity {
            return Err(RegistryBuildError::CapacityExceeded);
        }

        // Build into local maps and publish only after complete validation.
        let mut installations = HashMap::with_capacity(entries.len());
        let mut fingerprints = HashMap::new();
        for entry in entries {
            let installation_id = entry
                .installation_id
                .parse::<InstallationId>()
                .map_err(|_| RegistryBuildError::InvalidInstallationId)?;
            if installations.contains_key(&installation_id) {
                return Err(RegistryBuildError::DuplicateInstallationId);
            }

            if entry.tenant_ids.is_empty() {
                return Err(RegistryBuildError::EmptyTenantSet);
            }
            if entry.tenant_ids.len() > MAX_TENANTS_PER_INSTALLATION {
                return Err(RegistryBuildError::TooManyTenantIds);
            }
            let mut tenant_ids = Vec::with_capacity(entry.tenant_ids.len());
            let mut unique_tenants = HashSet::with_capacity(entry.tenant_ids.len());
            for tenant in entry.tenant_ids {
                let tenant_id = tenant
                    .parse::<TenantId>()
                    .map_err(|_| RegistryBuildError::InvalidTenantId)?;
                if !unique_tenants.insert(tenant_id) {
                    return Err(RegistryBuildError::DuplicateTenantId);
                }
                tenant_ids.push(tenant_id);
            }

            if entry.authorized_fingerprints.is_empty() {
                return Err(RegistryBuildError::EmptyFingerprintSet);
            }
            if entry.authorized_fingerprints.len() > MAX_AUTHORIZED_FINGERPRINTS_PER_INSTALLATION {
                return Err(RegistryBuildError::TooManyAuthorizedFingerprints);
            }
            let mut parsed_fingerprints = Vec::with_capacity(entry.authorized_fingerprints.len());
            for configured in entry.authorized_fingerprints {
                let fingerprint = configured
                    .parse::<CertificateFingerprint>()
                    .map_err(|_| RegistryBuildError::InvalidFingerprint)?;
                if fingerprints.contains_key(&fingerprint)
                    || parsed_fingerprints.contains(&fingerprint)
                {
                    return Err(RegistryBuildError::DuplicateFingerprint);
                }
                parsed_fingerprints.push(fingerprint);
            }

            for fingerprint in parsed_fingerprints {
                fingerprints.insert(fingerprint, installation_id);
            }
            installations.insert(
                installation_id,
                InstallationRecord {
                    installation_id,
                    tenant_ids: tenant_ids.into(),
                    enabled: entry.enabled,
                },
            );
        }

        Ok(Self {
            capacity,
            installations,
            fingerprints,
        })
    }

    pub fn capacity(&self) -> usize {
        self.capacity
    }

    pub fn len(&self) -> usize {
        self.installations.len()
    }

    pub fn is_empty(&self) -> bool {
        self.installations.is_empty()
    }

    /// Reports membership only; raw fingerprints do not produce authorization.
    pub fn contains_fingerprint(&self, fingerprint: &CertificateFingerprint) -> bool {
        self.fingerprints.contains_key(fingerprint)
    }

    pub fn authorize(
        &self,
        identity: &AuthenticatedAgentIdentity,
    ) -> Result<AuthorizedInstallationContext, AuthorizationError> {
        let installation_id = self
            .fingerprints
            .get(&identity.fingerprint())
            .ok_or(AuthorizationError::AgentNotAuthorized)?;
        let record = self
            .installations
            .get(installation_id)
            .filter(|record| record.enabled)
            .ok_or(AuthorizationError::AgentNotAuthorized)?;
        Ok(AuthorizedInstallationContext {
            installation_id: record.installation_id,
            tenant_ids: Arc::clone(&record.tenant_ids),
        })
    }
}

fn parse_canonical_uuid(value: &str) -> Option<Uuid> {
    let parsed = Uuid::parse_str(value).ok()?;
    (parsed.to_string() == value).then_some(parsed)
}

#[cfg(test)]
mod tests {
    use super::*;

    const INSTALLATION_A: &str = "11111111-1111-4111-8111-111111111111";
    const INSTALLATION_B: &str = "22222222-2222-4222-8222-222222222222";
    const TENANT_A: &str = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    const TENANT_B: &str = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

    fn fingerprint(byte: u8) -> String {
        CertificateFingerprint::from_der(&[byte]).to_hex()
    }

    fn entry(
        installation_id: &str,
        tenants: &[&str],
        enabled: bool,
        fingerprints: &[String],
    ) -> InstallationRegistryEntryConfig {
        InstallationRegistryEntryConfig::new(
            installation_id,
            tenants.iter().map(|id| (*id).to_owned()).collect(),
            enabled,
            fingerprints.to_vec(),
        )
    }

    #[test]
    fn accepts_rotation_overlap_for_one_installation() {
        let first = fingerprint(1);
        let second = fingerprint(2);
        let registry = InstallationRegistry::new(vec![entry(
            INSTALLATION_A,
            &[TENANT_A],
            true,
            &[first.clone(), second.clone()],
        )])
        .unwrap();
        assert!(registry.contains_fingerprint(&first.parse().unwrap()));
        assert!(registry.contains_fingerprint(&second.parse().unwrap()));
    }

    #[test]
    fn rejects_duplicate_installations_and_fingerprint_ownership() {
        let one = fingerprint(1);
        assert_eq!(
            InstallationRegistry::new(vec![
                entry(
                    INSTALLATION_A,
                    &[TENANT_A],
                    true,
                    std::slice::from_ref(&one)
                ),
                entry(INSTALLATION_A, &[TENANT_B], true, &[fingerprint(2)]),
            ])
            .unwrap_err(),
            RegistryBuildError::DuplicateInstallationId
        );
        assert_eq!(
            InstallationRegistry::new(vec![
                entry(
                    INSTALLATION_A,
                    &[TENANT_A],
                    true,
                    std::slice::from_ref(&one)
                ),
                entry(
                    INSTALLATION_B,
                    &[TENANT_B],
                    true,
                    std::slice::from_ref(&one)
                ),
            ])
            .unwrap_err(),
            RegistryBuildError::DuplicateFingerprint
        );
    }

    #[test]
    fn rejects_invalid_fields_duplicate_tenants_and_empty_sets() {
        for (config, expected) in [
            (
                entry("", &[TENANT_A], true, &[fingerprint(1)]),
                RegistryBuildError::InvalidInstallationId,
            ),
            (
                entry("installation-a", &[TENANT_A], true, &[fingerprint(1)]),
                RegistryBuildError::InvalidInstallationId,
            ),
            (
                entry(INSTALLATION_A, &[""], true, &[fingerprint(1)]),
                RegistryBuildError::InvalidTenantId,
            ),
            (
                entry(INSTALLATION_A, &[], true, &[fingerprint(1)]),
                RegistryBuildError::EmptyTenantSet,
            ),
            (
                entry(
                    INSTALLATION_A,
                    &[TENANT_A, TENANT_A],
                    true,
                    &[fingerprint(1)],
                ),
                RegistryBuildError::DuplicateTenantId,
            ),
            (
                entry(INSTALLATION_A, &[TENANT_A], true, &[]),
                RegistryBuildError::EmptyFingerprintSet,
            ),
            (
                entry(
                    INSTALLATION_A,
                    &[TENANT_A],
                    true,
                    &["bad-fingerprint".into()],
                ),
                RegistryBuildError::InvalidFingerprint,
            ),
        ] {
            assert_eq!(
                InstallationRegistry::new(vec![config]).unwrap_err(),
                expected
            );
        }
    }

    #[test]
    fn rejects_registry_capacity_overflow_and_invalid_capacity() {
        let entry_for = |index| {
            let installation = format!("00000000-0000-4000-8000-{index:012x}");
            entry(
                &installation,
                &[TENANT_A],
                true,
                &[fingerprint(index as u8)],
            )
        };
        assert_eq!(
            InstallationRegistry::with_capacity(vec![entry_for(1), entry_for(2)], 1).unwrap_err(),
            RegistryBuildError::CapacityExceeded
        );
        assert_eq!(
            InstallationRegistry::with_capacity(vec![], 0).unwrap_err(),
            RegistryBuildError::InvalidCapacity
        );
        assert_eq!(
            InstallationRegistry::with_capacity(vec![], MAX_INSTALLATION_REGISTRY_CAPACITY + 1)
                .unwrap_err(),
            RegistryBuildError::InvalidCapacity
        );
    }

    #[test]
    fn bounds_nested_tenant_and_fingerprint_collections() {
        let tenants = (0..=MAX_TENANTS_PER_INSTALLATION)
            .map(|index| format!("00000000-0000-4000-8000-{index:012x}"))
            .collect();
        let tenant_overflow = InstallationRegistryEntryConfig::new(
            INSTALLATION_A,
            tenants,
            true,
            vec![fingerprint(1)],
        );
        assert_eq!(
            InstallationRegistry::new(vec![tenant_overflow]).unwrap_err(),
            RegistryBuildError::TooManyTenantIds
        );

        let fingerprints = (0..=MAX_AUTHORIZED_FINGERPRINTS_PER_INSTALLATION)
            .map(|index| CertificateFingerprint::from_der(&(index as u64).to_be_bytes()).to_hex())
            .collect();
        let fingerprint_overflow = InstallationRegistryEntryConfig::new(
            INSTALLATION_A,
            vec![TENANT_A.into()],
            true,
            fingerprints,
        );
        assert_eq!(
            InstallationRegistry::new(vec![fingerprint_overflow]).unwrap_err(),
            RegistryBuildError::TooManyAuthorizedFingerprints
        );

        let boundary_tenants = (0..MAX_TENANTS_PER_INSTALLATION)
            .map(|index| format!("00000000-0000-4000-8000-{index:012x}"))
            .collect();
        let boundary_fingerprints = (0..MAX_AUTHORIZED_FINGERPRINTS_PER_INSTALLATION)
            .map(|index| CertificateFingerprint::from_der(&(index as u64).to_be_bytes()).to_hex())
            .collect();
        assert!(
            InstallationRegistry::new(vec![InstallationRegistryEntryConfig::new(
                INSTALLATION_A,
                boundary_tenants,
                true,
                boundary_fingerprints,
            )])
            .is_ok()
        );
    }
}
