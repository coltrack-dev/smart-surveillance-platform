//! Bounded binary codec for the external gateway registration preface.

use std::fmt;
use uuid::Uuid;

pub const PROTOCOL_VERSION: u8 = 1;
pub const REGISTRATION_REQUEST_LEN: usize = 18;
pub const REGISTRATION_RESPONSE_LEN: usize = 2;

const REQUEST_TYPE: u8 = 0x01;
const ACKNOWLEDGEMENT_TYPE: u8 = 0x02;
const REJECTION_TYPE: u8 = 0x03;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct RegistrationRequest {
    pub installation_id: Uuid,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RegistrationResponse {
    Acknowledged,
    Rejected,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RegistrationCodecError {
    InvalidLength { expected: usize, actual: usize },
    InvalidMessageType(u8),
    UnsupportedProtocolVersion(u8),
}

impl fmt::Display for RegistrationCodecError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidLength { expected, actual } => {
                write!(
                    f,
                    "invalid registration message length: expected {expected}, got {actual}"
                )
            }
            Self::InvalidMessageType(message_type) => {
                write!(f, "invalid registration message type: {message_type:#04x}")
            }
            Self::UnsupportedProtocolVersion(version) => {
                write!(f, "unsupported registration protocol version: {version}")
            }
        }
    }
}

impl std::error::Error for RegistrationCodecError {}

/// Encodes a request as type (1 byte), version (1 byte), and UUID (16 bytes).
pub fn encode_registration_request(request: RegistrationRequest) -> [u8; REGISTRATION_REQUEST_LEN] {
    let mut message = [0; REGISTRATION_REQUEST_LEN];
    message[0] = REQUEST_TYPE;
    message[1] = PROTOCOL_VERSION;
    message[2..].copy_from_slice(request.installation_id.as_bytes());
    message
}

pub fn decode_registration_request(
    message: &[u8],
) -> Result<RegistrationRequest, RegistrationCodecError> {
    validate_length(message, REGISTRATION_REQUEST_LEN)?;
    validate_type(message[0], REQUEST_TYPE)?;
    validate_version(message[1])?;
    let installation_id =
        Uuid::from_slice(&message[2..]).expect("a UUID is always exactly 16 bytes");
    Ok(RegistrationRequest { installation_id })
}

/// Acknowledgement and rejection are explicit two-byte type/version messages.
pub fn encode_acknowledgement() -> [u8; REGISTRATION_RESPONSE_LEN] {
    [ACKNOWLEDGEMENT_TYPE, PROTOCOL_VERSION]
}

pub fn encode_rejection() -> [u8; REGISTRATION_RESPONSE_LEN] {
    [REJECTION_TYPE, PROTOCOL_VERSION]
}

pub fn decode_registration_response(
    message: &[u8],
) -> Result<RegistrationResponse, RegistrationCodecError> {
    validate_length(message, REGISTRATION_RESPONSE_LEN)?;
    validate_version(message[1])?;
    match message[0] {
        ACKNOWLEDGEMENT_TYPE => Ok(RegistrationResponse::Acknowledged),
        REJECTION_TYPE => Ok(RegistrationResponse::Rejected),
        message_type => Err(RegistrationCodecError::InvalidMessageType(message_type)),
    }
}

fn validate_length(message: &[u8], expected: usize) -> Result<(), RegistrationCodecError> {
    if message.len() != expected {
        return Err(RegistrationCodecError::InvalidLength {
            expected,
            actual: message.len(),
        });
    }
    Ok(())
}

fn validate_type(message_type: u8, expected: u8) -> Result<(), RegistrationCodecError> {
    if message_type != expected {
        return Err(RegistrationCodecError::InvalidMessageType(message_type));
    }
    Ok(())
}

fn validate_version(version: u8) -> Result<(), RegistrationCodecError> {
    if version != PROTOCOL_VERSION {
        return Err(RegistrationCodecError::UnsupportedProtocolVersion(version));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request() -> RegistrationRequest {
        RegistrationRequest {
            installation_id: Uuid::parse_str("11111111-1111-4111-8111-111111111111").unwrap(),
        }
    }

    #[test]
    fn registration_request_round_trip() {
        let request = request();
        let encoded = encode_registration_request(request);
        assert_eq!(decode_registration_request(&encoded), Ok(request));
    }

    #[test]
    fn rejects_unsupported_protocol_version() {
        let mut encoded = encode_registration_request(request());
        encoded[1] = PROTOCOL_VERSION + 1;
        assert_eq!(
            decode_registration_request(&encoded),
            Err(RegistrationCodecError::UnsupportedProtocolVersion(
                PROTOCOL_VERSION + 1
            ))
        );
    }

    #[test]
    fn rejects_truncated_message() {
        let encoded = encode_registration_request(request());
        assert_eq!(
            decode_registration_request(&encoded[..encoded.len() - 1]),
            Err(RegistrationCodecError::InvalidLength {
                expected: REGISTRATION_REQUEST_LEN,
                actual: REGISTRATION_REQUEST_LEN - 1,
            })
        );
    }

    #[test]
    fn rejects_oversized_message() {
        let mut encoded = encode_registration_request(request()).to_vec();
        encoded.push(0);
        assert_eq!(
            decode_registration_request(&encoded),
            Err(RegistrationCodecError::InvalidLength {
                expected: REGISTRATION_REQUEST_LEN,
                actual: REGISTRATION_REQUEST_LEN + 1,
            })
        );
    }

    #[test]
    fn rejects_invalid_message_type() {
        let mut encoded = encode_registration_request(request());
        encoded[0] = 0xff;
        assert_eq!(
            decode_registration_request(&encoded),
            Err(RegistrationCodecError::InvalidMessageType(0xff))
        );
    }

    #[test]
    fn acknowledgement_round_trip() {
        let encoded = encode_acknowledgement();
        assert_eq!(
            decode_registration_response(&encoded),
            Ok(RegistrationResponse::Acknowledged)
        );
        assert_eq!(
            decode_registration_response(&encode_rejection()),
            Ok(RegistrationResponse::Rejected)
        );
    }
}
