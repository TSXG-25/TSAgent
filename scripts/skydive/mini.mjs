// Standalone Mini trial. No TSAgent service or cloud credentials required.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFileSync, writeFileSync } from 'node:fs';
import { setTimeout as sleep } from 'node:timers/promises';
import { SkydiveEngine, createModelAdapter } from './core.mjs';

process.chdir(import.meta.dirname);
const interactive = process.argv[2] === 'interactive';
const model = 'sc117-qwen4-35b';
const baseUrl = 'http://127.0.0.1:' + Number(process.env.TSAGENT_QWEN_PORT || 18084) + '/v1';
const report = { model, stage: 'endpoint', frames: 0, imageRequests: 0, commands: 0 };
const start = performance.now();
const elapsed = () => Math.round(performance.now() - start);
function stage(name) {
  report.stage = name;
  report.ms = elapsed();
  console.log(name, report.ms, 'ms');
  if (!interactive) writeFileSync('result.json', JSON.stringify(report, null, 2));
}
const settings = { provider: 'openai-compatible', modelName: model, baseUrl,
  mode: 'drive', coordinateSpace: 'norm1000', instantCommandsEnabled: interactive };
const adapter = createModelAdapter({
  ...settings, model, supportsVision: true, enableThinking: true,
  fetchFn(url, init) {
    if (JSON.parse(init.body).messages.some(m => Array.isArray(m.content) && m.content.some(c => c.type === 'image_url'))) report.imageRequests++;
    return fetch(url, init);
  }
});
const engine = new SkydiveEngine({ modelAdapter: adapter, settings, awaitCommandResults: true });
engine.on('frame', () => { report.frames++; });
engine.on('commandResult', () => { report.commands++; });

let overlay, fixture;
function launch(name, extra = {}, args = []) {
  return spawn('./' + name + '.app/Contents/MacOS/' + name, args,
    { env: { HOME: process.env.HOME, TMPDIR: process.env.TMPDIR, ...extra }, stdio: 'ignore' });
}

async function run() {
  stage('endpoint');
  const catalog = await fetch(baseUrl + '/models', { signal: AbortSignal.timeout(5000) });
  if (!(await catalog.json()).data.some(m => m.id === model)) throw Error('Local model not listed');
  stage('overlay');
  const socket = await engine.start();
  const ready = once(engine, 'permissions', { signal: AbortSignal.timeout(20000) });
  overlay = launch('OpenSkydiveOverlay', { SKYDIVE_CONTROL_SOCKET: socket, SKYDIVE_CONTROL_TOKEN: engine.authToken });
  const [permissions] = await ready;
  report.permissions = permissions;
  if (permissions.screen_recording !== 'granted' || permissions.accessibility !== 'granted') {
    stage('needs_permissions');
    for (const key of ['screen_recording', 'accessibility']) {
      if (permissions[key] !== 'granted') await engine.requestPermission(key, 'prompt');
    }
    throw Error('Grant OpenSkydiveOverlay screen recording and accessibility, then rerun');
  }
  engine.open(undefined, interactive);
  if (interactive) {
    console.log('Option+Space 打开输入框，双按 Esc 中止操作，Ctrl+C 退出服务。');
    await once(overlay, 'exit');
    return;
  }

  stage('fixture');
  writeFileSync('fixture.jsonl', '');
  fixture = launch('FixtureApp', {}, ['--log', process.cwd() + '/fixture.jsonl']);
  const deadline = elapsed() + 20000;
  while (!engine.frameRing.latestComplete() ||
         engine.composition.frontmostBundleId !== 'com.heylinger.open-skydive.fixture') {
    if (elapsed() > deadline) throw Error('No foreground fixture frame');
    await sleep(100);
  }
  stage('play');
  const begin = elapsed();
  const turn = await engine.runTurn(
    'Only use the OpenSkydive Fixture window. Click Click Target exactly once. Look again and finish with the literal text Clicks: N using the observed number in place of N. Do not type or switch apps.',
    { requiresVision: true, maxTurns: 5, targetPid: fixture.pid, targetBundleId: 'com.heylinger.open-skydive.fixture' });
  report.playMs = elapsed() - begin;
  report.turnOK = turn.ok;
  report.errorCode = turn.errorCode;
  report.parseErrors = turn.parseErrors.length;
  const events = readFileSync('fixture.jsonl', 'utf8').trim().split('\n').map(line => JSON.parse(line));
  const clicks = events.filter(e => e.event === 'clicked');
  report.clicks = clicks.length;
  report.reportedOne = /clicks\s*[:=]?\s*1\b/i.test(turn.doneSummary || '');
  const passed = turn.ok && report.imageRequests > 0 && clicks.length === 1 &&
                 clicks[0].count === 1 && report.reportedOne;
  stage(passed ? 'passed' : 'failed');
  if (!passed) process.exitCode = 1;
}

const stop = new AbortController();
process.once('SIGINT', () => stop.abort());
process.once('SIGTERM', () => stop.abort());
const timeout = interactive ? null : setTimeout(() => stop.abort(), 180000);
try {
  await Promise.race([run(), once(stop.signal, 'abort').then(() => { throw Error('Stopped'); })]);
} catch (err) {
  console.error(err.message);
  if (!interactive) {
    report.error = err.name;
    stage(report.stage);
  }
  process.exitCode = 1;
} finally {
  clearTimeout(timeout);
  await engine.stop();
  fixture?.kill();
  overlay?.kill();
}
