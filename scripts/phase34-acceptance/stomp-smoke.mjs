import { Client } from "../../frontend/node_modules/@stomp/stompjs/esm6/index.js";

let input = "";
for await (const chunk of process.stdin) input += chunk;
const options = JSON.parse(input);
const timeoutMs = options.timeoutMs ?? 10000;
const observationMs = options.observationMs ?? 1500;
let connected = false;
let subscriptionSubmitted = false;
let settled = false;
let receiptTimer;
let connectTimer;
let resolveResult;
let rejectResult;
const resultPromise = new Promise((resolve, reject) => {
  resolveResult = resolve;
  rejectResult = reject;
});
const settle = (value) => {
  if (settled) return;
  settled = true;
  clearTimeout(receiptTimer);
  clearTimeout(connectTimer);
  resolveResult(value);
};
const fail = (error) => {
  if (settled) return;
  settled = true;
  clearTimeout(receiptTimer);
  clearTimeout(connectTimer);
  rejectResult(error);
};
const client = new Client({
    brokerURL: options.brokerUrl,
    connectHeaders: {
      Authorization: `Bearer ${options.accessToken}`,
      "X-Tenant-ID": options.tenantId,
    },
    reconnectDelay: 0,
    heartbeatIncoming: 0,
    heartbeatOutgoing: 0,
    debug: () => {},
    onConnect: () => {
      connected = true;
      const destination = `/topic/tenants/${options.tenantId}/cameras/status`;
      client.subscribe(destination, () => {
        // ENV-08 verifies CONNECT and an authorized subscription only. No event
        // is published by this smoke scenario.
      });
      subscriptionSubmitted = true;
      // Spring's SimpleBroker does not provide a SUBSCRIBE receipt. The
      // inbound tenant interceptor validates synchronously; remain connected
      // for a bounded window and fail on STOMP ERROR or socket close.
      receiptTimer = setTimeout(() => {
        if (client.connected && connected && subscriptionSubmitted) {
          settle({ connected, subscriptionSubmitted, destination,
                   stableWindowMs: observationMs, brokerReceiptSupported: false });
        } else {
          fail(new Error("STOMP subscription was not retained"));
        }
      }, observationMs);
    },
    onStompError: () => fail(new Error("STOMP broker rejected the connection or subscription")),
    onWebSocketError: () => fail(new Error("WebSocket transport failed")),
    onWebSocketClose: () => {
      if (!settled) fail(new Error("WebSocket closed before subscription observation completed"));
    },
  });

connectTimer = setTimeout(() => fail(new Error("STOMP CONNECT timeout")), timeoutMs);
client.activate();

const deactivateBounded = async () => {
  let timer;
  await Promise.race([
    client.deactivate(),
    new Promise((resolve) => { timer = setTimeout(resolve, 1000); }),
  ]);
  clearTimeout(timer);
  client.forceDisconnect();
};

try {
  const result = await resultPromise;
  await deactivateBounded();
  console.log(JSON.stringify(result));
} catch (error) {
  await deactivateBounded().catch(() => {});
  console.error(error.message);
  process.exitCode = 1;
}
