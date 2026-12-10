//! Minimal agent-side TCP forwarding over accepted Yamux streams.

use crate::yamux_session::{ManagedStream, YamuxSession};
use std::{net::SocketAddr, time::Duration};
use tokio::{net::TcpStream, sync::mpsc, task::JoinSet, time::timeout};
use tokio_util::compat::FuturesAsyncReadCompatExt;

pub const DEFAULT_MAX_FORWARD_TASKS: usize = 64;
pub const UPSTREAM_CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
pub const FORWARD_BUFFER_BYTES: usize = 16 * 1024;

#[derive(Debug)]
pub struct ForwardResult {
    pub result: std::io::Result<(u64, u64)>,
}

#[derive(Clone, Copy)]
pub struct TcpForwarder {
    upstream: SocketAddr,
    connect_timeout: Duration,
    max_tasks: usize,
}

impl TcpForwarder {
    pub fn new(upstream: SocketAddr) -> Self {
        Self::with_limits(
            upstream,
            UPSTREAM_CONNECT_TIMEOUT,
            DEFAULT_MAX_FORWARD_TASKS,
        )
    }

    pub fn with_limits(upstream: SocketAddr, connect_timeout: Duration, max_tasks: usize) -> Self {
        assert!(max_tasks > 0, "forward task limit must be nonzero");
        Self {
            upstream,
            connect_timeout,
            max_tasks,
        }
    }

    /// Owns the forwarding tasks and accepts new streams without blocking the Yamux driver.
    /// Completion and upstream errors are sent through a bounded event channel.
    pub async fn serve(self, mut session: YamuxSession, events: mpsc::Sender<ForwardResult>) {
        let mut tasks = JoinSet::new();
        let mut accepting = true;
        while accepting || !tasks.is_empty() {
            if !accepting || tasks.len() >= self.max_tasks {
                if let Some(result) = tasks.join_next().await {
                    let event = result.unwrap_or_else(|error| ForwardResult {
                        result: Err(std::io::Error::other(format!(
                            "forward task failed: {error}"
                        ))),
                    });
                    if events.send(event).await.is_err() {
                        break;
                    }
                }
                continue;
            }
            tokio::select! {
                stream = session.accept_stream() => match stream {
                    Some(stream) => {
                        let forwarder = self;
                        tasks.spawn(async move { forwarder.forward_stream(stream).await });
                    }
                    None => accepting = false,
                },
                result = tasks.join_next(), if !tasks.is_empty() => {
                    if let Some(result) = result {
                        let event = result.unwrap_or_else(|error| ForwardResult {
                            result: Err(std::io::Error::other(format!("forward task failed: {error}"))),
                        });
                        if events.send(event).await.is_err() { break; }
                    }
                }
            }
        }
    }

    pub async fn forward_stream(self, stream: ManagedStream) -> ForwardResult {
        let upstream = match timeout(self.connect_timeout, TcpStream::connect(self.upstream)).await
        {
            Ok(Ok(stream)) => stream,
            Ok(Err(error)) => return ForwardResult { result: Err(error) },
            Err(_) => {
                return ForwardResult {
                    result: Err(std::io::Error::new(
                        std::io::ErrorKind::TimedOut,
                        "upstream connect timed out",
                    )),
                }
            }
        };
        let mut logical = stream.compat();
        let mut upstream = upstream;
        ForwardResult {
            result: tokio::io::copy_bidirectional_with_sizes(
                &mut logical,
                &mut upstream,
                FORWARD_BUFFER_BYTES,
                FORWARD_BUFFER_BYTES,
            )
            .await,
        }
    }
}
