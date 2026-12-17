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
