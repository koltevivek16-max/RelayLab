'use strict';
const $ = id => document.getElementById(id);
const hints = {
  lost:'The shop saves the order before the connection drops. Watch what happens on retry.',
  healthy:'The shop accepts the first signed request. No retry is needed.',
  flaky:'The shop returns HTTP 503 twice. Watch the delay increase before the third attempt.',
  offline:'The shop stays offline. After four attempts, RelayLab moves the event to the dead-letter queue.',
  rejected:'The shop returns HTTP 422. Retrying the same invalid request would not fix it.'
};
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let mode='lost', generation=0, sample, step=0, playing=false, fraction=0;
let previous=0, lastFrame=0, lastStep=-1, phase=0;
const canvas=$('flow'), ctx=canvas.getContext('2d');
let width=0,height=0;
function resize(){
  const scale=Math.min(2,devicePixelRatio||1);
  width=canvas.clientWidth;
  height=canvas.clientHeight;
  canvas.width=width*scale;
  canvas.height=height*scale;
  ctx.setTransform(scale,0,0,scale,0,0);
  draw();
}
function path(points,fill,stroke,weight=1){
  ctx.beginPath();
  points.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));
  if(fill){ctx.closePath();ctx.fillStyle=fill;ctx.fill();}
  if(stroke){ctx.lineWidth=weight;ctx.strokeStyle=stroke;ctx.stroke();}
}
function glow(x,y,r,color){
  const g=ctx.createRadialGradient(x,y,0,x,y,r);
  g.addColorStop(0,color);g.addColorStop(1,'transparent');
  ctx.fillStyle=g;ctx.fillRect(x-r,y-r,2*r,2*r);
}
function stack(x,y,index,lit,tint){
  const k=Math.min(width/685,1.16)*(index===1?1.18:.96);
  ctx.save();ctx.translate(x,y);ctx.scale(k,k);
  const color=lit?tint:'#8190a0';
  glow(0,12,104,lit?color+'49':'#8399bd18');
  // Draw the three chassis faces separately so LEDs and reflections follow the bevel.
  for(let level=2;level>=0;level--){
    const t=-20+level*17;
    const top=[[0,t-29],[53,t],[0,t+29],[-53,t],[0,t-29]];
    path([[-53,t],[0,t+29],[0,t+40],[-53,t+11]],'#1a2027','#46505b');
    path([[0,t+29],[53,t],[53,t+11],[0,t+40]],'#0f1219','#3b4550');
    const metal=ctx.createLinearGradient(-42,t-25,40,t+30);
    metal.addColorStop(0,level?'#303942':'#687380');
    metal.addColorStop(.5,level?'#20272e':'#303841');
    metal.addColorStop(1,'#171d26');
    path(top,metal,level===0?'#9da7b2':'#596674');
    path([[-51,t+10],[0,t+38],[51,t+10]],null,color,1.4);
    for(let i=0;i<6;i++){
      const a=9+i*5;
      path([[a,t+35-a*.55],[a+2,t+34-a*.55]],null,i<2?color:'#606875',2);
    }
  }
  ctx.transform(.9,.49,-.9,.49,0,-20);
  ctx.fillStyle=lit?color:'#b8c2ca';
  ctx.strokeStyle=ctx.fillStyle;
  ctx.lineWidth=3;
  if(index===1){
    for(let j=-1;j<=1;j++)path([[j*11-7,15],[j*11+2,-15],[j*11+9,-15],[j*11,15]],ctx.fillStyle);
  }else if(index===0){
    path([[-15,0],[15,0],[4,-11]],null,ctx.fillStyle,4);
    path([[15,0],[4,11]],null,ctx.fillStyle,4);
  }else{
    for(const d of [9,16]){ctx.beginPath();ctx.arc(0,0,d,0,Math.PI*2);ctx.stroke();}
    ctx.fillRect(-3,-3,6,6);
  }
  ctx.restore();
}
function draw(){
  if(!width)return;
  ctx.clearRect(0,0,width,height);
  const y=height*.43;
  const action=sample?.trace[step]?.action || '';
  const error=/lost|503|422|dead/.test(action), success=/recorded|ignored|delivered/.test(action);
  const tint=error?'#ff795c':success?'#62efbb':'#ff9949';
  const focus=step===0?0:success||error?2:1;
  const xs=[width*.16,width*.50,width*.84];
  const moving=playing&&!reduced.matches;
  const wave=Math.min(1,width/650);
  for(let i=0;i<2;i++){
    const a=xs[i], b=xs[i+1], len=b-a;
    for(let j=-12;j<=12;j++){
      const points=[];
      for(let z=0;z<=64;z++){
        const t=z/64;
        const envelope=Math.sin(t*Math.PI);
        const offset=wave*envelope*(j*2.6*Math.cos(t*5+phase+i)+11*Math.sin(t*6+phase+j*.11));
        points.push([a+t*len,y+offset]);
      }
      path(points,null,tint+(j===0?'dd':'47'),j===0?1.7:.8);
      if(moving && j%4===0){
        const point=points[Math.floor(((phase*.33+(j+12)/28)%1)*64)];
        glow(...point,9,tint+'99');
        ctx.fillStyle='#fff5e3';ctx.fillRect(point[0]-1.5,point[1]-1,3,2);
      }
    }
  }
  xs.forEach((x,i)=>stack(x,y,i,i===focus||i===1,i===1?'#ff9949':tint));
}
function toggle(on){
  playing=on;
  $('play').textContent=on?'Ⅱ':(step===sample?.trace.length-1?'↻':'▶');
  $('play').setAttribute('aria-label',on?'Pause':'Play');
  previous=performance.now();
  if(!on)draw();
}
function present(){
  if(!sample)return;
  const t=sample.trace;
  const entry=t[step];
  const current=t.slice(0,step+1).map(e=>e.action);
  const ended=step===t.length-1;
  const state=ended?(sample.state==='dead'?'Dead letter':'Delivered'):
    /retry in/.test(entry.action)?'Retry scheduled':step?'In progress':'Queued';
  $('result').textContent=state;
  $('result').className='tag '+(ended?sample.state:'sending');
  $('attempts').textContent=ended?sample.attempts:current.filter(x=>x.startsWith('Attempt ')).length;
  $('saved').textContent=ended?sample.records:Number(current.includes('Shop recorded order'));
  $('blocked').textContent=current.filter(x=>x==='Duplicate ignored').length;
  $('duration').textContent=entry.ms+' ms';
  $('position').textContent=(step+1)+' / '+t.length;
  $('seek').value=step;
  $('seek').setAttribute('aria-valuetext',entry.action);
  $('now').textContent=entry.action;
  for(const [i,b] of [...$('timeline').querySelectorAll('button')].entries()){
    b.setAttribute('aria-current',String(i===step));
  }
  if(ended)toggle(false);
  lastStep=step;
  draw();
}
function jump(to){
  if(!sample)return;
  step=Math.max(0,Math.min(sample.trace.length-1,to));
  fraction=0;toggle(false);present();
}
function play(){
  if(!sample)return;
  if(step===sample.trace.length-1)jump(0);
  toggle(!playing);
}
function frame(now){
  if(playing && !document.hidden && now-lastFrame>=32){
    const elapsed=Math.max(0,Math.min(120,now-previous));
    previous=lastFrame=now;
    const delta=elapsed*Number($('speed').value);
    fraction+=delta/950;
    phase+=delta*.0023;
    if(fraction>=1){fraction-=1;step++;}
    if(step!==lastStep)present();
    else if(!reduced.matches)draw();
  }
  requestAnimationFrame(frame);
}
async function load(next){
  const ticket=++generation;
  mode=next;toggle(false);sample=null;step=0;fraction=0;lastStep=-1;
  $('timeline').replaceChildren();
  $('hint').textContent=hints[mode];
  $('result').className='tag';$('result').textContent='Loading';
  $('now').textContent='Reading the recorded delivery…';
  $('position').textContent='0 / 0';$('seek').value=0;
  for(const id of ['attempts','saved','blocked','duration'])$(id).textContent='—';
  for(const id of ['play','seek','download','reset'])$(id).disabled=true;
  for(const b of document.querySelectorAll('[data-mode]'))b.setAttribute('aria-pressed',String(b.dataset.mode===mode));
  draw();
  try {
    for(let i=0;i<20;i++){
      const response=await fetch('/example.json?mode='+mode,{signal:AbortSignal.timeout(12000)});
      if(!response.ok)throw Error();
      const data=await response.json();
      if(ticket!==generation)return;
      if(['dead','delivered'].includes(data.state)&&data.trace?.length){sample=data;break;}
      $('now').textContent='Capturing this scenario on the server…';
      await new Promise(resolve=>setTimeout(resolve,1000));
      if(ticket!==generation)return;
    }
    if(!sample)throw Error();
    sample.trace.forEach((entry,i)=>{
      const li=document.createElement('li'),btn=document.createElement('button'),time=document.createElement('time');
      time.textContent='+'+(entry.ms/1000).toFixed(3)+'s';
      btn.append(time,document.createTextNode(entry.action));
      btn.onclick=()=>jump(i);
      li.append(btn);$('timeline').append(li);
    });
    for(const id of ['play','seek','download','reset'])$(id).disabled=false;
    $('seek').max=sample.trace.length-1;
    jump(reduced.matches?sample.trace.length-1:0);
    if(!reduced.matches)toggle(true);
  } catch {
    if(ticket!==generation)return;
    $('result').textContent='Unavailable';
    $('now').textContent='Could not load the trace. Select the scenario to try again.';
  }
}
async function check(){
  if($('check').disabled)return;
  $('check').disabled=true;
  let data={};
  try{
    const res=await fetch('/status.json',{signal:AbortSignal.timeout(10000)});
    if(res.ok)data=await res.json();
  }catch{}
  const keys=['database','cache','workers'];
  for(const key of keys){
    $(key).textContent=data[key]?'Ready':data[key]===false?'Unavailable':'Unknown';
    $(key).className=data[key]?'good':'bad';
  }
  const ok=keys.every(k=>data[k]);
  $('summary').textContent=ok?'All systems online':'Check service health';
  $('summary').className='healthlink '+(ok?'good':'bad');
  $('last').textContent='Checked at '+new Date().toLocaleTimeString();
  $('check').disabled=false;
}
$('scenarios').onclick=e=>{const b=e.target.closest('[data-mode]');if(b)load(b.dataset.mode);};
$('play').onclick=play;
$('reset').onclick=()=>jump(0);
$('seek').oninput=()=>jump(Number($('seek').value));
$('download').onclick=()=>{
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([JSON.stringify({mode,...sample},null,2)],{type:'application/json'}));
  a.download='relaylab-'+mode+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
document.addEventListener('keydown',e=>{
  if(e.target!==document.body||e.altKey||e.ctrlKey||e.metaKey)return;
  if(e.code==='Space'){e.preventDefault();play();}
  if(e.key==='ArrowLeft')jump(step-1);
  if(e.key==='ArrowRight')jump(step+1);
});
$('check').onclick=check;
setInterval(()=>{if(!document.hidden)check();},60000);
new ResizeObserver(resize).observe(canvas);
requestAnimationFrame(frame);
load('lost');check();
