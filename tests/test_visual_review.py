"""Tests for lightweight multi-state screenshot visual review."""
from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest

from agent import visual_review as vr


def _write_png(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (320, 200)) -> None:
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


def test_review_web_candidate_separates_blocking_and_advisory(tmp_path, monkeypatch):
    base_dir = tmp_path / "base"
    cand_dir = tmp_path / "cand"
    out_dir = tmp_path / "out"
    cache_dir = tmp_path / "cache"
    base_dir.mkdir()
    cand_dir.mkdir()
    (base_dir / "index.html").write_text("<html>base</html>")
    (cand_dir / "index.html").write_text("<html>cand</html>")

    capture_roots: list[Path] = []

    def fake_capture(root: Path, init_p: Path, act_p: Path, *, actions=()):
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
    res_pass = asyncio.run(vr.review_web_candidate(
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
            }],
        }, {}

    monkeypatch.setattr(vr, "local_vision", blocking_vision)
    res_fix = asyncio.run(vr.review_web_candidate(
        base_dir, cand_dir, out_dir / "r2",
        goal="优化首页", base_commit="aaa111", candidate_commit="ccc333", cache_dir=cache_dir,
    ))
    assert res_fix.status == "fix"
    assert "状态栏与按钮重叠" in res_fix.rework_feedback
    assert len(res_fix.rework_images) == 2 and all(Path(p).is_file() for p in res_fix.rework_images)
    # Baseline was reused from cache_dir!
    assert capture_roots == [cand_dir, base_dir, cand_dir]


def test_review_web_candidate_degrades_gracefully_when_vision_unavailable(tmp_path, monkeypatch):
    base_dir = tmp_path / "base"
    cand_dir = tmp_path / "cand"
    base_dir.mkdir()
    cand_dir.mkdir()
    (base_dir / "index.html").write_text("<html>base</html>")
    (cand_dir / "index.html").write_text("<html>cand</html>")

    def clean_capture(root: Path, init_p: Path, act_p: Path, *, actions=()):
        _write_png(init_p, (40, 40, 80))
        _write_png(act_p, (80, 40, 40))
        return vr.CaptureTelemetry()

    async def broken_vision(*args, **kwargs):
        raise RuntimeError("vision endpoint offline")

    monkeypatch.setattr(vr, "capture_web_states_sync", clean_capture)
    monkeypatch.setattr(vr, "local_vision", broken_vision)

    res = asyncio.run(vr.review_web_candidate(
        base_dir, cand_dir, tmp_path / "out1",
        goal="优化首页", base_commit="a1", candidate_commit="b1",
    ))
    assert res.status == "skipped"
    assert "未审查" in res.summary
    assert set(res.screenshots) == {"before_initial", "before_active", "after_initial", "after_active"}

    # With deterministic browser runtime error, vision failure still reports blocking fix
    def error_capture(root: Path, init_p: Path, act_p: Path, *, actions=()):
        _write_png(init_p, (40, 40, 80))
        _write_png(act_p, (80, 40, 40))
        return vr.CaptureTelemetry(page_errors=["ReferenceError: foo is not defined"])

    monkeypatch.setattr(vr, "capture_web_states_sync", error_capture)
    res_err = asyncio.run(vr.review_web_candidate(
        base_dir, cand_dir, tmp_path / "out2",
        goal="优化首页", base_commit="a1", candidate_commit="b2",
    ))
    assert res_err.status == "fix"
    assert res_err.model == "browser_telemetry"
    assert "ReferenceError" in res_err.rework_feedback


def test_review_web_candidate_skips_non_web_repo(tmp_path):
    res = asyncio.run(vr.review_web_candidate(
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
