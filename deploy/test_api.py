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
