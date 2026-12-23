#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;
use std::{collections::HashMap, path::PathBuf};

use anyhow::{Context, Result};
use serde::Deserialize;
use url::Url;
use uuid::Uuid;

use crate::{camera::CameraSource, storage};

pub struct Config {
    pub control_url: String,
    pub server_ca_file: PathBuf,
    pub media_base_url: Url,
    pub media_tls_name: String,
    pub publisher_bin: PathBuf,
    pub state_dir: PathBuf,
    pub cameras: HashMap<Uuid, CameraSource>,
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let control_url = required("AGENT_CONTROL_URL")?;
        validate_control_url(&control_url)?;
        let ca = PathBuf::from(required("AGENT_SERVER_CA_FILE")?);
        anyhow::ensure!(ca.is_file(), "configured server CA file is not readable");
        let media_base_url = validate_media_base_url(&required("AGENT_MEDIA_BASE_URL")?)?;
        let media_tls_name = required("AGENT_MEDIA_TLS_NAME")?;
        anyhow::ensure!(
            media_base_url.host_str() == Some(media_tls_name.as_str()),
            "AGENT_MEDIA_TLS_NAME must match the RTSPS endpoint hostname"
        );
        let state_dir = PathBuf::from(
            std::env::var_os("AGENT_STATE_DIR")
                .unwrap_or_else(|| "/var/lib/customer-edge-agent".into()),
        );
        let cameras = storage::camera_sources_from_systemd()?;
        let publisher =
            PathBuf::from(std::env::var_os("AGENT_PUBLISHER_BIN").unwrap_or_else(|| {
                "/usr/libexec/customer-edge-agent/secure-libav-publisher".into()
            }));
        let publisher_metadata = std::fs::metadata(&publisher)
            .context("qualified secure libavformat publisher helper is not installed")?;
        anyhow::ensure!(
            publisher_metadata.is_file(),
            "configured publisher helper is not a regular file"
        );
        #[cfg(unix)]
        anyhow::ensure!(
            publisher_metadata.permissions().mode() & 0o111 != 0,
            "publisher helper is not executable"
        );
        Ok(Self {
            control_url,
            server_ca_file: ca,
            media_base_url,
            media_tls_name,
            publisher_bin: publisher,
            state_dir,
            cameras,
        })
    }
}

fn validate_control_url(value: &str) -> Result<Url> {
    let url = Url::parse(value).context("AGENT_CONTROL_URL is invalid")?;
    anyhow::ensure!(
        url.scheme() == "wss"
            && url.host_str().is_some()
            && url.username().is_empty()
            && url.password().is_none()
            && url.query().is_none()
            && url.fragment().is_none(),
        "AGENT_CONTROL_URL must use wss without embedded credentials"
    );
    Ok(url)
}

fn validate_media_base_url(value: &str) -> Result<Url> {
    let media_base_url = Url::parse(value).context("AGENT_MEDIA_BASE_URL is invalid")?;
    anyhow::ensure!(
        media_base_url.scheme() == "rtsps"
            && media_base_url.host_str().is_some()
            && (media_base_url.path().is_empty() || media_base_url.path() == "/")
            && media_base_url.username().is_empty()
            && media_base_url.password().is_none()
            && media_base_url.query().is_none()
            && media_base_url.fragment().is_none(),
        "AGENT_MEDIA_BASE_URL must be an RTSPS origin without credentials"
    );
    Ok(media_base_url)
}

fn required(name: &str) -> Result<String> {
    std::env::var(name).with_context(|| format!("{name} is required and must be valid UTF-8"))
}

#[derive(Deserialize)]
pub struct CameraCredentialFile {
    pub cameras: Vec<CameraSource>,
}

impl CameraCredentialFile {
    pub fn into_map(self) -> Result<HashMap<Uuid, CameraSource>> {
        let mut result = HashMap::new();
        for camera in self.cameras {
            camera.validate()?;
            anyhow::ensure!(
                result.insert(camera.camera_id, camera).is_none(),
                "duplicate local camera ID"
            );
        }
        Ok(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn camera_credential_file_rejects_duplicate_camera_ids() {
        let id = Uuid::new_v4();
        let source = CameraSource {
            camera_id: id,
            source_url: "rtsp://camera.local/live".into(),
            username: "u".into(),
            password: "p".into(),
        };
        let error = CameraCredentialFile {
            cameras: vec![source.clone(), source],
        }
        .into_map()
        .unwrap_err();
        assert!(error.to_string().contains("duplicate local camera ID"));
    }

    #[test]
    fn platform_urls_require_tls_and_reject_embedded_userinfo() {
        assert!(validate_control_url("ws://manager.example/control/v1").is_err());
        assert!(validate_control_url("wss://user:secret@manager.example/control/v1").is_err());
        assert!(validate_media_base_url("rtsp://media.example:8322").is_err());
        assert!(validate_media_base_url("rtsps://user:secret@media.example:8322").is_err());
        assert!(validate_control_url("wss://manager.example/control/v1").is_ok());
        assert!(validate_media_base_url("rtsps://media.example:8322").is_ok());
    }
}
