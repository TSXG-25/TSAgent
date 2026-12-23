import asyncio
import json
from zipfile import ZipFile

import httpx
import pytest

from evals.aelia.collector import collect as c


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(c, "results", {})


def test_evidence_bound_to_page():
    f = c.Finding(id=1, game="A", fact="example", quote="five coins")
    assert c.check(f, {1: "five  coins"})["matched"]
    assert not c.check(f, {1: "other page", 2: "five coins"})["matched"]


def test_adapt_after_empty_read_and_reject_snippet(monkeypatch):
    async def ask(log, schema, instruction, data):
        if schema is c.Brief:
            assert data == {1: "body only"}
            return c.Brief(findings=[c.Finding(game="A", id=1, fact="example", quote="snippet only")],
                           analysis="", gaps=["missing source"])
        n = len(data["history"])
        if n == 1:
            assert data["history"][0]["status"]["ddg"] == "ddg_empty_or_blocked"
        if n == 2:
            assert data["hits"][1]["title"] == "Guide"
        if n == 3:
            assert data["pages"] == {1: "body only"}
        return c.Step(action=["ddg", "bing", "read", "finish"][n],
                      ids=[1] if n == 2 else [], query=["a", "short", "", ""][n], rationale="why")

    async def call(tool, args):
        if tool == "search":
            return "No results were found for your search query."
        return "body only\n\n---\n[Content info: ...]"

    async def get(self, url, params):
        assert params["q"] == "short"
        return httpx.Response(200, request=httpx.Request("GET", url), text=(
            "<rss><channel><item><title>Guide</title><link>https://example.com</link>"
            "<description>snippet only</description></item></channel></rss>"))

    monkeypatch.setattr(c, "ask", ask)
    monkeypatch.setattr(c, "call_duckduckgo_tool", call)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    log = dict(calls=[])
    assert asyncio.run(c.collect(log)) == "review_required"
    assert not log["brief"]["findings"][0]["matched"]


def test_fixed_survives_online_failure_and_diagnostics_are_separate(monkeypatch):
    async def ask(log, schema, instruction, data):
        if schema is c.Brief:
            assert "1.2" in data[2] and len(data) == 4
            return c.Brief(findings=[], analysis="fixed", gaps=[])
        assert log["task"] == c.TASK and not data["hits"]
        return c.Step(action="ddg", query="retry", ids=[], rationale="why")

    async def search(engine, query, row):
        if query == c.CONTROL:
            return [{"title": "control"}]
        raise RuntimeError("offline")

    async def probe(row):
        row.update(challenge=True, http=202)

    monkeypatch.setattr(c, "ask", ask)
    monkeypatch.setattr(c, "search", search)
    monkeypatch.setattr(c, "probe", probe)
    asyncio.run(c.main())
    with ZipFile("Aelia-Mini-Qwen-Collector-v2-results.zip") as z:
        assert z.namelist() == ["collection.json"]
        result = json.loads(z.read("collection.json"))
    assert result["fixed"]["brief"]["analysis"] == "fixed"
    assert len(result["online"]["calls"]) == 1
    assert result["online"]["state"] == "no_search_results"
    assert result["diagnostic"]["calls"][-1]["challenge"]


def test_wiki_order_and_page_id(monkeypatch):
    async def pages(host, **params):
        if "generator" in params:
            return [dict(index=i, title=str(i), pageid=i, fullurl=f"https://{host}/{i}") for i in (2, 1)]
        assert params["pageids"] == 1
        return [dict(extract="real body", lastrevid=123)]

    monkeypatch.setattr(c, "wiki_pages", pages)
    hits = asyncio.run(c.search(c.WIKIS[0], "savings", {}))
    row = {}
    assert asyncio.run(c.fetch(hits[0], row)) == "real body"
    assert row["revision"] == 123


@pytest.mark.parametrize("text", ["Error: Refusing to fetch", "\n\n---\n[Content info: 0]"])
def test_empty_or_error_body_is_not_evidence(monkeypatch, text):
    async def call(*args):
        return text
    monkeypatch.setattr(c, "call_duckduckgo_tool", call)
    assert not asyncio.run(c.fetch({"url": "https://example.org"}, {}))


def test_unparsed_ddg_distinct_from_empty(monkeypatch):
    async def call(*args):
        return "Unexpected format"
    monkeypatch.setattr(c, "call_duckduckgo_tool", call)
    row = {}
    assert not asyncio.run(c.search("ddg", "test", row))
    assert row["status"] == "unparsed_response" and row["sample"] == "Unexpected format"
