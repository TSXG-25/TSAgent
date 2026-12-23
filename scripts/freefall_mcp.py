"""Use Freefall's MCP tools only with the dedicated app client, even on disconnect."""
import asyncio
import json
import os
from pathlib import Path


async def rpc(op, **args):
    path = Path.home()/".freefall"/f"control-{int(os.environ['FREEFALL_PORT'])}.sock"
    reader, writer = await asyncio.open_unix_connection(path, limit=16 << 20)
    try:
        writer.write(json.dumps({"op":op, **args}, separators=(",",":")).encode()+b"\n")
        await writer.drain()
        response = json.loads(await asyncio.wait_for(reader.readline(), 15))
    finally:
        writer.close()
        await writer.wait_closed()
    return response


class AppBridge:
    async def call(self, op, **args):
        # Upstream Bridge starts a desktop-capturing local Session when offline.
        # Require the native server's reply for this very request.
        response = await rpc(op, **args)
        if "error" in response:
            raise RuntimeError(response["error"])
        if "value" not in response:
            raise RuntimeError("FREEFALL_CLIENT_OFFLINE")
        return response["value"]

    async def close(self):
        # The MCP lifespan owns no persistent connection here.
        pass


if __name__ == "__main__":
    from freefall.mcp import build
    build(bridge=AppBridge()).run()
