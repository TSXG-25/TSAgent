import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { sha, stats, verdict } from './metrics.mjs';

const summary = {};
const md = ['# 灯下异闻录 · Skydive 对照', '',
  '|模式|终局|最远战次|进入首战 s|首次组合 s|首战结束 s|整局 s|有推理信号的视觉请求|首 token P50 ms|执行 P50 ms|',
  '|---|---|---|---|---|---|---|---|---|---|',
  '|Freefall 4C v3.2|defeat|4|26.40|115.25|约 707.68|2658.82|未知|未知|未知|'];
for (const mode of ['on','off']) {
  const path = 'results/'+mode;
  if (!existsSync(path+'/events.jsonl')) continue;
  const lines = readFileSync(path+'/events.jsonl','utf8').trim().split('\n').map(s=>JSON.parse(s));
  const of = type => lines.filter(x=>x.type===type);
  const game = of('game'), turns = of('turn'), commands = of('ack');
  const steps = turns.flatMap(t=>t.timing?.steps ?? []);
  const visual = of('request').filter(r=>r.image);
  const result = existsSync(path+'/result.json') ? JSON.parse(readFileSync(path+'/result.json')) : {status:'interrupted'};
  const completed = ['victory','defeat'].includes(result.status) && result.status===verdict(game)
    && result.sha===sha && visual.length>0 && visual.every(r=>r.thinking===(mode==='on')) && commands.some(c=>c.ok);
  const first = pred => game.find(pred)?.playMs;
  const enter = first(e=>e.screen==='game-screen');
  const combo = first(e=>e.kind==='combo');
  const battleEnd = first(e=>e.screen==='result-screen');
  const reasoning = visual.filter(r=>r.reasoningChars>0 || r.reasoningTokens>0).length;
  const timings = { captureToNode: result.captureToNode };
  for (const [rows, keys] of [[visual,['headers','firstToken','firstContent','elapsed','prefill','decode']],
      [commands,['queue','execute']], [steps,['inputReadyMs','axWaitMs','modelMs','settleMs','captureAfterAckMs','captureToQueueMs']]]) {
    for (const key of keys) timings[key]=stats(rows.map(r=>r[key]));
  }
  const lastBattle = Math.max(0,...game.filter(e=>e.screen==='game-screen').map(e=>e.battle));
  summary[mode] = { result, completed, lastBattle, enter, combo, battleEnd, timings, reasoning,
    visual: visual.length, truncated: visual.filter(r=>r.finish==='length').length,
    parseErrors: turns.reduce((n,t)=>n+t.parseErrors,0), ackCount:commands.length, failed:commands.filter(c=>!c.ok).length,
    within10min:completed && result.playMs<=600000 };
  const sec = v => v==null ? '—' : (v/1000).toFixed(2);
  md.push('|'+[mode,completed?result.status:'未验收 '+result.status,lastBattle,sec(enter),sec(combo),sec(battleEnd),
    completed?sec(result.playMs):'—',reasoning+'/'+visual.length,timings.firstToken?.p50??'—',timings.execute?.p50??'—'].join('|')+'|');
}
md.push('', 'Freefall 数据来自 4C v3.2 的 task 2，分段时间以客户端 42.32 秒为起点。整局取 session.elapsed_s，含最终核对。Skydive 从游戏首帧就绪到游戏窗口终局事件。单局、不同操作策略和终局复核方式，只作历史参考。',
  '思考列统计有独立 reasoning 字段或 token 的视觉请求。无信号不代表后端已关闭思考。各阶段可能重叠，不能把分项求和当墙钟时间。');
writeFileSync('results/summary.json', JSON.stringify(summary,null,2));
writeFileSync('results/report.md', md.join('\n')+'\n');
console.log(md.join('\n'));
