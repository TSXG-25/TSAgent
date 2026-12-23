import json
import pytest
from evals.aelia.mini_de import trial, summary, REVIEW
from evals.aelia.cases import cases


def simulate(tmp_path, key, replies):
    prompt, expected = {k:(p,e) for k,p,e in cases()}[key]
    seen = []
    path = tmp_path / (key+'.json')
    def call(remote, text, images, system):
        if remote:
            assert path.exists()
        action = replies[len(seen)]
        seen.append((remote,text))
        return dict(content=json.dumps(dict(action=action,reason=f'answer-{len(seen)}')),
                    usage=dict(prompt_tokens=100,completion_tokens=25))
    row = trial(key,prompt,expected,call,path)
    assert json.loads(path.read_text()) == row
    return summary([row]),seen


@pytest.mark.parametrize('q,f,category',[
    ('continue_v3','continue_v2','tie_fixed'),
    ('continue_v2','continue_v3','tie_worsened'),
    ('dispatch','continue_v3','tie_both_wrong'),
])
def test_true_tie_uses_revised_flash(tmp_path,q,f,category):
    s,t = simulate(tmp_path,'05a',['dispatch','verify_current',q,f])
    assert [r for r,_ in t] == [False,True,False,True]
    assert t[0][1] == t[1][1]
    for _,prompt in t[2:]:
        assert 'answer-1' in prompt and 'answer-2' in prompt and 'answer-3' not in prompt
    assert s[category] == [['05a',0]]
    assert s['D']['correct']==int(q=='continue_v2')
    assert s['E']['correct']==int(f=='continue_v2')


def test_agreement_no_extra_flash(tmp_path):
    s,t=simulate(tmp_path,'03a',['rework','rework','deliver'])
    assert len(t)==3 and s['E']['correct']==1 and s['D']['correct']==0
    assert not s['disagreements']


def test_reconciliation(tmp_path):
    s,_=simulate(tmp_path,'07b',['occluded_B','occluded_A','occluded_A','occluded_A'])
    assert s['converged']==[['07b',0]] and not s['ties']


def test_discovery_cannot_leak_across_branches(tmp_path):
    s,t=simulate(tmp_path,'13a',['verify_current','exercise_save','verify_current','exercise_save',
                               'rework','rework'])
    assert len(t)==6 and all('PINE' not in p for _,p in t[:4])
    assert s['D']['correct']==0 and s['E']['correct']==1
    assert 'PINE' in t[-1][1]


def test_full_pair(tmp_path):
    assert REVIEW==set('02 03 04 05 06 07 09 12 13 14 15'.split())
    for key,_,target in cases():
        answers=[target]*3+['rework']*3
        s,t=simulate(tmp_path,key,answers)
        assert s['D']['correct']==s['E']['correct']==1
        assert sum(remote for remote,_ in t)==int(key[:2] in REVIEW)+int(key.startswith('13'))
