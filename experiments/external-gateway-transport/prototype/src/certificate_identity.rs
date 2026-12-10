//! Certificate-derived Agent identity values.
//!
//! Raw hashing is deliberately separate from authenticated identity creation:
//! only the latter accepts a completed server-side mTLS stream.

use anyhow::{ensure, Context, Result};
use std::{fmt, str::FromStr};
use tokio_rustls::server::TlsStream;

pub const CERTIFICATE_FINGERPRINT_BYTES: usize = 32;
pub const CERTIFICATE_FINGERPRINT_HEX_LENGTH: usize = CERTIFICATE_FINGERPRINT_BYTES * 2;

/// SHA-256 over the complete DER encoding of one leaf certificate.
#[derive(Clone, Copy, Eq, Hash, PartialEq)]
pub struct CertificateFingerprint([u8; CERTIFICATE_FINGERPRINT_BYTES]);

impl CertificateFingerprint {
    /// Hashes certificate bytes only. This value alone does not prove that the
    /// certificate was trusted or presented by an authenticated peer.
    pub fn from_der(der: &[u8]) -> Self {
        let digest = aws_lc_rs::digest::digest(&aws_lc_rs::digest::SHA256, der);
        let mut fingerprint = [0; CERTIFICATE_FINGERPRINT_BYTES];
        fingerprint.copy_from_slice(digest.as_ref());
        Self(fingerprint)
    }

    pub fn as_bytes(&self) -> &[u8; CERTIFICATE_FINGERPRINT_BYTES] {
        &self.0
    }

    /// Canonical configuration/diagnostic representation: 64 lowercase hex
    /// characters, without separators or a `sha256:` prefix.
    pub fn to_hex(self) -> String {
        const HEX: &[u8; 16] = b"0123456789abcdef";
        let mut text = String::with_capacity(CERTIFICATE_FINGERPRINT_HEX_LENGTH);
        for byte in self.0 {
            text.push(HEX[(byte >> 4) as usize] as char);
            text.push(HEX[(byte & 0x0f) as usize] as char);
        }
        text
    }
}

impl FromStr for CertificateFingerprint {
    type Err = anyhow::Error;

    fn from_str(text: &str) -> Result<Self> {
        ensure!(
            text.len() == CERTIFICATE_FINGERPRINT_HEX_LENGTH,
            "certificate fingerprint must contain exactly 64 lowercase hexadecimal characters"
        );
        ensure!(
            text.bytes()
                .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)),
            "certificate fingerprint must use canonical lowercase hexadecimal"
        );
        let mut fingerprint = [0; CERTIFICATE_FINGERPRINT_BYTES];
        for (index, pair) in text.as_bytes().chunks_exact(2).enumerate() {
            let high = hex_nibble(pair[0]).context("invalid fingerprint hex digit")?;
            let low = hex_nibble(pair[1]).context("invalid fingerprint hex digit")?;
            fingerprint[index] = (high << 4) | low;
        }
        Ok(Self(fingerprint))
    }
}

impl fmt::Display for CertificateFingerprint {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.to_hex())
    }
}

impl fmt::Debug for CertificateFingerprint {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter
            .debug_tuple("CertificateFingerprint")
            .field(&self.to_hex())
            .finish()
    }
}

/// An Agent identity whose leaf certificate was supplied by Rustls after a
/// successfully completed and verified TLS server handshake.
///
/// ```compile_fail
/// use external_gateway_transport_prototype::certificate_identity::{
///     AuthenticatedAgentIdentity, CertificateFingerprint,
/// };
///
/// let identity = AuthenticatedAgentIdentity {
///     fingerprint: CertificateFingerprint::from_der(b"unverified certificate"),
/// };
/// ```
#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub struct AuthenticatedAgentIdentity {
    fingerprint: CertificateFingerprint,
}

impl AuthenticatedAgentIdentity {
    pub(crate) fn from_verified_peer<IO>(stream: &TlsStream<IO>) -> Result<Self> {
        let chain = crate::tls::verified_peer_certificates(stream)
            .context("cannot derive Agent identity without an authenticated TLS peer")?;
        let leaf = chain
            .first()
            .context("authenticated TLS peer certificate chain is empty")?;
        Ok(Self {
            fingerprint: CertificateFingerprint::from_der(leaf.as_ref()),
        })
    }

    pub fn fingerprint(&self) -> CertificateFingerprint {
        self.fingerprint
    }
}

fn hex_nibble(byte: u8) -> Result<u8> {
    match byte {
        b'0'..=b'9' => Ok(byte - b'0'),
        b'a'..=b'f' => Ok(byte - b'a' + 10),
        _ => anyhow::bail!("invalid lowercase hexadecimal digit"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_sha256_vector_and_determinism() {
        let expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        let first = CertificateFingerprint::from_der(b"abc");
        let second = CertificateFingerprint::from_der(b"abc");
        assert_eq!(first.to_hex(), expected);
        assert_eq!(first, second);
    }

    #[test]
    fn canonical_fingerprint_round_trip_and_strict_rejection() {
        let fingerprint = CertificateFingerprint::from_der(b"certificate der test bytes");
        let encoded = fingerprint.to_hex();
        assert_eq!(
            encoded.parse::<CertificateFingerprint>().unwrap(),
            fingerprint
        );
        assert_eq!(fingerprint.to_string(), encoded);
        assert!(encoded
            .to_uppercase()
            .parse::<CertificateFingerprint>()
            .is_err());
        assert!(format!("sha256:{encoded}")
            .parse::<CertificateFingerprint>()
            .is_err());
        assert!(encoded[..62].parse::<CertificateFingerprint>().is_err());
        assert!(format!("{}g", &encoded[..63])
            .parse::<CertificateFingerprint>()
            .is_err());
    }
}
