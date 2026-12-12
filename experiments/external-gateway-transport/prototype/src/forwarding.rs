//! Minimal agent-side TCP forwarding over accepted Yamux streams.

use crate::yamux_session::{ManagedStream, YamuxSession};
use std::{net::SocketAddr, time::Duration};
use tokio::{
    net::TcpStream,
    sync::{mpsc, watch},
    task::JoinSet,
    time::timeout,
};
use tokio_util::compat::FuturesAsyncReadCompatExt;

pub const DEFAULT_MAX_FORWARD_TASKS: usize = 64;
pub const UPSTREAM_CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
pub const FORWARD_BUFFER_BYTES: usize = 16 * 1024;

#[derive(Debug)]
pub struct ForwardResult {
    pub result: std::io::Result<(u64, u64)>,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ForwarderState {
    pub active_stream_tasks: usize,
    pub serving: bool,
    pub completion_events_reported: usize,
}

#[derive(Clone)]
pub struct ForwarderObserver(watch::Receiver<ForwarderState>);

impl ForwarderObserver {
    pub async fn wait_for_active(&mut self, min_active: usize) -> ForwarderState {
        loop {
            let state = *self.0.borrow_and_update();
            if state.active_stream_tasks >= min_active {
                return state;
            }
            self.0.changed().await.expect("forwarder observer closed");
        }
    }

    pub async fn wait_idle(&mut self) -> ForwarderState {
        loop {
            let state = *self.0.borrow_and_update();
            if state.active_stream_tasks == 0 {
                return state;
            }
            self.0.changed().await.expect("forwarder observer closed");
        }
    }

    pub async fn wait_stopped(&mut self) -> ForwarderState {
        loop {
            let state = *self.0.borrow_and_update();
            if !state.serving && state.active_stream_tasks == 0 {
                return state;
            }
            self.0.changed().await.expect("forwarder observer closed");
        }
    }

    pub async fn wait_for_reported_completions(&mut self, min_count: usize) -> ForwarderState {
        loop {
            let state = *self.0.borrow_and_update();
            if state.completion_events_reported >= min_count {
                return state;
            }
            self.0.changed().await.expect("forwarder observer closed");
        }
    }
}

#[derive(Clone)]
pub struct TcpForwarder {
    upstream: SocketAddr,
    connect_timeout: Duration,
    max_tasks: usize,
    lifecycle: watch::Sender<ForwarderState>,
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
        let (lifecycle, _) = watch::channel(ForwarderState::default());
        Self {
            upstream,
            connect_timeout,
            max_tasks,
            lifecycle,
        }
    }

    pub fn observer(&self) -> ForwarderObserver {
        ForwarderObserver(self.lifecycle.subscribe())
    }

    /// Owns the forwarding tasks and accepts new streams without blocking the Yamux driver.
    /// Completion and upstream errors are sent through a bounded event channel.
    pub async fn serve(self, session: YamuxSession, events: mpsc::Sender<ForwardResult>) {
        self.serve_until(session, events, std::future::pending())
            .await;
    }

    /// Stop admission, abort and join owned stream tasks before releasing the session.
    pub async fn serve_until<F: std::future::Future<Output = ()>>(
        self,
        mut session: YamuxSession,
        events: mpsc::Sender<ForwardResult>,
        stop: F,
    ) {
        tokio::pin!(stop);
        self.lifecycle.send_modify(|state| state.serving = true);
        let lifecycle = self.lifecycle.clone();
        let mut tasks = JoinSet::new();
        let mut accepting = true;
        while accepting || !tasks.is_empty() {
            if !accepting || tasks.len() >= self.max_tasks {
                let result = tokio::select! { biased;
                    _ = &mut stop => break,
                    result = tasks.join_next() => result,
                };
                if let Some(result) = result {
                    let event = result.unwrap_or_else(|error| ForwardResult {
                        result: Err(std::io::Error::other(format!(
                            "forward task failed: {error}"
                        ))),
                    });
                    // Completion reporting is best-effort: a full observer queue
                    // must never stop the accept loop from releasing stream tasks.
                    report_completion(&events, event, &lifecycle);
                }
                continue;
            }
            tokio::select! {
                _ = &mut stop => break,
                stream = session.accept_stream() => match stream {
                    Some(stream) => {
                        let forwarder = self.clone();
                        lifecycle.send_modify(|state| state.active_stream_tasks += 1);
                        let task_guard = ForwardTaskGuard(lifecycle.clone());
                        tasks.spawn(async move {
                            let _task_guard = task_guard;
                            forwarder.forward_stream(stream).await
                        });
                    }
                    None => accepting = false,
                },
                result = tasks.join_next(), if !tasks.is_empty() => {
                    if let Some(result) = result {
                        let event = result.unwrap_or_else(|error| ForwardResult {
                            result: Err(std::io::Error::other(format!("forward task failed: {error}"))),
                        });
                        report_completion(&events, event, &lifecycle);
                    }
                }
            }
        }
        tasks.abort_all();
        while tasks.join_next().await.is_some() {}
        lifecycle.send_modify(|state| state.serving = false);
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

fn report_completion(
    events: &mpsc::Sender<ForwardResult>,
    event: ForwardResult,
    lifecycle: &watch::Sender<ForwarderState>,
) {
    let _ = events.try_send(event);
    lifecycle.send_modify(|state| state.completion_events_reported += 1);
}

struct ForwardTaskGuard(watch::Sender<ForwarderState>);

impl Drop for ForwardTaskGuard {
    fn drop(&mut self) {
        self.0.send_modify(|state| state.active_stream_tasks -= 1);
    }
}
