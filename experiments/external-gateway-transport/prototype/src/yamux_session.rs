//! Minimal reusable owner for one Yamux connection.

use futures_util::future::poll_fn;
use std::task::Poll;
use tokio::sync::{mpsc, oneshot};
use yamux::{Connection, Stream};

pub const MAX_CONCURRENT_STREAMS: usize = 64;
pub const MAX_PENDING_OUTBOUND_STREAMS: usize = 32;
pub const MAX_QUEUED_INBOUND_STREAMS: usize = 32;
const COMMAND_CAPACITY: usize = MAX_PENDING_OUTBOUND_STREAMS;
const ACCEPTED_STREAM_CAPACITY: usize = MAX_QUEUED_INBOUND_STREAMS;

enum Command {
    Open(oneshot::Sender<Stream>),
}

/// Owns a Yamux connection and exposes bounded open/accept operations.
pub struct YamuxSession {
    commands: mpsc::Sender<Command>,
    accepted: mpsc::Receiver<Stream>,
}

impl YamuxSession {
    pub fn new<T>(connection: Connection<T>) -> Self
    where
        T: futures_util::io::AsyncRead + futures_util::io::AsyncWrite + Unpin + Send + 'static,
    {
        Self::with_inbound_capacity(connection, ACCEPTED_STREAM_CAPACITY)
    }

    /// Construct a session with a bounded accepted-stream queue.
    pub fn with_inbound_capacity<T>(mut connection: Connection<T>, inbound_capacity: usize) -> Self
    where
        T: futures_util::io::AsyncRead + futures_util::io::AsyncWrite + Unpin + Send + 'static,
    {
        assert!(inbound_capacity > 0, "inbound capacity must be nonzero");
        let (commands, mut command_rx) = mpsc::channel::<Command>(COMMAND_CAPACITY);
        let (accepted_tx, accepted) = mpsc::channel::<Stream>(inbound_capacity);

        tokio::spawn(async move {
            enum Progress {
                Opened(Stream),
                Accepted(Stream),
                Closed,
            }

            let mut pending_open = None;
            loop {
                tokio::select! {
                    command = command_rx.recv(), if pending_open.is_none() => match command {
                        Some(Command::Open(reply)) => pending_open = Some(reply),
                        None => { let _ = poll_fn(|cx| connection.poll_close(cx)).await; break; }
                    },
                    progress = poll_fn(|cx| {
                        if pending_open.is_some() {
                            if let Poll::Ready(Ok(stream)) = connection.poll_new_outbound(cx) {
                                return Poll::Ready(Progress::Opened(stream));
                            }
                        }
                        match connection.poll_next_inbound(cx) {
                            Poll::Ready(Some(Ok(stream))) => Poll::Ready(Progress::Accepted(stream)),
                            Poll::Ready(Some(Err(_))) | Poll::Ready(None) => Poll::Ready(Progress::Closed),
                            Poll::Pending => Poll::Pending,
                        }
                    }) => match progress {
                        Progress::Opened(stream) => if let Some(reply) = pending_open.take() { let _ = reply.send(stream); },
                        Progress::Accepted(stream) => match accepted_tx.try_send(stream) {
                            Ok(()) => {}
                            Err(mpsc::error::TrySendError::Full(rejected)) => drop(rejected),
                            Err(mpsc::error::TrySendError::Closed(rejected)) => { drop(rejected); break; }
                        },
                        Progress::Closed => break,
                    }
                }
            }
        });

        Self { commands, accepted }
    }

    /// Request one outbound stream. The caller must write nonempty data before
    /// waiting for the peer to accept it: Yamux 0.13.10 emits SYN lazily on the
    /// first stream write, so waiting for remote acceptance first can deadlock.
    pub async fn open_stream(&self) -> Result<Stream, &'static str> {
        let (reply, response) = oneshot::channel();
        self.commands
            .send(Command::Open(reply))
            .await
            .map_err(|_| "session closed")?;
        response.await.map_err(|_| "session closed")
    }

    pub async fn accept_stream(&mut self) -> Option<Stream> {
        self.accepted.recv().await
    }
}
