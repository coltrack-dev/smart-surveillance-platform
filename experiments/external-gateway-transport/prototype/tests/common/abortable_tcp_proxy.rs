use std::net::SocketAddr;
use tokio::{
    io::copy_bidirectional,
    net::{TcpListener, TcpStream},
    sync::oneshot,
    task::JoinHandle,
    time::{timeout, Duration},
};

pub struct AbortableTcpProxy {
    abort: Option<oneshot::Sender<()>>,
    task: JoinHandle<()>,
}

impl AbortableTcpProxy {
    pub async fn start(target: SocketAddr) -> (SocketAddr, Self) {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        (
            address,
            Self::start_on(std::sync::Arc::new(listener), target),
        )
    }

    /// Reuse a listener across sequential physical connections.
    pub fn start_on(listener: std::sync::Arc<TcpListener>, target: SocketAddr) -> Self {
        let (abort, mut aborted) = oneshot::channel();
        let task = tokio::spawn(async move {
            let (mut downstream, _) = tokio::select! {
                result = listener.accept() => match result { Ok(value) => value, Err(_) => return },
                _ = &mut aborted => return,
            };
            let mut upstream = tokio::select! {
                result = TcpStream::connect(target) => match result { Ok(value) => value, Err(_) => return },
                _ = &mut aborted => return,
            };
            tokio::select! {
                _ = &mut aborted => {}
                _ = copy_bidirectional(&mut downstream, &mut upstream) => {}
            }
            // Aborting drops both TCP sockets without sending protocol shutdown.
        });
        Self {
            abort: Some(abort),
            task,
        }
    }

    pub async fn abort_and_wait(mut self) {
        let _ = self.abort.take().unwrap().send(());
        timeout(Duration::from_secs(2), self.task)
            .await
            .expect("TCP proxy forwarding task did not terminate")
            .expect("TCP proxy task panicked");
    }
}
