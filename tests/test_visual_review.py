"""Tests for lightweight multi-state screenshot visual review."""
from __future__ import annotations

import asyncio
import json
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest

from agent import visual_review as vr


def _write_png(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (320, 200)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    # Paint a contrasting block so it is non-blank
    for x in range(10, 80):
        for y in range(10, 60):
            img.putpixel((x, y), (255 - color[0], 255 - color[1], 255 - color[2]))
    img.save(path, format="PNG")


def test_build_labeled_review_sheet_resizes_and_stacks(tmp_path):
    init_png = tmp_path / "initial.png"
    act_png = tmp_path / "active.png"
    _write_png(init_png, (20, 40, 80), size=(1280, 800))
    _write_png(act_png, (60, 20, 40), size=(1280, 800))

    raw = vr.build_labeled_review_sheet(init_png, act_png, max_width=1024)
    with Image.open(BytesIO(raw)) as sheet:
        assert sheet.width == 1024
        # Two 640px panels + two 28px header bars = 1336px
        assert sheet.height == 2 * (640 + 28)


def test_review_visual_candidate_separates_blocking_and_advisory(tmp_path, monkeypatch):
    base_dir = tmp_path / "base"
    cand_dir = tmp_path / "cand"
    out_dir = tmp_path / "out"
    cache_dir = tmp_path / "cache"
    base_dir.mkdir()
    cand_dir.mkdir()
    (base_dir / "index.html").write_text("<html>base</html>")
    (cand_dir / "index.html").write_text("<html>cand</html>")

    capture_roots: list[Path] = []

    def fake_capture(root: Path, init_p: Path, act_p: Path, *, actions=(), viewport="desktop"):
        capture_roots.append(root)
        _write_png(init_p, (30, 50, 90))
        _write_png(act_p, (90, 50, 30))
        return vr.CaptureTelemetry(interaction_performed="click:#start", interaction_changed_screen=True)

    monkeypatch.setattr(vr, "capture_web_states_sync", fake_capture)

    # 1) Pure advisory suggestions -> verdict must be pass, no rework_feedback
    async def advisory_only(sheet, mime, prompt, **kwargs):
        assert "像素" in prompt and "craft" in prompt
        return {
            "verdict": "fix",  # Even if model mislabels verdict, zero blocking defects -> pass
            "summary": "整体正常，配色略素雅",
            "defects": [{
                "severity": "advisory", "dimension": "originality", "screen": "initial",
                "issue": "配色偏素雅", "fix_hint": "可适当提高饱和度",
            }],
        }, {}

    monkeypatch.setattr(vr, "local_vision", advisory_only)
    res_pass = asyncio.run(vr.review_visual_candidate(
        base_dir, cand_dir, out_dir / "r1",
        goal="优化首页", base_commit="aaa111", candidate_commit="bbb222", cache_dir=cache_dir,
    ))
    assert res_pass.status == "pass"
    assert res_pass.rework_feedback == "" and res_pass.rework_images == []
    assert set(res_pass.screenshots) == {"before_initial", "before_active", "after_initial", "after_active"}
    assert capture_roots == [cand_dir, base_dir]

    # 2) Blocking defect + cached baseline -> skips re-capturing base_dir, populates rework_images
    async def blocking_vision(sheet, mime, prompt, **kwargs):
        return {
            "verdict": "fix",
            "summary": "画布按钮文字重叠",
            "defects": [{
                "severity": "blocking", "dimension": "craft", "screen": "active",
                "issue": "状态栏与按钮重叠", "fix_hint": "将按钮下移 16px",
                "criterion": "优化首页", "region": "顶栏", "impact": "按钮不可读",
            }],
        }, {}

    monkeypatch.setattr(vr, "local_vision", blocking_vision)
    res_fix = asyncio.run(vr.review_visual_candidate(
        base_dir, cand_dir, out_dir / "r2",
        goal="优化首页", base_commit="aaa111", candidate_commit="ccc333", cache_dir=cache_dir,
    ))
    assert res_fix.status == "fix"
    assert "状态栏与按钮重叠" in res_fix.rework_feedback
    assert len(res_fix.rework_images) == 2 and all(Path(p).is_file() for p in res_fix.rework_images)
    # Baseline was reused from cache_dir!
    assert capture_roots == [cand_dir, base_dir, cand_dir]


def test_review_visual_candidate_degrades_gracefully_when_vision_unavailable(tmp_path, monkeypatch):
    base_dir = tmp_path / "base"
    cand_dir = tmp_path / "cand"
    base_dir.mkdir()
    cand_dir.mkdir()
    (base_dir / "index.html").write_text("<html>base</html>")
    (cand_dir / "index.html").write_text("<html>cand</html>")

    def clean_capture(root: Path, init_p: Path, act_p: Path, *, actions=(), viewport="desktop"):
        _write_png(init_p, (40, 40, 80))
        _write_png(act_p, (80, 40, 40))
        return vr.CaptureTelemetry()

    async def broken_vision(*args, **kwargs):
        raise RuntimeError("vision endpoint offline")

    monkeypatch.setattr(vr, "capture_web_states_sync", clean_capture)
    monkeypatch.setattr(vr, "local_vision", broken_vision)

    res = asyncio.run(vr.review_visual_candidate(
        base_dir, cand_dir, tmp_path / "out1",
        goal="优化首页", base_commit="a1", candidate_commit="b1",
    ))
    assert res.status == "skipped"
    assert "未审查" in res.summary
    assert set(res.screenshots) == {"before_initial", "before_active", "after_initial", "after_active"}

    # With deterministic browser runtime error, vision failure still reports blocking fix
    def error_capture(root: Path, init_p: Path, act_p: Path, *, actions=(), viewport="desktop"):
        _write_png(init_p, (40, 40, 80))
        _write_png(act_p, (80, 40, 40))
        return vr.CaptureTelemetry(page_errors=["ReferenceError: foo is not defined"])

    monkeypatch.setattr(vr, "capture_web_states_sync", error_capture)
    res_err = asyncio.run(vr.review_visual_candidate(
        base_dir, cand_dir, tmp_path / "out2",
        goal="优化首页", base_commit="a1", candidate_commit="b2",
    ))
    assert res_err.status == "fix"
    assert res_err.model == "browser_telemetry"
    assert "ReferenceError" in res_err.rework_feedback


def test_review_visual_candidate_skips_non_web_repo(tmp_path):
    res = asyncio.run(vr.review_visual_candidate(
        tmp_path, tmp_path, tmp_path / "out",
        goal="backend refactor", base_commit="a", candidate_commit="b",
    ))
    assert res.status == "skipped" and "index.html" in res.summary


def test_capture_web_states_real_playwright(tmp_path):
    if not Path(vr._CHROME_EXECUTABLE).is_file():
        pytest.skip("Local Google Chrome not installed")
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(
        "<!doctype html><html><body style='margin:0;background:#102030;color:#fff;font:24px sans-serif'>"
        "<div id='screen' style='padding:40px'><h1>Title Screen</h1>"
        "<button id='start' style='font-size:20px;padding:12px 24px'>Start Game</button></div>"
        "<script>document.getElementById('start').onclick=()=>{document.body.style.background='#301020';"
        "document.getElementById('screen').innerHTML='<h1>Active Gameplay</h1><p>Score: 100</p>';};</script>"
        "</body></html>",
        encoding="utf-8",
    )
    init_png = tmp_path / "initial.png"
    act_png = tmp_path / "active.png"
    tel = vr.capture_web_states_sync(site, init_png, act_png)
    if tel.error and ("Operation not permitted" in tel.error or "Permission" in tel.error):
        pytest.skip(f"Headless Chrome blocked by sandbox: {tel.error}")
    assert tel.error == "", tel
    assert init_png.is_file() and act_png.is_file()
    assert not tel.blank_initial and not tel.blank_active
    assert tel.interaction_changed_screen is True
    assert tel.page_errors == [] and tel.failed_assets == []


def test_static_preview_server_blocks_symlinks_secrets_and_listings(tmp_path):
    import urllib.error
    import urllib.request

    secret = tmp_path / "outside-secret.txt"
    secret.write_text("TOP_SECRET_VALUE", encoding="utf-8")
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    (site / ".env").write_text("API_KEY=secret", encoding="utf-8")
    (site / "escape.txt").symlink_to(secret)
    (site / "subdir").mkdir()
    (site / "subdir" / "note.txt").write_text("hi", encoding="utf-8")

    with vr._local_preview_server(site) as port:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as resp:
            assert resp.status == 200 and b"ok" in resp.read()
        for blocked in ("/escape.txt", "/.env", "/subdir/", "/../outside-secret.txt"):
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(f"http://127.0.0.1:{port}{blocked}")
            assert exc.value.code == 403, (blocked, exc.value.code)
        with pytest.raises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/does-not-exist.js")
        assert missing.value.code == 404


def test_strict_preview_url_blocks_other_localhost_ports():
    assert vr._is_allowed_preview_url("http://127.0.0.1:45678/index.html", 45678) is True
    assert vr._is_allowed_preview_url("data:image/png;base64,abc", 45678) is True
    assert vr._is_allowed_preview_url("http://127.0.0.1:18084/v1/models", 45678) is False
    assert vr._is_allowed_preview_url("http://localhost:45678/", 45678) is False
    assert vr._is_allowed_preview_url("https://example.com/a.js", 45678) is False


def test_explicit_action_failure_blocks_and_never_substitutes_other_button(tmp_path, monkeypatch):
    if not Path(vr._CHROME_EXECUTABLE).is_file():
        pytest.skip("Local Google Chrome not installed")
    site = tmp_path / "disabled_game"
    site.mkdir()
    (site / "index.html").write_text(
        "<!doctype html><html><body style='margin:0;background:#101828;color:#fff;font:24px sans-serif'>"
        "<main id='view' style='padding:40px'><h1>Game Title</h1>"
        "<button id='start' disabled style='padding:12px 24px;opacity:0.5'>Start</button>"
        "<button id='settings' style='padding:12px 24px;margin-left:16px'>Settings</button></main>"
        "<script>document.getElementById('settings').onclick=()=>{"
        "document.getElementById('view').innerHTML='<h1>Settings Panel</h1><p>Volume: 80%</p>';};</script>"
        "</body></html>",
        encoding="utf-8",
    )
    init_png = tmp_path / "initial.png"
    act_png = tmp_path / "active.png"
    tel = vr.capture_web_states_sync(
        site, init_png, act_png, actions=[{"kind": "click", "target": "Start", "wait_ms": 200}],
    )
    if tel.error and ("Operation not permitted" in tel.error or "Permission" in tel.error):
        pytest.skip(f"Headless Chrome blocked by sandbox: {tel.error}")
    assert tel.error == "", tel
    assert tel.requested_actions == ["click:Start"]
    assert len(tel.failed_actions) == 1 and "禁用" in tel.failed_actions[0]
    # Must NOT fall back to clicking Settings!
    assert tel.interaction_performed == "none"
    assert tel.interaction_changed_screen is False

    # Even if VL naively returns pass, deterministic browser failed_actions forces blocking fix
    seen_prompts: list[str] = []

    async def lenient_vl(sheet, mime, prompt, **kwargs):
        seen_prompts.append(prompt)
        return {"verdict": "pass", "summary": "画面无异常", "defects": []}, {}

    monkeypatch.setattr(vr, "local_vision", lenient_vl)
    res = asyncio.run(vr.review_visual_candidate(
        site, site, tmp_path / "out",
        goal="点击开始进入游戏",
        base_commit="base111", candidate_commit="cand222",
        visual_check_actions=[{"kind": "click", "target": "Start", "wait_ms": 200}],
    ))
    assert res.status == "fix"
    assert any(d.severity == "blocking" and d.dimension == "functionality" and "Start" in d.issue for d in res.defects)
    assert "01 INITIAL / 首屏画面" in seen_prompts[0] and "验收工具" in seen_prompts[0]


def test_planning_and_visual_review_share_baseline_cache_across_worktrees(tmp_path, monkeypatch):
    from agent import project_research as pr

    wt_a = tmp_path / "wt-plan-a"
    wt_b = tmp_path / "wt-plan-b"
    cand = tmp_path / "wt-cand"
    cache = tmp_path / "cache"
    for d in (wt_a, wt_b, cand):
        d.mkdir()
        (d / "index.html").write_text("<html><body>game</body></html>", encoding="utf-8")

    init_calls: list[Path] = []
    state_calls: list[Path] = []

    def fake_init_cap(root: Path, out: Path) -> bool:
        init_calls.append(root)
        _write_png(out, (20, 40, 80))
        return True

    def fake_state_cap(root: Path, init_p: Path, act_p: Path, *, actions=(), viewport="desktop"):
        state_calls.append(root)
        _write_png(init_p, (40, 60, 100))
        _write_png(act_p, (100, 60, 40))
        return vr.CaptureTelemetry(interaction_performed="click:Start", interaction_changed_screen=True)

    async def fake_diag_vision(*args, **kwargs):
        return {"diagnosis": "首屏正常"}, {}

    async def fake_review_vision(*args, **kwargs):
        return {"verdict": "pass", "summary": "ok", "defects": []}, {}

    monkeypatch.setattr(vr, "capture_initial_web_screenshot_sync", fake_init_cap)
    monkeypatch.setattr(vr, "capture_web_states_sync", fake_state_cap)
    monkeypatch.setattr(pr, "local_vision", fake_diag_vision)
    monkeypatch.setattr(vr, "local_vision", fake_review_vision)

    commit = "abcdef1234567890abcdef"
    diag1, path1 = asyncio.run(pr.capture_visual_baseline_diagnosis(str(wt_a), commit, cache_dir=cache))
    diag2, path2 = asyncio.run(pr.capture_visual_baseline_diagnosis(str(wt_b), commit, cache_dir=cache))
    assert diag1 == "首屏正常" and diag2 == "首屏正常"
    # Second planning run in a different temp worktree hits the exact same commit cache!
    assert path1 == path2 and path1 == cache / "visual-baselines" / "commit-abcdef1234567890" / "before-initial.png"
    assert len(init_calls) == 1

    # Visual review writes/reuses in the exact same commit cache directory and preserves planning's before-initial.png
    planned_bytes = path1.read_bytes()
    out1 = tmp_path / "rev1"
    res1 = asyncio.run(vr.review_visual_candidate(
        wt_b, cand, out1, goal="优化画面", base_commit=commit, candidate_commit="new999", cache_dir=cache,
    ))
    assert res1.status == "pass"
    assert (out1 / "before-initial.png").read_bytes() == planned_bytes
    # Second review reuses both cached before-initial.png and before-active-*.png without re-capturing base!
    state_calls.clear()
    res2 = asyncio.run(vr.review_visual_candidate(
        wt_a, cand, tmp_path / "rev2", goal="优化画面", base_commit=commit, candidate_commit="new999", cache_dir=cache,
    ))
    assert res2.status == "pass" and state_calls == [cand]


def test_exact_click_target_rejects_fuzzy_substring_and_ambiguous_matches(tmp_path):
    if not Path(vr._CHROME_EXECUTABLE).is_file():
        pytest.skip("Local Google Chrome not installed")

    # Case 1 & 2: Disabled "Start" / "开始" with enabled substring decoy ("Restart" / "开始设置") placed FIRST
    for label, decoy, disabled_btn in (
        ("en", "Restart", "Start"),
        ("zh", "开始设置", "开始"),
    ):
        site = tmp_path / f"site-{label}"
        site.mkdir()
        (site / "index.html").write_text(
            "<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body style='margin:0;background:#101828;color:#fff;font:24px sans-serif'>"
            f"<main id='view' style='padding:40px'><h1>Demo {label}</h1>"
            f"<button id='decoy'>{decoy}</button>"
            f"<button id='real' disabled>{disabled_btn}</button></main>"
            "<script>document.getElementById('decoy').onclick=()=>{"
            "document.getElementById('view').innerHTML='<h1>WRONG DECOY CLICKED</h1>';};</script>"
            "</body></html>",
            encoding="utf-8",
        )
        tel = vr.capture_web_states_sync(
            site, tmp_path / f"{label}-init.png", tmp_path / f"{label}-act.png",
            actions=[{"kind": "click", "target": disabled_btn, "wait_ms": 150}],
        )
        if tel.error and ("Operation not permitted" in tel.error or "Permission" in tel.error):
            pytest.skip(f"Headless Chrome blocked by sandbox: {tel.error}")
        assert tel.error == "", tel
        assert tel.interaction_performed == "none", (label, tel)
        assert tel.interaction_changed_screen is False, (label, tel)
        assert len(tel.failed_actions) == 1 and "禁用" in tel.failed_actions[0], (label, tel)

    # Case 3: Ambiguous duplicate buttons fail instead of clicking .first; CSS selector logs actual label
    dup_site = tmp_path / "site-dup"
    dup_site.mkdir()
    (dup_site / "index.html").write_text(
        "<!doctype html><html><head><meta charset='utf-8'></head>"
        "<body style='margin:0;background:#101828;color:#fff;font:24px sans-serif'>"
        "<main id='view' style='padding:40px'><button>Play</button><button>Play</button>"
        "<button id='go'>立即出发</button></main>"
        "<script>document.getElementById('go').onclick=()=>{"
        "document.getElementById('view').innerHTML='<h1>PLAYING</h1>';};</script>"
        "</body></html>",
        encoding="utf-8",
    )
    amb_tel = vr.capture_web_states_sync(
        dup_site, tmp_path / "dup-init.png", tmp_path / "dup-act.png",
        actions=[{"kind": "click", "target": "Play", "wait_ms": 150}],
    )
    assert amb_tel.interaction_performed == "none"
    assert len(amb_tel.failed_actions) == 1 and "无法唯一确定" in amb_tel.failed_actions[0]

    sel_tel = vr.capture_web_states_sync(
        dup_site, tmp_path / "sel-init.png", tmp_path / "sel-act.png",
        actions=[{"kind": "click", "target": "#go", "wait_ms": 150}],
    )
    assert sel_tel.failed_actions == []
    assert sel_tel.interaction_performed == "click:#go[立即出发]"
    assert sel_tel.interaction_changed_screen is True

    # Case 4: Valid CSS selectors (button#go, button.play) AND button text containing '+' ("继续 +1") all work
    combo_site = tmp_path / "site-combo"
    combo_site.mkdir()
    (combo_site / "index.html").write_text(
        "<!doctype html><html><head><meta charset='utf-8'></head>"
        "<body style='margin:0;background:#101828;color:#fff;font:24px sans-serif'>"
        "<main id='view' style='padding:40px'>"
        "<button id='go' class='play'>继续 +1</button></main>"
        "<script>document.getElementById('go').onclick=()=>{"
        "document.getElementById('view').innerHTML='<h1>CLICKED OK</h1>';};</script>"
        "</body></html>",
        encoding="utf-8",
    )
    for target in ("#go", "button#go", "button.play", "继续 +1"):
        t_res = vr.capture_web_states_sync(
            combo_site, tmp_path / f"c-{abs(hash(target))}-i.png", tmp_path / f"c-{abs(hash(target))}-a.png",
            actions=[{"kind": "click", "target": target, "wait_ms": 150}],
        )
        assert t_res.failed_actions == [], (target, t_res)
        assert t_res.interaction_changed_screen is True, (target, t_res)

    # Case 5: Empty click/key target is recorded as a failure rather than silently skipped
    empty_tel = vr.capture_web_states_sync(
        combo_site, tmp_path / "empty-i.png", tmp_path / "empty-a.png",
        actions=[{"kind": "click", "target": ""}],
    )
    assert empty_tel.requested_actions == ["click:"]
    assert len(empty_tel.failed_actions) == 1 and "缺少" in empty_tel.failed_actions[0]


def test_wait_respects_explicit_zero_and_defaults_only_when_omitted():
    from unittest.mock import Mock

    page = Mock()
    performed, _, failed = vr._run_interaction_actions(page, [{"kind": "wait", "wait_ms": 0}, {"kind": "wait"}])
    assert not failed and performed == "wait:0ms, wait:600ms"
    page.wait_for_timeout.assert_called_once_with(600)


def test_long_plan_preserves_tail_clarifications_in_visual_review_prompt(tmp_path, monkeypatch):
    init_png = tmp_path / "init.png"
    act_png = tmp_path / "act.png"
    _write_png(init_png, (20, 40, 80))
    _write_png(act_png, (80, 40, 20))

    seen_prompts: list[str] = []

    async def capture_prompt(sheet, mime, prompt, **kwargs):
        seen_prompts.append(prompt)
        return {"verdict": "pass", "summary": "ok", "defects": []}, {}

    monkeypatch.setattr(vr, "local_vision", capture_prompt)
    tail = "\n\n### 用户开工前确认\n- 补充方向 — 维护期间取消进入游戏的要求，Start 必须保持禁用。只验收 Settings 展示 Volume: 50%。"
    for padding_len in (1_500, 15_000):
        long_goal = ("实施步骤详情说明。" * (padding_len // 9 + 1))[:padding_len] + tail
        verdict, _ = asyncio.run(vr.evaluate_visual_screenshots(
            init_png, act_png, goal=long_goal, telemetry=vr.CaptureTelemetry(),
        ))
        assert verdict.verdict == "pass"
        assert "维护期间取消进入游戏的要求" in seen_prompts[-1]
        assert "Volume: 50%" in seen_prompts[-1]


def _godot_project(root: Path) -> None:
    root.mkdir(exist_ok=True)
    (root / "project.godot").write_text("""config_version=5
[application]
config/name="Visual test"
run/main_scene="res://main.tscn"
[display]
window/size/viewport_width=1280
window/size/viewport_height=800
""")
    (root / "main.tscn").write_text("""[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://main.gd" id="1"]

[node name="Main" type="ColorRect"]
offset_right = 1280.0
offset_bottom = 800.0
color = Color(0.065, 0.11, 0.25, 1)
script = ExtResource("1")

[node name="Title" type="Label" parent="."]
offset_left = 96.0
offset_top = 112.0
theme_override_font_sizes/font_size = 54
text = "Flight Deck"

[node name="Launch" type="Button" parent="."]
offset_left = 96.0
offset_top = 260.0
offset_right = 360.0
offset_bottom = 340.0
theme_override_font_sizes/font_size = 32
text = "Start"

[node name="Locked" type="Button" parent="."]
offset_left = 96.0
offset_top = 380.0
offset_right = 360.0
offset_bottom = 460.0
theme_override_font_sizes/font_size = 32
text = "Locked"
disabled = true
""")
    (root / "main.gd").write_text("""extends ColorRect
func _ready():
    $Launch.pressed.connect(start)

func start():
    color = Color(0.02, 0.38, 0.30)
    $Title.text = "Flight active"
    $Launch.hide()
    $Locked.hide()

func _input(event):
    if event is InputEventKey and event.pressed and event.keycode == KEY_SPACE:
        start()
""")


async def test_godot_missing_cli_and_web_precedence(tmp_path, monkeypatch):
    _godot_project(tmp_path)
    monkeypatch.setattr("agent.project_research.tool_binary", lambda name: None)
    res = await vr.review_visual_candidate(tmp_path / "empty", tmp_path, tmp_path / "out", goal="启动",
                                           base_commit="a", candidate_commit="b")
    assert res.status == "skipped" and "本机未安装 Godot CLI" in res.summary
    (tmp_path / "index.html").write_text("web")
    assert vr.visual_entry(tmp_path) == "index.html"


@pytest.mark.parametrize("error,capture_error", [
    ("SCRIPT ERROR: Invalid access", ""), ("Godot 退出码 1", ""),
    ("ERROR: res://main.tscn:2 - Parse Error", "Godot 主场景无法加载"),
])
async def test_godot_failure_before_screenshot_blocks(tmp_path, monkeypatch, error, capture_error):
    _godot_project(tmp_path)

    async def capture(*args, **kwargs):
        return vr.CaptureTelemetry(page_errors=[error], error=capture_error)

    monkeypatch.setattr(vr, "capture_godot_states", capture)
    res = await vr.review_visual_candidate(tmp_path / "empty", tmp_path, tmp_path / "out", goal="启动",
                                           base_commit="a", candidate_commit="b")
    assert res.status == "fix" and error in res.rework_feedback and not res.rework_images


@pytest.mark.parametrize("missing", [False, True])
async def test_real_godot_configured_scene_must_load(tmp_path, missing):
    from agent.project_research import tool_binary
    if not tool_binary("godot"):
        pytest.skip("requires local Godot 4 and a graphical session")
    project = tmp_path / "candidate"
    _godot_project(project)
    scene = project / "main.tscn"
    if missing:
        scene.unlink()
    else:
        scene.write_text("[gd_scene format=3]\n[node name=\n")
    result = await vr.review_visual_candidate(
        tmp_path / "empty", project, tmp_path / "out", goal="打开主场景", base_commit="a", candidate_commit="b",
    )
    assert result.status == "fix" and not result.rework_images, result
    assert result.telemetry["page_errors"]
    assert ("run/main_scene" if missing else "Parse Error") in result.rework_feedback


@pytest.mark.parametrize("setting", ["OS.low_processor_usage_mode = true", "get_window().mode = Window.MODE_MINIMIZED"])
async def test_godot_capture_does_not_depend_on_window_redraw(tmp_path, setting):
    from agent.project_research import tool_binary
    if not tool_binary("godot"):
        pytest.skip("requires local Godot 4 and a graphical session")
    project = tmp_path / "candidate"
    _godot_project(project)
    script = project / "main.gd"
    script.write_text(script.read_text().replace("func _ready():", f"func _ready():\n    {setting}"))
    initial, active = tmp_path / "initial.png", tmp_path / "active.png"
    result = await vr.capture_godot_states(
        project, initial, active, actions=[{"kind": "click", "target": "Start"}],
    )
    assert not result.error and not result.page_errors and not result.failed_actions, result
    assert not result.blank_initial and not result.blank_active and result.interaction_changed_screen
    # The scene changes from blue to green. A stale frame or cursor change is insufficient.
    with Image.open(initial) as before, Image.open(active) as after:
        _, green, blue = before.convert("RGB").getpixel((600, 400))
        assert blue > green
        _, green, blue = after.convert("RGB").getpixel((600, 400))
        assert green > blue


async def test_real_godot_renders_and_blocks_failed_actions(tmp_path, monkeypatch):
    from agent.project_research import tool_binary
    if not tool_binary("godot"):
        pytest.skip("requires local Godot 4 and a graphical session")

    async def vision(*args, **kwargs):
        return {"verdict": "pass", "summary": "场景已显示", "defects": []}, {}

    monkeypatch.setattr(vr, "local_vision", vision)
    project = tmp_path / "candidate"
    _godot_project(project)

    async def check(target):
        return await vr.review_visual_candidate(
            tmp_path / "empty", project, tmp_path / target, goal="检查按钮", base_commit="a", candidate_commit="b",
            visual_check_actions=[{"kind": "click", "target": target, "expect": "Flight active"}],
        )

    unsupported = await vr.review_visual_candidate(
        tmp_path / "empty", project, tmp_path / "reload", goal="检查刷新", base_commit="a", candidate_commit="b",
        visual_check_actions=[{"kind": "reload", "expect": "Start"}])
    assert unsupported.status == "uncovered" and not unsupported.rework_feedback
    assert not unsupported.telemetry["failed_actions"]
    ok = await check("Start")
    assert ok.status == "pass" and ok.telemetry["interaction_changed_screen"], ok
    for name in ok.screenshots.values():
        assert not vr._is_blank_image(tmp_path / "Start" / name)
    for target in ("Locked", "Missing"):
        bad = await check(target)
        assert bad.status == "fix" and target in bad.telemetry["failed_actions"][0], bad
        assert not bad.telemetry["interaction_performed"] and not bad.telemetry["interaction_changed_screen"]
    script = project / "main.gd"
    script.write_text(script.read_text().replace("    color =", "    var items := []\n    print(items[5])\n    color ="))
    broken = await check("Launch")
    assert broken.status == "fix" and "SCRIPT ERROR:" in broken.rework_feedback, broken
    (project / "project.godot").write_text("config_version=5\n[application]\n")
    skipped = await check("NoScene")
    assert skipped.status == "uncovered" and "main_scene" in skipped.summary


@pytest.mark.parametrize("model", ["", "kimi-k3"])
async def test_vision_format_retry_reuses_same_sheet(tmp_path, monkeypatch, model):
    from agent import project_cloud
    sheets = []
    path = tmp_path / "screen.png"
    _write_png(path, (30, 50, 90))

    async def ask(*args, **kwargs):
        sheets.append(kwargs["image"] if model else args[0])
        if len(sheets) == 1:
            return ("{}" if model else {}), {}
        assert "上次失败" in args[-1]
        result = dict(verdict="pass", summary="界面清晰")
        return (json.dumps(result) if model else result), {}

    monkeypatch.setattr(project_cloud if model else vr, "ask" if model else "local_vision", ask)
    verdict, _ = await vr.evaluate_visual_screenshots(
        path, path, goal="检查布局", telemetry=vr.CaptureTelemetry(), vision_model=model,
    )
    assert verdict.verdict == "pass" and len(sheets) == 2 and sheets[0] == sheets[1]


@pytest.mark.parametrize("mode", ["menu", "lost", "stuck", "confirm", "reload"])
async def test_final_state_proof_beats_intermediate_frames(tmp_path, monkeypatch, mode):
    if not Path(vr._CHROME_EXECUTABLE).is_file():
        pytest.skip("Local Google Chrome not installed")

    async def vision(*args, **kwargs):
        assert mode in ("confirm", "reload"), "incomplete evidence went to the reviewer"
        return {"verdict": "pass", "summary": "目标已显示"}, {}

    monkeypatch.setattr(vr, "local_vision", vision)
    site = tmp_path / "site"
    site.mkdir()
    js = {
        "menu": "document.body.style.background='silver'",
        "lost": "done()",
        "reload": "localStorage.ok='yes'; done()",
        "confirm": "button.innerText='Confirm'; button.onclick=done",
        "stuck": "button.innerText='Confirm'; button.onclick=()=>{}",
    }[mode]
    (site / "index.html").write_text(f"""<h1>Project</h1><button id="button">Go</button>
<script>
function done() {{button.outerHTML='<h2>Ready</h2>'}}
button.onclick=()=>{{{js}}}
if (localStorage.ok) done()
</script>""")
    first = "Confirm" if mode in ("stuck", "confirm") else "Ready"
    actions = [dict(kind="click", target="Go", expect=first, wait_ms=0)]
    if mode in ("lost", "reload"):
        actions.append(dict(kind="reload", expect="Ready", wait_ms=0))
    if first == "Confirm":
        actions.append(dict(kind="click", target="Confirm", expect="Ready", wait_ms=0))
    out = tmp_path / "out"
    result = await vr.review_visual_candidate(tmp_path / "base", site, out, goal="Complete",
                                               base_commit="a", candidate_commit="b", visual_check_actions=actions, visual_viewport="mobile")
    if "Operation not permitted" in result.summary:
        pytest.skip(result.summary)
    assert result.status == ("pass" if mode in ("confirm", "reload") else "uncovered"), result
    assert not result.rework_images
    assert result.telemetry["observations"][-1]["reached"] == (result.status == "pass")
    assert ("after_middle" in result.screenshots) == (len(actions) == 2)
    with Image.open(out / "after-active.png") as frame:
        assert frame.size == (375, 667)


async def test_taste_without_confirmed_criterion_cannot_spend_quota(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("site")

    async def capture(root, initial, active, actions, viewport):
        _write_png(initial, (50, 60, 90))
        _write_png(active, (40, 60, 70))
        return vr.CaptureTelemetry()

    async def taste(*args, **kwargs):
        return vr.VisualReviewVerdict(verdict="fix", summary="偏好渐变", defects=[
            vr.VisualDefect(severity="blocking", dimension="originality", screen="active",
                            region="背景", impact="不够炫", criterion="大量渐变", issue="低分", fix_hint="增加渐变")
        ]), "fixture"

    monkeypatch.setattr(vr, "_capture_states", capture)
    monkeypatch.setattr(vr, "evaluate_visual_screenshots", taste)
    result = await vr.review_visual_candidate(tmp_path / "empty", tmp_path, tmp_path / "out",
                                              goal="清晰", base_commit="a", candidate_commit="b")
    assert result.status == "pass" and result.defects[0].severity == "advisory"
    assert not result.rework_images and not result.rework_feedback


@pytest.mark.parametrize("interactive", [False, True])
async def test_mobile_viewport_is_not_an_action(tmp_path, monkeypatch, interactive):
    if not Path(vr._CHROME_EXECUTABLE).is_file():
        pytest.skip("Local Google Chrome not installed")

    async def vision(*args, **kwargs):
        assert not interactive
        return {"verdict": "pass", "summary": "标题可见"}, {}

    monkeypatch.setattr(vr, "local_vision", vision)
    (tmp_path / "index.html").write_text("""<h1>Workshop</h1>
<button onclick="this.textContent='Done'">Open</button>""")
    out = tmp_path / "out"
    result = await vr.review_visual_candidate(
        tmp_path / "empty", tmp_path, out, goal="移动页", base_commit="a", candidate_commit="b",
        visual_viewport="mobile", visual_criteria=["标题可见"],
        visual_check_actions=[dict(kind="click", target="Open")] if interactive else [])
    assert result.status == ("uncovered" if interactive else "pass"), result
    with Image.open(out / "after-active.png") as frame:
        assert frame.size == (375, 667)
    assert result.telemetry["interaction_changed_screen"] == interactive
