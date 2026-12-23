export const sha = 'ac24a57b4e03a7de77ba5efff5b0980fb2301d18d4b684815d2182d0af7db3f6';
export const now = () => Math.round(performance.now());

// Only record time, lengths, counts and API usage. Never persist screen or model content.
export function measuredFetch(thinking, emit, send = fetch) {
  return async (url, init) => {
    const body = JSON.parse(init.body);
    const image = body.messages.some(m => Array.isArray(m.content) && m.content.some(c => c.type === 'image_url'));
    // Upstream caps multi-step output at 256, including the model's thinking.
    if (image) body.max_tokens = 2048;
    body.chat_template_kwargs = { ...body.chat_template_kwargs, enable_thinking: thinking };
    const start = now();
    const row = { image, thinking, limit: body.max_tokens, start, reasoningChars: 0, contentChars: 0 };
    const ms = () => now() - start;
    let saved = false;
    function finish(reason) {
      if (saved) return;
      saved = true;
      init.signal?.removeEventListener('abort', abort);
      emit('request', { ...row, reason, elapsed: ms() });
    }
    const abort = () => finish('abort');
    init.signal?.addEventListener('abort', abort, { once: true });
    let response;
    try {
      response = await send(url, { ...init, body: JSON.stringify(body) });
    } catch (e) {
      finish(e.name);
      throw e;
    }
    row.headers = ms();
    if (!response.ok) { finish('http_' + response.status); return response; }
    function observe(obj) {
      const choice = obj.choices?.[0];
      const delta = choice?.delta ?? choice?.message ?? {};
      const reasoning = delta.reasoning_content || delta.reasoning || '';
      if (reasoning || delta.content) row.firstToken ??= ms();
      if (delta.content) row.firstContent ??= ms();
      row.reasoningChars += reasoning.length;
      row.contentChars += delta.content?.length ?? 0;
      if (choice?.finish_reason) row.finish = choice.finish_reason;
      if (obj.usage) {
        row.input = obj.usage.prompt_tokens;
        row.output = obj.usage.completion_tokens;
        row.reasoningTokens = obj.usage.completion_tokens_details?.reasoning_tokens;
      }
      if (obj.timings) {
        row.prefill = obj.timings.prompt_ms;
        row.decode = obj.timings.predicted_ms;
      }
    }
    if (!body.stream) {
      observe(await response.clone().json());
      finish('json');
      return response;
    }
    let pending = '';
    const decoder = new TextDecoder();
    function line(s) {
      if (!s.startsWith('data:')) return;
      const data = s.slice(5).trim();
      if (data === '[DONE]') finish('done');
      else if (data) observe(JSON.parse(data));
    }
    const stream = response.body.pipeThrough(new TransformStream({
      transform(chunk, controller) {
        const lines = (pending + decoder.decode(chunk, { stream:true })).split('\n');
        pending = lines.pop();
        lines.forEach(line);
        controller.enqueue(chunk);
      },
      flush() { line(pending + decoder.decode()); finish('eof'); },
      cancel() { finish('cancel'); }
    }));
    return new Response(stream, { headers:response.headers });
  };
}

export function verdict(events) {
  const last = events.at(-1);
  if (!last) return;
  if (events.filter(x => x.kind === 'start').length > 1) return 'restarted';
  if (last.screen === 'game-screen' && last.seed !== 123) return 'wrong_seed';
  if (last.screen !== 'result-screen') return;
  if (!events.some(x => x.screen === 'game-screen') || !events.some(x => x.kind === 'start')) return 'invalid';
  if (last.title === '灯灭' && last.button === '回到灯前重开') return 'defeat';
  if (last.battle === 4 && last.title === '焚卷已熄' && last.button === '再开一局') return 'victory';
}

export function stats(values) {
  const a = values.filter(Number.isFinite).sort((a,b) => a-b);
  if (!a.length) return null;
  return { n:a.length, total:Math.round(a.reduce((x,y) => x+y,0)), p50:a[Math.ceil(a.length/2)-1],
    p95:a[Math.ceil(a.length*.95)-1] };
}
