"""Read Codex account windows without starting a thread or consuming a reset credit."""
import asyncio
import json
import time


def summarize(response: dict, now: int) -> dict:
    buckets = response.get("rateLimitsByLimitId") or {"codex": response["rateLimits"]}
    windows = []
    for name, bucket in buckets.items():
        for key in ("primary", "secondary"):
            window = bucket.get(key)
            if window:
                windows.append(dict(bucket=name, window=key, used=window["usedPercent"],
                                    minutes=window.get("windowDurationMins"), resets_at=window.get("resetsAt")))
    limits = [50 - w["used"] for w in windows if w["bucket"] == "codex"]
    # Account snapshots do not reserve any part of the quota.
    return dict(observed_at=now, windows=windows,
                observed_headroom_pct=max(0, min(limits)) if limits else None)


async def read_limits() -> dict:
    process = await asyncio.create_subprocess_exec(
        "codex", "app-server", "--listen", "stdio://", stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    assert process.stdin and process.stdout
    writer, reader = process.stdin, process.stdout

    async def request(method, **fields):
        writer.write((json.dumps({"method": method, **fields}) + "\n").encode())
        await writer.drain()
        if "id" not in fields:
            return
        while line := await reader.readline():
            reply = json.loads(line)
            if reply.get("id") == fields["id"]:
                if "error" in reply:
                    raise RuntimeError(f"{method} failed ({reply['error']['code']})")
                return reply["result"]
        raise RuntimeError(f"Codex stopped during {method}")

    try:
        async with asyncio.timeout(25):
            await request("initialize", id=1, params={"clientInfo": {"name": "aelia", "version": "4E"}})
            await request("initialized")
            data = await request("account/rateLimits/read", id=2)
            return summarize(data, int(time.time()))
    finally:
        writer.close()
        if process.returncode is None:
            process.terminate()
        await process.wait()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(read_limits()), indent=2))
