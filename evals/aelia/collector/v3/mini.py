import asyncio
from pathlib import Path
import subprocess

from research import MAX_ROUNDS, round_evidence, write
from transfer import INBOX, name, pack, receive


async def main():
    job = Path("job.txt").read_text().strip()
    context = dict(used=[], previous_queries=[], feedback=[])
    for index in range(1, MAX_ROUNDS+1):
        folder = Path(f"round-{index}")
        packet = await round_evidence(folder, context)
        answer = INBOX/name(job, index, "review")
        sent = folder/"sent"
        if not answer.exists() and not sent.exists():
            out = Path(name(job, index, "evidence"))
            pack(out, packet)
            subprocess.run(["tailscale", "file", "cp", "--verbose", str(out.resolve()),
                            "s-macbook-pro-2:"], check=True)
            sent.touch()
        review = await receive(answer)
        write(folder/"review.json", review)
        if review["done"]:
            print("Finished", review["state"], answer, flush=True)
            return
        context["used"].extend(sorted({e["url"] for e in packet["evidence"]}))
        context["previous_queries"].extend(packet["plan"]["queries"])
        context["feedback"] = review["feedback"]
        context["covered"] = review["covered"]


if __name__ == "__main__":
    asyncio.run(main())
