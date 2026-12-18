//! Метрики агента в текстовом формате Prometheus.

use anyhow::Result;
use prometheus::{Encoder, GaugeVec, HistogramVec, IntCounter, IntCounterVec, IntGauge, IntGaugeVec, Opts, Registry, TextEncoder};
use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::time::Instant;

/// Набор metric handles.
///
/// Клонирование handle не создаёт новую метрику: копии указывают на один и тот
/// же внутренний atomic-счётчик, поэтому их можно передавать в async-задачи.
#[derive(Clone)]
pub struct Metrics {
    registry: Registry,
    pub active_pipelines: IntGauge,
    pub process_starts: IntCounter,
    pub process_failures: IntCounter,
    pub reconnects: IntCounter,
    pub progress_updates: IntCounter,
    pub output_readiness_successes: IntCounter,
    pub output_readiness_failures: IntCounter,
    pub output_health_successes: IntCounter,
    pub output_health_failures: IntCounter,
    pub output_stalls: IntCounter,
    pub last_progress_timestamp_seconds: IntGauge,
    camera_running: IntGaugeVec,
    camera_restarts: IntCounterVec,
    camera_failed_starts: IntCounterVec,
    camera_exits: IntCounterVec,
    camera_progress_timestamp: IntGaugeVec,
    camera_output_ready: IntGaugeVec,
    camera_cpu_seconds: GaugeVec,
    camera_cpu_utilization: GaugeVec,
    camera_rss_bytes: IntGaugeVec,
    camera_uptime_seconds: GaugeVec,
    camera_ids: Arc<Mutex<HashSet<String>>>,
    recovery_started: Arc<Mutex<HashMap<String, Instant>>>,
    recovery_state: IntGaugeVec,
    recovery_failures: IntCounterVec,
    recovery_successes: IntCounterVec,
    recovery_duration: HistogramVec,
    failure_timestamp: IntGaugeVec,
    recovery_timestamp: IntGaugeVec,
}

impl Metrics {
    pub fn new() -> Result<Self> {
        // Отдельный Registry не загрязняет глобальный реестр процесса и делает
        // набор экспортируемых метрик полностью явным.
        let registry = Registry::new();
        let active_pipelines = IntGauge::new(
            "video_ingest_active_pipelines",
            "Number of currently registered video pipelines",
        )?;
        let process_starts = IntCounter::new(
            "video_ingest_process_starts_total",
            "Number of FFmpeg process starts",
        )?;
        let process_failures = IntCounter::new(
            "video_ingest_process_failures_total",
            "Number of unsuccessful FFmpeg exits or spawn failures",
        )?;
        let reconnects = IntCounter::new(
            "video_ingest_reconnects_total",
            "Number of FFmpeg reconnect attempts",
        )?;
        let progress_updates = IntCounter::new(
            "video_ingest_progress_updates_total",
            "Number of FFmpeg output progress updates",
        )?;
        let output_readiness_successes = IntCounter::new(
            "video_ingest_output_readiness_successes_total",
            "Number of published RTSP outputs confirmed by ffprobe",
        )?;
        let output_readiness_failures = IntCounter::new(
            "video_ingest_output_readiness_failures_total",
            "Number of published RTSP outputs that missed their readiness deadline",
        )?;
        let output_health_successes = IntCounter::new(
            "video_ingest_output_health_successes_total",
            "Number of periodic published RTSP output checks that succeeded",
        )?;
        let output_health_failures = IntCounter::new(
            "video_ingest_output_health_failures_total",
            "Number of periodic published RTSP output checks that failed",
        )?;
        let output_stalls = IntCounter::new(
            "video_ingest_output_stalls_total",
            "Number of FFmpeg processes restarted because output stopped advancing",
        )?;
        let last_progress_timestamp_seconds = IntGauge::new(
            "video_ingest_last_progress_timestamp_seconds",
            "Unix timestamp of the most recent FFmpeg output progress update",
        )?;
        let camera_running = IntGaugeVec::new(Opts::new("video_ingest_camera_process_running", "FFmpeg process exists (not source or output health)"), &["camera_id"])?;
        let camera_restarts = IntCounterVec::new(Opts::new("video_ingest_camera_process_restarts_total", "FFmpeg restart attempts"), &["camera_id"])?;
        let camera_failed_starts = IntCounterVec::new(Opts::new("video_ingest_camera_process_failed_starts_total", "FFmpeg spawn or startup failures"), &["camera_id"])?;
        let camera_exits = IntCounterVec::new(Opts::new("video_ingest_camera_process_exits_total", "FFmpeg exits by bounded reason"), &["camera_id", "reason"])?;
        let camera_progress_timestamp = IntGaugeVec::new(Opts::new("video_ingest_camera_last_progress_timestamp_seconds", "Unix time of last FFmpeg progress block; processing activity only"), &["camera_id"])?;
        let camera_output_ready = IntGaugeVec::new(Opts::new("video_ingest_camera_published_output_ready", "Published RTSP output probe succeeded (not source health)"), &["camera_id"])?;
        let camera_cpu_seconds = GaugeVec::new(Opts::new("video_ingest_camera_process_cpu_seconds_total", "CPU seconds for current FFmpeg process; resets on restart"), &["camera_id"])?;
        let camera_cpu_utilization = GaugeVec::new(Opts::new("video_ingest_camera_process_cpu_utilization_ratio", "CPU cores used by current FFmpeg process between samples"), &["camera_id"])?;
        let camera_rss_bytes = IntGaugeVec::new(Opts::new("video_ingest_camera_process_resident_memory_bytes", "Current FFmpeg resident memory"), &["camera_id"])?;
        let camera_uptime_seconds = GaugeVec::new(Opts::new("video_ingest_camera_process_uptime_seconds", "Current FFmpeg process uptime"), &["camera_id"])?;
        let recovery_state = IntGaugeVec::new(Opts::new("video_ingest_camera_recovery_in_progress", "Automatic recovery interval is active"), &["camera_id"])?;
        let recovery_failures = IntCounterVec::new(Opts::new("video_ingest_camera_recovery_failures_total", "Bounded detected failure categories; repeated events during one outage are counted once"), &["camera_id", "reason"])?;
        let recovery_successes = IntCounterVec::new(Opts::new("video_ingest_camera_recovery_successes_total", "Recovery intervals completed after published output readiness"), &["camera_id"])?;
        let recovery_duration = HistogramVec::new(Opts::new("video_ingest_camera_recovery_duration_seconds", "Monotonic time from detected outage to confirmed published output readiness").into(), &["camera_id"])?;
        let failure_timestamp = IntGaugeVec::new(Opts::new("video_ingest_camera_last_failure_timestamp_seconds", "Unix timestamp of last automatic recovery failure"), &["camera_id"])?;
        let recovery_timestamp = IntGaugeVec::new(Opts::new("video_ingest_camera_last_recovery_timestamp_seconds", "Unix timestamp of last confirmed recovery"), &["camera_id"])?;

        // Registry хранит trait object в heap (`Box`). Handle оставляем в
        // структуре, чтобы затем вызывать inc/dec из менеджера.
        registry.register(Box::new(active_pipelines.clone()))?;
        registry.register(Box::new(process_starts.clone()))?;
        registry.register(Box::new(process_failures.clone()))?;
        registry.register(Box::new(reconnects.clone()))?;
        registry.register(Box::new(progress_updates.clone()))?;
        registry.register(Box::new(output_readiness_successes.clone()))?;
        registry.register(Box::new(output_readiness_failures.clone()))?;
        registry.register(Box::new(output_health_successes.clone()))?;
        registry.register(Box::new(output_health_failures.clone()))?;
        registry.register(Box::new(output_stalls.clone()))?;
        registry.register(Box::new(last_progress_timestamp_seconds.clone()))?;
        registry.register(Box::new(camera_running.clone()))?;
        registry.register(Box::new(camera_restarts.clone()))?;
        registry.register(Box::new(camera_failed_starts.clone()))?;
        registry.register(Box::new(camera_exits.clone()))?;
        registry.register(Box::new(camera_progress_timestamp.clone()))?;
        registry.register(Box::new(camera_output_ready.clone()))?;
        registry.register(Box::new(camera_cpu_seconds.clone()))?;
        registry.register(Box::new(camera_cpu_utilization.clone()))?;
        registry.register(Box::new(camera_rss_bytes.clone()))?;
        registry.register(Box::new(camera_uptime_seconds.clone()))?;
        registry.register(Box::new(recovery_state.clone()))?;
        registry.register(Box::new(recovery_failures.clone()))?;
        registry.register(Box::new(recovery_successes.clone()))?;
        registry.register(Box::new(recovery_duration.clone()))?;
        registry.register(Box::new(failure_timestamp.clone()))?;
        registry.register(Box::new(recovery_timestamp.clone()))?;

        Ok(Self {
            registry,
            active_pipelines,
            process_starts,
            process_failures,
            reconnects,
            progress_updates,
            output_readiness_successes,
            output_readiness_failures,
            output_health_successes,
            output_health_failures,
            output_stalls,
            last_progress_timestamp_seconds,
            camera_running, camera_restarts, camera_failed_starts, camera_exits, camera_progress_timestamp, camera_output_ready, camera_cpu_seconds, camera_cpu_utilization, camera_rss_bytes, camera_uptime_seconds, camera_ids: Arc::new(Mutex::new(HashSet::new())), recovery_started: Arc::new(Mutex::new(HashMap::new())), recovery_state, recovery_failures, recovery_successes, recovery_duration, failure_timestamp, recovery_timestamp,
        })
    }

    /// Собирает текущие значения и кодирует их для ответа `GET /metrics`.
    pub fn encode(&self) -> Result<String> {
        let families = self.registry.gather();
        let mut buffer = Vec::new();
        TextEncoder::new().encode(&families, &mut buffer)?;
        Ok(String::from_utf8(buffer)?)
    }

    /// Учитывает heartbeat FFmpeg и сохраняет время последнего progress агента.
    pub fn record_progress(&self) {
        self.progress_updates.inc();
        let timestamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        self.last_progress_timestamp_seconds
            .set(i64::try_from(timestamp).unwrap_or(i64::MAX));
    }

    pub fn track_camera(&self, id: &str) -> bool { let mut ids=self.camera_ids.lock().unwrap_or_else(|e| e.into_inner()); if ids.len() >= 256 && !ids.contains(id) { return false; } ids.insert(id.to_owned()); true }
    pub fn remove_camera(&self,id:&str) { let _=self.camera_running.remove_label_values(&[id]); let _=self.camera_restarts.remove_label_values(&[id]); let _=self.camera_failed_starts.remove_label_values(&[id]); let _=self.camera_progress_timestamp.remove_label_values(&[id]); let _=self.camera_output_ready.remove_label_values(&[id]); for reason in ["clean","nonzero","signal","spawn","timeout","output_unavailable","stalled","unknown","process_exit","processing_stalled"] { let _=self.camera_exits.remove_label_values(&[id,reason]); let _=self.recovery_failures.remove_label_values(&[id,reason]); } let _=self.recovery_state.remove_label_values(&[id]); let _=self.recovery_successes.remove_label_values(&[id]); let _=self.recovery_duration.remove_label_values(&[id]); let _=self.failure_timestamp.remove_label_values(&[id]); let _=self.recovery_timestamp.remove_label_values(&[id]); self.recovery_started.lock().unwrap_or_else(|e|e.into_inner()).remove(id); self.camera_ids.lock().unwrap_or_else(|e|e.into_inner()).remove(id); }
    pub fn set_process_stats(&self,id:&str,cpu:f64,utilization:Option<f64>,rss:i64,uptime:f64){if self.tracked(id){self.camera_cpu_seconds.with_label_values(&[id]).set(cpu);if let Some(value)=utilization{self.camera_cpu_utilization.with_label_values(&[id]).set(value)}else{let _=self.camera_cpu_utilization.remove_label_values(&[id]);}self.camera_rss_bytes.with_label_values(&[id]).set(rss);self.camera_uptime_seconds.with_label_values(&[id]).set(uptime)}}
    pub fn clear_process_stats(&self,id:&str){let _=self.camera_cpu_seconds.remove_label_values(&[id]);let _=self.camera_cpu_utilization.remove_label_values(&[id]);let _=self.camera_rss_bytes.remove_label_values(&[id]);let _=self.camera_uptime_seconds.remove_label_values(&[id]);}
    pub fn begin_recovery(&self,id:&str,reason:&str){if !self.tracked(id){return} let mut active=self.recovery_started.lock().unwrap_or_else(|e|e.into_inner()); if active.contains_key(id){return} active.insert(id.to_owned(),Instant::now()); self.recovery_state.with_label_values(&[id]).set(1); self.recovery_failures.with_label_values(&[id,reason]).inc(); self.failure_timestamp.with_label_values(&[id]).set(epoch_seconds());}
    pub fn complete_recovery(&self,id:&str){if !self.tracked(id){return} let start=self.recovery_started.lock().unwrap_or_else(|e|e.into_inner()).remove(id); if let Some(start)=start { self.recovery_duration.with_label_values(&[id]).observe(start.elapsed().as_secs_f64()); self.recovery_successes.with_label_values(&[id]).inc(); self.recovery_state.with_label_values(&[id]).set(0); self.recovery_timestamp.with_label_values(&[id]).set(epoch_seconds()); }}
    fn tracked(&self,id:&str)->bool{self.camera_ids.lock().unwrap_or_else(|e|e.into_inner()).contains(id)}
    pub fn set_running(&self,id:&str,v:i64){if self.tracked(id){self.camera_running.with_label_values(&[id]).set(v)}}
    pub fn set_output_ready(&self,id:&str,v:i64){if self.tracked(id){self.camera_output_ready.with_label_values(&[id]).set(v)}}
    pub fn progress_camera(&self,id:&str){if self.tracked(id){let t=SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs() as i64;self.camera_progress_timestamp.with_label_values(&[id]).set(t)}}
    pub fn restart_camera(&self,id:&str){if self.tracked(id){self.camera_restarts.with_label_values(&[id]).inc()}}
    pub fn failed_start(&self,id:&str){if self.tracked(id){self.camera_failed_starts.with_label_values(&[id]).inc()}}
    pub fn exit_camera(&self,id:&str,reason:&str){if self.tracked(id){self.camera_exits.with_label_values(&[id,reason]).inc()}}
}

fn epoch_seconds()->i64{SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs().try_into().unwrap_or(i64::MAX)}

#[cfg(test)]
mod tests {
    use super::Metrics;

    #[test]
    fn per_camera_lifecycle_counters_persist_until_explicit_cleanup() {
        let metrics = Metrics::new().unwrap();
        assert!(metrics.track_camera("camera-a"));
        metrics.set_running("camera-a", 1);
        metrics.progress_camera("camera-a");
        metrics.set_output_ready("camera-a", 1);
        metrics.restart_camera("camera-a");
        metrics.failed_start("camera-a");
        metrics.exit_camera("camera-a", "nonzero");
        // A new FFmpeg process resets only process gauges, preserving camera counters.
        metrics.set_running("camera-a", 0);
        metrics.set_output_ready("camera-a", 0);
        let scrape = metrics.encode().unwrap();
        assert!(scrape.contains("video_ingest_camera_process_restarts_total{camera_id=\"camera-a\"} 1"));
        assert!(scrape.contains("video_ingest_camera_process_failed_starts_total{camera_id=\"camera-a\"} 1"));
        assert!(scrape.contains("video_ingest_camera_process_exits_total{camera_id=\"camera-a\",reason=\"nonzero\"} 1"));
        assert!(scrape.contains("video_ingest_camera_process_running{camera_id=\"camera-a\"} 0"));
        metrics.remove_camera("camera-a");
        metrics.set_running("camera-a", 1); // Delayed supervisor updates cannot recreate removed series.
        let scrape = metrics.encode().unwrap();
        assert!(!scrape.contains("camera_id=\"camera-a\""));
    }

    #[test]
    fn camera_series_are_isolated_and_cardinality_overflow_is_fail_open() {
        let metrics = Metrics::new().unwrap();
        for id in 0..256 { assert!(metrics.track_camera(&format!("camera-{id}"))); }
        assert!(!metrics.track_camera("camera-overflow"));
        metrics.set_running("camera-overflow", 1);
        metrics.set_running("camera-1", 1);
        metrics.restart_camera("camera-1");
        metrics.restart_camera("camera-2");
        let scrape = metrics.encode().unwrap();
        assert!(scrape.contains("camera_id=\"camera-1\"} 1"));
        assert!(scrape.contains("camera_id=\"camera-2\"} 1"));
        assert!(!scrape.contains("camera-overflow"));
    }

    #[test]
    fn recovery_is_one_interval_until_ready_and_isolated_per_camera() {
        let metrics = Metrics::new().unwrap();
        assert!(metrics.track_camera("a")); assert!(metrics.track_camera("b"));
        metrics.begin_recovery("a", "process_exit");
        metrics.begin_recovery("a", "output_unavailable");
        metrics.begin_recovery("b", "processing_stalled");
        metrics.complete_recovery("a");
        metrics.complete_recovery("a");
        let scrape=metrics.encode().unwrap();
        assert!(scrape.contains("video_ingest_camera_recovery_successes_total{camera_id=\"a\"} 1"));
        assert!(scrape.contains("video_ingest_camera_recovery_in_progress{camera_id=\"b\"} 1"));
        assert!(scrape.contains("video_ingest_camera_recovery_failures_total{camera_id=\"a\",reason=\"process_exit\"} 1"));
        metrics.remove_camera("b");
        metrics.begin_recovery("b", "process_exit");
        assert!(!metrics.encode().unwrap().contains("camera_id=\"b\""));
    }
}
