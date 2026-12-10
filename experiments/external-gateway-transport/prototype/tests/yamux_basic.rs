use external_gateway_transport_prototype::ws_stream::{WsByteStream, DEFAULT_BUFFER_CAPACITY};
use futures_util::{
    future::poll_fn,
    io::{AsyncReadExt, AsyncWriteExt},
};
use std::{task::Poll, time::Duration};
use tokio::{net::TcpListener, sync::mpsc};
use tokio_tungstenite::{accept_async, connect_async};
use yamux::{Config, Connection, Mode, Stream};

enum Command {
    Open(tokio::sync::oneshot::Sender<Stream>),
}

async fn drive<T>(mut connection: Connection<T>) -> (mpsc::Sender<Command>, mpsc::Receiver<Stream>)
where
    T: futures_util::io::AsyncRead + futures_util::io::AsyncWrite + Unpin + Send + 'static,
{
    let (commands_tx, mut commands_rx) = mpsc::channel::<Command>(8);
    let (streams_tx, streams_rx) = mpsc::channel::<Stream>(8);
    tokio::spawn(async move {
        enum Progress {
            Opened(Stream),
            Accepted(Stream),
            Closed,
        }
        let mut pending_open = None;
        loop {
            tokio::select! {
                command = commands_rx.recv(), if pending_open.is_none() => match command {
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
                    Progress::Accepted(stream) => if streams_tx.try_send(stream).is_err() { break; },
                    Progress::Closed => break,
                }
            }
        }
    });
    (commands_tx, streams_rx)
}

async fn open(sender: &mpsc::Sender<Command>) -> Stream {
    let (tx, rx) = tokio::sync::oneshot::channel();
    sender.send(Command::Open(tx)).await.unwrap();
    rx.await.unwrap()
}

#[tokio::test]
async fn yamux_stream_over_real_websocket() {
    tokio::time::timeout(Duration::from_secs(5), async {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let server_ws = tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            WsByteStream::new(accept_async(socket).await.unwrap(), DEFAULT_BUFFER_CAPACITY)
        });
        let (client_ws, _) = connect_async(format!("ws://{address}")).await.unwrap();
        let client_ws = WsByteStream::new(client_ws, DEFAULT_BUFFER_CAPACITY);
        let server_ws = server_ws.await.unwrap();

        let mut config = Config::default();
        config.set_max_num_streams(16);
        let (_client_open, mut client_inbound) =
            drive(Connection::new(client_ws, config.clone(), Mode::Client)).await;
        let (server_open, _server_inbound) =
            drive(Connection::new(server_ws, config, Mode::Server)).await;

        // Exercise reverse initiation from the WebSocket server/Yamux server side.
        let mut gateway_stream = open(&server_open).await;
        eprintln!("outbound stream created; first payload write starting");
        let request = b"deterministic-yamux-request\0\xff";
        gateway_stream.write_all(request).await.unwrap();
        gateway_stream.flush().await.unwrap();
        eprintln!("first payload flushed");
        let mut agent_stream = client_inbound.recv().await.unwrap();
        eprintln!("inbound stream accepted");
        let mut received = vec![0; request.len()];
        agent_stream.read_exact(&mut received).await.unwrap();
        eprintln!("request received");
        assert_eq!(received, request);

        let response = b"yamux-response-integrity-ok";
        agent_stream.write_all(response).await.unwrap();
        agent_stream.flush().await.unwrap();
        eprintln!("response flushed");
        let mut returned = vec![0; response.len()];
        gateway_stream.read_exact(&mut returned).await.unwrap();
        eprintln!("response received");
        assert_eq!(returned, response);

        // Keep the opposite direction's accept queue alive while asserting the
        // session remains usable after the stream exchange.
        assert!(gateway_stream.write_all(b"still-open").await.is_ok());
    })
    .await
    .expect("Yamux loopback exchange timed out");
}
