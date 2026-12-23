use anyhow::Result;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use ring::signature::{Ed25519KeyPair, KeyPair};
use serde::{Deserialize, Serialize};
use zeroize::Zeroize;

const ED25519_SPKI_PREFIX: &[u8] = &[
    0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00,
];

#[derive(Serialize, Deserialize)]
pub struct IdentityBundle {
    pub pkcs8_base64: String,
    pub certificate_pem: String,
    pub certificate_serial: String,
    pub certificate_fingerprint: String,
    pub certificate_expires_at: String,
    pub agent_id: String,
    pub tenant_id: String,
}

impl std::fmt::Debug for IdentityBundle {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("IdentityBundle")
            .field("agent_id", &self.agent_id)
            .field("tenant_id", &self.tenant_id)
            .field("certificate_serial", &self.certificate_serial)
            .field("certificate_expires_at", &self.certificate_expires_at)
            .field("private_key", &"<redacted>")
            .finish()
    }
}

impl Drop for IdentityBundle {
    fn drop(&mut self) {
        self.pkcs8_base64.zeroize();
    }
}

pub struct GeneratedIdentity {
    pub pkcs8: Vec<u8>,
    pub public_key: Vec<u8>,
    pub public_key_base64: String,
}

impl Drop for GeneratedIdentity {
    fn drop(&mut self) {
        self.pkcs8.zeroize();
    }
}

pub fn generate() -> Result<GeneratedIdentity> {
    let pkcs8 = Ed25519KeyPair::generate_pkcs8(&ring::rand::SystemRandom::new())
        .map_err(|_| anyhow::anyhow!("cannot generate local Ed25519 key"))?
        .as_ref()
        .to_vec();
    let pair = Ed25519KeyPair::from_pkcs8(&pkcs8)
        .map_err(|_| anyhow::anyhow!("generated Ed25519 key is invalid"))?;
    let mut public_key = ED25519_SPKI_PREFIX.to_vec();
    public_key.extend_from_slice(pair.public_key().as_ref());
    let public_key_base64 = URL_SAFE_NO_PAD.encode(&public_key);
    Ok(GeneratedIdentity {
        pkcs8,
        public_key,
        public_key_base64,
    })
}

pub fn sign(pkcs8: &[u8], message: &[u8]) -> Result<Vec<u8>> {
    let pair = Ed25519KeyPair::from_pkcs8(pkcs8)
        .map_err(|_| anyhow::anyhow!("invalid local Ed25519 key"))?;
    Ok(pair.sign(message).as_ref().to_vec())
}

pub fn public_key_spki(pkcs8: &[u8]) -> Result<Vec<u8>> {
    let pair = Ed25519KeyPair::from_pkcs8(pkcs8)
        .map_err(|_| anyhow::anyhow!("invalid local Ed25519 key"))?;
    let mut public_key = ED25519_SPKI_PREFIX.to_vec();
    public_key.extend_from_slice(pair.public_key().as_ref());
    Ok(public_key)
}

pub fn key_fingerprint(public_key_base64: &str) -> String {
    let digest = ring::digest::digest(&ring::digest::SHA256, public_key_base64.as_bytes());
    digest
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generated_public_key_is_ed25519_spki_and_signs_proof() {
        let identity = generate().unwrap();
        assert_eq!(identity.public_key.len(), 44);
        assert_eq!(
            &identity.public_key[..ED25519_SPKI_PREFIX.len()],
            ED25519_SPKI_PREFIX
        );
        let signature = sign(&identity.pkcs8, b"agent enrollment proof").unwrap();
        ring::signature::UnparsedPublicKey::new(
            &ring::signature::ED25519,
            &identity.public_key[12..],
        )
        .verify(b"agent enrollment proof", &signature)
        .unwrap();
    }

    #[test]
    fn identity_debug_redacts_private_key() {
        let bundle = IdentityBundle {
            pkcs8_base64: "sensitive-private-key".into(),
            certificate_pem: "CERT".into(),
            certificate_serial: "1".into(),
            certificate_fingerprint: "f".into(),
            certificate_expires_at: "later".into(),
            agent_id: "agent".into(),
            tenant_id: "tenant".into(),
        };
        assert!(!format!("{bundle:?}").contains("sensitive-private-key"));
    }
}
