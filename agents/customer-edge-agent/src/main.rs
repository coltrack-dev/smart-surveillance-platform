mod camera;
mod config;
mod control;
mod enrollment;
mod identity;
mod lease;
mod observability;
mod publisher;
mod reconcile;
mod storage;

use anyhow::{Context, Result};

#[tokio::main]
async fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    match args.next().as_deref() {
        Some("enroll") => {
            let server = args.next().context(
                "usage: customer-edge-agent enroll <https-enrollment-url> <ca.pem> <identity.cred>",
            )?;
            let ca_file = args.next().context("missing server CA path")?;
            let output = args
                .next()
                .context("missing encrypted identity output path")?;
            anyhow::ensure!(args.next().is_none(), "unexpected enrollment argument");
            enrollment::enroll(&server, &ca_file, &output).await
        }
        Some("run") => control::run(config::Config::from_env()?).await,
        Some("prepare-rotation") => enrollment::prepare_rotation(storage::identity_from_systemd()?),
        Some("install-rotation") => {
            let response = args.next().context(
                "usage: customer-edge-agent install-rotation <certificate-response.json>",
            )?;
            enrollment::install_rotation(&response)
        }
        _ => anyhow::bail!("usage: customer-edge-agent <enroll|run|prepare-rotation> ..."),
    }
}
