use std::net::SocketAddr;
use tokio::{
    io::{copy_bidirectional, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    sync::{oneshot, watch},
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

/// Traffic policy for a connected proxy whose physical sockets remain open.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
#[allow(dead_code)]
pub enum SilentProxyMode {
    Forward,
    Blackhole,
    BlockAgentToGateway,
    BlockGatewayToAgent,
    Stop,
}

#[derive(Clone, Copy, Debug)]
#[allow(dead_code)]
struct Control {
    generation: u64,
    mode: SilentProxyMode,
}

#[derive(Clone, Copy, Debug, Default)]
#[allow(dead_code)]
struct Status {
    generation: u64,
    acknowledged_directions: u8,
    connected: bool,
    closed: bool,
}

/// One-connection test proxy that can silently block either or both directions.
#[allow(dead_code)]
pub struct SilentTcpProxy {
    control: watch::Sender<Control>,
    status: watch::Receiver<Status>,
    task: JoinHandle<()>,
}

impl SilentTcpProxy {
    #[allow(dead_code)]
    pub fn start_on(listener: std::sync::Arc<TcpListener>, target: SocketAddr) -> Self {
        let (control, control_rx) = watch::channel(Control {
            generation: 0,
            mode: SilentProxyMode::Forward,
        });
        let (status_tx, status) = watch::channel(Status::default());
        let task = tokio::spawn(async move {
            let (agent_socket, _) = match listener.accept().await {
                Ok(accepted) => accepted,
                Err(_) => {
                    status_tx.send_modify(|state| state.closed = true);
                    return;
                }
            };
            let gateway_socket = match TcpStream::connect(target).await {
                Ok(socket) => socket,
                Err(_) => {
                    status_tx.send_modify(|state| state.closed = true);
                    return;
                }
            };
            status_tx.send_modify(|state| state.connected = true);
            let (agent_read, agent_write) = agent_socket.into_split();
            let (gateway_read, gateway_write) = gateway_socket.into_split();
            let mut agent_to_gateway = tokio::spawn(relay_direction(
                agent_read,
                gateway_write,
                control_rx.clone(),
                status_tx.clone(),
                1,
                SilentProxyMode::BlockAgentToGateway,
            ));
            let mut gateway_to_agent = tokio::spawn(relay_direction(
                gateway_read,
                agent_write,
                control_rx,
                status_tx.clone(),
                2,
                SilentProxyMode::BlockGatewayToAgent,
            ));
            tokio::select! {
                _ = &mut agent_to_gateway => {
                    gateway_to_agent.abort();
                    let _ = gateway_to_agent.await;
                }
                _ = &mut gateway_to_agent => {
                    agent_to_gateway.abort();
                    let _ = agent_to_gateway.await;
                }
            }
            // A finished direction terminates its peer so both physical sockets close
            // only after the transport itself has failed or the test explicitly stops.
            // The other relay owns the remaining halves and is canceled here.
            // JoinHandles are awaited after cancellation so no proxy worker is detached.
            // (The selected handle is already complete.)
            status_tx.send_modify(|state| {
                state.connected = false;
                state.closed = true;
            });
        });
        Self {
            control,
            status,
            task,
        }
    }

    #[allow(dead_code)]
    pub async fn wait_connected(&mut self) {
        loop {
            let status = *self.status.borrow_and_update();
            if status.connected {
                return;
            }
            self.status
                .changed()
                .await
                .expect("silent proxy status channel closed");
        }
    }

    #[allow(dead_code)]
    pub fn physical_sockets_open(&self) -> bool {
        self.status.borrow().connected && !self.status.borrow().closed
    }

    #[allow(dead_code)]
    pub async fn set_mode(&mut self, mode: SilentProxyMode) {
        let generation = self.control.borrow().generation.wrapping_add(1);
        self.control.send_replace(Control { generation, mode });
        timeout(Duration::from_secs(2), async {
            loop {
                let status = *self.status.borrow_and_update();
                if status.closed
                    || (status.generation == generation && status.acknowledged_directions == 3)
                {
                    return;
                }
                self.status
                    .changed()
                    .await
                    .expect("silent proxy stopped before applying mode");
            }
        })
        .await
        .expect("silent proxy did not apply the requested mode");
    }

    #[allow(dead_code)]
    pub async fn wait_closed(&mut self) {
        timeout(Duration::from_secs(3), async {
            loop {
                if self.status.borrow_and_update().closed {
                    return;
                }
                self.status
                    .changed()
                    .await
                    .expect("silent proxy status channel closed");
            }
        })
        .await
        .expect("silent proxy physical connection remained open");
        timeout(Duration::from_secs(2), &mut self.task)
            .await
            .expect("silent proxy task did not terminate")
            .expect("silent proxy task panicked");
    }

    #[allow(dead_code)]
    pub async fn stop(mut self) {
        self.set_mode(SilentProxyMode::Stop).await;
        self.wait_closed().await;
    }
}

#[allow(dead_code)]
async fn relay_direction<R, W>(
    mut reader: R,
    mut writer: W,
    mut control: watch::Receiver<Control>,
    status: watch::Sender<Status>,
    ack_bit: u8,
    blocked_mode: SilentProxyMode,
) where
    R: AsyncRead + Unpin,
    W: AsyncWrite + Unpin,
{
    let mut acknowledged_generation = 0;
    let mut buffer = [0_u8; 8192];
    loop {
        let current = *control.borrow_and_update();
        if current.generation != acknowledged_generation {
            acknowledged_generation = current.generation;
            status.send_modify(|state| {
                if state.generation != current.generation {
                    state.generation = current.generation;
                    state.acknowledged_directions = 0;
                }
                state.acknowledged_directions |= ack_bit;
            });
        }
        if current.mode == SilentProxyMode::Stop {
            return;
        }
        let blocked = current.mode == SilentProxyMode::Blackhole || current.mode == blocked_mode;
        if blocked {
            if control.changed().await.is_err() {
                return;
            }
            continue;
        }
        tokio::select! {
            changed = control.changed() => if changed.is_err() { return; },
            read = reader.read(&mut buffer) => {
                let count = match read {
                    Ok(0) | Err(_) => return,
                    Ok(count) => count,
                };
                if writer.write_all(&buffer[..count]).await.is_err() {
                    return;
                }
            }
        }
    }
}
