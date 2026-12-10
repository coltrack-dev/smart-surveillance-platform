//! Minimal reusable owner for one Yamux connection.

use futures_util::future::poll_fn;
use std::task::Poll;
use tokio::sync::{mpsc, oneshot};
use yamux::{Connection, Stream};

const COMMAND_CAPACITY: usize = 8;
const ACCEPTED_STREAM_CAPACITY: usize = 8;

enum Command {
    Open(oneshot::Sender<Stream>),
}

/// Owns a Yamux connection and exposes bounded open/accept operations.
pub struct YamuxSession {
    commands: mpsc::Sender<Command>,
    accepted: mpsc::Receiver<Stream>,
}

impl YamuxSession {
    pub fn new<T>(mut connection: Connection<T>) -> Self
    where
        T: futures_util::io::AsyncRead + futures_util::io::AsyncWrite + Unpin + Send + 'static,
    {
        let (commands, mut command_rx) = mpsc::channel::<Command>(COMMAND_CAPACITY);
        let (accepted_tx, accepted) = mpsc::channel::<Stream>(ACCEPTED_STREAM_CAPACITY);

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
                        Progress::Accepted(stream) => if accepted_tx.send(stream).await.is_err() { break; },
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
