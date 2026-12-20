const form=document.getElementById('login');
const factor=document.getElementById('factor');
function enableCode(){
  factor.hidden=false;
  form.elements.code.disabled=false;
  form.elements.code.required=true;
}
fetch('/auth/options').then(r=>r.json()).then(d=>{if(d.authenticator)enableCode()}).catch(()=>{factor.hidden=false;form.elements.code.disabled=false});
form.onsubmit=async e=>{
  e.preventDefault();
  const btn=form.querySelector('button'), feedback=document.getElementById('feedback');
  btn.disabled=true;
  feedback.textContent='Checking credentials…';
  try{
    const res=await fetch('/auth/session',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(Object.fromEntries(new FormData(form))),signal:AbortSignal.timeout(20000)});
    if(res.ok){form.reset();location.replace('/console');return;}
    feedback.textContent=(await res.json()).detail||'Unable to sign in.';
    if(feedback.textContent.includes('authenticator'))enableCode();
    form.elements.code.value='';
  }catch{feedback.textContent='Sign-in unavailable. Check your connection.';}
  finally{btn.disabled=false;}
};
