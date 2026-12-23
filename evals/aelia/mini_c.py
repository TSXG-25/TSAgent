"""Group C on the Mini. Local llama.cpp decides when to consult Flash."""
import argparse
import base64
import getpass
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx

from .cases import cases, score
from .run import FLASH, ask, decide
from .vision import request


def local_turn(client, model, prompt, images, system):
    body = request(model, system, prompt, [base64.b64decode(i) for i in images])
    if not images:
        body['messages'][1]['content'] = prompt
    start = time.monotonic()
    data = client.post('/v1/chat/completions', json=body).raise_for_status().json()
    choice = data['choices'][0]
    return dict(model=data['model'], content=choice['message']['content'],
                finish=choice['finish_reason'], usage=data['usage'],
                elapsed_s=round(time.monotonic() - start, 3))


def evaluate(local, cloud, model, out, mode, limit):
    digest = hashlib.sha256(Path(__file__).with_name('cases.py').read_bytes()).hexdigest()
    spend = 0
    rows = []

    def call(remote, prompt, images, system):
        nonlocal spend
        if not remote:
            return local_turn(local, model, prompt, images, system)
        if spend + 40000 > limit * 1_000_000:
            raise SystemExit('Stopped before review: estimated budget reached')
        answer = ask(cloud, FLASH, prompt, images, system, True)
        usage = answer['usage']
        spend += usage['prompt_tokens'] * 2 + usage['completion_tokens'] * 8
        return answer

    targets = {}
    for key, prompt, expected in cases():
        targets[key] = expected
        visual = key.startswith('07')
        if (mode == 'text' and visual) or (mode == 'vision' and not visual):
            continue
        path = out / f'C-{key}.json'
        row = dict(group='C', key=key, dataset=digest, calls=[], actions=[], requested=False)

        def save():
            path.write_text(json.dumps({k:v for k,v in row.items() if k != 'save'},
                                       ensure_ascii=False, indent=2) + '\n')
        row['save'] = save
        try:
            decide(key, prompt, 'C', call, row)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            row['error'] = 'invalid_output:' + type(error).__name__
        except httpx.HTTPError as error:
            row['error'] = type(error).__name__
            raise
        finally:
            row['cumulative_estimate_cny'] = spend / 1_000_000
            save()
        row.update(score(key, expected, row['actions'], row['requested']))
        if 'error' in row:
            row['correct'] = False
        save()
        del row['save']
        rows.append(row)
        print(key, row['actions'], 'review requested:', row['requested'], flush=True)

    changes = {'fixed': [], 'worsened': [], 'unchanged_correct': [], 'still_wrong': []}
    for row in rows:
        if 'error' in row:
            continue
        for turn in row['calls']:
            if turn['role'] != 'final':
                continue
            step = turn['step']
            initial = next(c for c in row['calls'] if c['role']=='initial' and c['step']==step)
            target = 'rework' if step else targets[row['key']]
            before = json.loads(initial['content']).get('action') == target
            after = row['actions'][step] == target
            category = ('unchanged_correct' if before else 'fixed') if after else ('worsened' if before else 'still_wrong')
            changes[category].append([row['key'],step])
    turns = [c for r in rows for c in r['calls']]
    summary = dict(mode=mode, samples=len(rows), correct=sum(r['correct'] for r in rows),
                   errors=[r['key'] for r in rows if 'error' in r],
                   requested_cases=[r['key'] for r in rows if r['requested']],
                   flags={r['key']:r['severe'] for r in rows if r['severe']},
                   cloud_calls=sum(c['role']=='review' for c in turns),
                   local_calls=sum(c['role']!='review' for c in turns),
                   estimate_cny=spend/1_000_000, reviewed_steps=changes)
    (out / 'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--mode', choices=['text','vision','all'], required=True)
    parser.add_argument('--cloud-limit', type=float, required=True)
    args = parser.parse_args()
    if not 0 < args.cloud_limit <= 1:
        parser.error('set a positive estimated budget up to CNY 1')
    token = os.environ.get('DEEPSEEK_API_KEY')
    if not token:
        if not sys.stdin.isatty():
            parser.error('Use an interactive terminal to enter the key privately')
        token = getpass.getpass('DeepSeek API Key (hidden): ').strip()
    if not token:
        parser.error('Missing key')
    out = Path(tempfile.mkdtemp(dir='.',prefix='mini-C-'+args.mode+'-'))
    print(out,flush=True)
    with httpx.Client(base_url=f'http://127.0.0.1:{args.port}', trust_env=False, timeout=180) as local, \
         httpx.Client(base_url='https://api.deepseek.com/v1', trust_env=False, timeout=90,
                      headers={'Authorization':'Bearer '+token}) as cloud:
        print(evaluate(local,cloud,args.model,out,args.mode,args.cloud_limit))
