import secrets
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from relay.api import create_app
from relay.store import Store


class Cache:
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
