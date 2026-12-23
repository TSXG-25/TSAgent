"""Run once with an empty directory and the bundled offline AeliaCounter open."""
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys


from agent.desktop import desktop_session
from agent.executor.executors.tool import ToolExecutor
from agent.interruption import CancelRunRequest, RunInterruptionRequested, await_interruptibly
from agent.desktop import local_vision as vision
from agent.runtime_store import SqliteRuntimeStore
from agent.runtime_store.contracts import ArtifactCommitFact
from agent.service import AgentService, StartRunRequest
from agent.service.runtime_launcher import RuntimeExecutionLauncher
from agent.service.context_factory import ServiceContextFactory
from agent.task import ExecutionPlan, ExecutionStep, Task, Verb
from agent.workflow import ExecutionContext


def now():
    return datetime.now(timezone.utc).isoformat()


async def step(ctx, desktop, name, **args):
    path = args.get("path")
    task = Task(id=name, verb=Verb.WRITE if path else Verb.EXECUTE,
                output_paths=[path] if path else [])
    execution = ExecutionContext(variables={
        "desktop": desktop, "workspace": ctx.workspace, "cancellation_view": ctx.cancellation_view,
        "execution_plan": ExecutionPlan(task, [ExecutionStep(name, args)]),
    })
    result = await ToolExecutor().execute(task, execution)
    if not result.success:
        raise RuntimeError(result.error)


class CounterSmoke:
    worker = None

    async def start(self, *, session_context, run_context, request):
        self.worker = asyncio.current_task()
        ctx = run_context
        view = ctx.durable_store_view
        view.transition_run_with_event(run_status="RUNNING", event_id="start", event_type="run_started",
                                       timestamp=now(), payload={"request_id": request.request_id})
        try:
            await self.verify_counter(ctx, view)
        except (asyncio.CancelledError, RunInterruptionRequested):
            if not RuntimeExecutionLauncher._converge_interruption(ctx, self):
                raise
        except Exception as error:
            if RuntimeExecutionLauncher._converge_interruption(ctx, self):
                return
            while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
                error = error.exceptions[0]
            view.transition_run_with_event(
                run_status="FAILED_TERMINAL", event_id="failed", event_type="run_failed", timestamp=now(),
                payload={"failure_code":"DESKTOP_SMOKE_FAILED", "failure_class":"execution",
                         "failure_detail":str(error)[:300]},
                run_output={"text":str(error)[:300], "evidence_ids":[], "artifact_ids":[]})
            raise

    async def verify_counter(self, ctx, view):
        facts = []
        async with desktop_session(ctx, cli=Path.home()/".local/bin/dsh",
                                   bundle_id="local.tsagent.AeliaCounter", app_name="AeliaCounter",
                                   title="Aelia Counter") as desktop:
            for phase in ("before", "after"):
                path = phase + ".png"
                await step(ctx, desktop, "desktop.observe", path=path)
                raw = ctx.workspace.resolve_path(path).read_bytes()
                prompt = ("Read the large counter numeral. To increment once choose the center of Add 1. "
                          'Return JSON {"value":integer,"action":"click","x":integer,"y":integer} '
                          "with integer x,y in original screenshot pixels from top left." if phase == "before" else
                          'Read the large displayed counter numeral, not the button. Return JSON {"value":integer}.')
                answer, usage = await await_interruptibly(vision(raw, desktop.mime, prompt), view=ctx.cancellation_view)
                evidence = dict(window=desktop.window, action=answer, usage=usage, sha256=desktop.digest,
                                accessibility=desktop.ax, path=path, model="sc117-qwen4-35b", time=now())
                print(phase, json.dumps(evidence, ensure_ascii=False), flush=True)
                view.store.append_event(ctx.tenant_id, ctx.session_id, ctx.run_id, event_id=phase,
                                        event_type="desktop.observation", timestamp=now(), payload=evidence)
                facts.append(ArtifactCommitFact(phase, "image", path, desktop.digest, "counter", phase))
                expected = int(phase == "after")
                values = re.findall(r'AXStaticText "Counter value" = "(\d+)"', desktop.ax)
                if answer["value"] != expected or values != [str(expected)]:
                    raise RuntimeError("Counter value not corroborated")
                if phase == "before":
                    if answer["action"] != "click":
                        raise RuntimeError("Model declined click")
                    await step(ctx, desktop, "desktop.click", x=answer["x"], y=answer["y"],
                               observation=desktop.digest)
                    view.store.append_event(ctx.tenant_id, ctx.session_id, ctx.run_id, event_id="click",
                                            event_type="desktop.dispatched", timestamp=now(), payload=answer)
                    await asyncio.sleep(0.4)
        if facts[0].digest == facts[1].digest:
            raise RuntimeError("Unchanged screenshot")
        view.transition_run_with_event(
            run_status="COMPLETED", event_id="done", event_type="run_completed", timestamp=now(),
            payload={"counter": [0, 1]}, artifacts=tuple(facts),
            run_output={"text": "0 → 1", "evidence_ids": ["before", "click", "after"],
                        "artifact_ids": ["before", "after"]})


async def main(root):
    root.mkdir(mode=0o700)
    workspace = root / "evidence"
    workspace.mkdir()
    store = SqliteRuntimeStore.open(root/"smoke.sqlite")
    smoke = CounterSmoke()
    service = AgentService(runtime_store=store, launcher=smoke,
                           context_factory=ServiceContextFactory(store, workspace_root=workspace))
    ids = dict(tenant_id="demo", user_id="operator", session_id="counter")
    try:
        run = await service.start_run(StartRunRequest(**ids, request_id="counter-test",
                                                      request_text="Increment isolated counter once"))
        print("Run", run.run_id, "Ctrl+C 停止并接管", flush=True)
        while True:
            snap = store.read_run_snapshot("demo", run.run_id, session_id="counter")
            if snap.head.run_status in ("COMPLETED", "FAILED_TERMINAL", "CANCELLED"):
                print(snap.head.run_status, snap.output)
                if snap.head.run_status != "COMPLETED":
                    raise RuntimeError("Run did not complete")
                return
            await asyncio.sleep(0.15)
    except asyncio.CancelledError:
        await service.cancel_run(CancelRunRequest(**ids, run_id=run.run_id, request_id="takeover",
                                                  requested_by="operator"))
        print("已请求接管，等待桌面操作停止。")
        if smoke.worker is not None:
            await smoke.worker
    finally:
        await service.close()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]).resolve()))
