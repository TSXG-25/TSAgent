import asyncio
import json
from pathlib import Path
from zipfile import ZipFile

import httpx

from evals.aelia.collector.v3 import primary as p, research as r
from evals.aelia.collector.v3.transfer import name, pack


def test_tavily_basic_free_only_and_resume(monkeypatch, tmp_path):
    requests = []
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")

    def answer(req):
        if req.url.host == "api.github.com":
            assert "authorization" not in req.headers
            return httpx.Response(200, json={"items":[]})
        if req.url.path == "/usage":
            return httpx.Response(200, json={"account":dict(plan_limit=1000, plan_usage=999, paygo_limit=0)})
        requests.append(json.loads(req.content))
        return httpx.Response(200, json={"usage":{"credits":1}, "results":[
            dict(title="no",url="https://example.com/a",content="snippet"),
            dict(title="yes",url="https://example.com/b",raw_content="full text")]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            plan = [r.Query(kind="project",terms="personal agent"), r.Query(kind="skill",terms="skills")]
            for _ in range(2):
                trace = []
                _, pages = await r.search(client,tmp_path,plan,trace)
                assert "test-key" not in str(trace)
                assert [x["body"] for x in pages] == ["full text"]
    asyncio.run(run())
    assert all(x["search_depth"] == "basic" and not x["auto_parameters"] for x in requests)
    assert len(requests) == 1


def test_paygo_and_depleted_free_quota_skip():
    async def run():
        for paygo,used in [(1,0),(0,1000)]:
            def answer(req):
                return httpx.Response(200, json={"account":dict(plan_limit=1000,plan_usage=used,paygo_limit=paygo)})
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                assert await r.tavily_remaining(client,"key") == 0
    asyncio.run(run())


def test_github_no_key_and_pinned_skill(monkeypatch, tmp_path):
    monkeypatch.delenv("TAVILY_API_KEY",raising=False)

    def answer(req):
        if req.url.path == "/search/repositories":
            return httpx.Response(200,json=dict(items=[dict(full_name="a/b",default_branch="main",
                license={"spdx_id":"MIT"},description="Test")]))
        return httpx.Response(200,json=dict(sha="abc",truncated=False,tree=[
            dict(type="blob",path=x) for x in ("example/SKILL.md","docs/review/SKILL.md","data.bin")]))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            repos,_ = await r.search(client,tmp_path,[r.Query(kind="skill",terms="review")],[])
            docs = await r.documents(client,repos[0],[])
            assert [d["url"] for d in docs] == ["https://github.com/a/b/blob/abc/docs/review/SKILL.md"]
    asyncio.run(run())


def test_only_exact_source_and_line():
    docs = {"1":dict(lines={"2":"A real source line."}, url="test")}
    notes = r.Notes(facts=[r.Fact(source=i,line=n,fact="claim",relevance="idea")
                           for i,n in [(1,2),(1,3),(2,2)]],gaps=[])
    approved, rejected = r.evidence(notes,docs)
    assert len(rejected)==2 and approved[0]["quote"]=="A real source line."


def facts():
    return [dict(kind="project",repo=x,license="MIT",quote="delegate work",fact=x,url="https://example.org")
            for x in ["repo1","repo2"]] + [
            dict(kind="skill",skill=x,quote="independent review",fact=x,url="https://example.org")
            for x in ["skill1","skill2"]]


def test_false_acceptance_and_invalid_advice():
    f = dict(enumerate(facts(),1))
    f[2]["license"] = "NOASSERTION"
    f[4]["skill"] = "skill1"
    decision = p.Review(accepted=[1,2,3,4],actions=[p.Advice(decision="d",why="w",verify="v",refs=[99])],
                        gaps=[],defer=[])
    _, actions, gaps = p.assess(decision,f)
    assert len(gaps)==3 and not actions


def test_primary_loop_stops_and_reuses_receipts(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(p,"INBOX",tmp_path)
    sent = []
    monkeypatch.setattr(p.subprocess,"run",lambda cmd, check: sent.append(Path(cmd[-1])))
    calls = []
    async def flash(role,data,**kwargs):
        calls.append(data)
        n = len(data["evidence"])
        assert kwargs["model"]=="deepseek-flash"
        return json.dumps(dict(accepted=list(range(1,n+1)),gaps=[],defer=[],
            actions=[dict(decision="d",why="w",verify="v",refs=[1])])),dict(upper_micro_cny=50)
    monkeypatch.setattr(p.project_cloud,"ask",flash)
    for n in [1,2]:
        pack(tmp_path/name("job",n,"evidence"),dict(evidence=facts()[(n-1)*2:n*2],gaps=[],plan={}))
    for _ in range(2):
        asyncio.run(p.main("job"))
    assert len(sent)==len(calls)==2
    with ZipFile(sent[0]) as z:
        assert not json.loads(z.read("data.json"))["done"]
    with ZipFile(sent[1]) as z:
        assert json.loads(z.read("data.json"))["done"]
        assert "skill1" in z.read("report.md").decode()


def test_mini_two_rounds_actual_handoff(tmp_path,monkeypatch):
    import importlib
    from types import SimpleNamespace
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    mini = importlib.import_module("mini")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mini,"INBOX",tmp_path)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    Path("job.txt").write_text("demo")
    monkeypatch.setenv("TSAGENT_QWEN_PORT","18084")
    packets = []

    async def get(self,url,**kwargs):
        request = httpx.Request("GET",url)
        if "/search/repositories" in url:
            return httpx.Response(200,request=request,json={"items":[dict(full_name="a/b",
                default_branch="main",description="d",license={"spdx_id":"MIT"})]})
        if "git/trees" in url:
            path = "review/SKILL.md" if packets else "README.md"
            return httpx.Response(200,request=request,json=dict(sha="abc",tree=[dict(path=path,type="blob")],
                                                               truncated=False))
        return httpx.Response(200,request=request,text="---\nname: review\ndescription: independent\n---\nVerify before accepting changes.")

    async def post(self,url,json):
        import json as codec
        schema = json["response_format"]["schema"]["title"]
        if schema == "Plan":
            if packets:
                assert "need more skills" in str(json["messages"])
            answer = {"queries":[{"terms":"agent skill","kind":"skill"}]}
        elif schema == "Pick":
            answer = {"ids":[1],"why":"relevant"}
        else:
            answer = dict(facts=[dict(source=1,line=1,fact="claim",relevance="relevant")], gaps=[])
        return httpx.Response(200,request=httpx.Request("POST",url),json=dict(
            choices=[dict(finish_reason="stop",message=dict(content=codec.dumps(answer)))],model="mock"))

    def send(cmd, check):
        with ZipFile(cmd[-2]) as archive:
            packets.append(json.loads(archive.read("data.json")))
        n = len(packets)
        pack(tmp_path/name("demo",n,"review"),dict(done=n==2,state="ok",feedback=["need more skills"],covered=[]))

    monkeypatch.setattr(mini, "subprocess",SimpleNamespace(run=send))
    monkeypatch.setattr(httpx.AsyncClient,"get",get)
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    for _ in range(2):
        asyncio.run(mini.main())
    assert [packet["evidence"][0]["kind"] for packet in packets]==["project","skill"]
    assert packets[1]["evidence"][0]["quote"]=="Verify before accepting changes."
