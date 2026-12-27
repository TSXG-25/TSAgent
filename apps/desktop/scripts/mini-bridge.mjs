// Tauri JSONL <-> Mini HTTP RPC via a private SSH-forwarded Unix socket.
import { Agent, request } from "node:http";
import { createInterface } from "node:readline";

const socketPath = process.env.TSAGENT_MINI_SOCKET;
if (!socketPath) throw new Error("Missing TSAGENT_MINI_SOCKET");

// The Mini listener has a backlog of five. Queue workspace bursts here
// before opening SSH channels, without replaying any RPC after a reset.
const agent = new Agent({ maxSockets: 4 });

async function rpc(message, signal) {
  // Studio owns the bridge, never the resident service.
  if (message.method === "shutdown") {
    return { id: message.id, ok: true, result: { status: "shutting_down" } };
  }
  const body = JSON.stringify(message);
  const response = await new Promise((resolve, reject) => {
    const req = request({
      socketPath, path: "/rpc", method: "POST", agent, signal,
      headers: {
        Host: "127.0.0.1:8765",
        "Content-Type": "application/json",
        "Content-Length": Buffer.byteLength(body),
      },
    }, resolve);
    req.setTimeout(300_000, () => req.destroy(new Error("Mini timeout")));
    req.on("error", reject);
    req.end(body);
  });
  let data = "";
  response.setEncoding("utf8");
  for await (const chunk of response) data += chunk;
  if (response.statusCode !== 200) throw new Error(`Mini HTTP ${response.statusCode}`);
  const result = JSON.parse(data);
  if (result.id !== message.id) throw new Error("Mismatched Mini response ID");
  return result;
}

async function checkBackend() {
  // One deadline for startup only. Normal work RPCs retain their long timeout.
  const signal = AbortSignal.timeout(5000);
  const check = async (message) => {
    try {
      return await rpc(message, signal);
    } catch (error) {
      const reason = signal.aborted ? "超时（5 秒），请检查 Mini 后端是否阻塞" : error.code ?? error.message;
      throw new Error(`Mini 后端 ${message.method} 检查失败，${reason}`);
    }
  };
  const health = await check({ id: "check", method: "health", params: {} });
  if (!health.ok || health.result.status !== "ok" || health.result.service !== "ready") {
    throw new Error("Mini 后端 health 未就绪");
  }
  const settings = await check({
    id: "model", method: "get_settings",
    params: {
      tenant_id: process.env.VITE_TSAGENT_TENANT_ID,
      user_id: process.env.VITE_TSAGENT_USER_ID,
      session_id: "check", request_id: "check",
    },
  });
  if (!settings.ok) throw new Error("Mini 后端 get_settings 读取失败");
  console.log(`Mac mini · ready · ${settings.result.active_model}`);
}

if (process.argv[2] === "--check") {
  try {
    await checkBackend();
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
} else {
  const pending = new Set(["health", "get_settings", "list_runs"]);
  createInterface({ input: process.stdin }).on("line", async (line) => {
    const message = JSON.parse(line);
    try {
      const response = await rpc(message);
      if (response.ok && pending.delete(message.method)) {
        console.error(`Studio → Mac mini · ${message.method} OK`);
      }
      console.log(JSON.stringify(response));
    } catch {
      console.log(JSON.stringify({
        id: message.id, ok: false,
        error: { code: "PROVIDER_UNAVAILABLE", message: "Mac mini connection unavailable", retryable: true },
      }));
    }
  });
}
