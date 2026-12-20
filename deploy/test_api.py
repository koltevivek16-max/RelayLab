import secrets
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from relay.api import create_app
from relay.store import Store


class Cache:
    def __init__(self):
        import threading
        self.data={}
        self.mutex=threading.Lock()

    def get(self,key):
        return self.data.get(key)

    def lock(self,key,**kwargs):
        return self.mutex

    def set(self,key,value,**kwargs):
        self.data[key]=value
        return True

    count = 0
    online = True

    def ping(self):
        return self.online

    def eval(self, *args):
        if not self.online:
            raise ConnectionError()
        self.count += 1
        return self.count, 50

    def close(self):
        pass


class ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Cache()
        self.store = Store(Path(tmp.name)/'local.sqlite')
        self.password = secrets.token_hex(24)
        self.client = self.enterContext(TestClient(create_app(self.store,self.cache,self.password,limit=3)))
        self.client.auth = ('operator',self.password)

    def send(self, amount=100, **headers):
        return self.client.post('/api/events',json={'mode':'lost','amount':amount},
                                headers={'Idempotency-Key':'test',**headers})

    def test_access(self):
        for route in ('/', '/api/events','/metrics','/app.js'):
            self.assertEqual(self.client.get(route,auth=None).status_code,401)
            self.assertEqual(self.client.get(route,auth=('operator','wrong')).status_code,401)
            self.assertEqual(self.client.get(route).status_code,200)
        self.assertEqual(self.client.get('/shop').status_code,404)
        self.assertEqual(self.client.get('/ready',auth=None).status_code,200)
        self.assertEqual(self.send(**{'Sec-Fetch-Site':'cross-site'}).status_code,403)
        self.assertEqual(self.send(True).status_code,400)
        self.assertEqual(self.send('5'*5000).status_code,413)

    def test_billing_boundary(self):
        for path in ['/billing','/billing.js','/manage/billing']:
            self.assertEqual(self.client.get(path,auth=None).status_code,401)
        path='/manage/billing'
        payload={'action':'start','revision':'new','period':'yearly'}
        self.assertEqual(self.client.post(path,auth=None,json=payload).status_code,401)
        self.assertEqual(self.client.post(path,json={**payload,'amount':1}).status_code,400)
        result=self.client.post(path,json=payload).json()
        self.assertEqual(result['invoices'][0]['amount'],499000)
        self.assertEqual(self.client.post(path,json=payload).status_code,409)
        self.cache.count=0
        for action,status in [('fail','past_due'),('recover','active'),('cancel','cancelled')]:
            result=self.client.post(path,json={'revision':result['revision'],'action':action}).json()
            self.assertEqual(result['status'],status)
        self.assertEqual(len(result['invoices']),2)
        self.assertTrue(all(i['paid'] for i in result['invoices']))
        self.assertEqual(self.client.get('/manage/teams').json(),[])

    def test_protected_test_checkout(self):
        from unittest.mock import patch
        path='/manage/billing/razorpay/monthly/'
        self.assertEqual(self.client.post(path+'checkout',json={},auth=None).status_code,401)
        plan=dict(id='plan_123',period='monthly',interval=1,item=dict(currency='INR',amount=49900))
        sub=dict(id='sub_456',plan_id='plan_123',quantity=1,status='created',
                 short_url='https://rzp.io/i/example',email='private')
        with patch.dict('os.environ',RAZORPAY_TEST_KEY_ID='rzp_test_fake',
                        RAZORPAY_TEST_KEY_SECRET='stub',RAZORPAY_TEST_MONTHLY_PLAN='plan_123'), patch('relay.billing.provider') as api:
            scripted=iter([plan,plan,sub,plan,sub])
            def scripted_provider(method,path,body=None):
                result=next(scripted)
                if method=='POST':
                    return {**result,'notes':body['notes'],'total_count':body['total_count']}
                return result
            api.side_effect=scripted_provider
            self.assertTrue(self.client.post(path+'verify',json={}).json()['verified'])
            payload=dict(action='create',period='monthly',revision='new')
            self.assertEqual(self.client.post('/manage/billing/razorpay',json=payload).status_code,200)
            self.assertEqual(self.client.post(path+'checkout',json={}).json(),{'url':sub['short_url']})
            self.assertNotIn('example',str(self.cache.data))
            self.assertNotIn('private',str(self.cache.data))
            for change in [dict(short_url='https://example.invalid/i/x'),dict(id='sub_other'),
                           dict(status='active'),dict(quantity=2),dict(plan_id='plan_other')]:
                self.cache.count=0
                api.side_effect=[plan,{**sub,**change}]
                self.assertEqual(self.client.post(path+'checkout',json={}).status_code,409)
            self.cache.count=0
            api.side_effect=[{**plan,'interval':2}]
            self.assertEqual(self.client.post(path+'verify',json={}).status_code,409)
            self.assertEqual(self.client.get('/manage/teams').json(),[])

    def test_uncertain_gateway_creation_is_recoverable_without_resending(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        with patch.dict('os.environ',RAZORPAY_TEST_KEY_ID='rzp_test_fake',
                        RAZORPAY_TEST_KEY_SECRET='stub',RAZORPAY_TEST_MONTHLY_PLAN='plan_123'), patch('relay.billing.provider') as api:
            path='/manage/billing/razorpay'
            plan=dict(id='plan_123',period='monthly',interval=1,item=dict(currency='INR',amount=49900))
            api.side_effect=[plan,HTTPException(502,'Lost provider reply')]
            create=dict(action='create',period='monthly',revision='new')
            self.assertEqual(self.client.post(path,json=create).status_code,502)
            pending=self.client.get('/manage/billing').json()['gateway']['monthly']
            self.assertEqual(pending['status'],'uncertain')
            note=api.call_args.args[2]['notes']['relaylab_reference']
            self.assertEqual(note,pending['reference'])
            self.cache.count=0
            self.assertEqual(self.client.post(path,json={**create,'revision':pending['revision']}).status_code,409)
            self.assertEqual(api.call_count,2)
            recover=dict(action='reconcile',period='monthly',revision=pending['revision'],subscription_id='sub_456')
            sub=dict(id='sub_456',plan_id='plan_123',quantity=1,total_count=12,status='created',
                     paid_count=0,notes={'relaylab_reference':note},email='private')
            api.side_effect=[plan,{**sub,'notes':{'relaylab_reference':'other'}}]
            self.assertEqual(self.client.post(path,json=recover).status_code,409)
            self.cache.count=0
            api.side_effect=[plan,sub]
            recovered=self.client.post(path,json=recover)
            self.assertEqual(recovered.status_code,200)
            self.assertEqual(recovered.json()['id'],'sub_456')
            self.assertNotIn('email',recovered.json())
            self.assertEqual(self.client.get('/manage/teams').json(),[])

    def test_dismiss_uncertain_test_creation_never_contacts_provider(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        with patch.dict('os.environ',RAZORPAY_TEST_KEY_ID='rzp_test_fake',
                        RAZORPAY_TEST_KEY_SECRET='stub',RAZORPAY_TEST_MONTHLY_PLAN='plan_123'), patch('relay.billing.provider') as api:
            path='/manage/billing/razorpay'
            plan=dict(id='plan_123',period='monthly',interval=1,item=dict(currency='INR',amount=49900))
            api.side_effect=[plan,HTTPException(502,'Lost reply'),plan,HTTPException(502,'Lost reply')]
            payload=dict(action='create',period='monthly',revision='new')
            self.assertEqual(self.client.post(path,json=payload).status_code,502)
            pending=self.client.get('/manage/billing').json()['gateway']['monthly']
            dismissed=self.client.post(path,json={**payload,'action':'dismiss','revision':pending['revision']})
            self.assertEqual(dismissed.status_code,200)
            self.assertEqual(api.call_count,2)
            self.assertEqual(self.client.post(path,json={**payload,'revision':dismissed.json()['revision']}).status_code,502)
            self.assertEqual(api.call_count,4)

    def test_early_error_headers(self):
        response=self.client.post('/manage/billing',content='broken')
        self.assertEqual(response.status_code,415)
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertEqual(response.headers['x-frame-options'],'DENY')

    def test_limits(self):
        self.assertEqual(self.send().status_code,201)
        self.assertEqual(self.send().status_code,200)
        self.assertEqual(self.send(200).status_code,409)
        denied = self.send()
        self.assertEqual(denied.status_code,429)
        self.assertEqual(denied.headers['Retry-After'],'50')

    def test_outage(self):
        self.cache.online = False
        self.assertEqual(self.client.get('/ready').status_code,503)
        self.assertEqual(self.client.get('/health').status_code,200)
        self.assertEqual(self.send().status_code,503)
        self.assertEqual(self.client.get('/api/events').json()['events'],[])

    def test_public_status_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp)/'preview.sqlite')
            cache = Cache()
            with TestClient(create_app(store,cache,self.password,public_status=True)) as client:
                for path in ('/', '/status.css', '/status.js'):
                    self.assertEqual(client.get(path).status_code,200)
                self.assertEqual(client.get('/status.json').json(),
                                 dict(database=True, cache=True, workers=True))
                for path in ('/console','/api/events','/metrics','/app.js'):
                    self.assertEqual(client.get(path).status_code,401)
                self.assertEqual(client.get('/console',auth=('operator',self.password)).status_code,200)
                cache.online = False
                self.assertFalse(client.get('/status.json').json()['cache'])
                self.assertEqual(client.get('/ready').status_code,503)

    def test_example_is_fixed_and_survives_restart(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp)/'sample.sqlite')
            private, _ = store.submit('private','healthy',999)
            for _ in range(2):
                with TestClient(create_app(store,Cache(),self.password,public_status=True)) as client:
                    end = time.monotonic()+7
                    while time.monotonic()<end:
                        response = client.get('/example.json',params={'id':private})
                        sample = response.json()
                        if sample['state']=='delivered':
                            break
                        time.sleep(.1)
                    self.assertNotIn(private,response.text)
                    self.assertEqual(set(sample),{'attempts','records','state','trace'})
                    self.assertEqual((sample['attempts'],sample['records']),(2,1))
                    self.assertIn('Duplicate ignored',[s['action'] for s in sample['trace']])
                    self.assertEqual(store.snapshot()['orders'],2)


class SessionTests(unittest.TestCase):
    def test_protected_session(self):
        from relay.access import Access, derive
        secret = secrets.token_hex(20)
        salt = secrets.token_bytes(16)
        access = Access('tester',salt.hex()+'.'+derive(secret,salt).hex())
        with tempfile.TemporaryDirectory() as temp:
            store=Store(Path(temp)/'session.sqlite')
            old=secrets.token_hex(24)
            with TestClient(create_app(store,Cache(),old,public_status=True,access=access),
                            base_url='https://testserver') as client:
                self.assertIn('Sign in',client.get('/console').text)
                self.assertEqual(client.get('/api/events',auth=('operator',old)).status_code,401)
                self.assertEqual(client.post('/auth/session',json=dict(username='tester',password=old)).status_code,401)
                data=dict(username='tester',password=secret)
                self.assertEqual(client.post('/auth/session',json=data,headers={'Sec-Fetch-Site':'cross-site'}).status_code,403)
                resp=client.post('/auth/session',json=data)
                self.assertEqual(resp.status_code,200)
                self.assertNotIn(secret,resp.text)
                for flag in ('HttpOnly','Secure','SameSite=strict'):
                    self.assertIn(flag,resp.headers['set-cookie'])
                token=client.cookies.get('__Host-relay')
                self.assertEqual(client.get('/auth/me').json(),{'username':'tester'})
                self.assertIn('Delivery console',client.get('/console').text)
                self.assertEqual(client.post('/api/events',headers={'Idempotency-Key':'one'},
                                 json={'mode':'healthy','amount':42}).status_code,201)
                self.assertEqual(client.post('/auth/logout-all',json={}).status_code,200)
                self.assertEqual(client.post('/auth/logout-all',json={}).status_code,401)
                self.assertEqual(client.post('/auth/logout',json={}).status_code,200)
                self.assertEqual(client.get('/api/events',headers={'Cookie':'__Host-relay='+token}).status_code,401)

    def test_trial_isolation(self):
        with tempfile.TemporaryDirectory() as temp:
            store=Store(Path(temp)/'trial.sqlite')
            cache=Cache()
            with TestClient(create_app(store,cache,secrets.token_hex(24),public_status=True)) as client:
                body={'mode':'lost','amount':88}
                trial=client.post('/trial',json=body)
                self.assertEqual(trial.status_code,200)
                self.assertEqual((trial.json()['records'],trial.json()['attempts']),(1,2))
                self.assertEqual(len(store.snapshot()['events']),1)
                self.assertEqual(client.post('/trial',json={**body,'extra':True}).status_code,400)
                cache.count=12
                self.assertEqual(client.post('/trial',json=body).status_code,429)
                cache.online=False
                self.assertEqual(client.post('/trial',json=body).status_code,503)


class Workspaces(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        from relay.dispatch import Queue
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Store(Path(tmp)/'teams.sqlite')
        password = secrets.token_hex(24)
        self.enterContext(patch.object(Queue,'run',lambda self,stop:stop.wait()))
        self.enterContext(patch.dict('os.environ',RENDER_EXTERNAL_HOSTNAME='relaylab.onrender.com',
                                     RENDER_GIT_COMMIT='a'*40,RELAY_DATA_KEY=password))
        self.q = Queue(self.db,password)
        self.password_root = password
        self.cache = Cache()
        self.c = self.enterContext(TestClient(create_app(self.db,self.cache,password)))
        self.auth = ('operator',password)
        self.send = self.enterContext(patch('relay.outbound.send',side_effect=self.receive))
        self.q.step()
        self.assertEqual(self.c.get('/release-check').json()['state'],'delivered')
        self.assertEqual(self.c.get('/manage/teams',auth=self.auth).json(),[])
        self.owner = self.team()

    def receive(self,url,body,headers):
        path = url.split('onrender.com')[1]
        self.assertEqual(self.c.post(path,content=body+b' ',headers=headers).status_code,403)
        return self.c.post(path,content=body,headers=headers).status_code,0

    def team(self,alert='',quota=5):
        r = self.c.post('/manage/teams',auth=self.auth,json={'name':'Sample','alert':alert,'quota':quota})
        return self.join(r.json()['token'])

    def join(self,code):
        data = {'code':code,'name':'Member'}
        r = self.c.post('/v1/register',json=data)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.c.post('/v1/register',json=data).status_code,401)
        return {'Authorization':'Bearer '+r.json()['token']}

    def push(self,user,idem='abc',value=2):
        return self.c.post('/v1/events',headers={**user,'Idempotency-Key':idem},json={'qty':value})

    def view(self,user):
        return self.c.get('/v1/dashboard',headers=user).json()

    def test_delivery_limits_tenants(self):
        other = self.team(quota=1)
        self.assertEqual(self.push(other).status_code,202)
        self.assertFalse(self.push(other).json()['fresh'])
        self.assertEqual(self.push(other,value=3).status_code,409)
        self.assertEqual(self.push(other,'xyz').status_code,429)
        self.assertTrue(self.q.step())
        dashboard = self.view(other)
        self.assertEqual(dashboard['used'],1)
        self.assertTrue(dashboard['jobs'][0]['received'])
        self.assertEqual(dashboard['stats'],{'delivered':1})
        self.assertEqual(self.view(self.owner)['jobs'],[])
        self.assertEqual(self.push(self.owner).status_code,202)
        with self.db.transaction(False) as db:
            self.assertNotIn('qty',db.execute('SELECT body FROM receipts').fetchone()['body'])

    def test_roles(self):
        for role in ['publish','viewer','editor']:
            token = self.c.post('/v1/grants',headers=self.owner,json={'role':role,'label':'User'}).json()['token']
            user = {'Authorization':'Bearer '+token} if role=='publish' else self.join(token)
            self.assertEqual(self.push(user,role).status_code,403 if role=='viewer' else 202)
            self.assertEqual(self.c.get('/v1/dashboard',headers=user).status_code,403 if role=='publish' else 200)
            self.assertEqual(self.c.get('/v1/signing-key',headers=user).status_code,403)
            key = next(m['id'] for m in self.view(self.owner)['members'] if m['role']==role)
            self.assertEqual(self.c.post('/v1/revoke/'+key,json={},headers=self.owner).status_code,200)
            self.assertEqual(self.push(user).status_code,401)

    def test_retry_failure_alert_replay(self):
        other = self.team(alert='https://alerts.example/webhook')
        self.send.side_effect = [(503,0),(403,0),(200,0),(200,0)]
        job = self.push(other).json()['id']
        self.q.step()
        self.assertEqual(self.view(other)['stats'],{'retry':1})
        with self.db.transaction() as db:
            db.execute('UPDATE jobs SET due=0 WHERE id=?',(job,))
        self.q.step()
        self.q.step()
        self.assertEqual(self.view(other)['jobs'][0]['kind'],'alert')
        path = '/v1/events/'+job+'/replay'
        self.assertEqual(self.c.post(path,json={},headers=self.owner).status_code,409)
        self.assertEqual(self.c.post(path,json={},headers=other).status_code,202)
        self.q.step()
        self.assertEqual(self.view(other)['stats'],{'delivered':1})

    def test_destinations(self):
        from relay import outbound
        from unittest.mock import patch
        for url in ['http://example.org','https://localhost','https://127.0.0.1','https://u@host.org','https://a.org:22']:
            with self.assertRaises(ValueError):
                outbound.validate(url)
        with patch('socket.getaddrinfo',return_value=[(0,0,0,0,('10.0.0.1',443))]):
            with self.assertRaises(ValueError):
                outbound.DirectHTTPS('example.org').connect()
        self.assertEqual(self.c.get('/manage/teams').status_code,401)

    def test_backup_restore_and_truncation(self):
        from relay.archive import restore
        from relay.dispatch import Queue
        from cryptography.fernet import InvalidToken
        from io import BytesIO
        self.push(self.owner)
        self.q.step()
        self.assertEqual(self.c.post('/manage/snapshot',headers=self.owner,json={}).status_code,401)
        self.cache.count = 0  # The stub shares counters across all Redis keys.
        result = self.c.post('/manage/snapshot',auth=self.auth,json={})
        self.assertEqual(result.status_code,200)
        archive = result.content
        self.assertNotIn(b'Sample',archive)
        db = Store(Path(self.db.path).with_name('restore.sqlite'))
        target = Queue(db,self.password_root)
        with self.assertRaises(InvalidToken):
            restore(Queue(db,'wrong'),BytesIO(archive))
        with self.assertRaises(ValueError):
            restore(target,BytesIO(archive[:archive.rfind(b'\n',0,-1)+1]))
        with db.transaction(False) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM teams').fetchone()[0],0)
        self.assertEqual(restore(target,BytesIO(archive))['rows'],5)
        with db.transaction(False) as conn:
            self.assertEqual(conn.execute('SELECT paused FROM teams').fetchone()[0],1)
            self.assertEqual(conn.execute('SELECT active FROM members').fetchone()[0],0)
            self.assertEqual(target.read(conn.execute('SELECT body FROM jobs').fetchone()[0]),'{"qty":2}')
        with self.assertRaises(ValueError):
            restore(target,BytesIO(archive))

    def test_retry_after_and_filter(self):
        import time
        from relay.outbound import retry_delay
        from email.utils import formatdate
        self.assertEqual(retry_delay('invalid'),0)
        self.assertEqual(retry_delay('999999'),86400)
        self.assertGreater(retry_delay(formatdate(time.time()+100,usegmt=True)),90)
        self.send.side_effect = [(429,90)]
        self.push(self.owner)
        self.q.step()
        self.assertEqual(self.c.get('/v1/dashboard?state=dead',headers=self.owner).json()['jobs'],[])
        job = self.c.get('/v1/dashboard?state=retry',headers=self.owner).json()['jobs'][0]
        self.assertGreater(job['due'],time.time()+85)
        self.assertFalse(self.q.step())

    def test_automatic_backups(self):
        from relay.backups import daily, prepare
        from relay.archive import restore
        from io import BytesIO
        vault = Store(Path(self.db.path).with_name('vault.sqlite'))
        prepare(vault)
        self.push(self.owner)
        for day in range(10,20):
            self.assertTrue(daily(self.q,vault,day*86400))
            self.assertFalse(daily(self.q,vault,day*86400+1))
        with vault.transaction(False) as db:
            rows = db.execute('SELECT day,archive FROM relay_snapshots ORDER BY day').fetchall()
        self.assertEqual([r['day'] for r in rows],list(range(13,20)))
        for row in rows:
            self.assertEqual(restore(self.q,BytesIO(row['archive']),True)['rows'],4)
        self.assertEqual(self.c.get('/manage/backups',headers=self.owner).status_code,401)
        self.assertEqual(self.c.get('/manage/backups',auth=self.auth).status_code,200)


    def test_local_archive_survives_external_failure(self):
        import threading
        from unittest.mock import patch
        from relay.backups import Scheduler, latest
        with patch.dict('os.environ',RELAY_BACKUP_URL='invalid'):
            scheduler = Scheduler(self.q)
        stop = threading.Event()
        def fail_remote(*args):
            stop.set()
            raise ConnectionError()
        from relay.backups import prepare
        prepare(self.db)
        with self.db.transaction() as db:
            db.execute('DELETE FROM relay_snapshots')
        calls = [0]
        def simulate(store):
            calls[0] += 1
            if calls[0]>1:
                fail_remote()
            prepare(store)
        class Unavailable:
            class pool:
                @staticmethod
                def close(): pass
        scheduler.destination = Unavailable()
        with patch('relay.backups.prepare',side_effect=simulate):
            scheduler.run(stop)
        self.assertTrue(scheduler.failed)
        self.assertIsNotNone(latest(self.db))


    def test_recovery_rechecks_existing_archives_without_live_writes(self):
        from relay.backups import daily, prepare, verify_saved
        from cryptography.fernet import InvalidToken
        vault = Store(Path(self.db.path).with_name('rehearsal.sqlite'))
        prepare(vault)
        self.push(self.owner)
        self.q.step()
        stamp = 20*86400
        daily(self.q,vault,stamp)
        self.assertEqual(verify_saved(self.q,vault,stamp+1),stamp)
        with self.db.transaction(False) as db:
            self.assertTrue(db.execute("SELECT 1 FROM members WHERE active=1").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM teams WHERE paused=0").fetchone())
        for other in (stamp-1,stamp+86400):
            with self.assertRaises(ValueError):
                verify_saved(self.q,vault,other)
        with vault.transaction() as db:
            db.execute("UPDATE relay_snapshots SET archive=?",(b'damaged',))
        self.assertFalse(daily(self.q,vault,stamp+2))
        with self.assertRaises(InvalidToken):
            verify_saved(self.q,vault,stamp+2)

    def test_backup_status_expires_at_utc_rollover(self):
        from relay.backups import Scheduler
        from unittest.mock import patch
        scheduler = Scheduler(self.q)
        self.assertEqual(scheduler.status(),'pending')
        scheduler.last = 86399
        with patch('relay.backups.time.time',return_value=86400):
            self.assertEqual(scheduler.status(),'stale')
            scheduler.last = 86400
            self.assertEqual(scheduler.status(),'verified')
            scheduler.failed = True
            self.assertEqual(scheduler.status(),'failed')

    def test_private_operations_and_queue_delay(self):
        import time
        self.assertEqual(self.c.get('/manage/operations',headers=self.owner).status_code,401)
        job=self.push(self.owner).json()['id']
        with self.db.transaction() as db:
            db.execute("UPDATE jobs SET due=? WHERE id=?",(time.time()-120,job))
        self.push(self.owner)
        self.assertEqual(self.c.get('/manage/usage',headers=self.owner).status_code,401)
        usage=self.c.get('/manage/usage',auth=self.auth).json()
        self.assertEqual([row['used'] for row in usage],[1])
        self.assertEqual(set(usage[0]),{'team','period','used'})
        report=self.c.get('/manage/operations',auth=self.auth).json()
        self.assertEqual(report['jobs'],{'queued':1})
        self.assertGreaterEqual(report['overdue_seconds'],120)
        metrics=self.c.get('/metrics',auth=self.auth).text
        self.assertNotIn(job,metrics)
        self.assertIn('relay_workspace_jobs{state="queued"} 1',metrics)
        self.assertTrue(self.q.step())
        self.assertEqual(self.c.get('/manage/operations',auth=self.auth).json()['overdue_seconds'],0)


class OperatorFactor(unittest.TestCase):
    def test_second_factor_replay_and_outage(self):
        import base64
        from unittest.mock import Mock,patch
        from relay.access import Access,Login,derive
        from fastapi import HTTPException, Response
        cache=Mock()
        cache.set.side_effect=[True,False,ConnectionError()]
        secret=secrets.token_hex(20)
        salt=secrets.token_bytes(16)
        verifier=salt.hex()+'.'+derive(secret,salt).hex()
        seed=base64.b32encode(secrets.token_bytes(20)).decode()
        with self.assertRaises(ValueError):
            Access('test',verifier,'',cache)
        access=Access('test',verifier,seed,cache)
        with patch('relay.access.time.time',return_value=1800000000):
            token=access.factor.generate(1800000000).decode()
            for code,expected in [('',401),(token,200),(token,401),(token,503)]:
                login=Login(username='test',password=secret,code=code)
                response=Response()
                if expected==200:
                    access.sign_in(login,response)
                    self.assertIn('set-cookie',response.headers)
                else:
                    with self.assertRaises(HTTPException) as err:
                        access.sign_in(login,response)
                    self.assertEqual(err.exception.status_code,expected)
                    self.assertNotIn('set-cookie',response.headers)
        self.assertEqual(cache.set.call_count,3)
        self.assertEqual(cache.set.call_args.kwargs,dict(nx=True,ex=120))


class GatewayTests(unittest.TestCase):
    def test_razorpay_contract(self):
        from relay.billing import GatewayAction,gateway,plans
        from unittest.mock import patch
        from fastapi import HTTPException
        create=GatewayAction(action='create',revision='new',period='monthly')
        with patch.dict('os.environ',RAZORPAY_TEST_KEY_ID='rzp_live_invalid',
                        RAZORPAY_TEST_KEY_SECRET='stub',RAZORPAY_TEST_MONTHLY_PLAN='plan_123'):
            self.assertFalse(plans())
            with self.assertRaises(HTTPException):
                gateway({},create)
            with patch.dict('os.environ',RAZORPAY_TEST_KEY_ID='rzp_test_fake'),patch('relay.billing.provider') as api:
                data={'id':'sub_456','plan_id':'plan_123','status':'created','email':'private','quantity':1,'total_count':12}
                scripted=iter([{'id':'plan_123','period':'monthly','interval':1,'item':{'amount':49900,'currency':'INR'}},data,
                               {**data,'status':'active'},{**data,'status':'cancelled'}])
                def answer(method,path,body=None):
                    item=next(scripted)
                    if path=='subscriptions':
                        item={**item,'notes':body['notes']}
                    return item
                api.side_effect=answer
                result=gateway({},create)
                self.assertNotIn('email',result)
                self.assertFalse(api.call_args.args[2]['customer_notify'])
                self.assertEqual(gateway(result,create.model_copy(update={'action':'refresh'}))['status'],'active')
                self.assertEqual(gateway(result,create.model_copy(update={'action':'cancel'}))['status'],'cancelled')
                self.assertEqual(api.call_args.args[1],'subscriptions/sub_456/cancel')


class Monitoring(unittest.TestCase):
    def test_monitor_retries_cold_start_and_stops(self):
        from deploy.check_health import monitor
        from unittest.mock import patch
        with patch('deploy.check_health.time.sleep') as sleep, patch('deploy.check_health.report') as report:
            report.side_effect=[TimeoutError(),['readiness'],[]]
            self.assertTrue(monitor())
            self.assertEqual(sleep.call_count,3)
            report.side_effect=[['backup verification']]*4
            self.assertFalse(monitor())

    def test_monitor_validates_headers(self):
        from deploy.check_health import get
        from unittest.mock import patch
        with patch('deploy.check_health.http.client.HTTPSConnection') as connection:
            response=connection.return_value.getresponse.return_value
            response.status=200
            headers={'Content-Type':'application/json','X-Frame-Options':'DENY',
                     'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}
            response.getheader.side_effect=headers.get
            response.read.return_value=b'{"status":"ready"}'
            self.assertEqual(get('/ready')['status'],'ready')
            del headers['X-Frame-Options']
            with self.assertRaises(ValueError):
                get('/ready')
            self.assertEqual(connection.return_value.close.call_count,2)

    def test_failed_dependency_cannot_report_healthy(self):
        from deploy.check_health import check
        from unittest.mock import patch
        ok=dict(state='delivered',received=1,backup='verified',separate_backup=True,migration_complete=True)
        for k in [None,*ok]:
            with patch('deploy.check_health.get',side_effect=[{'status':'ready'},ok if k is None else {**ok,k:None}]):
                self.assertEqual(check(),k is None)


class ReceiverTest(unittest.TestCase):
    def test_https_retry_against_separate_receiver(self):
        # Independent receiver in a disposable TLS server. No live service or customer credentials.
        import datetime, hashlib, hmac, json, socket, ssl, threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from unittest.mock import patch
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes,serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from relay.dispatch import Queue
        key=ec.generate_private_key(ec.SECP256R1())
        host='receiver.test'
        name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,host)])
        now=datetime.datetime.now(datetime.timezone.utc)
        cert=(x509.CertificateBuilder().issuer_name(name).subject_name(name)
              .public_key(key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now-datetime.timedelta(minutes=1)).not_valid_after(now+datetime.timedelta(hours=1))
              .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]),critical=False)
              .sign(key,hashes.SHA256()))
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        pem=tmp/'server.pem'
        pem.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption())+cert.public_bytes(serialization.Encoding.PEM))
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version=ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(pem)
        client=ssl.create_default_context(cadata=cert.public_bytes(serialization.Encoding.PEM).decode())
        client.minimum_version=ssl.TLSVersion.TLSv1_2
        received=[]
        secret=secrets.token_hex(16)
        class Receiver(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_POST(self):
                body=self.rfile.read(int(self.headers['Content-Length']))
                event=self.headers['Relay-Id']
                msg=(self.headers['Relay-Timestamp']+'.'+event+'.').encode()+body
                signed=hmac.new(secret.encode(),msg,hashlib.sha256).hexdigest()
                if not hmac.compare_digest(signed,self.headers['Relay-Signature']):
                    self.send_error(403)
                    return
                received.append((event,json.loads(body)))
                self.send_response(503 if len(received)==1 else 204)
                self.end_headers()
        server=self.enterContext(HTTPServer(('127.0.0.1',0),Receiver))
        server.socket=tls.wrap_socket(server.socket,server_side=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(server.shutdown)
        queue=Queue(Store(tmp/'test.sqlite'),secrets.token_hex(24))
        with queue.store.transaction() as db:
            db.execute("INSERT INTO teams VALUES('t','Test',?,'',?,3,0)",
                       (queue.seal('https://receiver.test/hook'),queue.seal(secret)))
            ident=queue.enqueue(db,'t','example',{'ok':True})
        connect=socket.create_connection
        def route(addr,timeout):
            self.assertEqual(addr,('8.8.8.8',443))
            return connect(server.server_address,timeout)
        def resolve(*args,**kwargs):
            if args[0]=='127.0.0.1':
                return original(*args,**kwargs)
            return [(socket.AF_INET,socket.SOCK_STREAM,6,'',('8.8.8.8',443))]
        original=socket.getaddrinfo
        with patch('relay.outbound.ssl.create_default_context',return_value=client),patch(
                'relay.outbound.socket.getaddrinfo',side_effect=resolve),patch(
                'relay.outbound.socket.create_connection',side_effect=route):
            self.assertTrue(queue.step())
            with queue.store.transaction() as db:
                record=db.execute('SELECT state,due,created FROM jobs').fetchone()
                self.assertEqual(record['state'],'retry')
                self.assertGreaterEqual(record['due']-record['created'],5)
                db.execute('UPDATE jobs SET due=0')
            self.assertTrue(queue.step())
        with queue.store.transaction(False) as db:
            self.assertEqual(tuple(db.execute('SELECT state,tries FROM jobs').fetchone()),('delivered',2))
        self.assertEqual(received,[(ident,{'ok':True})]*2)
