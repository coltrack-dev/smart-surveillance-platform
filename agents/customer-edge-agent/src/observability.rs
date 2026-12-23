use uuid::Uuid;

#[derive(Clone, Copy, Debug)]
pub enum Event {
    ControlConnected,
    ControlDisconnected,
    PublisherStarted,
    PublisherStopped,
    PublisherFailed,
    LeaseExpired,
    CertificateRenewed,
}

impl Event {
    fn as_str(self) -> &'static str {
        match self {
            Self::ControlConnected => "control_connected",
            Self::ControlDisconnected => "control_disconnected",
            Self::PublisherStarted => "publisher_started",
            Self::PublisherStopped => "publisher_stopped",
            Self::PublisherFailed => "publisher_failed",
            Self::LeaseExpired => "lease_expired",
            Self::CertificateRenewed => "certificate_renewed",
        }
    }
}

/// Emit only fixed event names and opaque camera UUIDs; never accept diagnostic text.
pub fn event(kind: Event, camera_id: Option<Uuid>) {
    match camera_id {
        Some(camera_id) => eprintln!(
            "customer_edge_agent event={} camera_id={camera_id}",
            kind.as_str()
        ),
        None => eprintln!("customer_edge_agent event={}", kind.as_str()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn event_names_are_fixed_and_do_not_accept_secret_values() {
        assert_eq!(Event::LeaseExpired.as_str(), "lease_expired");
        assert_eq!(Event::CertificateRenewed.as_str(), "certificate_renewed");
    }
}
