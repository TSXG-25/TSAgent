import asyncio
import json
import os
from pathlib import Path
import shutil

import pytest

from agent.visual_review import save_json_atomic as save, sha256_bytes as digest
from agent.project_planning import Assignment
from agent.service import codex_quota as quota
from evals.aelia.lantern import handoff


def test_limits_handle_multiple_windows_and_unknown_bucket():
    p = {"primary": {"usedPercent": 30}, "secondary": {"usedPercent": 48}}
    assert quota.check_codex_quota_gate(quota.account_snapshot({"rateLimits": p}, 1)).allowed
    p["secondary"]["usedPercent"] = 88
    assert not quota.check_codex_quota_gate(quota.account_snapshot({"rateLimits": p}, 1)).allowed
    with pytest.raises(ValueError, match="账户窗口"):
        quota.account_snapshot({"rateLimitsByLimitId": {"other": p}}, 1)


@pytest.fixture
def pkg(tmp_path):
    source = os.environ.get("AELIA_TEST_HANDOFF")
    if not source:
        pytest.skip("Requires the original single-file game and 4E research packet")
    root = tmp_path / "packet"
    root.mkdir()
    for name in [*handoff.read(Path(source), "handoff.json"), "handoff.json"]:
        shutil.copyfile(Path(source) / name, root / name)
    return root


def test_game_fixture_and_candidate_boundary(pkg):
    game = (pkg / "index.html").read_bytes()
    with pytest.raises(ValueError, match="CSS"):
        handoff.verify(game, game)
    with pytest.raises(ValueError, match="appending"):
        handoff.verify(game.replace(b"G.gold-=price", b"G.gold-=0"), game)
    candidate = game.replace(b"</style>", b"#shop-screen .price{color:black}</style>")
    assert [s[:3] for s in json.loads(handoff.verify(candidate, game))] == [
        [20,0,0], [8,0,0], [20,0,0], [10,10,1], [20,0,0]]


def test_changed_plan_cannot_reuse_review(pkg,tmp_path):
    (pkg / "design.json").write_text("{}")
    with pytest.raises(ValueError, match="design.json"):
        asyncio.run(handoff.evaluate(pkg, tmp_path))


def test_hold_returns_to_qwen_no_dispatch_and_resume(pkg, tmp_path, monkeypatch):
    calls = []
    async def ask(system, data, *, stage, schema):
        calls.append(stage)
        assert data["baseline_states"][3][:3] == [10,10,1]
        items = [dict(finding=i+1, kind="check_on_candidate", evidence="截图", next_step="查截图")
                 for i in range(len(data["review"]["findings"]))]
        return json.dumps(dict(items=items, recommendation="查证")), {"stage":stage}

    monkeypatch.setattr(handoff, "_ask", ask)
    first = asyncio.run(handoff.evaluate(pkg, tmp_path))
    assert first == asyncio.run(handoff.evaluate(pkg, tmp_path))
    assert calls == ["review_findings"]
    assert first["status"] == "candidate_checks" and not first["dispatched"]


def test_missing_findings_do_not_complete_checkpoint(pkg, tmp_path, monkeypatch):
    async def ask(*args, **kwargs):
        return '{"items": [], "recommendation":"skip"}', {}
    monkeypatch.setattr(handoff, "_ask", ask)
    with pytest.raises(ValueError, match="Missing"):
        asyncio.run(handoff.evaluate(pkg,tmp_path))
    assert list(tmp_path.rglob("prepared.json"))
    assert not list(tmp_path.rglob("result.json"))


def test_approved_plan_goes_to_local_decision_only(pkg, tmp_path, monkeypatch):
    report = handoff.read(pkg, "review.json")
    report["result"] = dict(verdict="approve", reason="test", findings=[])
    save(pkg / "review.json", report)
    binding = handoff.read(pkg, "handoff.json")
    binding["review.json"] = digest((pkg/"review.json").read_bytes())
    save(pkg / "handoff.json", binding)

    async def decide(item, files, feedback, *, saved_plan):
        assert item.aelia_managed and item.baseline_commit and item.allowed_paths == ("index.html",)
        assert json.loads(saved_plan)["proposal"] == handoff.read(pkg, "design.json")["result"]
        return Assignment(action="dispatch", reason="test", brief=saved_plan), saved_plan, []
    monkeypatch.setattr(handoff, "decide_assignment", decide)
    result = asyncio.run(handoff.evaluate(pkg, tmp_path))
    assert result["status"] == "quota_hold" and not result["dispatched"]


def test_structured_handoff_uses_primary_decision_once(pkg, tmp_path, monkeypatch):
    from evals.aelia.lantern import main_flash

    (pkg / "review.json").unlink()
    calls = []

    async def review(material, plan):
        calls.append("review")
        return main_flash.Review(reason="ready", findings=[]), {"stage":"flash_review", "finish_reason":"stop", "upper_micro_cny":1}

    monkeypatch.setattr(main_flash, "review_design", review)
    for _ in range(2):
        asyncio.run(main_flash.main(pkg))
    binding = handoff.read(pkg, "handoff.json")
    binding["review.json"] = digest((pkg / "review.json").read_bytes())
    save(pkg / "handoff.json", binding)

    result = asyncio.run(handoff.evaluate(pkg, tmp_path))
    assert calls == ["review"]
    assert result["status"] == "prototype" and not result["dispatched"]
    assert result["decision"]["assignee"] == "programmer"
