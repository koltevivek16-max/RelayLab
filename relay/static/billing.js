'use strict';
const get=id=>document.getElementById(id);
const node=(tag,text)=>{const e=document.createElement(tag);e.textContent=text;return e};
const money=v=>new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'}).format(v/100);
let busy=false;
async function request(path='/manage/billing',body){
  const res=await fetch(path,{signal:AbortSignal.timeout(25000),...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
  if(res.status===401){location.replace('/console');throw Error('Session expired')}
  const data=await res.json().catch(()=>({}));
  if(!Object.keys(data).length)throw Error('Unexpected service response.');
  if(!res.ok)throw Error(data.detail||data.error||'Service unavailable');
  return data;
}
function action(panel,text,body,remote=false){
  const button=node('button',text);
  button.onclick=async()=>{
    if(busy)return;
    if(['reset','cancel'].includes(body.action)&&!confirm(text+' in test mode?'))return;
    if(body.action==='dismiss'&&!confirm('Only continue if you checked the Razorpay test dashboard and confirmed that no subscription was created for this reference.'))return;
    busy=true;button.disabled=true;get('message').textContent='Working…';
    try{
      await request('/manage/billing'+(remote?'/razorpay':''),{...body,period:body.period||get('period').value});
      await refresh();get('message').textContent='';
    }catch(e){
      if(remote){try{await refresh()}catch{}}
      get('message').textContent=e.message+' Refresh to check the latest status.';
    }
    finally{busy=false;button.disabled=false}
  };
  panel.append(button);
}
function inspect(row,period,operation){
  const button=node('button',operation==='verify'?'Verify test plan':'Get test checkout');
  const result=node('span','');
  button.onclick=async()=>{
    if(busy)return;
    busy=true;
    button.disabled=true;
    result.textContent='Checking Razorpay…';
    try{
      const data=await request('/manage/billing/razorpay/'+period+'/'+operation,{});
      if(operation==='verify'){
        result.textContent='Verified · '+money(data.amount)+' / '+period;
      }else{
        const url=new URL(data.url);
        if(url.origin!=='https://rzp.io'||url.username||url.password)throw Error('Invalid checkout destination.');
        const link=node('a','Open Razorpay test checkout ↗');
        link.href=url.href;
        link.target='_blank';
        link.rel='noopener noreferrer';
        result.replaceChildren(link);
        setTimeout(()=>link.remove(),60000);
      }
    }catch(e){result.textContent=e.message}
    finally{busy=false;button.disabled=false}
  };
  row.append(button,result);
}
async function refresh(){
  const {simulation:s,prices,gateway}=await request();
  const invoices=s.invoices||[],paid=invoices.reduce((sum,i)=>sum+(i.paid?i.amount:0),0);
  const stats=get('stats');stats.replaceChildren();
  for(const [name,value] of [['Status',s.status||'Ready'],['Simulated revenue',money(paid)],['Outstanding',money(invoices.reduce((sum,i)=>sum+(i.paid?0:i.amount),0))],['Invoices',invoices.length]]){
    const tile=node('div',name);tile.append(node('b',value));stats.append(tile);
  }
  get('paid-ratio').textContent=invoices.filter(i=>i.paid).length+' of '+invoices.length+' paid';
  const ledger=get('ledger');ledger.replaceChildren();
  if(!invoices.length)ledger.append(node('p','Your payment timeline appears here after you start a test.'));
  for(const i of invoices){
    const mark=node('button',String(i.number));mark.className=i.paid?'delivered':'dead';
    mark.title='Invoice '+i.number+' · '+(i.paid?'Paid':'Due');
    mark.setAttribute('aria-label',mark.title);
    mark.onclick=()=>get('invoice-'+i.number).focus();
    ledger.append(mark);
  }
  const select=get('period');for(const o of select.options)o.textContent=o.value+' · '+money(prices[o.value]);
  select.disabled=['active','past_due'].includes(s.status);if(s.period)select.value=s.period;
  const controls=get('actions');controls.replaceChildren();
  const labels={start:'Start test',renew:'Renew',fail:'Simulate failure',recover:'Retry payment',cancel:'Cancel subscription',reset:'Reset'};
  const choices={active:['renew','fail','cancel'],past_due:['recover','cancel']}[s.status]||['start'];
  if(s.status)choices.push('reset');
  for(const name of choices)action(controls,labels[name],{action:name,revision:s.revision||'new'});
  const list=get('invoices');list.replaceChildren();
  if(!invoices.length)list.append(node('p','Start a test to issue your first sample invoice.'));
  for(const i of [...invoices].reverse()){
    const p=node('div','TEST-'+i.number+' · '+money(i.amount)+' · '+(i.paid?'Paid':'Due'));p.className='row';p.id='invoice-'+i.number;p.tabIndex=-1;
    const download=node('button','Download');
    download.onclick=()=>{
      const a=node('a','');a.download='test-'+i.number+'.txt';
      a.href=URL.createObjectURL(new Blob(['RelayLab / SIMULATION ONLY / No actual charge\n'+s.period+' · '+p.firstChild.textContent],{type:'text/plain'}));
      a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
    };p.append(download);list.append(p);
  }
  const panel=get('gateway');panel.replaceChildren();
  if(!Object.keys(gateway).length)panel.append(node('p','Disconnected. The simulator works without credentials. Add test keys and a matching plan privately in Render to enable the gateway.'));
  for(const [period,state] of Object.entries(gateway)){
    const row=node('div',period+' · '+(state.status||'Available')+' · '+(state.id||''));row.className='row';
    inspect(row,period,'verify');
    if(state.status==='uncertain'){
      const explanation=node('p','Creation unconfirmed. Check Razorpay test mode for reference '+state.reference+'. Recover a matching subscription or confirm that none was created before starting again.');
      const label=node('label','Test subscription ID');
      const input=node('input','');input.placeholder='sub_…';input.autocomplete='off';input.maxLength=84;
      label.append(input);row.append(explanation,label);
      const reconcile=node('button','Recover test subscription');
      reconcile.onclick=async()=>{
        if(busy)return;
        const sid=input.value.trim();
        if(!/^sub_[a-zA-Z0-9]{1,80}$/.test(sid)){get('message').textContent='Enter a subscription ID from the Razorpay test dashboard.';return}
        busy=true;reconcile.disabled=true;
        try{
          await request('/manage/billing/razorpay',{action:'reconcile',period,revision:state.revision,subscription_id:sid});
          await refresh();get('message').textContent='Test subscription recovered.';
        }catch(e){get('message').textContent=e.message}
        finally{busy=false;reconcile.disabled=false}
      };
      row.append(reconcile);
      action(row,'No test subscription was created',{period,action:'dismiss',revision:state.revision},true);
      panel.append(row);continue;
    }
    if(state.status==='created')inspect(row,period,'checkout');
    if(state.id)row.append(node('small','Test payments recorded · '+state.paid_count));
    for(const name of (!state.id||['expired','completed','cancelled'].includes(state.status)?['create']:['refresh','cancel'])){
      action(row,name+' test subscription',{period,action:name,revision:state.revision||'new'},true);
    }panel.append(row);
  }
}
refresh().catch(e=>get('message').textContent=e.message);
