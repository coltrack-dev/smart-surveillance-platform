//! A bounded byte-stream adapter for WebSocket binary messages.
//!
//! WebSocket message boundaries are deliberately hidden from the consumer.
//! The Tokio duplex buffer bounds bytes in flight in both directions. Native
//! WebSocket Ping/Pong frames are handled by the owned pumps and never enter
//! the byte stream presented to Yamux.

use futures_util::{io::*, SinkExt, StreamExt};
use std::{future::pending, time::Duration};
use tokio::{
    io as tokio_io,
    sync::watch,
    task::JoinHandle,
    time::{interval_at, sleep_until, timeout_at, Instant, MissedTickBehavior},
};
use tokio_tungstenite::{
    tungstenite::{protocol::WebSocketConfig, Message},
    WebSocketStream,
};
use tokio_util::compat::{Compat, TokioAsyncReadCompatExt};

pub const DEFAULT_BUFFER_CAPACITY: usize = 64 * 1024;
pub const MAX_MESSAGE_SIZE: usize = 64 * 1024;
pub const MAX_FRAME_SIZE: usize = 64 * 1024;
pub const MAX_OUTBOUND_BINARY_CHUNK: usize = 64 * 1024;
pub const WS_WRITE_BUFFER_SIZE: usize = 32 * 1024;
pub const WS_MAX_WRITE_BUFFER_SIZE: usize = 256 * 1024;
pub const WS_READ_BUFFER_SIZE: usize = 64 * 1024;
pub const DEFAULT_HEARTBEAT_INTERVAL: Duration = Duration::from_secs(15);
pub const DEFAULT_PONG_TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct HeartbeatConfig {
    pub interval: Duration,
    pub pong_timeout: Duration,
}

impl Default for HeartbeatConfig {
    fn default() -> Self {
        Self {
            interval: DEFAULT_HEARTBEAT_INTERVAL,
            pong_timeout: DEFAULT_PONG_TIMEOUT,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum HeartbeatConfigError {
    ZeroInterval,
    ZeroPongTimeout,
    PongTimeoutMustBeLessThanInterval,
}

impl HeartbeatConfig {
    pub fn validate(self) -> std::result::Result<Self, HeartbeatConfigError> {
        if self.interval.is_zero() {
            return Err(HeartbeatConfigError::ZeroInterval);
        }
        if self.pong_timeout.is_zero() {
            return Err(HeartbeatConfigError::ZeroPongTimeout);
        }
        if self.pong_timeout >= self.interval {
            return Err(HeartbeatConfigError::PongTimeoutMustBeLessThanInterval);
        }
        Ok(self)
    }
}

pub fn websocket_config() -> WebSocketConfig {
    WebSocketConfig::default()
        .read_buffer_size(WS_READ_BUFFER_SIZE)
        .write_buffer_size(WS_WRITE_BUFFER_SIZE)
        .max_write_buffer_size(WS_MAX_WRITE_BUFFER_SIZE)
        .max_message_size(Some(MAX_MESSAGE_SIZE))
        .max_frame_size(Some(MAX_FRAME_SIZE))
}

/// The byte-stream side of a WebSocket connection.
pub struct WsByteStream {
    io: Compat<tokio_io::DuplexStream>,
    reader_task: JoinHandle<()>,
    writer_task: JoinHandle<()>,
    tasks_remaining: watch::Receiver<usize>,
    heartbeat_stats: watch::Receiver<HeartbeatStats>,
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct HeartbeatStats {
    pub pings_sent: u64,
    pub matching_pongs_received: u64,
}

#[derive(Clone)]
pub struct WsTaskObserver {
    tasks_remaining: watch::Receiver<usize>,
    heartbeat_stats: watch::Receiver<HeartbeatStats>,
}

impl WsTaskObserver {
    pub async fn wait_terminated(mut self) {
        while *self.tasks_remaining.borrow() != 0 {
            if self.tasks_remaining.changed().await.is_err() {
                break;
            }
        }
    }

    pub fn is_terminated(&self) -> bool {
        *self.tasks_remaining.borrow() == 0
    }

    pub fn heartbeat_stats(&self) -> HeartbeatStats {
        *self.heartbeat_stats.borrow()
    }

    pub async fn wait_for_heartbeats(&mut self, pings: u64, pongs: u64) -> HeartbeatStats {
        loop {
            let stats = *self.heartbeat_stats.borrow_and_update();
            if stats.pings_sent >= pings && stats.matching_pongs_received >= pongs {
                return stats;
            }
            self.heartbeat_stats
                .changed()
                .await
                .expect("WebSocket heartbeat observer closed");
        }
    }
}

struct PumpCompletionGuard(watch::Sender<usize>);

impl Drop for PumpCompletionGuard {
    fn drop(&mut self) {
        self.0
            .send_modify(|remaining| *remaining = remaining.saturating_sub(1));
    }
}

fn handle_pong(
    data: &[u8],
    reader_outstanding: &mut watch::Receiver<Option<[u8; 16]>>,
    matching_pong: &watch::Sender<Option<[u8; 16]>>,
    heartbeat_stats: &watch::Sender<HeartbeatStats>,
) {
    let outstanding = *reader_outstanding.borrow_and_update();
    let matched = outstanding.is_some_and(|expected| data == expected);
    if let Some(expected) = outstanding {
        if matched {
            matching_pong.send_replace(Some(expected));
            heartbeat_stats.send_modify(|stats| stats.matching_pongs_received += 1);
        }
    }
}

impl WsByteStream {
    /// Adapt a WebSocket using bounded buffers and the default heartbeat.
    pub fn new<S>(websocket: WebSocketStream<S>, capacity: usize) -> Self
    where
        S: tokio_io::AsyncRead + tokio_io::AsyncWrite + Unpin + Send + 'static,
    {
        Self::new_with_heartbeat(websocket, capacity, HeartbeatConfig::default())
            .expect("the default WebSocket heartbeat configuration is valid")
    }

    /// Adapt a WebSocket using bounded buffers and a validated heartbeat.
    pub fn new_with_heartbeat<S>(
        websocket: WebSocketStream<S>,
        capacity: usize,
        heartbeat: HeartbeatConfig,
    ) -> std::result::Result<Self, HeartbeatConfigError>
    where
        S: tokio_io::AsyncRead + tokio_io::AsyncWrite + Unpin + Send + 'static,
    {
        assert!(capacity > 0, "buffer capacity must be nonzero");
        let heartbeat = heartbeat.validate()?;
        let (mut ws_sink, mut ws_source) = websocket.split();
        let (app_io, pump_io) = tokio_io::duplex(capacity);
        let (mut pump_read, mut pump_write) = tokio_io::split(pump_io);
        let (task_tx, tasks_remaining) = watch::channel(2usize);
        let (heartbeat_stats_tx, heartbeat_stats) = watch::channel(HeartbeatStats::default());
        let (stop_tx, stop_rx) = watch::channel(false);
        let (outstanding_ping_tx, outstanding_ping_rx) = watch::channel(None::<[u8; 16]>);
        let (matching_pong_tx, matching_pong_rx) = watch::channel(None::<[u8; 16]>);

        let reader_completion = task_tx.clone();
        let reader_stop = stop_rx.clone();
        let reader_stop_signal = stop_tx.clone();
        let reader_outstanding = outstanding_ping_rx;
        let reader_heartbeat_stats = heartbeat_stats_tx.clone();
        let reader_task = tokio::spawn(async move {
            let _completion = PumpCompletionGuard(reader_completion);
            let mut reader_stop = reader_stop;
            let mut reader_outstanding = reader_outstanding;
            let mut pending_binary = None;
            loop {
                let message = if let Some(data) = pending_binary.take() {
                    Some(Ok(Message::Binary(data)))
                } else {
                    tokio::select! {
                        changed = reader_stop.changed() => {
                            if changed.is_err() || *reader_stop.borrow_and_update() {
                                break;
                            }
                            continue;
                        }
                        message = ws_source.next() => message,
                    }
                };
                match message {
                    Some(Ok(Message::Binary(data))) => {
                        if data.len() > MAX_MESSAGE_SIZE {
                            break;
                        }
                        // Keep reading WebSocket control frames while this bounded
                        // application write waits for duplex-buffer capacity. Retain
                        // at most one following binary message to preserve wire order.
                        let write = tokio::time::timeout(
                            heartbeat.pong_timeout,
                            tokio_io::AsyncWriteExt::write_all(&mut pump_write, &data),
                        );
                        tokio::pin!(write);
                        let mut write_result = None;
                        loop {
                            tokio::select! {
                                biased;
                                result = &mut write => {
                                    write_result = Some(result);
                                    break;
                                }
                                changed = reader_stop.changed() => {
                                    if changed.is_err() || *reader_stop.borrow_and_update() {
                                        break;
                                    }
                                }
                                message = ws_source.next(), if pending_binary.is_none() => {
                                    match message {
                                        Some(Ok(Message::Ping(_))) => {
                                            // Tungstenite queues the automatic Pong. The
                                            // next source poll flushes it before reading.
                                        }
                                        Some(Ok(Message::Pong(data))) => handle_pong(
                                            data.as_ref(),
                                            &mut reader_outstanding,
                                            &matching_pong_tx,
                                            &reader_heartbeat_stats,
                                        ),
                                        Some(Ok(Message::Binary(next))) => pending_binary = Some(next),
                                        Some(Ok(Message::Close(_))) | None | Some(Err(_)) | Some(Ok(_)) => break,
                                    }
                                }
                            }
                        }
                        match write_result {
                            Some(Ok(Ok(()))) => {}
                            Some(Err(_)) => break,
                            Some(Ok(Err(_))) | None => break,
                        }
                    }
                    Some(Ok(Message::Ping(_))) => {
                        // Tungstenite queues and flushes the matching native Pong while
                        // reading the next frame. Do not place the control frame on Yamux.
                    }
                    Some(Ok(Message::Pong(data))) => handle_pong(
                        data.as_ref(),
                        &mut reader_outstanding,
                        &matching_pong_tx,
                        &reader_heartbeat_stats,
                    ),
                    Some(Ok(Message::Close(_))) | None | Some(Err(_)) | Some(Ok(_)) => break,
                }
            }
            let _ = tokio_io::AsyncWriteExt::shutdown(&mut pump_write).await;
            reader_stop_signal.send_replace(true);
        });

        let writer_completion = task_tx;
        let mut writer_stop = stop_rx;
        let writer_matching_pong = matching_pong_rx;
        let writer_heartbeat_stats = heartbeat_stats_tx;
        let writer_task = tokio::spawn(async move {
            let _completion = PumpCompletionGuard(writer_completion);
            let mut writer_matching_pong = writer_matching_pong;
            let mut buffer = vec![0_u8; capacity.min(MAX_OUTBOUND_BINARY_CHUNK)];
            let mut ticker = interval_at(Instant::now() + heartbeat.interval, heartbeat.interval);
            ticker.set_missed_tick_behavior(MissedTickBehavior::Skip);
            let mut outstanding: Option<([u8; 16], Instant)> = None;
            loop {
                let deadline = outstanding.map(|(_, deadline)| deadline);
                tokio::select! {
                    biased;
                    changed = writer_stop.changed() => {
                        if changed.is_err() {
                            break;
                        }
                        if *writer_stop.borrow_and_update() {
                            break;
                        }
                    }
                    changed = writer_matching_pong.changed(), if outstanding.is_some() => {
                        if changed.is_err() {
                            break;
                        }
                        let pong = *writer_matching_pong.borrow_and_update();
                        if outstanding.is_some_and(|(token, _)| pong == Some(token)) {
                            outstanding = None;
                            outstanding_ping_tx.send_replace(None);
                        }
                    }
                    _ = async {
                        if let Some(deadline) = deadline {
                            sleep_until(deadline).await;
                        } else {
                            pending::<()>().await;
                        }
                    }, if deadline.is_some() => {
                        break;
                    }
                    _ = ticker.tick(), if outstanding.is_none() => {
                        // The first crypto RNG call can initialize synchronously. Keep
                        // that work off the async executor so it cannot stall timers.
                        let token = match tokio::task::spawn_blocking(|| {
                            let mut token = [0_u8; 16];
                            aws_lc_rs::rand::fill(&mut token).map(|()| token)
                        }).await {
                            Ok(Ok(token)) => token,
                            _ => break,
                        };
                        outstanding_ping_tx.send_replace(Some(token));
                        let send_deadline = Instant::now() + heartbeat.pong_timeout;
                        match timeout_at(send_deadline, ws_sink.send(Message::Ping(token.to_vec().into()))).await {
                            Err(_) => break,
                            Ok(Err(_)) => break,
                            Ok(Ok(())) => {}
                        }
                        writer_heartbeat_stats.send_modify(|stats| stats.pings_sent += 1);
                        outstanding = Some((token, Instant::now() + heartbeat.pong_timeout));
                    }
                    read = tokio_io::AsyncReadExt::read(&mut pump_read, &mut buffer) => {
                        match read {
                            Ok(0) | Err(_) => break,
                            Ok(n) => {
                                let write_deadline = deadline.unwrap_or_else(|| Instant::now() + heartbeat.pong_timeout);
                                match timeout_at(
                                    write_deadline,
                                    ws_sink.send(Message::Binary(buffer[..n].to_vec().into())),
                                )
                                .await {
                                    Err(_) => break,
                                    Ok(Err(_)) => break,
                                    Ok(Ok(())) => {}
                                }
                            }
                        }
                    }
                }
            }
            outstanding_ping_tx.send_replace(None);
            stop_tx.send_replace(true);
            // Closing the WebSocket makes Yamux and its owner observe termination.
            let _ = timeout_at(
                Instant::now() + heartbeat.pong_timeout,
                ws_sink.send(Message::Close(None)),
            )
            .await;
        });

        Ok(Self {
            io: app_io.compat(),
            reader_task,
            writer_task,
            tasks_remaining,
            heartbeat_stats,
        })
    }

    pub fn task_observer(&self) -> WsTaskObserver {
        WsTaskObserver {
            tasks_remaining: self.tasks_remaining.clone(),
            heartbeat_stats: self.heartbeat_stats.clone(),
        }
    }

    /// Abort both pumps when the stream owner is canceled or dropped.
    pub fn abort_pumps(&self) {
        self.reader_task.abort();
        self.writer_task.abort();
    }
}

impl AsyncRead for WsByteStream {
    fn poll_read(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
        buf: &mut [u8],
    ) -> std::task::Poll<std::io::Result<usize>> {
        std::pin::Pin::new(&mut self.io).poll_read(cx, buf)
    }
}

impl AsyncWrite for WsByteStream {
    fn poll_write(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
        buf: &[u8],
    ) -> std::task::Poll<std::io::Result<usize>> {
        std::pin::Pin::new(&mut self.io).poll_write(cx, buf)
    }

    fn poll_flush(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<std::io::Result<()>> {
        std::pin::Pin::new(&mut self.io).poll_flush(cx)
    }

    fn poll_close(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<std::io::Result<()>> {
        std::pin::Pin::new(&mut self.io).poll_close(cx)
    }
}

impl Drop for WsByteStream {
    fn drop(&mut self) {
        self.abort_pumps();
    }
}
