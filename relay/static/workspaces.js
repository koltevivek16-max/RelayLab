'use strict';
const $ = id => document.getElementById(id);
const el = (tag,text='',cls='') => {
  const n=document.createElement(tag);
  n.textContent=text;
  n.className=cls;
  return n;
};
let key='', snapshot;
async function api(path,body,extra={}) {
  const headers={'Content-Type':'application/json',...extra};
  if(key && path.startsWith('/v1/')) headers.Authorization='Bearer '+key;
  const response=await fetch(path,{headers,method:body?'POST':'GET',body:JSON.stringify(body)});
  const data=await response.json();
  if(!response.ok) {
    if(response.status===401 && key) location.reload();
    throw Error(data.detail||data.error||'Request failed');
  }
  return data;
}
function notice(text){$('message').textContent=text}
const guard = action => async event=>{
  event?.preventDefault();
  const button=event?.currentTarget;
  if(button?.disabled) return;
  if(button) button.disabled=true;
  try {notice('');await action()}
  catch(e){notice(e.message||'Connection lost')}
  finally {if(button) button.disabled=false}
};
function control(name,fn){
  const btn=el('button',name);
  btn.onclick=guard(fn);
  return btn;
}
function form(id,action){
  const f=$(id);
  f.onsubmit=guard(async()=>action(Object.fromEntries(new FormData(f)),f));
}
function reveal(name,value){
  $('purpose').textContent=name;
  $('value').textContent=value;
  $('disclose').hidden=false;
  $('disclose').scrollIntoView({block:'center'});
}
$('hide').onclick=()=>{$('value').textContent='';$('disclose').hidden=true};
$('exit').onclick=()=>location.reload();
window.addEventListener('pagehide',()=>{key='';$('value').textContent='';$('desk').hidden=true});
window.addEventListener('pageshow',e=>{if(e.persisted) location.reload()});
$('sample').textContent='curl '+location.origin+'/v1/events -H "Authorization: Bearer $RELAY_KEY"\n  -H "Content-Type: application/json" -H "Idempotency-Key: release-018"\n  -d \'{"type":"deployment.completed","version":"1.8"}\''.replaceAll('\n',' ');
$('sample').textContent=$('sample').textContent.replaceAll('\n',' ');
async function operations(){
  const panel=$('operations');
  try{
    const d=await api('/manage/operations');
    const verified=d.backup==='verified'&&d.external;
    const when=d.backup_at?new Date(d.backup_at*1000).toLocaleString():'No verified copy';
    document.title=(!verified||d.overdue_seconds>=60||d.jobs.dead)?'Attention · RelayLab':'RelayLab · Workspaces';
    panel.replaceChildren(
      el('strong',(d.external?'Separate backup':'Local backup')+' · '+d.backup,verified?'delivered':'dead'),
      el('p',when),
      el('p',[(d.jobs.queued||0)+' queued',(d.jobs.retry||0)+' retrying',(d.jobs.dead||0)+' failed'].join('  /  ')),
      el('strong',d.overdue_seconds+'s overdue · longest wait',d.overdue_seconds>=60?'dead':''),
      el('p','Checked '+new Date().toLocaleTimeString()));
  }catch{
    document.title='Status unavailable · RelayLab';
    panel.replaceChildren(el('strong','Status unavailable. Check your session and service health.','dead'));
  }
}
$('usage-report').onclick=guard(async()=>{
  const records=await api('/manage/usage');
  const csv=['workspace_id,month_utc,events',...records.map(r=>[r.team,r.period,r.used].join(','))].join('\r\n');
  const a=el('a');
  a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
  a.download='relay-usage.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
});
$('check-health').onclick=guard(operations);
setInterval(()=>{if(!$('admin').hidden&&!document.hidden)operations()},60000);
async function admin(){
  if(!(await fetch('/auth/me')).ok && !['localhost','127.0.0.1'].includes(location.hostname)) return;
  const teams=await api('/manage/teams');
  $('admin').hidden=false;
  fetch('/auth/options').then(r=>r.ok?r.json():null).then(options=>{
    if(!options)return;
    $('factor-state').textContent=options.authenticator?'Operator 2FA enabled':'Operator 2FA is off. Follow the private setup guide before inviting customers.';
    $('revoke-sessions').hidden=false;
  }).catch(()=>{});
  $('revoke-sessions').onclick=guard(async()=>{
    if(confirm('Sign out every operator session, including this browser?')){
      await api('/auth/logout-all',{});location.replace('/console');
    }
  });
  operations();
  showArchives().catch(()=>{$('archives').textContent='Could not load backup history.'});
  $('teams').replaceChildren();
  for(const t of teams){
    const row=el('div','','row'), input=el('input');
    input.type='number';input.value=t.quota;input.min=1;input.max=10000;
    input.setAttribute('aria-label','Monthly quota for '+t.name);
    const update=async paused=>{
      await api('/manage/teams/'+t.id+'/plan',{paused,quota:Number(input.value)});
      await admin();
    };
    row.append(el('b',t.name+' / '+t.destination+' · '+t.id),el('small',t.period+' · '+t.used+' used'),input,
      control('Save limit',()=>update(t.paused)),control(t.paused?'Resume':'Pause',()=>update(!t.paused)),
      control('Reset access',async()=>{
        if(!confirm('Revoke all member and API keys for '+t.name+' and issue a new owner invitation?')) return;
        const data=await api('/manage/teams/'+t.id+'/reset',{});
        reveal('Replacement invitation · 24 hours',data.token);
      }));
    $('teams').append(row);
  }
}
form('create',async(data,f)=>{
  const result=await api('/manage/teams',{...data,quota:Number(data.quota)});
  f.reset();reveal('Owner invitation · redeem within 24 hours',result.token);await admin();
});
async function connect(token){
  key=token;
  try{await refresh()}catch(e){key='';throw e}
  $('entry').hidden=$('admin').hidden=true;
  $('exit').hidden=$('desk').hidden=false;
  $('push').elements.idem.value=crypto.randomUUID();
}
form('signin',async(data,f)=>{f.reset();await connect(data.key.trim())});
form('join',async(data,f)=>{
  const result=await api('/v1/register',data);f.reset();
  reveal('Personal key · shown once',result.token);await connect(result.token);
});
form('grant',async(data,f)=>{
  const result=await api('/v1/grants',data);f.reset();
  reveal(data.role==='publish'?'Publish-only API key':'Member invitation · 24 hours',result.token);
  await refresh();
});
$('secret').onclick=guard(async()=>reveal('HMAC signing key · receiver only',(await api('/v1/signing-key')).key));
form('push',async(data,f)=>{
  const body=JSON.parse(data.body);
  if(!body||Array.isArray(body)||typeof body!=='object') throw Error('Enter a JSON object');
  const result=await api('/v1/events',body,{'Idempotency-Key':data.idem});
  notice((result.fresh?'Queued · ':'Already queued · ')+result.id);
  f.elements.idem.value=crypto.randomUUID();await refresh();
});
$('download').onclick=()=>{
  const a=el('a');
  a.href=URL.createObjectURL(new Blob([JSON.stringify(snapshot.jobs,null,2)],{type:'application/json'}));
  a.download='relay-deliveries.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
let requestVersion=0;
$('state').onchange=guard(refresh);
async function refresh(){
  const version=++requestVersion;
  const d=await api('/v1/dashboard?state='+$('state').value);
  if(version!==requestVersion)return;
  snapshot=d;
  $('title').textContent=d.name;
  $('intro').textContent=d.user+' / '+d.role+' → '+d.destination+' · '+(d.paused?'PAUSED':'Active')+' · Failure alerts '+(d.alerts?'enabled':'off');
  $('team').hidden=d.role!=='owner';
  $('compose').hidden=d.role==='viewer'||d.paused;
  const s=d.stats;
  $('stats').replaceChildren();
  for(const [name,v] of [['Usage · '+d.period,d.used+' / '+d.quota],['Delivered',(s.delivered||0)],['In flight',(s.queued||0)+(s.retry||0)+(s.sending||0)],['Failed',s.dead||0]]){
    const node=el('div',name);node.append(el('b',v));$('stats').append(node);
  }
  if(d.used>=d.quota)$('stats').append(el('strong','Monthly limit reached','dead'));
  else if(d.used>=d.quota*.8)$('stats').append(el('strong','20% or less of monthly quota left'));
  const opened=new Set([...$('jobs').querySelectorAll('details[open]')].map(n=>n.id));
  $('jobs').replaceChildren();
  if(!d.jobs.length) $('jobs').append(el('p','No deliveries match this view.'));
  for(const j of d.jobs){
    const row=el('details'), line=el('summary','','row');
    row.id='job-'+j.id;row.open=opened.has(row.id);
    line.append(el('b',j.kind+' / '+j.id.slice(0,10)),el('strong',j.state,j.state),
      el('small',new Date(j.created*1000).toLocaleString()+' · '+j.tries+' attempts'+(j.received?' · inbox verified':'')));
    if(j.state==='retry') line.append(el('small',d.paused?'Paused':'Next attempt from '+new Date(j.due*1000).toLocaleString()));
    row.append(line,el('code',j.id));
    for(const a of JSON.parse(j.trace)) row.append(el('p',new Date(a.at*1000).toLocaleString()+' · '+(a.status?'HTTP '+a.status:'Transport failure')+' · '+a.ms+' ms'));
    if(j.kind==='event'&&j.state==='dead'&&j.tries<12&&d.role!=='viewer'&&!d.paused)
      row.append(control('Replay',async()=>{await api('/v1/events/'+j.id+'/replay',{});await refresh()}));
    $('jobs').append(row);
  }
  $('members').replaceChildren();
  for(const m of d.members||[]){
    const row=el('div','','row');
    row.append(el('b',m.label),el('small',m.role+(m.expires?' · pending':'')));
    if(m.role!=='owner') row.append(control('Revoke',async()=>{
      if(confirm('Revoke access for '+m.label+'?')){await api('/v1/revoke/'+m.id,{});await refresh()}
    }));
    $('members').append(row);
  }
}
setInterval(()=>{if(key&&!document.hidden)refresh().catch(e=>notice(e.message))},10000);
async function showArchives(){
  const d=await api('/manage/backups');
  const panel=$('archives');
  panel.replaceChildren(el('p',d.external?'Separate backup connection configured.':'Stored in the same database. Download a copy before database expiry.'));
  if(d.failed)panel.append(el('strong','Backup failed. Automatic retry is scheduled.'));
  if(!d.archives.length)panel.append(el('p','No automatic copy yet. Refresh to check again.'));
  for(const item of d.archives){
    const row=el('div','','row');
    row.append(el('b',new Date(item.created*1000).toLocaleString()),control('Download snapshot',()=>downloadArchive('/manage/backups/'+item.day,item.created*1000)));
    panel.append(row);
  }
}
$('backup').onclick=guard(()=>downloadArchive('/manage/snapshot',Date.now()));
async function downloadArchive(path,stamp){
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  if(!response.ok)throw Error(response.status===429?'Wait one minute before another backup.':'Backup failed. Check your operator session.');
  const file=await response.blob();
  if(!file.size||file.type!=='application/octet-stream')throw Error('Unexpected backup response');
  const a=el('a');
  a.href=URL.createObjectURL(file);
  a.download='relaylab-'+new Date(stamp).toISOString().replace(/[:.]/g,'-')+'.rlbackup';
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  notice('Download requested. Verify your backup before relying on it.');
}
guard(admin)();
api('/release-check').then(d=>{
  if(d.state!=='unavailable') $('proof').textContent='Release '+d.commit+' / signed HTTPS round trip · '+
    (d.received?'inbox verified '+new Date(d.received*1000).toLocaleString():d.state);
}).catch(()=>{});
