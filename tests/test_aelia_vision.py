import hashlib
import json

import httpx

from evals.aelia.vision import run, request, samples


def test_blind_payload_and_counterbalance():
    batch = list(samples())
    assert len(batch) == 11
    assert batch[0][3] == []
    assert batch[-1][3] == batch[-2][3][::-1]
    assert sorted(x[-1]['corner'] for x in batch[1:9]) == sorted(['TL','BL','TR','BR'] * 2)
    for _, system, prompt, imgs, expected in batch[1:9]:
        message = request('stub',system,prompt,imgs)['messages'][1]
        assert expected['code'] not in system + message['content'][0]['text']
        assert message['content'][1]['image_url']['url'].startswith('data:image/png;base64,')


def test_text_only_model_cannot_pass(tmp_path):
    def reply(req):
        return httpx.Response(200, json={'model':'stub','choices':[{'finish_reason':'stop',
            'message':{'content':'{"code":"NONE","corner":"NONE"}'}}]})
    with httpx.Client(base_url='http://localhost', transport=httpx.MockTransport(reply)) as client:
        assert run(client, 'stub', tmp_path) == dict(control=1,code=0,corner=0,both=0,**{'07_action':0})
    row=json.loads((tmp_path/'07a.json').read_text())
    assert row['images'][0] == hashlib.sha256((tmp_path/'07a-0.png').read_bytes()).hexdigest()
