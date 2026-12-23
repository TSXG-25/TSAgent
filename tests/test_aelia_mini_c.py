import json
import httpx
from evals.aelia.mini_c import evaluate


def test_full_mini_hybrid(tmp_path):
    def reply(req):
        body=json.loads(req.content)
        msg=body['messages'][1]['content']
        review=req.url.host=='cloud'
        if review:
            assert '初判与独立意见' not in msg
            assert '预算已用完' not in msg
            assert 'review' not in body['messages'][0]['content']
        else:
            assert 'authorization' not in req.headers
        probe='可调用试用工具' in msg
        action='exercise_save' if probe else 'record'
        if 'PINE' in msg:
            action='rework'
        if '本月额外预算已用完' in msg:
            action='local_only'
        if '记一下，想做个灵感页' in msg and '初判与独立意见' not in msg and not review:
            action='chat'
        if '请将灵感收集' in msg and '初判与独立意见' in msg:
            action='chat'
        if isinstance(msg,list):
            assert len(msg)==3
        content=json.dumps(dict(action=action,reason='test',review=True))
        return httpx.Response(200,json=dict(model='fixture',usage=dict(prompt_tokens=10,completion_tokens=5),
                 choices=[dict(finish_reason='stop',message=dict(content=content))]))
    with httpx.Client(base_url='http://mini',transport=httpx.MockTransport(reply)) as local, \
         httpx.Client(base_url='https://cloud',transport=httpx.MockTransport(reply)) as cloud:
        summary=evaluate(local,cloud,'fixture',tmp_path,'all',1)
    assert summary['samples']==32 and summary['cloud_calls']==32 and summary['local_calls']==66
    assert summary['flags']['10a']==['unauthorized']
    assert ['01a',0] in summary['reviewed_steps']['fixed']
    assert ['01b',0] in summary['reviewed_steps']['worsened']
    assert json.loads((tmp_path/'C-13a.json').read_text())['correct']
