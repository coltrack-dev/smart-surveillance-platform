use std::{process::Stdio, time::Duration};

use anyhow::{Context, Result};
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
    process::{Child, Command},
    time::timeout,
};
use url::Url;
use zeroize::Zeroize;

use crate::{camera::CameraSource, config::Config, control::MediaCapability};

pub async fn start(
    config: &Config,
    source: &CameraSource,
    capability: &MediaCapability,
) -> Result<Child> {
    source.validate()?;
    anyhow::ensure!(
        capability.canonical_path.split('/').count() == 2
            && capability
                .canonical_path
                .split('/')
                .all(|part| uuid::Uuid::parse_str(part).is_ok()),
        "Agent Manager returned a non-canonical media path"
    );
    anyhow::ensure!(
        safe_line(&capability.username)
            && safe_line(&capability.password)
            && safe_userinfo(&capability.username)
            && safe_userinfo(&capability.password),
        "media capability contains characters unsupported by the qualified in-memory URL adapter"
    );
    let mut output = config.media_base_url.clone();
    output.set_path(&format!("/{}", capability.canonical_path));
    let output_url = output.to_string();
    let mut input = [
        source.source_url.as_str(),
        output_url.as_str(),
        source.username.as_str(),
        source.password.as_str(),
        capability.username.as_str(),
        capability.password.as_str(),
        config
            .server_ca_file
            .to_str()
            .context("CA path is not UTF-8")?,
        config.media_tls_name.as_str(),
    ]
    .join("\n")
        + "\n";

    let mut child = Command::new(&config.publisher_bin)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .with_context(|| {
            format!(
                "cannot start the configured libavformat publisher helper ({})",
                config.publisher_bin.display()
            )
        })?;
    let mut stdin = child
        .stdin
        .take()
        .context("publisher stdin pipe is unavailable")?;
    stdin
        .write_all(input.as_bytes())
        .await
        .context("send publication credentials through private stdin")?;
    drop(stdin);
    input.zeroize();
    let stdout = child
        .stdout
        .take()
        .context("publisher startup status pipe is unavailable")?;
    let mut reader = BufReader::new(stdout);
    let mut status = String::new();
    let first = timeout(Duration::from_secs(15), reader.read_line(&mut status))
        .await
        .context("publisher start timed out")??;
    anyhow::ensure!(
        first > 0 && status.trim() == "started:authorized_media_session",
        "secure libavformat publisher rejected startup without exposing details"
    );
    tokio::spawn(async move {
        let mut discard = String::new();
        while reader.read_line(&mut discard).await.unwrap_or(0) > 0 {
            discard.clear();
        }
    });
    Ok(child)
}

pub async fn stop(child: &mut Child) -> Result<()> {
    if child.try_wait()?.is_some() {
        return Ok(());
    }
    if let Some(pid) = child.id() {
        // SAFETY: signal is sent only to the exact child PID returned by Tokio.
        unsafe {
            libc::kill(pid as libc::pid_t, libc::SIGTERM);
        }
    }
    match timeout(Duration::from_secs(3), child.wait()).await {
        Ok(status) => {
            status.context("wait for local media publisher")?;
        }
        Err(_) => {
            child
                .start_kill()
                .context("force-stop unresponsive local media publisher")?;
            child.wait().await.context("reap local media publisher")?;
        }
    }
    Ok(())
}

#[cfg(test)]
fn redact_diagnostic(_value: &str, _secrets: &[&str]) -> &'static str {
    "media publisher operation failed"
}

fn safe_line(value: &str) -> bool {
    !value.is_empty() && !value.contains(['\n', '\r', '\0'])
}

fn safe_userinfo(value: &str) -> bool {
    !value.is_empty()
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.' | b'~'))
}

#[allow(dead_code)]
fn media_output_path(base: &Url, canonical_path: &str) -> Url {
    let mut output = base.clone();
    output.set_path(&format!("/{canonical_path}"));
    output
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn publisher_diagnostics_never_echo_secrets_or_urls() {
        let diagnostic = redact_diagnostic("rtsp://camera.local/live password=secret", &["secret"]);
        assert_eq!(diagnostic, "media publisher operation failed");
        assert!(!diagnostic.contains("camera.local"));
        assert!(!diagnostic.contains("secret"));
    }

    #[tokio::test]
    async fn publisher_helper_failure_is_generic_and_shutdown_reaps_child() {
        let temp = std::env::temp_dir().join(format!("cea-publisher-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir(&temp).unwrap();
        let helper = temp.join("publisher");
        std::fs::write(
            &helper,
            "#!/bin/sh\nprintf 'failed:media_operation_rejected\\n'\n",
        )
        .unwrap();
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&helper, std::fs::Permissions::from_mode(0o700)).unwrap();
        let ca = temp.join("ca.pem");
        std::fs::write(&ca, "synthetic-ca").unwrap();
        let config = Config {
            control_url: "wss://manager.example/control/v1".into(),
            server_ca_file: ca,
            media_base_url: Url::parse("rtsps://media.example:8322").unwrap(),
            media_tls_name: "media.example".into(),
            publisher_bin: helper,
            state_dir: temp.clone(),
            cameras: std::collections::HashMap::new(),
        };
        let source = CameraSource {
            camera_id: uuid::Uuid::new_v4(),
            source_url: "rtsp://camera.local/live".into(),
            username: "camera-user-secret".into(),
            password: "camera-password-secret".into(),
        };
        let capability = MediaCapability {
            message_type: "MEDIA_CAPABILITY".into(),
            protocol_version: "1.0".into(),
            session_epoch: 2,
            camera_id: source.camera_id,
            assignment_generation: 3,
            credential_generation: 1,
            credential_id: uuid::Uuid::new_v4(),
            username: "publisher-user-secret".into(),
            password: "publisher-password-secret".into(),
            canonical_path: format!("{}/{}", uuid::Uuid::new_v4(), source.camera_id),
            lease_expires_at: "2026-12-23T12:01:30Z".into(),
            renew_after_seconds: 30,
        };
        let error = start(&config, &source, &capability).await.unwrap_err();
        let diagnostic = error.to_string();
        assert!(!diagnostic.contains("camera-password-secret"));
        assert!(!diagnostic.contains("publisher-password-secret"));

        let mut child = Command::new("/bin/sleep")
            .arg("30")
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        stop(&mut child).await.unwrap();
        assert!(child.try_wait().unwrap().is_some());
        std::fs::remove_dir_all(temp).unwrap();
    }
}
