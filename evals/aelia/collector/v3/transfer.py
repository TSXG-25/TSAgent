"""One job, three rounds at most. Taildrop carries only JSON or the final Markdown."""
import asyncio
import json
import os
from pathlib import Path
from time import monotonic
from zipfile import ZipFile, ZIP_DEFLATED

INBOX = Path.home()/"Downloads"


def name(job, index, kind):
    return f"Aelia-Mini-Collector-v3-{job}-{index}-{kind}.zip"


def pack(path, data, report=None):
    with ZipFile(path, "w", ZIP_DEFLATED) as z:
        z.writestr("data.json", json.dumps(data, ensure_ascii=False))
        if report:
            z.writestr("report.md", report)


async def receive(path):
    until = monotonic() + int(os.environ.get("COLLECTOR_WAIT_SECONDS", "21600"))
    print("Waiting", path.name, flush=True)
    while not path.exists():
        if monotonic() >= until:
            raise TimeoutError(path.name)
        await asyncio.sleep(5)
    with ZipFile(path) as z:
        return json.loads(z.read("data.json"))
