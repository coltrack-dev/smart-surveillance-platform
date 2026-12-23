use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[derive(Clone, Debug)]
pub struct Lease {
    pub expires_at: Instant,
    pub renew_at: Instant,
}

impl Lease {
    pub fn from_server(expires_at: &str, renew_after_seconds: u64) -> anyhow::Result<Self> {
        let expires_epoch = parse_rfc3339_epoch(expires_at)?;
        let now_epoch = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs();
        anyhow::ensure!(
            expires_epoch > now_epoch,
            "server returned an expired media lease"
        );
        let lease_seconds = expires_epoch - now_epoch;
        anyhow::ensure!(
            lease_seconds <= 90,
            "server returned a media lease longer than the established 90-second contract"
        );
        anyhow::ensure!(
            (1..=30).contains(&renew_after_seconds),
            "server returned an invalid media renewal interval"
        );
        let remaining = Duration::from_secs(lease_seconds);
        let now = Instant::now();
        Ok(Self {
            expires_at: now + remaining,
            renew_at: now + remaining.min(Duration::from_secs(renew_after_seconds)),
        })
    }
}

pub fn parse_rfc3339_epoch(value: &str) -> anyhow::Result<u64> {
    let bytes = value.as_bytes();
    anyhow::ensure!(
        bytes.len() >= 20 && bytes[4] == b'-' && bytes[7] == b'-' && bytes[10] == b'T',
        "server timestamp is not RFC3339 UTC"
    );
    anyhow::ensure!(
        value.ends_with('Z'),
        "server timestamp must use UTC Z suffix"
    );
    let year = parse_part(bytes, 0, 4)? as i64;
    let month = parse_part(bytes, 5, 2)? as i64;
    let day = parse_part(bytes, 8, 2)? as i64;
    let hour = parse_part(bytes, 11, 2)? as i64;
    let minute = parse_part(bytes, 14, 2)? as i64;
    let second = parse_part(bytes, 17, 2)? as i64;
    anyhow::ensure!(
        (1..=12).contains(&month)
            && (1..=31).contains(&day)
            && hour < 24
            && minute < 60
            && second < 60,
        "server timestamp is out of range"
    );
    let adjusted_year = year - i64::from(month <= 2);
    let era = adjusted_year.div_euclid(400);
    let year_of_era = adjusted_year - era * 400;
    let month_prime = month + if month > 2 { -3 } else { 9 };
    let day_of_year = (153 * month_prime + 2) / 5 + day - 1;
    let day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
    let days = era * 146_097 + day_of_era - 719_468;
    anyhow::ensure!(days >= 0, "server timestamp predates Unix epoch");
    Ok(days as u64 * 86_400 + hour as u64 * 3_600 + minute as u64 * 60 + second as u64)
}

fn parse_part(bytes: &[u8], start: usize, len: usize) -> anyhow::Result<u32> {
    std::str::from_utf8(&bytes[start..start + len])?
        .parse()
        .map_err(Into::into)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_utc_lease_timestamp_and_rejects_non_utc() {
        assert_eq!(parse_rfc3339_epoch("1970-01-01T00:00:00Z").unwrap(), 0);
        assert_eq!(
            parse_rfc3339_epoch("2026-12-23T00:00:00Z").unwrap(),
            1_797_984_000
        );
        assert!(parse_rfc3339_epoch("2026-12-23T00:00:00+00:00").is_err());
    }
}
