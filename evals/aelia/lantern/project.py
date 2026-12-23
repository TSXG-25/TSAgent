"""Isolated Lantern work item, candidate repository and metered dispatch."""
import json
from pathlib import Path
import subprocess

from agent.desktop_trial import save
from agent.runtime_store.sqlite import SqliteRuntimeStore
from agent.service.contracts import EventStreamRequest, StartWorkItemRequest, WorkItemLookupRequest
from evals.aelia.lantern import quota

SCOPE = ("4f", "owner")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def read(folder, name):
    return json.loads((folder / name).read_text(encoding="utf-8"))


def link_stop(folder):
    """Use the enclosing trial's stop signal even after moving the workspace."""
    link = folder / "STOP"
    if link.is_symlink():
        link.unlink()
    link.symlink_to("../STOP")


def prepare_item(root, html, goal, identity, *, tenant, verifier):
    repo = root / "game"
    repo.mkdir(exist_ok=True)

    if not (repo / ".git").exists():
        (repo / "index.html").write_bytes(html)
        (repo / "baseline.html").write_bytes(html)
        (repo / "verify.py").write_bytes(Path(__file__).with_name(verifier).read_bytes())
        git(repo, "init", "-q")
        git(repo, "add", "index.html", "baseline.html", "verify.py")
        git(repo, "-c", "user.name=Aelia", "-c", "user.email=aelia@localhost", "-c", "commit.gpgsign=false",
            "commit", "-qm", "Lantern baseline")
    if git(repo, "status", "--porcelain") or (repo / "index.html").read_bytes() != html:
        raise ValueError("Handoff workspace has changed")
    baseline = git(repo, "rev-parse", "HEAD").decode().strip()
    with SqliteRuntimeStore.open(root / "trial.db") as store:
        item = store.create_work_item(tenant, "owner", identity, goal)
        if item.baseline_commit:
            if item.baseline_commit != baseline or item.repository_root != str(repo):
                raise ValueError("Work item baseline changed")
            return item
        store.upsert_workspace(tenant, "game", path=str(repo))
        return store.confirm_work_item(
            tenant, "owner", item.task_id, workspace_id="game", registered_path=str(repo),
            repository_root=str(repo), baseline_commit=baseline, goal=goal,
            allowed_paths=("index.html",), verification_command="python verify.py", aelia_managed=True)


async def dispatch(service, item, out, number, reason, previous, feedback, *, prefix):
    key = f"{prefix}-{number}"
    # Replaying an existing request consumes no new quota.
    if not service._store.find_idempotency(SCOPE[0], key):
        limits = await quota.read_limits()
        save(out / f"{key}-quota.json", limits)
        if not limits["observed_headroom_pct"]:
            return None, "quota_hold"
    handle = await service.start_work_item(StartWorkItemRequest(
        *SCOPE, key, item.task_id, "aelia", previous, feedback), dispatch_reason=reason)
    failure = ""
    async for event in service.stream_events(EventStreamRequest(
            *SCOPE, item.session_id, handle.run_id, f"events-{number}")):
        if event.event_type == "run_failed":
            failure = event.to_dict()["payload"]["failure_code"]
        if event.event_type == "project.assignment":
            save(out / f"{key}-assignment.json", dict(run_id=handle.run_id, **event.to_dict()["payload"]))
    detail = await service.get_work_item(WorkItemLookupRequest(*SCOPE, key, item.task_id))
    receipt = next((v for v in detail.verifications if v.run_id == handle.run_id), None)
    if not receipt:
        save(out / f"{key}-stop.json", dict(run_id=handle.run_id, failure=failure))
        return None, failure or "missing_verification"
    return receipt, ""
