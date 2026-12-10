//! A bounded byte-stream adapter for WebSocket binary messages.
//!
//! WebSocket message boundaries are deliberately hidden from the consumer.
//! The Tokio duplex buffer bounds bytes in flight in both directions; a
//! message larger than that buffer is forwarded incrementally with backpressure.

use futures_util::{io::*, SinkExt, StreamExt};
use tokio::{io as tokio_io, sync::watch, task::JoinHandle};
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
}

#[derive(Clone)]
pub struct WsTaskObserver(watch::Receiver<usize>);

impl WsTaskObserver {
    pub async fn wait_terminated(mut self) {
        while *self.0.borrow() != 0 {
            if self.0.changed().await.is_err() {
                break;
            }
        }
    }
}

impl WsByteStream {
    /// Adapt a WebSocket using explicitly bounded in-flight buffers.
    pub fn new<S>(websocket: WebSocketStream<S>, capacity: usize) -> Self
    where
        S: tokio_io::AsyncRead + tokio_io::AsyncWrite + Unpin + Send + 'static,
    {
        assert!(capacity > 0, "buffer capacity must be nonzero");
        let (mut ws_sink, mut ws_source) = websocket.split();
        let (app_io, pump_io) = tokio_io::duplex(capacity);
        let (mut pump_read, mut pump_write) = tokio_io::split(pump_io);
        let (task_tx, tasks_remaining) = watch::channel(2usize);

        let reader_tx = task_tx.clone();
        let reader_task = tokio::spawn(async move {
            loop {
                match ws_source.next().await {
                    Some(Ok(Message::Binary(data))) => {
                        if data.len() > MAX_MESSAGE_SIZE {
                            break;
                        }
                        if tokio_io::AsyncWriteExt::write_all(&mut pump_write, &data)
                            .await
                            .is_err()
                        {
                            break;
                        }
                    }
                    Some(Ok(Message::Ping(_))) | Some(Ok(Message::Pong(_))) => {}
                    Some(Ok(Message::Close(_))) | None | Some(Err(_)) => break,
                    Some(Ok(_)) => break,
                }
            }
            let _ = tokio_io::AsyncWriteExt::shutdown(&mut pump_write).await;
            reader_tx.send_modify(|remaining| *remaining -= 1);
        });

        let writer_tx = task_tx;
        let writer_task = tokio::spawn(async move {
            let mut buffer = vec![0_u8; capacity.min(MAX_OUTBOUND_BINARY_CHUNK)];
            loop {
                match tokio_io::AsyncReadExt::read(&mut pump_read, &mut buffer).await {
                    Ok(0) | Err(_) => break,
                    Ok(n) => {
                        if ws_sink
                            .send(Message::Binary(buffer[..n].to_vec().into()))
                            .await
                            .is_err()
                        {
                            break;
                        }
                    }
                }
            }
            let _ = ws_sink.send(Message::Close(None)).await;
            writer_tx.send_modify(|remaining| *remaining -= 1);
        });

        Self {
            io: app_io.compat(),
            reader_task,
            writer_task,
            tasks_remaining,
        }
    }

    pub fn task_observer(&self) -> WsTaskObserver {
        WsTaskObserver(self.tasks_remaining.clone())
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
