import asyncio
import hashlib
import threading
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from agent import project_assets as assets
from agent.service.codex_work_item import _used_assets
from agent.model_policy import PROJECT_MODELS
from tests.test_codex_work_item import project


def make_library(root):
    folder = root / "sun"
    folder.mkdir(parents=True)
    Image.new("RGB", (64, 48), "#e95421").save(folder / "tile.png")
    (folder / "notes.txt").write_text("Made for the offline test")
    (folder / "unused.txt").write_text("not selected")
    spec = dict(source="Work fixture", description="橙色矩形色块，64×48", license="CC-BY-4.0",
                redistribute=True, attribution="Work test author · CC BY 4.0 · https://creativecommons.org/licenses/by/4.0/",
                entry="tile.png", dependencies=["notes.txt"])
    (folder / "asset.json").write_text(json.dumps(spec))
    return folder, spec


def snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("case", ["license", "permission", "missing", "escape", "link", "reference", "size", "total", "texture"])
async def test_excluded(tmp_path, monkeypatch, case):
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(tmp_path))
    folder, spec = make_library(tmp_path)
    if case == "license":
        spec["license"] = "unknown"
    if case == "permission":
        spec["redistribute"] = False
    if case == "missing":
        spec["dependencies"] = ["missing.png"]
    if case == "escape":
        spec["dependencies"] = ["../other.png"]
        (tmp_path / "other.png").write_bytes(b"private")
    if case == "link":
        (folder / "notes.txt").unlink()
        (folder / "notes.txt").symlink_to(folder / "unused.txt")
    if case == "reference":
        spec["preview"] = "tile.png"
    if case == "size":
        monkeypatch.setattr(assets, "FILE_LIMIT", 32)
    if case == "total":
        monkeypatch.setattr(assets, "TOTAL_LIMIT", 200)
    if case == "texture":
        spec["entry"] = "model.gltf"
        (folder / "model.gltf").write_text('{"images":[{"uri":"undeclared.png"}]}')
    (folder / "asset.json").write_text(json.dumps(spec))
    catalog, notes = await assets.catalog_for_plan("visual", [])
    assert not catalog and notes


async def test_missing_library_and_changed_or_unauthorized_files(tmp_path, monkeypatch):
    monkeypatch.delenv("TSAGENT_ASSET_LIBRARY", raising=False)
    assert await assets.catalog_for_plan("goal", []) == ({}, [])
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(tmp_path))
    folder, _ = make_library(tmp_path)
    records = list((await assets.catalog_for_plan("goal", []))[0].values())
    edit = tmp_path / "project"
    edit.mkdir()
    with pytest.raises(ValueError, match="越界"):
        assets.stage_assets(edit, records, ("src",))
    (folder / "notes.txt").write_text("new")
    with pytest.raises(ValueError, match="变化"):
        assets.stage_assets(edit, records, (".",))
    assert not list(edit.iterdir())


async def test_free_text_cannot_escape_as_preview_fit(tmp_path, monkeypatch):
    folder, spec = make_library(tmp_path)
    Image.new("RGB", (32, 24), "blue").save(folder / "preview.png")
    (folder / "asset.json").write_text(json.dumps(dict(spec, preview="preview.png")))
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(tmp_path))

    async def vision(*args, **kwargs):
        return dict(scene="private-caption", fit="private-filename.png"), {}

    monkeypatch.setattr("agent.project_research.local_vision", vision)
    catalog, notes = await assets.catalog_for_plan("选择图标", [])
    assert notes
    summary = assets.public_capability(catalog["sun"])
    assert "preview_fit" not in summary and "private" not in json.dumps(summary)


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                   cwd=root, check=True, capture_output=True)


async def checkout_asset(tmp_path: Path, records: list, use: bool):
    edit = tmp_path / "edit"
    edit.mkdir()
    git(edit, "init", "-q")
    git(edit, "commit", "--allow-empty", "-qm", "start")
    assets.stage_assets(edit, records, (".",))
    if use:
        (edit / "index.html").write_text(
            '<!doctype html><meta charset="utf-8"><style>body{text-align:center;margin:40px auto;font:16px system-ui}</style>'
            '<img width="128" height="96" src="assets/sun/tile.png" alt="Swatch">'
            '<p>Work test author · <a href="assets/sun/CREDITS.txt">CC BY 4.0</a></p>'
        )
    git(edit, "add", ".")
    assert await _used_assets(edit, records) == (records if use else [])
    git(edit, "commit", "--allow-empty", "-qm", "fixture")
    clean = tmp_path / "clean"
    git(edit, "worktree", "add", "--detach", str(clean), "HEAD")
    return clean


@pytest.mark.parametrize("use", [False, True])
async def test_clean_checkout(tmp_path, monkeypatch, use):
    root = tmp_path / "library"
    make_library(root)
    before = snapshot(root)
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(root))
    catalog, notes = await assets.catalog_for_plan("swatch", [])
    assert not notes
    clean = await checkout_asset(tmp_path, [catalog["sun"]], use)
    assert snapshot(root) == before
    if use:
        assert snapshot(clean / "assets/sun") == {Path(k).name: v for k, v in catalog["sun"]["files"].items()}
    else:
        assert not (clean / "assets").exists()


@pytest.mark.usefixtures("codex_quota")
@pytest.mark.parametrize("planner,mode", [
    *((p, "direct") for p in ("local", *PROJECT_MODELS)), ("local", "revise"), ("local", "review"),
])
async def test_work_plan_to_verified_delivery(tmp_path, monkeypatch, project, planner, mode):
    import io
    from agent.service.local_sidecar.dispatcher import SidecarDispatcher
    from tests.test_codex_work_item import stopped_run
    from tests.test_ha_r1_harness import setup_provider
    from tests.test_work_items import TENANT, rpc, service_at

    setup_provider(monkeypatch, [])
    lib = tmp_path / "library"
    make_library(lib)
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(lib))
    before = snapshot(lib)

    stages = []

    async def ask(system, data, *, stage, schema, **kwargs):
        stages.append(stage)
        if stage.startswith("flash"):
            assert "Work fixture" not in str(data) and "tile.png" not in str(data)
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage == "flash_review":
            assert data["待审提案"]["asset_ids"] == list(data["调研"]["本地可分发素材"])
            return '{"reason":"checked","findings":[]}', {}
        if stage in ("triage", "flash_triage"):
            return json.dumps(dict(action="plan_directly", project_diagnosis="已备素材", reason="无需外部调研")), {}
        alias, = data["本地可分发素材"]
        assert alias != "sun"
        proposal = dict(applications={}, steps=[dict(task="produce v2", check="测试")],
                        asset_ids=[alias], allowed_paths=["."])
        return json.dumps(proposal), {}

    monkeypatch.setattr("agent.project_planning._ask", ask)
    monkeypatch.setattr("agent.project_cloud.ask", ask)
    stub = tmp_path / "bin/codex"
    stub.write_text(stub.read_text().replace("# before changes", """
assert "TSAGENT_ASSET_LIBRARY" not in os.environ
assert Path("assets/sun/tile.png").exists()
Path("style.css").write_text("body{background:url(assets/sun/tile.png)}")
"""))
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text="produce v2", workspace_id="project"))["result"]
        tid = item["task_id"]
        spec = dict(task_id=tid, research=False, skills=False, examples=False, planner=planner,
                    allow_ogrouter=planner in ("kimi-k3", "qwen3.8-max"))
        if mode == "review":
            spec.update(flash_design_review=True, public_topic="色块")
        plan = await rpc(dispatcher, "start_run", request_text="produce v2", session_id=item["session_id"],
                         origin_planet="sun", metadata={"project_plan": spec})
        final = await stopped_run(dispatcher, plan["result"])
        assert final["status"] == "COMPLETED", final["output"]
        detail = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
        assert "assets/sun/tile.png" in detail["local_asset_manifest"]
        assert "tile.png" not in detail["plan_text"]
        confirmation = await rpc(dispatcher, "confirm_work_item", task_id=tid, workspace_id="project",
                                 goal=detail["plan_text"], allowed_paths=["."], verification_command="python tests/verify.py",
                                 plan_run_id=detail["plan_run_id"], aelia_managed=False)
        assert confirmation["ok"], confirmation
        if mode == "review":
            assert "flash_review" in stages
        if mode == "revise":
            spec.update(previous_plan_run_id=detail["plan_run_id"], revise_plan=True, planner="deepseek-flash")
            revision = await rpc(dispatcher, "start_run", request_id="revise", request_text="调整配色",
                                 session_id=item["session_id"],
                                 origin_planet="sun", metadata={"project_plan": spec})
            assert revision["ok"], revision
            updated = await stopped_run(dispatcher, revision["result"])
            assert updated["status"] == "COMPLETED", updated["output"]
            assert stages[-2:] == ["flash_triage", "flash_design"]
            return
        run = await rpc(dispatcher, "start_work_item", task_id=tid, approved_model="codex")
        result = await stopped_run(dispatcher, run["result"])
        assert result["status"] == "COMPLETED", result["output"]
        assert "CC-BY-4.0" in result["output"]["text"] and "CREDITS.txt" in result["output"]["text"]
        assert snapshot(lib) == before
        assert (project / "assets/sun/tile.png").read_bytes() == (lib / "sun/tile.png").read_bytes()
    finally:
        await dispatcher.close()
        store.close()


async def test_slow_library_does_not_block_loop(tmp_path, monkeypatch):
    make_library(tmp_path)
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(tmp_path))
    started, release = threading.Event(), threading.Event()
    pack = assets._pack

    def slow(*args):
        started.set()
        assert release.wait(2), "event loop could not respond during catalog scan"
        return pack(*args)

    monkeypatch.setattr(assets, "_pack", slow)
    task = asyncio.create_task(assets.catalog_for_plan("展示", []))
    assert await asyncio.to_thread(started.wait, 2)
    release.set()
    assert "sun" in (await task)[0]


@pytest.mark.parametrize("mode", ["css", "dynamic", "unused"])
async def test_clean_render_without_library(tmp_path, monkeypatch, mode):
    from agent import visual_review as vr
    if not Path(vr._CHROME_EXECUTABLE).is_file():
        pytest.skip("Local Google Chrome not installed")
    lib, edit, clean = (tmp_path / name for name in ("lib", "edit", "clean"))
    make_library(lib)
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(lib))
    catalog, _ = await assets.catalog_for_plan("橙色", [])
    record = catalog["sun"]
    edit.mkdir()
    git(edit, "init", "-q")
    assets.stage_assets(edit, [record], (".",))
    if mode == "css":
        (edit / "assets/main.css").write_text("body{background:url(sun/tile.png)}")
        html = '<link rel="stylesheet" href="assets/main.css">'
    elif mode == "dynamic":
        html = """<body><script>
document.body.style.background = 'url(' + ['assets','sun','tile.png'].join('/') + ')'
</script>"""
    else:
        html = "<body>"
        for name in record["files"]:
            (edit / name).unlink()
    (edit / "index.html").write_text(html + "<h1>Preview</h1>")
    git(edit, "add", ".")
    used = await _used_assets(edit, [record])
    assert used == ([] if mode == "unused" else [record])
    git(edit, "commit", "-qm", mode)
    git(edit, "worktree", "add", "--detach", str(clean), "HEAD")
    monkeypatch.delenv("TSAGENT_ASSET_LIBRARY")
    files = snapshot(clean / "assets/sun")
    assert files == {k.removeprefix("assets/sun/"): digest for r in used for k, digest in r["files"].items()}
    assert sum((clean / "assets/sun" / k).stat().st_size for k in files) == sum(r["size"] for r in used)
    frame = tmp_path / f"{mode}.png"
    result = await asyncio.to_thread(vr.capture_web_states_sync, clean, tmp_path / "initial.png", frame, actions=[])
    assert not result.error and not result.failed_assets and not result.page_errors
    with Image.open(frame) as image:
        assert image.getpixel((200, 200))[:3] == ((255, 255, 255) if mode == "unused" else (233, 84, 33))


@pytest.mark.parametrize("planner,review", [
    (None, True), ("local", True), ("deepseek-flash", False),
    ("kimi-k3", True), ("kimi-k3", False), ("qwen3.8-max", True), ("qwen3.8-max", False),
])
async def test_cloud_asset_wire(tmp_path, monkeypatch, planner, review):
    """Inspect the final serialized requests, including schema, retry and coordinator evidence."""
    import base64
    from types import SimpleNamespace
    import httpx
    from agent import project_planning as pp
    from agent.execution_errors import ModelOutputError
    from agent.flash_budget import allocation_for_store

    lib = tmp_path / "sentinel-library"
    original, spec = make_library(lib)
    folder = original.rename(lib / "sentinel-pack")
    spec.update(source="sentinel-source", description="sentinel-description", attribution="sentinel-author",
                entry="sentinel-image.png", preview="sentinel-preview.png")
    (folder / "tile.png").rename(folder / spec["entry"])
    Image.new("RGB", (48, 36), "#e95421").save(folder / spec["preview"])
    (folder / "asset.json").write_text(json.dumps(spec))
    (lib / "sentinel-invalid").mkdir()
    (lib / "sentinel-invalid/asset.json").write_text("{}")
    monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(lib))
    monkeypatch.setenv("OGROUTER_API_KEY", "offline")
    monkeypatch.setattr("agent.llm.DEEPSEEK_API_KEY", "offline")
    monkeypatch.setattr("agent.project_research.public_proxy", lambda: None)
    blocked = ["sentinel", str(tmp_path), "asset.json", "notes.txt", "base64",
               *(base64.b64encode((folder / spec[k]).read_bytes()).decode() for k in ("entry", "preview"))]
    stages, aliases = [], []
    saved = {}
    scenario = "retry"

    async def preview(raw, mime, prompt, *, schema, stage):
        assert "展示" in prompt and "sentinel" not in prompt
        assert "fit" in schema["properties"]
        return dict(scene="sentinel-caption", fit="主体匹配"), {}

    def design(data):
        stages.append("retry" if "上次失败" in data else "plan")
        ids = []
        if scenario == "absent":
            assert "本地可分发素材" not in data
        else:
            alias, = data["本地可分发素材"]
            aliases.append(alias)
            capability = data["本地可分发素材"][alias]
            assert capability == dict(preview_fit="主体匹配", format="png", size=capability["size"], license="CC-BY-4.0",
                                      visual=dict(dimensions=[48, 36], mean_rgb=[233, 84, 33]))
            ids = [alias if scenario == "retry" and "上次失败" in data else "unknown"]
        return dict(applications={}, steps=[dict(task="展示色块", check="检查比例")], asset_ids=ids)

    real_ask = pp._ask

    async def ask(system, data, *, stage, **kwargs):
        if stage == "skills":
            return '{"skills":[],"public_skill":"","facts":[]}', {}
        if stage == "plan":
            return json.dumps(design(data)), {}
        return await real_ask(system, data, stage=stage, **kwargs)

    async def send(self, request, **kwargs):
        if request.method == "GET":
            assert request.url.path.endswith("/models")
            return httpx.Response(200, request=request, json={"data": [
                dict(id=m, max_completion_tokens=4096, modalities=["text"]) for m in PROJECT_MODELS]})
        wire = request.content.decode()
        assert not any(token in wire for token in blocked)
        body = json.loads(wire)
        model = body["model"]
        data = json.loads(body["messages"][1]["content"])
        if "待审提案" in data:
            stages.append("review")
            assert data["待审提案"]["asset_ids"] == (aliases[-1:] if scenario == "retry" else [])
            reply = dict(reason="检查", findings=[dict(detail="检查比例", risk="none",
                                                      evidence="proposal", criterion="goal")])
        elif "options" in data:
            stages.append("coordinate")
            assert json.loads(data["evidence"]["proposal"])["asset_ids"] == (aliases[-1:] if scenario == "retry" else [])
            reply = dict(action="prototype", reason="看小样", evidence_refs=["proposal"],
                         acceptance_ids=["goal"], next_check="看结果")
        else:
            assert model == (planner or "deepseek-flash")
            reply = design(data)
        return httpx.Response(200, request=request, headers={"X-OGRouter-Model": model}, json={
            "model": model, "usage": dict(prompt_tokens=300, completion_tokens=100),
            "choices": [dict(finish_reason="stop", message=dict(content=json.dumps(reply)))]})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr("agent.project_research.local_vision", preview)
    monkeypatch.setattr(pp, "_ask", ask)
    options = dict(planner=planner, allow_flash=review, public_topic="展示", use_examples=False, use_skills=False,
                   profile={"summary": {}}, allocation=allocation_for_store(tmp_path / "runtime.db"),
                   on_plan=lambda text, fields: saved.update(fields))
    item = SimpleNamespace(goal="展示", repository_root=str(tmp_path), next_step="")
    if planner == "deepseek-flash":
        # A misplaced library must not leak through the project source excerpt either.
        options.pop("profile")
    text, _ = await pp.make_plan(item, **options)
    assert stages == ["plan", "retry"] + (["review", "coordinate"] if review else [])
    assert len(aliases) == 2 and aliases[0] == aliases[1] != folder.name
    assert "sentinel-caption" in saved["local_asset_manifest"]
    assert "sentinel-pack" in saved["local_asset_manifest"] and "sentinel" not in text
    selected, = saved["assets"]
    assert selected["id"] == folder.name and selected["preview_scene"] == "sentinel-caption"
    assert "sentinel-caption" not in assets.describe_assets([selected])
    assert selected["size"] > 0
    if planner is None:
        (folder / "notes.txt").write_text("changed")
        with pytest.raises(ValueError, match="变化"):
            assets.stage_assets(tmp_path, [selected], (".",))
        assert not (tmp_path / "assets").exists()
        scenario = "reject"
        saved.clear()
        with pytest.raises(ModelOutputError, match="已授权素材"):
            await pp.make_plan(item, **options)
        assert not saved and aliases[0] != aliases[-1]
        scenario = "absent"
        monkeypatch.delenv("TSAGENT_ASSET_LIBRARY")
        await pp.make_plan(item, **options)
        assert saved["assets"] == []


@pytest.mark.parametrize("case", ["edit", "visual", "local_to_cloud", "no_library"])
async def test_cloud_body_excludes_local_manifest(tmp_path, monkeypatch, project, case):
    """Run real sidecar, persistence and cloud serialization with an offline HTTP transport."""
    import base64
    import io
    import httpx
    from agent import project_planning as pp, visual_review as vr
    from agent.flash_budget import allocation_for_store
    from agent.service.local_sidecar.dispatcher import SidecarDispatcher
    from tests.test_codex_work_item import stopped_run
    from tests.test_ha_r1_harness import setup_provider
    from tests.test_work_items import TENANT, rpc, service_at

    setup_provider(monkeypatch, [])
    lib = tmp_path / "private-library"
    folder, spec = make_library(lib)
    spec.update(description="private-description", preview="private-preview.png")
    Image.new("RGB", (32, 24), "red").save(folder / spec["preview"])
    (folder / "asset.json").write_text(json.dumps(spec))
    (lib / "private-invalid").mkdir()
    (lib / "private-invalid/asset.json").write_text("{}")
    enabled = case != "no_library"
    if enabled:
        monkeypatch.setenv("TSAGENT_ASSET_LIBRARY", str(lib))
    else:
        monkeypatch.delenv("TSAGENT_ASSET_LIBRARY", raising=False)
    before = snapshot(lib)
    blocked = ["Work fixture", "tile.png", "notes.txt", "Work test author", "private-", str(lib),
               "assets/sun", "CREDITS.txt", "本地素材 ·", "asset.json",
               *(base64.b64encode((folder / spec[k]).read_bytes()).decode() for k in ("entry", "preview"))]
    stages, aliases, posts = [], [], []
    goal = "produce v2"

    async def preview(images, goal, *, asset_preview):
        assert asset_preview
        return ["private-exception"], [dict(source=images[0][0], scene="private-caption", fit="仅风格匹配")], []

    def response(data):
        assert data["目标"] == goal
        if "用户勾选调研" in data:
            stages.append("triage")
            return dict(action="plan_directly", project_diagnosis="已有项目", reason="无需调研")
        stages.append("design")
        ids = list(data.get("本地可分发素材", {}))
        assert len(ids) == int(enabled)
        if enabled:
            assert ids[0] != "sun" and ids[0] not in aliases
            assert data["本地可分发素材"][ids[0]]["preview_fit"] == "仅风格匹配"
            aliases.extend(ids)
        return dict(applications={}, steps=[dict(task="produce v2", check="测试")], asset_ids=ids, allowed_paths=["."])

    real_ask = pp._ask

    async def ask(system, data, *, stage, **kwargs):
        if stage in ("triage", "plan"):
            assert not any(token in str(data) for token in blocked)
            return json.dumps(response(data)), {}
        return await real_ask(system, data, stage=stage, **kwargs)

    async def send(self, request, **kwargs):
        if request.method == "GET":
            assert request.url.path.endswith("/models")
            return httpx.Response(200, request=request, json={"data": [
                dict(id="kimi-k3", max_completion_tokens=4096, modalities=["text", "image"])]})
        wire = request.content.decode()
        assert not any(token in wire for token in blocked)
        body = json.loads(wire)
        content = body["messages"][1]["content"]
        if isinstance(content, list):
            stages.append("visual")
            assert goal in body["messages"][0]["content"]
            assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
            reply = dict(verdict="pass", summary="ok", defects=[])
        else:
            assert "base64" not in wire
            reply = response(json.loads(content))
        posts.append(stages[-1])
        model = body["model"]
        return httpx.Response(200, request=request, headers={"X-OGRouter-Model": model}, json={
            "model": model, "usage": dict(prompt_tokens=300, completion_tokens=100),
            "choices": [dict(finish_reason="stop", message=dict(content=json.dumps(reply)))]})

    monkeypatch.setenv("OGROUTER_API_KEY", "offline")
    monkeypatch.setattr("agent.llm.DEEPSEEK_API_KEY", "offline")
    monkeypatch.setattr("agent.project_research.public_proxy", lambda: None)
    monkeypatch.setattr("agent.project_research.review_images", preview)
    monkeypatch.setattr(pp, "_ask", ask)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    service, store = service_at(tmp_path)
    dispatcher = SidecarDispatcher(service, diagnostics=io.StringIO())
    try:
        store.upsert_workspace(TENANT, "project", path=str(project))
        item = (await rpc(dispatcher, "create_work_item", original_text=goal, workspace_id="project"))["result"]
        tid = item["task_id"]
        options = dict(task_id=tid, research=False, skills=False, examples=False,
                       planner="local" if case == "local_to_cloud" else "deepseek-flash")
        for index, color in enumerate(["blue", "green", ""]):
            plan = await rpc(dispatcher, "start_run", request_id=f"plan-{index}", request_text=goal,
                             session_id=item["session_id"], origin_planet="sun", metadata={"project_plan": options})
            assert plan["ok"], plan
            final = await stopped_run(dispatcher, plan["result"])
            assert final["status"] == "COMPLETED", final["output"]
            assert stages[-2:] == ["triage", "design"]
            detail = (await rpc(dispatcher, "get_work_item", task_id=tid))["result"]
            text = detail["plan_text"]
            assert goal in text and not any(token in text for token in blocked)
            if enabled:
                assert "assets/sun/tile.png" in detail["local_asset_manifest"]
                assert "private-exception" in detail["local_asset_manifest"]
            else:
                assert not detail["local_asset_manifest"]
            if case == "visual":
                screen = tmp_path / "screen.png"
                Image.new("RGB", (160, 120), "blue").save(screen)
                error = "private-exception: assets/sun/tile.png"
                telemetry = vr.CaptureTelemetry(console_errors=[error], failed_actions=[error], error=error,
                    failed_assets=[error], interaction_performed=error, observations=[dict(actual=error)])
                await vr.evaluate_visual_screenshots(screen, screen, goal=text, telemetry=telemetry,
                    vision_model="kimi-k3", allocation=allocation_for_store(store.path))
                assert stages[-1] == "visual"
                break
            if color:
                goal = text.replace("produce v2", f"produce v2 {color}", 1)
                edit = await rpc(dispatcher, "revise_work_item_goal", request_id=f"edit-{index}",
                                 task_id=tid, workspace_id="project", new_goal=goal)
                assert edit["ok"], edit
                options.update(previous_plan_run_id=detail["plan_run_id"], revise_plan=True, planner="deepseek-flash")
        expected = ["triage", "design"]
        if case == "visual":
            assert posts == [*expected, "visual"]
        else:
            assert posts == expected * (2 if case == "local_to_cloud" else 3)
        assert snapshot(lib) == before
    finally:
        await dispatcher.close()
        store.close()
