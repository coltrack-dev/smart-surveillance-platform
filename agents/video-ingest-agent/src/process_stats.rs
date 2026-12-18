//! Lightweight Linux `/proc` reader for an already supervised child process.

use std::{fs, io};

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ProcessStats {
    pub identity_start_ticks: u64,
    pub cpu_seconds: f64,
    pub rss_bytes: u64,
    pub uptime_seconds: f64,
}

pub fn identity_matches(expected_start_ticks: u64, actual_start_ticks: u64) -> bool { expected_start_ticks == actual_start_ticks }
pub fn cpu_utilization(previous_cpu: f64, current_cpu: f64, elapsed_seconds: f64) -> Option<f64> {
    if !elapsed_seconds.is_finite() || elapsed_seconds <= 0.0 || !previous_cpu.is_finite() || !current_cpu.is_finite() || current_cpu < previous_cpu { return None; }
    Some((current_cpu - previous_cpu) / elapsed_seconds)
}

pub fn read(pid: u32) -> io::Result<ProcessStats> {
    let stat = fs::read_to_string(format!("/proc/{pid}/stat"))?;
    parse(&stat, page_size(), clock_ticks_per_second())
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "malformed process stat"))
}

fn parse(stat: &str, page_size: u64, ticks_per_second: u64) -> Option<ProcessStats> {
    // comm is parenthesized and may contain spaces or parentheses; fields after its final ')' start at field 3.
    let fields: Vec<_> = stat.rsplit_once(") ")?.1.split_whitespace().collect();
    let user_ticks: u64 = fields.get(11)?.parse().ok()?; // field 14
    let system_ticks: u64 = fields.get(12)?.parse().ok()?; // field 15
    let start_ticks: u64 = fields.get(19)?.parse().ok()?; // field 22
    let rss_pages: i64 = fields.get(21)?.parse().ok()?; // field 24
    if ticks_per_second == 0 || page_size == 0 || rss_pages < 0 { return None; }
    let uptime_ticks = fs::read_to_string("/proc/uptime").ok()?.split_whitespace().next()?.parse::<f64>().ok()? * ticks_per_second as f64;
    let cpu_seconds = (user_ticks + system_ticks) as f64 / ticks_per_second as f64;
    Some(ProcessStats { identity_start_ticks: start_ticks, cpu_seconds, rss_bytes: rss_pages as u64 * page_size, uptime_seconds: (uptime_ticks - start_ticks as f64).max(0.0) / ticks_per_second as f64 })
}

fn page_size() -> u64 { unsafe { libc::sysconf(libc::_SC_PAGESIZE).max(1) as u64 } }
fn clock_ticks_per_second() -> u64 { unsafe { libc::sysconf(libc::_SC_CLK_TCK).max(1) as u64 } }

#[cfg(test)]
mod tests {
    use super::parse;
    #[test]
    fn parses_linux_process_fields_and_converts_ticks_and_pages() {
        let mut fields = vec!["S".to_string(); 22];
        fields[11] = "100".into(); fields[12] = "50".into(); fields[19] = "200".into(); fields[21] = "3".into();
        let stat = format!("123 (name with spaces) {}", fields.join(" "));
        let value = parse(&stat, 4096, 100).unwrap();
        assert_eq!(value.cpu_seconds, 1.5);
        assert_eq!(value.rss_bytes, 12288);
        assert_eq!(value.identity_start_ticks, 200);
    }

    #[test]
    fn rejects_malformed_stats() { assert!(parse("broken", 4096, 100).is_none()); }

    #[test]
    fn detects_pid_reuse_by_start_time_identity() { assert!(super::identity_matches(10,10)); assert!(!super::identity_matches(10,11)); }

    #[test]
    fn disappearing_process_returns_not_found() { assert_eq!(super::read(u32::MAX).unwrap_err().kind(), std::io::ErrorKind::NotFound); }

    #[test]
    fn computes_cpu_cores_between_monotonic_samples() { assert_eq!(super::cpu_utilization(2.0,3.5,5.0),Some(0.3)); assert_eq!(super::cpu_utilization(3.5,3.0,1.0),None); }
}
