import concurrent.futures
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from relay.server import Lab, sign
from relay.store import Conflict, LEASE, Store


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'test.sqlite'
        self.now = 1000
        self.db = Store(self.path, lambda: self.now)
        self.uid, _ = self.db.submit('one', 'offline', 100)

    def test_concurrent_submissions(self):
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: self.db.submit('new','lost',200), range(40)))
        self.assertEqual(len(set(uid for uid, _ in results)), 1)
        self.assertEqual(sum(fresh for _, fresh in results), 1)

    def test_exclusive_claim(self):
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(bool(x) for x in pool.map(lambda _: self.db.claim(),range(20))),1)

    def test_recovery_and_stale_worker(self):
        first = self.db.claim()
        self.db.receive(first['body'])
        reopened = Store(self.path, lambda: self.now)
        self.assertIsNone(reopened.claim())
        self.now += LEASE
        second = reopened.claim()
        self.assertFalse(self.db.finish(first, 500))
        self.assertFalse(reopened.receive(second['body']))
        self.assertTrue(reopened.finish(second,200))
        self.assertEqual(reopened.snapshot()['orders'],1)

    def test_crash_budget(self):
        for _ in range(4):
            self.assertTrue(self.db.claim())
            self.now += LEASE
        self.assertIsNone(self.db.claim())
        self.assertEqual(self.db.snapshot(self.uid)['state'],'dead')

    def test_retry_schedule_and_replay(self):
        for n in range(4):
            self.db.finish(self.db.claim(),503)
            self.assertIsNone(self.db.claim())
            if n < 3:
                delay = self.db.snapshot(self.uid)['due'] - self.now
                self.assertTrue(.75 * 2**n <= delay <= 1.25 * 2**n)
            self.now += 20
        self.db.replay(self.uid)
        with self.assertRaises(Conflict):
            self.db.replay(self.uid)
        job = self.db.claim()
        self.assertEqual((job['cycle'],job['attempts'],job['id']),(1,1,self.uid))

    def test_permanent_error(self):
        self.db.finish(self.db.claim(),401)
        self.assertEqual(self.db.snapshot(self.uid)['state'],'dead')

    def test_invalid_input(self):
        for amount in [True,0,-1,1.5,'100',1000001]:
            with self.assertRaises(ValueError):
                self.db.submit('test','healthy',amount)


class HttpTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lab = Lab(Path(tmp.name)/'test.sqlite')
        self.addCleanup(self.lab.server_close)
        threading.Thread(target=self.lab.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.lab.shutdown)

    def post(self, path='/api/events', body=b'{"mode":"lost","amount":10}', **headers):
        client = http.client.HTTPConnection(*self.lab.server_address, timeout=3)
        try:
            client.request('POST',path,body,{'Content-Type':'application/json','Idempotency-Key':'test',**headers})
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def test_api_contract(self):
        self.assertEqual(self.post()[0],201)
        self.assertEqual(self.post()[0],200)
        self.assertEqual(self.post(body=b'{"mode":"lost","amount":11}')[0],409)
        self.assertEqual(self.post(body=b'[]')[0],400)
        self.assertEqual(self.post(body=b'x'*4097)[0],413)
        self.assertEqual(self.post(Origin='https://example.com')[0],403)

    def test_signature(self):
        body = b'{"id":"example"}'
        for offset, payload in [(0,b'{}'),(-120,body),(120,body)]:
            stamp = str(int(time.time()) + offset)
            headers = {'X-Time':stamp,'X-Fault':'healthy',
                       'X-Signature':sign(self.lab.secret,stamp,'healthy',body)}
            self.assertEqual(self.post('/shop',payload,**headers)[0],401)
        self.assertEqual(self.lab.store.snapshot()['orders'],0)

    def test_real_lost_ack(self):
        self.lab.start_workers()
        uid = self.post()[1]['id']
        end = time.monotonic()+6
        while time.monotonic()<end:
            event = self.lab.store.snapshot(uid)
            if event['state']=='delivered':
                break
            time.sleep(.05)
        self.assertEqual((event['state'], event['attempts'], event['recorded']),('delivered',2,1))
        self.assertIn('Duplicate ignored',[t['action'] for t in event['trace']])


class ReportingTests(unittest.TestCase):
    def test_old_failure_still_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp)/'stats.sqlite')
            uid,_ = store.submit('old','rejected',1500)
            job = store.claim()
            store.finish(job,422)
            for i in range(105):
                store.submit(str(i),'healthy',1)
            self.assertEqual(len(store.snapshot()['events']),100)
            self.assertEqual([e['id'] for e in store.snapshot(dead_only=True)['events']],[uid])
            metrics = store.metrics()
            self.assertEqual(metrics['states'],{'dead':1,'queued':105})
            self.assertEqual(metrics['attempts'],1)
            self.assertGreaterEqual(metrics['oldest_seconds'],0)
