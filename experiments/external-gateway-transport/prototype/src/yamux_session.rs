//! Minimal reusable owner for one Yamux connection.

use futures_util::future::poll_fn;
use std::{
    pin::Pin,
    task::{Context, Poll},
};
use tokio::sync::{mpsc, oneshot, watch, OwnedSemaphorePermit, Semaphore};
use yamux::{Config, Connection, Mode, Stream};

pub const MAX_CONCURRENT_STREAMS: usize = 64;
pub const NATIVE_YAMUX_STREAM_LIMIT: usize = 128;
pub const MAX_PENDING_OUTBOUND_STREAMS: usize = 32;
pub const MAX_QUEUED_INBOUND_STREAMS: usize = 32;
const COMMAND_CAPACITY: usize = MAX_PENDING_OUTBOUND_STREAMS;
const ACCEPTED_STREAM_CAPACITY: usize = MAX_QUEUED_INBOUND_STREAMS;

enum Command {
    Open(
        oneshot::Sender<std::result::Result<ManagedStream, &'static str>>,
        OwnedSemaphorePermit,
    ),
}

pub struct ManagedStream {
    stream: Stream,
    _permit: OwnedSemaphorePermit,
}

impl futures_util::io::AsyncRead for ManagedStream {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut [u8],
    ) -> Poll<std::io::Result<usize>> {
        Pin::new(&mut self.stream).poll_read(cx, buf)
    }
}
impl futures_util::io::AsyncWrite for ManagedStream {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<std::io::Result<usize>> {
        Pin::new(&mut self.stream).poll_write(cx, buf)
    }
    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<std::io::Result<()>> {
        Pin::new(&mut self.stream).poll_flush(cx)
    }
    fn poll_close(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<std::io::Result<()>> {
        Pin::new(&mut self.stream).poll_close(cx)
    }
}

/// Owns a Yamux connection and exposes bounded open/accept operations.
pub struct YamuxSession {
    commands: mpsc::Sender<Command>,
    accepted: mpsc::Receiver<ManagedStream>,
    admission: std::sync::Arc<Semaphore>,
    driver_terminated: watch::Receiver<bool>,
}

#[derive(Clone)]
pub struct YamuxSessionObserver(watch::Receiver<bool>);

impl YamuxSessionObserver {
    pub async fn wait_terminated(&mut self) {
        while !*self.0.borrow() {
            if self.0.changed().await.is_err() {
                break;
            }
        }
    }
}

impl YamuxSession {
    pub fn new<T>(io: T, mode: Mode) -> Self
    where
        T: futures_util::io::AsyncRead + futures_util::io::AsyncWrite + Unpin + Send + 'static,
    {
        Self::with_limits(io, mode, MAX_CONCURRENT_STREAMS, ACCEPTED_STREAM_CAPACITY)
    }

    /// Construct a session with native Yamux stream and inbound queue limits.
    pub fn with_limits<T>(
        io: T,
        mode: Mode,
        active_stream_limit: usize,
        inbound_capacity: usize,
    ) -> Self
    where
        T: futures_util::io::AsyncRead + futures_util::io::AsyncWrite + Unpin + Send + 'static,
    {
        assert!(
            active_stream_limit > 0,
            "active stream limit must be nonzero"
        );
        assert!(inbound_capacity > 0, "inbound capacity must be nonzero");
        let mut config = Config::default();
        config.set_max_num_streams(NATIVE_YAMUX_STREAM_LIMIT);
        config.set_max_connection_receive_window(Some(
            NATIVE_YAMUX_STREAM_LIMIT * yamux::DEFAULT_CREDIT as usize,
        ));
        let mut connection = Connection::new(io, config, mode);
        let admission = std::sync::Arc::new(Semaphore::new(active_stream_limit));
        let driver_admission = admission.clone();
        let (commands, mut command_rx) = mpsc::channel::<Command>(COMMAND_CAPACITY);
        let (accepted_tx, accepted) = mpsc::channel::<ManagedStream>(inbound_capacity);
        let (terminated_tx, driver_terminated) = watch::channel(false);

        tokio::spawn(async move {
            enum Progress {
                Opened(
                    Stream,
                    oneshot::Sender<std::result::Result<ManagedStream, &'static str>>,
                    OwnedSemaphorePermit,
                ),
                OpenRejected,
                OpenCancelled,
                Accepted(Stream),
                Closed,
            }

            let mut pending_open: Option<(
                oneshot::Sender<std::result::Result<ManagedStream, &'static str>>,
                OwnedSemaphorePermit,
            )> = None;
            loop {
                tokio::select! {
                    command = command_rx.recv(), if pending_open.is_none() => match command {
                        Some(Command::Open(reply, permit)) => pending_open = Some((reply, permit)),
                        None => { let _ = poll_fn(|cx| connection.poll_close(cx)).await; break; }
                    },
                    progress = poll_fn(|cx| {
                        if pending_open.as_ref().is_some_and(|(reply, _)| reply.is_closed()) {
                            pending_open.take();
                            return Poll::Ready(Progress::OpenCancelled);
                        }
                        if pending_open.is_some() {
                            match connection.poll_new_outbound(cx) {
                                Poll::Ready(Ok(stream)) => {
                                    let (reply, permit) = pending_open.take().unwrap();
                                    return Poll::Ready(Progress::Opened(stream, reply, permit));
                                }
                                Poll::Ready(Err(_)) => return Poll::Ready(Progress::OpenRejected),
                                Poll::Pending => {}
                            }
                        }
                        match connection.poll_next_inbound(cx) {
                            Poll::Ready(Some(Ok(stream))) => Poll::Ready(Progress::Accepted(stream)),
                            Poll::Ready(Some(Err(_))) | Poll::Ready(None) => Poll::Ready(Progress::Closed),
                            Poll::Pending => Poll::Pending,
                        }
                    }) => match progress {
                        Progress::Opened(stream, reply, permit) => {
                            let managed = ManagedStream { stream, _permit: permit };
                            let _ = reply.send(Ok(managed));
                        },
                        Progress::OpenRejected => if let Some((reply, permit)) = pending_open.take() { drop(permit); let _ = reply.send(Err("native Yamux hard limit reached")); },
                        Progress::OpenCancelled => {},
                        Progress::Accepted(stream) => match driver_admission.clone().try_acquire_owned() {
                            Ok(permit) => match accepted_tx.try_send(ManagedStream { stream, _permit: permit }) {
                            Ok(()) => {}
                            Err(mpsc::error::TrySendError::Full(rejected)) => drop(rejected),
                            Err(mpsc::error::TrySendError::Closed(rejected)) => { drop(rejected); break; }
                            },
                            Err(_) => drop(stream),
                        },
                        Progress::Closed => break,
                    }
                }
            }
            let _ = terminated_tx.send(true);
        });

        Self {
            commands,
            accepted,
            admission,
            driver_terminated,
        }
    }

    /// Request one outbound stream. The caller must write nonempty data before
    /// waiting for the peer to accept it: Yamux 0.13.10 emits SYN lazily on the
    /// first stream write, so waiting for remote acceptance first can deadlock.
    pub async fn open_stream(&self) -> Result<ManagedStream, &'static str> {
        let permit = self
            .admission
            .clone()
            .try_acquire_owned()
            .map_err(|_| "application stream limit reached")?;
        let (reply, response) = oneshot::channel();
        self.commands
            .send(Command::Open(reply, permit))
            .await
            .map_err(|_| "session closed")?;
        response.await.map_err(|_| "session closed")?
    }

    pub async fn accept_stream(&mut self) -> Option<ManagedStream> {
        self.accepted.recv().await
    }

    pub async fn wait_terminated(&self) {
        self.observer().wait_terminated().await;
    }

    pub fn observer(&self) -> YamuxSessionObserver {
        YamuxSessionObserver(self.driver_terminated.clone())
    }

    pub fn available_stream_permits(&self) -> usize {
        self.admission.available_permits()
    }
}
