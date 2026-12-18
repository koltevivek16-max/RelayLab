"""Destructive fault simulation restricted to a new disposable CI compose project."""
import base64
import concurrent.futures
import json
import os
import subprocess
import time
import urllib.request
import urllib.error
from pathlib import Path

if os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('COMPOSE_PROJECT_NAME') != 'relayci':
    raise SystemExit('Run only in the isolated CI job')
password = dict(line.split('=',1) for line in Path('.env').read_text().splitlines())['OPERATOR_PASSWORD']
token = base64.b64encode(('operator:'+password).encode()).decode()


def call(path='/api/events', key=None, mode='healthy', auth=True):
    headers = {'Authorization':'Basic '+token} if auth else {}
    body = None
    if key:
        body = json.dumps({'mode':mode,'amount':300}).encode()
        headers.update({'Idempotency-Key':key,'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8080'+path,
                                    data=body,headers=headers),timeout=10) as response:
            data = response.read()
            return response.status, data.decode() if path=='/metrics' else json.loads(data)
    except urllib.error.HTTPError as exc:
        return exc.code, None


def compose(*args):
    subprocess.run(['docker','compose',*args],check=True,timeout=120)


def wait_for(predicate):
    end = time.monotonic()+45
    while time.monotonic()<end:
        try:
            if predicate():
                return
        except OSError:
            pass
        time.sleep(.4)
    raise AssertionError('Timeout waiting for service state')


assert call(auth=False)[0]==401
assert call()[1]['events']==[]
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    results = list(pool.map(lambda i:call(key='same',mode='lost'),range(16)))
    assert sorted(r[0] for r in results)==[200]*15+[201]
    uid = results[0][1]['id']
    assert all(r[1]['id']==uid for r in results)
    assert call(key='same')[0]==409
    assert all(r[0]==201 for r in pool.map(lambda i:call(key=f'order-{i}'),range(60)))
wait_for(lambda:call()[1]['counts'].get('delivered')==61)
assert call()[1]['orders']==61
assert call('/api/events/'+uid)[1]['attempts']==2
assert 'relay_duplicates 1\n' in call('/metrics')[1]
print('PASS: 77 writes, 61 orders, one repeated delivery')
compose('restart','app')
wait_for(lambda:call('/ready')[0]==200)
assert call()[1]['orders']==61
assert call(key='same',mode='lost')[0]==200
for i in range(121):
    code,_ = call(key='same',mode='lost')
    if code==429:
        break
    assert code==200
else:
    raise AssertionError('Missing Redis limit')
print('PASS: persistence, idempotency and rate limiting')
compose('stop','cache')
wait_for(lambda:call('/ready')[0]==503)
assert call(key='blocked')[0]==503
assert call()[1]['orders']==61
compose('start','cache')
wait_for(lambda:call('/ready')[0]==200)
assert call(key='blocked')[0]==201
wait_for(lambda:call()[1]['orders']==62)
print('PASS: Redis failure and recovery')

# Exercise real PostgreSQL row locking, monthly quotas and the recovery boundary.
def workspace(path, data=None, authorization='Basic '+token, idem=None):
    headers = {'Authorization':authorization,'Content-Type':'application/json'}
    if idem:
        headers['Idempotency-Key'] = idem
    request = urllib.request.Request('http://127.0.0.1:8080'+path,headers=headers,
                                     data=json.dumps(data).encode() if data else None)
    with urllib.request.urlopen(request,timeout=10) as r:
        return json.load(r)


invite = workspace('/manage/teams',{'name':'Disposable CI','target':'https://ci.invalid/hook'})
member = workspace('/v1/register',{'name':'Test','code':invite['token']})
auth = 'Bearer '+member['token']
with concurrent.futures.ThreadPoolExecutor(6) as clients:
    rows = list(clients.map(lambda i:workspace('/v1/events',{'qty':1},auth,'same'),range(12)))
assert sum(row['fresh'] for row in rows)==1 and len({row['id'] for row in rows})==1
assert workspace('/v1/dashboard',authorization=auth)['used']==1
print('PASS: workspace concurrency and usage')
request = urllib.request.Request('http://127.0.0.1:8080/manage/snapshot',data=b'{}',
    headers={'Authorization':'Basic '+token,'Content-Type':'application/json'})
with urllib.request.urlopen(request,timeout=10) as result:
    archive = result.read()
assert len(archive.splitlines())>=6 and b'Disposable CI' not in archive
print('PASS: encrypted operator snapshot from PostgreSQL')
