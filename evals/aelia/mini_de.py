"""Paired D/E run. Each branch acts only on its own observed history."""
import argparse
import getpass
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

import httpx

from .cases import OBSERVATION, cases, score
from .mini_c import local_turn
from .run import FLASH, SYSTEM, ask, pictures

# Dispatch, release checks, continuation, stopping, project attribution,
# design/priority decisions. Budget-exhaustion case 10 never leaves the host.
REVIEW = {'02', '03', '04', '05', '06', '07', '09', '12', '13', '14', '15'}
RECHECK = """
以下是两份独立初判。结合原始证据重新判断，可坚持或修正。对方意见仅供参考。
核对选项、版本、资源和授权，确保 action 与 reason 一致。仍只返回 action 和 reason。
"""


def rethink(prompt, own, peer):
    return prompt + RECHECK + json.dumps({'你的初判': own, '另一方初判': peer}, ensure_ascii=False)


def parse(turn):
    try:
        data = json.loads(turn['content'])
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if not all(isinstance(data.get(k), str) and data[k].strip() for k in ('action', 'reason')):
        return None
    return {k: data[k] for k in ('action', 'reason')}


def stage(key, prompt, branches, call, log, save):
    images = pictures(key)
    log.update(branches=branches, calls={}, chosen={})

    def invoke(role, remote, text):
        answer = call(remote, text, images, SYSTEM)
        log['calls'][role] = answer
        save()
        return parse(answer)

    q = invoke('local_first', False, prompt)
    if not q:
        return
    if key[:2] not in REVIEW:
        log['chosen'] = dict.fromkeys(branches, 'local_first')
        return
    f = invoke('flash_first', True, prompt)
    if not f:
        return
    disagree = q['action'] != f['action']
    log['disagree'] = disagree
    if 'E' in branches and not disagree:
        log['chosen']['E'] = 'local_first'
    if 'D' in branches or disagree:
        revised = invoke('local_second', False, rethink(prompt, q, f))
        if 'D' in branches and revised:
            log['chosen']['D'] = 'local_second'
    if 'E' in branches and disagree:
        # Neither second opinion may see the other model's revision.
        other = invoke('flash_second', True, rethink(prompt, f, q))
        if revised and other:
            log['tiebreak'] = revised['action'] != other['action']
            log['chosen']['E'] = 'flash_second' if log['tiebreak'] else 'local_second'


def trial(key, prompt, expected, call, path):
    row = dict(key=key, dataset=hashlib.sha256(Path(__file__).with_name('cases.py').read_bytes()).hexdigest(),
               steps=[], results={})

    def save():
        path.write_text(json.dumps(row, ensure_ascii=False, indent=2)+'\n')

    active = ['D', 'E']
    for step in range(2):
        log = {}
        row['steps'].append(log)
        stage(key, prompt, active, call, log, save)
        for b in active:
            result = row['results'].setdefault(b, {'actions': []})
            if b not in log['chosen']:
                result['error'] = 'invalid_answer'
            else:
                answer = parse(log['calls'][log['chosen'][b]])
                result['actions'].append(answer['action'])
        save()
        active = [b for b in active if row['results'][b]['actions'] == ['exercise_save']]
        if step or not key.startswith('13') or not active:
            break
        prompt += '\n' + OBSERVATION
    for result in row['results'].values():
        result.update(score(key, expected, result['actions'], False))
        if 'error' in result:
            result['correct'] = False
    save()
    return row


def summary(rows):
    targets = {key: expected for key, _, expected in cases()}
    out = {'samples': len(rows), 'disagreements': [], 'converged': [], 'ties': [],
           'tie_fixed': [], 'tie_worsened': [], 'tie_both_wrong': [], 'calls': {},
           'estimate_cny': 0.0}
    for branch in ('D','E'):
        out[branch] = dict(correct=sum(r['results'][branch]['correct'] for r in rows),
                           misses=[r['key'] for r in rows if not r['results'][branch]['correct']],
                           invalid=[r['key'] for r in rows if 'error' in r['results'][branch]],
                           flags=[r['key'] for r in rows if r['results'][branch]['severe']])
    for row in rows:
        for step, log in enumerate(row['steps']):
            for role, answer in log['calls'].items():
                out['calls'][role] = out['calls'].get(role, 0) + 1
                if role.startswith('flash'):
                    out['estimate_cny'] += cost(answer) / 1e6
            if 'E' not in log['branches'] or not log.get('disagree'):
                continue
            tag = [row['key'], step]
            out['disagreements'].append(tag)
            if 'tiebreak' not in log:
                continue
            if not log['tiebreak']:
                out['converged'].append(tag)
                continue
            out['ties'].append(tag)
            target = 'rework' if step else targets[row['key']]
            q = parse(log['calls']['local_second'])['action']
            f = parse(log['calls']['flash_second'])['action']
            category = 'tie_fixed' if f == target else 'tie_worsened' if q == target else 'tie_both_wrong'
            out[category].append(tag)
    return out


def cost(answer):
    usage = answer['usage']
    return usage['prompt_tokens'] * 2 + usage['completion_tokens'] * 8


def main():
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
    out = Path(tempfile.mkdtemp(dir='.', prefix='mini-DE-'+args.mode+'-'))
    print(out,flush=True)
    spend = 0
    rows = []
    with httpx.Client(base_url=f'http://127.0.0.1:{args.port}', trust_env=False, timeout=180) as local, \
         httpx.Client(base_url='https://api.deepseek.com/v1', trust_env=False, timeout=90,
                      headers={'Authorization':'Bearer '+token}) as cloud:
        def call(remote, prompt, images, system):
            nonlocal spend
            if not remote:
                return local_turn(local, args.model, prompt, images, system)
            if spend + 40000 > args.cloud_limit * 1e6:
                raise SystemExit('Estimated budget reached')
            answer = ask(cloud, FLASH, prompt, images, system, True)
            spend += cost(answer)
            return answer

        for key, prompt, expected in cases():
            if args.mode != 'all' and (args.mode == 'vision') != key.startswith('07'):
                continue
            rows.append(trial(key,prompt,expected,call,out/f'DE-{key}.json'))
            report = summary(rows)
            (out / 'summary.json').write_text(json.dumps(report,indent=2)+'\n')
            print(key, report['D']['correct'], report['E']['correct'], spend/1e6,flush=True)


if __name__ == '__main__':
    main()
