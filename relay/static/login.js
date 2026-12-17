const form=document.getElementById('login');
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
  }catch{feedback.textContent='Sign-in unavailable. Check your connection.';}
  finally{btn.disabled=false;}
};
