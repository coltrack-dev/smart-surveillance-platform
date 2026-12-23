use anyhow::{Context, Result};
use serde::Deserialize;
use url::Url;
use uuid::Uuid;
use zeroize::Zeroize;

#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CameraSource {
    pub camera_id: Uuid,
    pub source_url: String,
    pub username: String,
    pub password: String,
}

impl CameraSource {
    pub fn validate(&self) -> Result<()> {
        let url = Url::parse(&self.source_url).context("camera source URL is invalid")?;
        anyhow::ensure!(url.scheme() == "rtsp" && url.host_str().is_some()
            && url.username().is_empty() && url.password().is_none()
            && url.query().is_none() && url.fragment().is_none(),
            "camera source URL must use RTSP and contain no embedded credentials, query or fragment");
        anyhow::ensure!(
            safe_line(&self.source_url) && safe_line(&self.username) && safe_line(&self.password),
            "camera source credentials contain unsupported line characters"
        );
        anyhow::ensure!((self.username.is_empty() && self.password.is_empty())
            || (safe_userinfo(&self.username) && safe_userinfo(&self.password)),
            "camera credential characters are not supported by the qualified in-memory libavformat URL adapter");
        Ok(())
    }
}

impl std::fmt::Debug for CameraSource {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("CameraSource")
            .field("camera_id", &self.camera_id)
            .field("source_url", &"<redacted>")
            .field("username", &"<redacted>")
            .field("password", &"<redacted>")
            .finish()
    }
}

impl Drop for CameraSource {
    fn drop(&mut self) {
        self.username.zeroize();
        self.password.zeroize();
    }
}

fn safe_line(value: &str) -> bool {
    !value.contains(['\n', '\r', '\0'])
}

fn safe_userinfo(value: &str) -> bool {
    !value.is_empty()
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b'~'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn source_credentials_must_not_be_embedded_in_url_or_multiline() {
        let mut source = CameraSource {
            camera_id: Uuid::new_v4(),
            source_url: "rtsp://user:pass@camera/live".into(),
            username: "u".into(),
            password: "p".into(),
        };
        assert!(source.validate().is_err());
        source.source_url = "rtsp://camera/live".into();
        source.password = "secret\nmalicious".into();
        assert!(source.validate().is_err());
        assert!(!format!("{source:?}").contains("secret"));
    }

    #[test]
    fn source_credentials_may_both_be_empty_for_anonymous_rtsp() {
        let source = CameraSource {
            camera_id: Uuid::new_v4(),
            source_url: "rtsp://camera.local/live".into(),
            username: String::new(),
            password: String::new(),
        };
        assert!(source.validate().is_ok());
    }

    #[test]
    fn source_credentials_must_be_both_empty_or_both_supported() {
        let source = CameraSource {
            camera_id: Uuid::new_v4(),
            source_url: "rtsp://camera.local/live".into(),
            username: "camera-user".into(),
            password: String::new(),
        };
        assert!(source.validate().is_err());
    }
}
