//! Compatibility facade for the historical experiment package.
//!
//! The authoritative transport implementation lives in `gateway-transport-core`.
//! Keep this crate as a thin re-export so existing experimental consumers do not
//! acquire a second copy of the protocol implementation.

pub use gateway_transport_core::*;
