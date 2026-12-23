use std::{
    fs,
    io::{Read, Write},
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};

use anyhow::{Context, Result};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde::Deserialize;
use url::Url;
use zeroize::{Zeroize, Zeroizing};

use crate::identity::{self, IdentityBundle};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct EnrollmentResponse {
    agent_id: String,
    certificate_pem: String,
    certificate_serial: String,
    certificate_fingerprint: String,
    certificate_expires_at: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct RotationResponse {
    agent_id: String,
    certificate_pem: String,
    serial_number: String,
    fingerprint: String,
    expires_at: String,
}

#[derive(serde::Serialize, Deserialize)]
struct PendingRotation {
    agent_id: String,
    tenant_id: String,
    pkcs8_base64: String,
}

impl Drop for PendingRotation {
    fn drop(&mut self) {
        self.pkcs8_base64.zeroize();
    }
}

pub async fn enroll(server_url: &str, ca_file: &str, output_file: &str) -> Result<()> {
    let enrollment_url = Url::parse(server_url).context("enrollment endpoint URL is invalid")?;
    anyhow::ensure!(
        enrollment_url.scheme() == "https"
            && enrollment_url.host_str().is_some()
            && enrollment_url.username().is_empty()
            && enrollment_url.password().is_none()
            && enrollment_url.query().is_none()
            && enrollment_url.fragment().is_none(),
        "enrollment endpoint must be HTTPS and contain no credentials or query data"
    );
    anyhow::ensure!(
        Path::new(ca_file).is_file(),
        "server CA file does not exist"
    );
    let identity = identity::generate()?;
    let mut input = String::new();
    std::io::stdin()
        .lock()
        .read_to_string(&mut input)
        .context("read one-time enrollment credential from stdin")?;
    let mut credential = input.trim().to_owned();
    input.zeroize();
    anyhow::ensure!(
        !credential.is_empty() && !credential.contains(['\n', '\r']),
        "stdin must contain exactly one enrollment credential"
    );
    let fingerprint = identity::key_fingerprint(&identity.public_key_base64);
    let mut proof_message = format!("AGENT_MANAGER_ENROLLMENT_V1\n{credential}\n{fingerprint}");
    let proof = URL_SAFE_NO_PAD.encode(identity::sign(&identity.pkcs8, proof_message.as_bytes())?);
    proof_message.zeroize();
    let mut request = serde_json::json!({
        "credential": &credential,
        "publicKey": identity.public_key_base64,
        "proof": proof,
    });
    let mut body = serde_json::to_vec(&request)?;
    let response_result = post_json(server_url, ca_file, &body);
    body.zeroize();
    if let Some(serde_json::Value::String(value)) = request.get_mut("credential") {
        value.zeroize();
    }
    if let Some(serde_json::Value::String(value)) = request.get_mut("proof") {
        value.zeroize();
    }
    credential.zeroize();
    let response = response_result?;
    let issued: EnrollmentResponse = serde_json::from_slice(&response)
        .context("Agent Manager enrollment response is malformed")?;
    let bundle = IdentityBundle {
        pkcs8_base64: base64::engine::general_purpose::STANDARD.encode(&identity.pkcs8),
        certificate_pem: issued.certificate_pem,
        certificate_serial: issued.certificate_serial,
        certificate_fingerprint: issued.certificate_fingerprint,
        certificate_expires_at: issued.certificate_expires_at,
        agent_id: issued.agent_id,
        tenant_id: String::new(),
    };
    verify_certificate_key(&bundle.certificate_pem, &identity.public_key)?;
    encrypt_bundle(&bundle, Path::new(output_file))?;
    println!(
        "Enrollment installed; agent certificate expires at {}",
        bundle.certificate_expires_at
    );
    Ok(())
}

pub fn prepare_rotation(current: IdentityBundle) -> Result<()> {
    let next = identity::generate()?;
    let fingerprint = identity::key_fingerprint(&next.public_key_base64);
    let proof_message = format!(
        "AGENT_CERT_ROTATION_V1\n{}\n{fingerprint}",
        current.agent_id
    );
    let proof = URL_SAFE_NO_PAD.encode(identity::sign(&next.pkcs8, proof_message.as_bytes())?);
    let pending = PendingRotation {
        agent_id: current.agent_id.clone(),
        tenant_id: current.tenant_id.clone(),
        pkcs8_base64: base64::engine::general_purpose::STANDARD.encode(&next.pkcs8),
    };
    let store = credential_store_dir();
    let mut payload = serde_json::to_vec(&pending)?;
    let result = encrypt_json(&payload, &store.join("identity-next.cred"));
    payload.zeroize();
    result?;
    println!(
        "{}",
        serde_json::json!({"agentId": current.agent_id, "publicKey": next.public_key_base64, "proof": proof})
    );
    Ok(())
}

pub fn install_rotation(response_file: &str) -> Result<()> {
    let response: RotationResponse = serde_json::from_slice(
        &fs::read(response_file).context("read Agent Manager rotation response")?,
    )
    .context("rotation response is malformed")?;
    let store = credential_store_dir();
    let temp = TempDir::new()?;
    let decrypted = temp.path.join("identity-next.json");
    let status = Command::new("systemd-creds")
        .arg("decrypt")
        .arg(store.join("identity-next.cred"))
        .arg(&decrypted)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .context("execute systemd-creds")?;
    anyhow::ensure!(status.success(), "cannot decrypt pending rotation identity");
    let plain_bundle = Zeroizing::new(fs::read(&decrypted)?);
    let mut pending: PendingRotation = serde_json::from_slice(&plain_bundle)?;
    anyhow::ensure!(
        pending.agent_id == response.agent_id,
        "rotated certificate belongs to another agent"
    );
    let pkcs8 = Zeroizing::new(
        base64::engine::general_purpose::STANDARD
            .decode(&pending.pkcs8_base64)
            .context("pending private key is malformed")?,
    );
    let public_key = identity::public_key_spki(&pkcs8)?;
    verify_certificate_key(&response.certificate_pem, &public_key)?;
    let bundle = IdentityBundle {
        pkcs8_base64: std::mem::take(&mut pending.pkcs8_base64),
        certificate_pem: response.certificate_pem,
        certificate_serial: response.serial_number,
        certificate_fingerprint: response.fingerprint,
        certificate_expires_at: response.expires_at,
        agent_id: response.agent_id,
        tenant_id: std::mem::take(&mut pending.tenant_id),
    };
    encrypt_bundle(&bundle, &store.join("identity.cred"))?;
    fs::remove_file(store.join("identity-next.cred"))
        .context("remove completed pending rotation credential")?;
    let state_dir = std::env::var_os("AGENT_STATE_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/var/lib/customer-edge-agent"));
    match fs::remove_file(state_dir.join("client-certificate.json")) {
        Ok(()) => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(error) => {
            return Err(error).context("remove the previous same-key renewal certificate")
        }
    }
    println!("Rotated certificate installed; restart the agent to reconnect with the new key");
    Ok(())
}

fn post_json(url: &str, ca_file: &str, body: &[u8]) -> Result<Vec<u8>> {
    let mut child = Command::new("curl")
        .args([
            "--silent",
            "--show-error",
            "--fail",
            "--proto",
            "=https",
            "--tlsv1.2",
            "--max-time",
            "30",
            "--cacert",
            ca_file,
            "--header",
            "Content-Type: application/json",
            "--data-binary",
            "@-",
            url,
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .context("execute curl for verified HTTPS enrollment")?;
    child
        .stdin
        .take()
        .context("open enrollment request pipe")?
        .write_all(body)
        .context("write enrollment request through stdin")?;
    let output = child
        .wait_with_output()
        .context("receive enrollment response")?;
    anyhow::ensure!(
        output.status.success(),
        "Agent Manager rejected enrollment or HTTPS request failed"
    );
    Ok(output.stdout)
}

pub(crate) fn verify_certificate_key(certificate_pem: &str, expected_spki: &[u8]) -> Result<()> {
    let mut child = Command::new("openssl")
        .args(["x509", "-pubkey", "-noout"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .context("execute OpenSSL certificate parser")?;
    child
        .stdin
        .take()
        .unwrap()
        .write_all(certificate_pem.as_bytes())?;
    let public_pem = child.wait_with_output()?;
    anyhow::ensure!(
        public_pem.status.success(),
        "Agent Manager certificate is invalid"
    );
    let mut key = Command::new("openssl")
        .args(["pkey", "-pubin", "-outform", "DER"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .context("execute OpenSSL public-key parser")?;
    key.stdin.take().unwrap().write_all(&public_pem.stdout)?;
    let actual = key.wait_with_output()?;
    anyhow::ensure!(
        actual.status.success() && actual.stdout == expected_spki,
        "Agent Manager certificate public key does not match the locally generated key"
    );
    Ok(())
}

fn encrypt_bundle(bundle: &IdentityBundle, output: &Path) -> Result<()> {
    let mut payload = serde_json::to_vec(bundle)?;
    let result = encrypt_json(&payload, output);
    payload.zeroize();
    result
}

fn encrypt_json(bytes: &[u8], output: &Path) -> Result<()> {
    let parent = output
        .parent()
        .context("encrypted credential output needs a parent directory")?;
    let credential_name = output
        .file_stem()
        .and_then(|value| value.to_str())
        .context("encrypted credential filename must have a UTF-8 name")?;
    fs::create_dir_all(parent).context("create encrypted credential directory")?;
    let temp = TempDir::new()?;
    let plain = temp.path.join("credential.json");
    let encrypted = temp.path.join("credential.cred");
    fs::write(&plain, bytes).context("write short-lived credential input")?;
    fs::set_permissions(&plain, fs::Permissions::from_mode(0o600))?;
    let credential_name_arg = format!("--name={credential_name}");
    let status = Command::new("systemd-creds")
        .args([
            "encrypt",
            "--with-key=host",
            &credential_name_arg,
            plain.to_str().context("credential path is not UTF-8")?,
            encrypted.to_str().context("credential path is not UTF-8")?,
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .context("execute systemd-creds encrypt")?;
    anyhow::ensure!(
        status.success(),
        "host credential encryption failed; plaintext output was not installed"
    );
    let final_temp = output.with_extension(format!("cred.{}.tmp", std::process::id()));
    fs::copy(encrypted, &final_temp).context("stage encrypted credential")?;
    fs::set_permissions(&final_temp, fs::Permissions::from_mode(0o600))?;
    fs::rename(final_temp, output).context("atomically install encrypted credential")?;
    Ok(())
}

fn credential_store_dir() -> PathBuf {
    std::env::var_os("AGENT_CREDENTIAL_STORE")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/etc/credstore.encrypted/customer-edge-agent"))
}

struct TempDir {
    path: PathBuf,
}

impl TempDir {
    fn new() -> Result<Self> {
        let nonce = SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos();
        let parent = Path::new("/dev/shm");
        anyhow::ensure!(
            parent.is_dir(),
            "a tmpfs at /dev/shm is required for short-lived private-key handling"
        );
        let path = parent.join(format!(
            "customer-edge-agent-{}-{nonce}",
            std::process::id()
        ));
        fs::create_dir(&path).context("create private temporary credential directory")?;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o700))?;
        Ok(Self { path })
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn enrollment_signature_matches_exact_manager_contract() {
        let key = identity::generate().unwrap();
        let credential = "synthetic-one-time-credential";
        let fingerprint = identity::key_fingerprint(&key.public_key_base64);
        let message = format!("AGENT_MANAGER_ENROLLMENT_V1\n{credential}\n{fingerprint}");
        let signature = identity::sign(&key.pkcs8, message.as_bytes()).unwrap();
        ring::signature::UnparsedPublicKey::new(&ring::signature::ED25519, &key.public_key[12..])
            .verify(message.as_bytes(), &signature)
            .unwrap();
        assert!(message.starts_with("AGENT_MANAGER_ENROLLMENT_V1\n"));
    }

    #[test]
    fn certificate_public_key_must_match_local_enrollment_key() {
        let temp = TempDir::new().unwrap();
        let key_pem = temp.path.join("key.pem");
        let other_key_pem = temp.path.join("other-key.pem");
        let public_der = temp.path.join("public.der");
        let other_public_der = temp.path.join("other-public.der");
        let cert = temp.path.join("cert.pem");
        assert!(Command::new("openssl")
            .args([
                "genpkey",
                "-algorithm",
                "ED25519",
                "-out",
                key_pem.to_str().unwrap()
            ])
            .status()
            .unwrap()
            .success());
        assert!(Command::new("openssl")
            .args([
                "genpkey",
                "-algorithm",
                "ED25519",
                "-out",
                other_key_pem.to_str().unwrap()
            ])
            .status()
            .unwrap()
            .success());
        assert!(Command::new("openssl")
            .args([
                "req",
                "-new",
                "-x509",
                "-key",
                key_pem.to_str().unwrap(),
                "-subj",
                "/CN=synthetic",
                "-days",
                "1",
                "-out",
                cert.to_str().unwrap()
            ])
            .status()
            .unwrap()
            .success());
        assert!(Command::new("openssl")
            .args([
                "pkey",
                "-in",
                key_pem.to_str().unwrap(),
                "-pubout",
                "-outform",
                "DER",
                "-out",
                public_der.to_str().unwrap()
            ])
            .status()
            .unwrap()
            .success());
        assert!(Command::new("openssl")
            .args([
                "pkey",
                "-in",
                other_key_pem.to_str().unwrap(),
                "-pubout",
                "-outform",
                "DER",
                "-out",
                other_public_der.to_str().unwrap()
            ])
            .status()
            .unwrap()
            .success());
        let certificate = fs::read_to_string(cert).unwrap();
        assert!(verify_certificate_key(&certificate, &fs::read(public_der).unwrap()).is_ok());
        assert!(
            verify_certificate_key(&certificate, &fs::read(other_public_der).unwrap()).is_err()
        );
    }
}
