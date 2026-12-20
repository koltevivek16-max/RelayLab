const $ = id => document.getElementById(id);
const names = {rejected:'Rejected',lost:'Lost confirmation', flaky:'Temporary failure', offline:'Shop offline', healthy:'Healthy'};
const hints = {
  rejected:'The shop rejects the order with HTTP 422. Inspect the dead letter immediately, without automatic retries.',
  lost:'The shop saves the order, then disconnects. A retry should leave just one order.',
  flaky:'The first two attempts return HTTP 503. The third should succeed.',
  offline:'After four failed attempts, restore the shop and replay the dead letter from its trace.',
  healthy:'The shop should acknowledge the first attempt.'
};
let paused=false, recent=[], selected = '', last, summary, current, generation = 0, refreshing = false;
const money = n => '₹' + n.toLocaleString('en-IN');
const active = state => ['queued','sending','retry'].includes(state);
async function api(path, data, key) {
  const opts = data ? {method:'POST', headers:{'Content-Type':'application/json',
    ...(key ? {'Idempotency-Key':key} : {})}, body:JSON.stringify(data)} : {};
  const response = await fetch('/api/events'+path,{...opts,signal:AbortSignal.timeout(10000)});
  if(response.status===401 && typeof location!=='undefined' && location.pathname==='/console'){location.replace('/console');throw Error('Session expired');}
  const result = await response.json().catch(()=>null);
  if(!result)throw Error('No response from the service. Refresh before retrying.');
  if (!response.ok) throw Error(result.error || result.detail || 'Request failed');
  return result;
}
function render() {
  const {events,counts:c,orders} = summary;
  const filter = $('filter').value;
  const query=($('search').value||'').toLowerCase().trim().replace(/^#/,'');
  const rows = events.filter(e =>
    (!filter || (filter==='active' ? active(e.state) : e.state===filter)) &&
    [e.id,names[e.mode],String(e.amount),e.state].some(field=>field.toLowerCase().includes(query)));
  $('matches').textContent=rows.length+' shown';
  const bins=Array(30).fill(0);
  const minute=Math.floor(Date.now()/60000);
  for(const item of recent){
    const i=29-(minute-Math.floor(item.created/60));
    if(i>=0 && i<30) bins[i]++;
  }
  const peak=Math.max(1,...bins);
  const totalRecent=bins.reduce((a,b)=>a+b,0);
  $('window').textContent=totalRecent+' events · 30 one-minute intervals · Latest 100 submissions';
  $('bars').innerHTML=bins.map((n,i)=>{
    const height=Math.round(48*n/peak);
    const label=new Date((minute-29+i)*60000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
    return `<div title="${label} · ${n} events"><svg viewBox="0 0 20 50" preserveAspectRatio="none" aria-hidden="true"><rect y="${50-height}" width="20" height="${height}" rx="1" fill="#ff9349"/></svg></div>`;
  }).join('');
  const metrics = {'In flight':(c.queued||0)+(c.sending||0)+(c.retry||0),
    Delivered:c.delivered||0,'Dead letters':c.dead||0,'Orders recorded':orders};
  $('metrics').innerHTML = Object.entries(metrics).map(([k,v])=>`<div>${k}<strong>${v}</strong></div>`).join('');
  const total = Object.values(c).reduce((sum,n)=>sum+n,0);
  const rate = total ? ((c.delivered||0)*100/total).toFixed(1)+'%' : '—';
  $('pressure').textContent = rate+' delivered · '+(c.retry||0)+' waiting to retry · '+(c.sending||0)+' sending';
  const html = rows.map(e=>`<button data-id="${e.id}" class="row ${selected===e.id?'selected':''}">
    <span>${names[e.mode]}<small>#${e.id.slice(0,8)}</small></span>
    <span>${money(e.amount)}<small>Attempts · ${e.attempts}</small></span>
    <span class="tag ${e.state}">${e.state}</span></button>`).join('') ||
    '<div class="empty">'+(events.length?'No matches in the latest 100 events.':'Send your first order to start the log.')+'</div>';
  if ($('events').innerHTML !== html) $('events').innerHTML = html;
}
async function refresh() {
  const gen = ++generation;
  refreshing = true;
  try {
    const deadOnly=$('filter').value==='dead';
    const [next,activity]=deadOnly?await Promise.all([api('?state=dead'),api('')]):[await api('')];
    if (gen !== generation) return;
    summary = next;
    recent=(activity||next).events;
    if(deadOnly&&!next.events.some(e=>e.id===selected)) selected='';
    selected ||= next.events[0]?.id;
    if(current?.id!==selected){
      current=null;
      $('copy').disabled=$('export').disabled=true;
      $('trace').textContent='Loading trace…';
    }
    render();
    const e = selected && await api('/'+selected);
    if (gen !== generation) return;
    current = e;
    $('copy').disabled = $('export').disabled = !e;
    $('status').textContent = paused?'Updates paused':'Server online';
    const trace = !e ? '<div class="empty">Select an order to inspect each attempt.</div>' :
      `<code>${e.id}</code><p>${money(e.amount)} · Shop records ${e.recorded} · Replays ${e.cycle}</p>` +
      (e.state==='dead'?`<button id="replay" data-event="${e.id}">Restore shop &amp; replay</button>`:'') +
      e.trace.map(t=>`<div class="step"><time>+${(t.at-e.created).toFixed(3)}s</time>${t.action}</div>`).join('');
    if ($('trace').innerHTML !== trace) $('trace').innerHTML = trace;
  } catch(err) {
    if (gen===generation){
      $('status').textContent=paused?'Refresh failed':'Offline · retrying';
      if(!current)$('trace').textContent='Trace unavailable. Use Refresh to retry.';
    }
  } finally {
    if (gen===generation) refreshing=false;
  }
}
let submitting=false;
async function submit(repeat) {
  if(submitting||(repeat&&!last))return;
  submitting=true;
  const primary=$('send').querySelector?.('button');
  if(primary)primary.disabled=true;
  if (!repeat) last = {data:{mode:$('mode').value,amount:Number($('amount').value)},key:crypto.randomUUID()};
  $('duplicate').disabled=true;
  try {
    const result=await api('',last.data,last.key);
    selected=result.id;
    $('filter').value='';
    $('search').value='';
    $('notice').textContent=result.fresh?'':'Same key recognized. No new event was queued.';
    refresh();
  } catch(err) { $('notice').textContent=err.message+' Use Resend same key if delivery is uncertain.'; }
  finally{submitting=false;$('duplicate').disabled=false;if(primary)primary.disabled=false}
}
$('send').onsubmit=e=>{e.preventDefault();return submit(false);};
$('duplicate').onclick=()=>submit(true);
$('mode').onchange=()=>{$('hint').textContent=hints[$('mode').value];};
$('mode').onchange();
$('filter').onchange=()=>{if(summary) render();refresh();};
$('export').onclick=()=>{
  if (!current) return;
  const link=document.createElement('a');
  const blob=new Blob([JSON.stringify(current,null,2)],{type:'application/json'});
  link.href=URL.createObjectURL(blob);
  link.download='relay-'+current.id+'.json';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
$('events').onclick=e=>{
  const row=e.target.closest('[data-id]');
  if(row){selected=row.dataset.id;refresh();}
};
$('trace').onclick=async e=>{
  if(e.target.id!=='replay'||e.target.disabled) return;
  e.target.disabled=true;
  try {
    await api('/'+e.target.dataset.event+'/replay',{});
    $('notice').textContent='';
    $('filter').value='';
    $('search').value='';
    refresh();
  } catch(err){$('notice').textContent=err.message;e.target.disabled=false;}
};
$('search').oninput=()=>{if(summary)render();};
$('refresh').onclick=refresh;
$('pause').onclick=()=>{
  paused=!paused;
  $('pause').textContent=paused?'Resume updates':'Pause updates';
  $('pause').setAttribute('aria-pressed',String(paused));
  if(paused)$('status').textContent='Updates paused';
  else refresh();
};
$('copy').onclick=async()=>{
  if(!current)return;
  try{
    await navigator.clipboard.writeText(current.id);
    $('notice').textContent='Event ID copied.';
  }catch{$('notice').textContent='Select the ID in the trace to copy it.';}
};
refresh();
setInterval(()=>{if (!paused && !refreshing && !document.hidden) refresh();},750);

if(typeof location!=='undefined' && location.pathname==='/console'){
  fetch('/auth/me').then(r=>r.ok?r.json():null).then(data=>{
    if(!data)return;
    $('identity').textContent=data.username;
    $('logout').hidden=false;
    $('logout').onclick=async()=>{
      try{
        const res=await fetch('/auth/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
        if(res.ok){location.replace('/console');return;}
      }catch{}
      $('notice').textContent='Sign-out failed. Check your connection and retry.';
    };
  }).catch(()=>{});
  window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();});
}
if(typeof location!=='undefined' && location.pathname==='/console') document.getElementById('manage').hidden=false;
