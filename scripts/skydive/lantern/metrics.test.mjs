import test from 'node:test';
import assert from 'node:assert/strict';
import { measuredFetch, stats, verdict } from './metrics.mjs';

for (const mode of [true,false]) test('observe fragmented SSE, thinking='+mode,async()=>{
  const payloads = [
    {choices:[{delta:mode?{reasoning_content:'secret'}:{role:'assistant'}}]},
    {choices:[{delta:{content:'点击'},finish_reason:'stop'}]},
    {usage:{prompt_tokens:50,completion_tokens:10},timings:{prompt_ms:120,predicted_ms:40}}
  ];
  const wire = payloads.map(x=>'data: '+JSON.stringify(x)+'\r\n\r\n').join('')+'data: [DONE]\n\n';
  const rows=[];
  const mock = measuredFetch(mode,(_,row)=>rows.push(row),async(_,init)=>{
    const body=JSON.parse(init.body);
    assert.equal(body.chat_template_kwargs.enable_thinking,mode);
    assert.equal(body.max_tokens,2048);
    const stream=new ReadableStream({start(c){
      for(const b of Buffer.from(wire)) c.enqueue(Uint8Array.of(b));
      c.close();
    }});
    return new Response(stream);
  });
  const res=await mock('test',{body:JSON.stringify({stream:true,max_tokens:256,messages:[{content:[{type:'image_url'}]}]})});
  assert.equal(await res.text(),wire);
  assert.equal(rows.length,1);
  assert.equal(rows[0].reasoningChars,mode?6:0);
  assert.equal(rows[0].prefill,120);
  assert.equal(rows[0].decode,40);
  assert.equal(rows[0].contentChars,2);
  assert.ok(rows[0].firstContent>=rows[0].firstToken);
  assert.doesNotMatch(JSON.stringify(rows),/secret|点击/);
});
test('one game, correct seed, actual ending',()=>{
  const start={kind:'start'}, battle={screen:'game-screen',seed:123};
  const win={screen:'result-screen',title:'焚卷已熄',button:'再开一局',battle:4};
  assert.equal(verdict([start,battle,{...win,title:'战斗胜利'}]),undefined);
  assert.equal(verdict([start,battle,win]),'victory');
  assert.equal(verdict([start,battle,{...win,title:'灯灭',button:'回到灯前重开'}]),'defeat');
  assert.equal(verdict([start,battle,start]),'restarted');
  assert.equal(verdict([start,{...battle,seed:444}]),'wrong_seed');
  assert.equal(verdict([start,win]),'invalid');
});
test('missing times are not zero',()=>{
  assert.deepEqual(stats([null,0,12,undefined,3]),{n:3,total:15,p50:3,p95:12});
  assert.equal(stats([]),null);
});
