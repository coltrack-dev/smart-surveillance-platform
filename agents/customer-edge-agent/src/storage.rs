use std::{
    env, fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
};

use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{from_slice, to_vec};
use zeroize::Zeroizing;

use crate::{camera::CameraSource, config::CameraCredentialFile, identity::IdentityBundle};

pub fn identity_from_systemd() -> Result<IdentityBundle> {
    let path = credential_path("AGENT_IDENTITY_CREDENTIAL", "identity")?;
    let bytes =
        Zeroizing::new(fs::read(path).context("cannot read systemd-delivered agent identity")?);
    from_slice(&bytes).context("systemd-delivered agent identity is malformed")
}

pub fn camera_sources_from_systemd() -> Result<std::collections::HashMap<uuid::Uuid, CameraSource>>
{
    let path = credential_path("AGENT_CAMERAS_CREDENTIAL", "cameras")?;
    let bytes = Zeroizing::new(
        fs::read(path).context("cannot read systemd-delivered camera configuration")?,
    );
    let config: CameraCredentialFile =
        from_slice(&bytes).context("systemd-delivered camera configuration is malformed")?;
    config.into_map()
}

pub fn load_persisted_certificate(state_dir: &Path, identity: &mut IdentityBundle) -> Result<()> {
    let path = state_dir.join("client-certificate.json");
    if path.exists() {
        let bytes =
            Zeroizing::new(fs::read(path).context("read renewed client certificate metadata")?);
        let stored: PersistedCertificate =
            from_slice(&bytes).context("renewed certificate metadata is malformed")?;
        identity.certificate_pem = stored.certificate_pem;
        identity.certificate_serial = stored.certificate_serial;
        identity.certificate_fingerprint = stored.certificate_fingerprint;
        identity.certificate_expires_at = stored.certificate_expires_at;
    }
    Ok(())
}

pub fn persist_certificate(state_dir: &Path, identity: &IdentityBundle) -> Result<()> {
    fs::create_dir_all(state_dir).context("create certificate state directory")?;
    let temp = state_dir.join("client-certificate.json.tmp");
    let final_path = state_dir.join("client-certificate.json");
    fs::write(&temp, to_vec(&PersistedCertificate::from(identity))?)
        .context("write renewed public certificate metadata")?;
    fs::set_permissions(&temp, fs::Permissions::from_mode(0o600))?;
    fs::rename(temp, final_path).context("atomically persist renewed client certificate")
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct PersistedCertificate {
    certificate_pem: String,
    certificate_serial: String,
    certificate_fingerprint: String,
    certificate_expires_at: String,
}

impl From<&IdentityBundle> for PersistedCertificate {
    fn from(identity: &IdentityBundle) -> Self {
        Self {
            certificate_pem: identity.certificate_pem.clone(),
            certificate_serial: identity.certificate_serial.clone(),
            certificate_fingerprint: identity.certificate_fingerprint.clone(),
            certificate_expires_at: identity.certificate_expires_at.clone(),
        }
    }
}

fn credential_path(variable: &str, filename: &str) -> Result<PathBuf> {
    if let Some(path) = env::var_os(variable) {
        return Ok(PathBuf::from(path));
    }
    let directory = env::var_os("CREDENTIALS_DIRECTORY")
        .context("CREDENTIALS_DIRECTORY is required; plaintext credential fallback is disabled")?;
    Ok(PathBuf::from(directory).join(filename))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn renewed_public_certificate_is_atomically_persisted_with_private_mode() {
        let directory =
            std::env::temp_dir().join(format!("cea-certificate-{}", uuid::Uuid::new_v4()));
        let mut identity = IdentityBundle {
            pkcs8_base64: "synthetic-private-key".into(),
            certificate_pem: "old-certificate".into(),
            certificate_serial: "old".into(),
            certificate_fingerprint: "old".into(),
            certificate_expires_at: "old".into(),
            agent_id: "agent".into(),
            tenant_id: "tenant".into(),
        };
        identity.certificate_pem = "new-certificate".into();
        identity.certificate_serial = "new-serial".into();
        identity.certificate_fingerprint = "new-fingerprint".into();
        identity.certificate_expires_at = "2030-01-01T00:00:00Z".into();
        persist_certificate(&directory, &identity).unwrap();
        load_persisted_certificate(&directory, &mut identity).unwrap();
        assert_eq!(identity.certificate_pem, "new-certificate");
        assert_eq!(identity.certificate_serial, "new-serial");
        assert_eq!(identity.certificate_expires_at, "2030-01-01T00:00:00Z");
        assert_eq!(
            fs::metadata(directory.join("client-certificate.json"))
                .unwrap()
                .permissions()
                .mode()
                & 0o777,
            0o600
        );
        fs::remove_dir_all(directory).unwrap();
    }
}
