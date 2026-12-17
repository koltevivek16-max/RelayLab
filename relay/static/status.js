const button = document.getElementById('check');
async function verify() {
  button.disabled = true;
  const summary = document.getElementById('summary');
  summary.textContent = 'Checking service readiness…';
  let checks = {};
  try {
    const response = await fetch('/status.json',{cache:'no-store',signal:AbortSignal.timeout(12000)});
    if (response.ok) checks = await response.json();
  } catch { /* Render may still be waking the service. */ }
  const names = ['database','cache','workers'];
  for (const name of names) {
    document.getElementById(name).textContent =
      checks[name] === true ? 'Ready' : checks[name] === false ? 'Unavailable' : 'Unknown';
  }
  summary.textContent = names.every(name=>checks[name]===true)
    ? 'All checks passed at '+new Date().toLocaleTimeString()+'.'
    : 'Some checks did not pass. Wait a moment and check again.';
  button.disabled = false;
}
button.onclick = verify;
verify();

async function example(remaining=5) {
  const result = document.getElementById('sample-result');
  const list = document.getElementById('timeline');
  try {
    const response = await fetch('/example.json',{signal:AbortSignal.timeout(12000)});
    if (!response.ok) throw Error('Unavailable');
    const sample = await response.json();
    result.textContent = sample.attempts+' attempts · '+sample.records+' shop record'+
      (sample.records===1?'':'s')+' · '+sample.state;
    list.replaceChildren();
    for (const step of sample.trace) {
      const item = document.createElement('li');
      const stamp = document.createElement('time');
      stamp.textContent = '+'+(step.ms/1000).toFixed(3)+'s';
      item.append(stamp, document.createTextNode(step.action));
      list.append(item);
    }
    if (remaining && !['delivered','dead'].includes(sample.state)) {
      setTimeout(()=>example(remaining-1),1200);
    }
  } catch {
    result.textContent = 'Trace temporarily unavailable. Reload to retry.';
  }
}
example();
