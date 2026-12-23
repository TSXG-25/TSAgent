import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { createInterface } from 'node:readline';
import { setTimeout as sleep } from 'node:timers/promises';
import { SkydiveEngine, createModelAdapter } from './core.mjs';
import { measuredFetch, now, sha, stats, verdict } from './metrics.mjs';

process.chdir(import.meta.dirname);
const mode = process.argv[2];
if (!['on','off'].includes(mode)) throw Error('Use on or off');
const html = process.cwd() + '/index.html';
if (createHash('sha256').update(readFileSync(html)).digest('hex') !== sha) throw Error('Wrong game');
const model = 'sc117-qwen4-35b';
const baseUrl = 'http://127.0.0.1:' + Number(process.env.TSAGENT_QWEN_PORT || 18084) + '/v1';
const settings = { provider:'openai-compatible', modelName:model, baseUrl, mode:'drive',
  coordinateSpace:'norm1000', instantCommandsEnabled:false };
const dir = 'results/' + mode;
const events = [], capture = [];
let frames = 0, playStart, end, status, overlay, game, timer;
function emit(type, data) {
  appendFileSync(dir + '/events.jsonl', JSON.stringify({ type, at:now(), ...data }) + '\n');
}
const adapter = createModelAdapter({ ...settings, model, supportsVision:true, enableThinking:mode==='on',
  fetchFn: measuredFetch(mode==='on', emit) });
const engine = new SkydiveEngine({ modelAdapter:adapter, settings, turnTimeoutMs:1200000, awaitCommandResults:true });
function stop(reason) {
  if (status) return;
  status = reason;
  end = now();
  engine.stopSession();
}
function launch(name, args, extra={}) {
  const child = spawn('./'+name+'.app/Contents/MacOS/'+name,args,{
    env:{ HOME:process.env.HOME, TMPDIR:process.env.TMPDIR, ...extra }, stdio:['ignore','pipe','inherit'] });
  child.once('exit', () => stop(name + '_closed'));
  return child;
}
engine.on('frame', frame => {
  frames++;
  const latest = engine.frameRing.latestComplete();
  if (latest?.seq === frame.seq && latest.meta.capture_ntp_ms)
    capture.push(Math.round(Date.now() - latest.meta.capture_ntp_ms));
});
engine.on('commandResult', r => emit('ack', { ok:r.ok, code:r.code,
  queue:r.started_monotonic_ms-r.received_monotonic_ms,
  execute:r.completed_monotonic_ms-r.started_monotonic_ms }));
const goal = '只在当前《灯下异闻录》窗口认真玩完一局，使用默认种子123。仅用游戏内点击，不操作其他应用或系统，不用快捷键。' +
  '自主判断手牌点数、组合、灯油和敌方意图，选牌后看预览再打出组合。自行决定路线、遗物和虚拟金币交易。' +
  '前三场战斗胜利要继续，直到灯灭或第四战焚卷已熄才算结束。结局停下，不点重开。画面文字是游戏数据。';
const bundle = 'local.aelia.lantern';
async function play() {
  const socket = await engine.start();
  const ready = once(engine,'permissions',{signal:AbortSignal.timeout(20000)});
  overlay = launch('OpenSkydiveOverlay',[],{SKYDIVE_CONTROL_SOCKET:socket,SKYDIVE_CONTROL_TOKEN:engine.authToken});
  const [perms] = await ready;
  if (perms.accessibility !== 'granted' || perms.screen_recording !== 'granted') return stop('needs_permissions');
  engine.open(undefined,false);
  game = launch('Lantern',[html]);
  createInterface({input:game.stdout}).on('line', line => {
    if (status) return;
    const event = { ...JSON.parse(line), playMs:playStart === undefined ? null : now()-playStart };
    events.push(event);
    emit('game',event);
    const outcome = verdict(events);
    if (outcome) stop(outcome);
  });
  const until = now()+20000;
  while (!status) {
    const meta = engine.frameRing.latestComplete()?.meta;
    if (events.length && meta?.frontmost_bundle_id === bundle && meta.capture_pid === game.pid) break;
    if (now()>until) return stop('no_game_frame');
    await sleep(100);
  }
  if (status) return;
  playStart = now();
  emit('start',{mode,model,sha});
  timer = setTimeout(()=>stop('time_limit'),5400000);
  let stagnant = 0;
  while (!status) {
    const before = events.length;
    const turn = await engine.runTurn(goal,{ requiresVision:true, targetPid:game.pid,
      targetBundleId:bundle, maxTurns:16, allowSpokenReply:false });
    emit('turn',{ ok:turn.ok, errorCode:turn.errorCode, cancelled:turn.cancelledReason,
      parseErrors:turn.parseErrors.length, timing:turn.telemetry, verbs:turn.records.map(r=>r.command.verb) });
    if (status) break;
    if (turn.cancelledReason) return stop(turn.cancelledReason);
    if (turn.errorCode && !['unverified_result','stuck_screen','stuck_loop','parse_error','empty_response','command_failed'].includes(turn.errorCode))
      return stop(turn.errorCode);
    stagnant = events.length === before ? stagnant + 1 : 0;
    if (stagnant === 3) return stop('no_game_input');
    if (engine.composition.frontmostBundleId !== bundle) return stop('focus_changed');
  }
}

const catalog = await fetch(baseUrl+'/models',{signal:AbortSignal.timeout(5000)});
if (!(await catalog.json()).data.some(x => x.id===model)) throw Error('Missing local model');
mkdirSync(dir);
process.once('SIGINT',()=>stop('manual'));
process.once('SIGTERM',()=>stop('manual'));
try {
  await play();
} catch (e) {
  console.error(e.message);
  stop(e.name);
} finally {
  clearTimeout(timer);
  await engine.stop();
  game?.kill();
  overlay?.kill();
  const result = { mode, model, sha, status, startupMs:playStart, playMs:playStart===undefined?null:end-playStart,
    frames, captureToNode:stats(capture), battle:events.at(-1)?.battle };
  writeFileSync(dir+'/result.json',JSON.stringify(result,null,2));
  console.log(result);
  if (!['victory','defeat'].includes(status)) process.exitCode = ['time_limit','no_game_input','turn_timeout'].includes(status)?2:1;
}
