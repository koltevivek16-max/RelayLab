// Minimal DOM adapter for running the real dashboard handlers against a fresh server.
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
const base = 'http://127.0.0.1:'+Number(process.argv[2]);
const request = global.fetch;
global.fetch = (url,opts)=>request(base+url,opts);
const html = await (await fetch('/')).text();
const nodes = Object.fromEntries(Array.from(html.matchAll(/id="(.*?)"/g),m=>[m[1],{value:''}]));
global.document={getElementById:id=>nodes[id]};
nodes.mode.value='lost';
nodes.amount.value='100';
await import('../relay/static/app.js');
async function until(check) {
  for(let i=0;i<160;i++) {
    if(check()) return;
    await delay(100);
  }
  throw Error(JSON.stringify(nodes));
}
async function send(mode) {
  nodes.mode.value=mode;
  await nodes.send.onsubmit({preventDefault(){}});
}
await send('lost');
await until(()=>nodes.trace.innerHTML?.includes('Duplicate ignored'));
await nodes.duplicate.onclick();
assert.match(nodes.notice.textContent,/Same key/);
await send('offline');
await until(()=>nodes.trace.innerHTML.includes('id="replay"'));
const event=nodes.trace.innerHTML.match(/data-event="(.*?)"/)[1];
await nodes.trace.onclick({target:{id:'replay',dataset:{event}}});
await until(()=>nodes.trace.innerHTML.includes('Replays 1'));
await send('healthy');
await send('flaky');
await until(()=>nodes.metrics.innerHTML.includes('Delivered<strong>4') && nodes.metrics.innerHTML.includes('Orders recorded<strong>4'));
nodes.filter.value='dead';
nodes.filter.onchange();
assert.match(nodes.events.innerHTML,/No matches/);
console.log('PASS: four scenarios, duplicate, replay, filter and metrics');
process.exit(0);
