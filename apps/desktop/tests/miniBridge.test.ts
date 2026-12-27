import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rmdir } from "node:fs/promises";
import { createServer } from "node:http";
import { join } from "node:path";
import { test, vi } from "vitest";
import { createAgentServiceClient } from "../src/service/clientFactory";
import type { LocalRpcResponse } from "../src/service/localTransport";

test("Mini mode without Tauri never connects to a local browser sidecar", async () => {
  vi.stubEnv("MODE", "mini");
  try {
    await assert.rejects(createAgentServiceClient().ready(), /Studio SSH bridge/);
  } finally {
    vi.unstubAllEnvs();
  }
});

async function send(socket: string, methods: string[]) {
  const bridge = spawn(process.execPath, ["scripts/mini-bridge.mjs"], {
    env: { TSAGENT_MINI_SOCKET: socket },
  });
  const closed = once(bridge, "close");
  let output = "";
  bridge.stdout.setEncoding("utf8").on("data", chunk => { output += chunk; });
  for (const [index, method] of methods.entries()) {
    bridge.stdin.write(JSON.stringify({ id: String(index), method, params: {} }) + "\n");
  }
  bridge.stdin.end();
  assert.equal((await closed)[0], 0);
  return output.trim().split("\n").map(line => JSON.parse(line) as LocalRpcResponse);
}

test("Mini bridge uses the SSH socket, checks IDs and keeps shutdown local", async () => {
  const dir = await mkdtemp("/tmp/tsmini-test-");
  const socket = join(dir, "rpc");
  const calls: string[] = [];
  const server = createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    const { id, method } = JSON.parse(body);
    calls.push(`${req.method} ${req.headers.host}${req.url} ${method}`);
    res.end(JSON.stringify({ id: method === "health" ? id : "wrong", ok: true, result: "就绪" }));
  });
  try {
    server.listen(socket);
    await once(server, "listening");
    const responses = await send(socket, ["health", "list_runs", "shutdown"]);
    assert.deepEqual(calls.sort(), ["POST 127.0.0.1:8765/rpc health", "POST 127.0.0.1:8765/rpc list_runs"]);
    const byId = Object.fromEntries(responses.map(r => [r.id, r]));
    assert.deepEqual(byId[0], { id: "0", ok: true, result: "就绪" });
    assert.deepEqual(byId[2], { id: "2", ok: true, result: { status: "shutting_down" } });
    assert.equal(byId[1].ok, false);
    const [disconnected] = await send(join(dir, "disconnected"), ["list_runs"]);
    assert.deepEqual(disconnected, { ...byId[1], id: "0" });
  } finally {
    server.close();
    await rmdir(dir);
  }
});

test("Mini startup reports a stuck health RPC even when SSH accepted the socket", async () => {
  const dir = await mkdtemp("/tmp/tsmini-test-");
  const socket = join(dir, "rpc");
  const server = createServer(() => { /* Simulate a blocked backend event loop. */ });
  try {
    server.listen(socket);
    await once(server, "listening");
    const bridge = spawn(process.execPath, ["scripts/mini-bridge.mjs", "--check"], {
      env: { TSAGENT_MINI_SOCKET: socket }, timeout: 8000,
    });
    let error = "";
    bridge.stderr.setEncoding("utf8").on("data", chunk => { error += chunk; });
    assert.equal((await once(bridge, "close"))[0], 1);
    assert.match(error, /health.*超时/);
  } finally {
    server.close();
    await rmdir(dir);
  }
}, 10000);

test("Mini bridge queues workspace bursts without dropping or replaying RPCs", async () => {
  const dir = await mkdtemp("/tmp/tsmini-test-");
  const socket = join(dir, "rpc");
  const calls: string[] = [];
  let active = 0;
  const server = createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    const { id } = JSON.parse(body);
    calls.push(id);
    if (active >= 4) return req.socket.destroy();
    active++;
    setTimeout(() => {
      active--;
      res.end(JSON.stringify({ id, ok: true, result: [] }));
    }, 25);
  });
  try {
    server.listen(socket);
    await once(server, "listening");
    const methods = Array<string>(12).fill("list_runs");
    const responses = await send(socket, methods);
    const ids = methods.map((_, i) => String(i)).sort();
    assert.deepEqual(responses.filter(r => !r.ok), []);
    assert.deepEqual(responses.map(r => r.id).sort(), ids);
    assert.deepEqual(calls.sort(), ids);
  } finally {
    server.close();
    await rmdir(dir);
  }
});
