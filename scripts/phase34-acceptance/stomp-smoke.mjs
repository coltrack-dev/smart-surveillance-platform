import { Client } from "../../frontend/node_modules/@stomp/stompjs/esm6/index.js";

let input = "";
for await (const chunk of process.stdin) input += chunk;
const options = JSON.parse(input);
const timeoutMs = options.timeoutMs ?? 10000;
const observationMs = options.observationMs ?? 4000;
const sessions = new Map();
let readyCount = 0;
let failed = false;
let finishTimer;
let connectTimer;
let resolveResult;
let rejectResult;
const resultPromise = new Promise((resolve, reject) => {
  resolveResult = resolve;
  rejectResult = reject;
});
const fail = (message) => {
  if (failed) return;
  failed = true;
  rejectResult(new Error(message));
};

for (const identity of options.identities) {
  const messages = [];
  sessions.set(identity.tenantId, { messages, client: null });
  const client = new Client({
    brokerURL: options.brokerUrl,
    connectHeaders: {
      Authorization: `Bearer ${identity.accessToken}`,
      "X-Tenant-ID": identity.tenantId,
    },
    reconnectDelay: 0,
    heartbeatIncoming: 0,
    heartbeatOutgoing: 0,
    debug: () => {},
    onConnect: () => {
      const destination = `/topic/tenants/${identity.tenantId}/cameras/status`;
      client.subscribe(destination, (message) => {
        try {
          messages.push({ destination, body: JSON.parse(message.body) });
        } catch {
          fail("STOMP delivered a non-JSON status message");
        }
      });
      readyCount += 1;
      if (readyCount === options.identities.length) {
        // Emit readiness before starting the timer so the caller can publish the
        // isolated Kafka event only after both subscriptions are installed.
        process.stdout.write("READY\n");
        finishTimer = setTimeout(() => resolveResult(true), observationMs);
      }
    },
    onStompError: () => fail("STOMP broker rejected a connection or subscription"),
    onWebSocketError: () => fail("WebSocket transport failed"),
    onWebSocketClose: () => {
      if (readyCount < options.identities.length) fail("WebSocket closed before subscriptions were installed");
    },
  });
  sessions.get(identity.tenantId).client = client;
  client.activate();
}

connectTimer = setTimeout(() => fail("STOMP CONNECT timeout"), timeoutMs);
try {
  await resultPromise;
  const result = {};
  for (const [tenantId, session] of sessions) {
    result[tenantId] = session.messages;
  }
  process.stdout.write(`${JSON.stringify({ ready: true, observations: result })}\n`);
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
} finally {
  clearTimeout(connectTimer);
  clearTimeout(finishTimer);
  await Promise.all([...sessions.values()].map(async ({ client }) => {
    let timer;
    await Promise.race([
      client.deactivate(),
      new Promise((resolve) => { timer = setTimeout(resolve, 1000); }),
    ]);
    clearTimeout(timer);
    client.forceDisconnect();
  }));
}
