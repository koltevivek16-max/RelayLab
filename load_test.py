"""Concurrent end-to-end experiment against an isolated loopback database."""
import argparse
import concurrent.futures
import http.client
import json
import math
import platform
import tempfile
import threading
import time
from pathlib import Path

from relay.server import Lab

parser = argparse.ArgumentParser()
parser.add_argument('--events', type=int, default=1000)
parser.add_argument('--clients', type=int, default=8)
args = parser.parse_args()
if not 10 <= args.events <= 100000 or not 1 <= args.clients <= 32:
    parser.error('Use 10–100000 events and 1–32 clients')


def submit(i):
    start = time.perf_counter()
    conn = http.client.HTTPConnection(*lab.server_address, timeout=15)
    try:
        conn.request('POST','/api/events',json.dumps({'mode':'healthy','amount':100}),
                     {'Idempotency-Key':f'load-{i}','Content-Type':'application/json'})
        response = conn.getresponse()
        response.read()
        if response.status not in (200,201):
            raise RuntimeError(f'HTTP {response.status}')
        return response.status, (time.perf_counter()-start)*1000
    finally:
        conn.close()


with tempfile.TemporaryDirectory() as tmp, Lab(Path(tmp)/'load.sqlite') as lab:
    threading.Thread(target=lab.serve_forever,daemon=True).start()
    lab.start_workers()
    try:
        ids = list(range(args.events)) + list(range(0,args.events,10))
        start = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(args.clients) as pool:
            results = list(pool.map(submit,ids))
        accepted = time.perf_counter()-start
        while True:
            metrics = lab.store.metrics()
            if metrics['states'].get('delivered') == args.events:
                break
            if time.perf_counter()-start > max(60,args.events/10):
                raise TimeoutError(metrics)
            time.sleep(.1)
        elapsed = time.perf_counter()-start
        times = sorted(t for _,t in results)
        repeats = sum(s==200 for s,_ in results)
        assert repeats == len(ids)-args.events and metrics['orders']==args.events
        print(platform.system(),platform.machine(),platform.python_version())
        print(f'{args.clients} clients, 2 workers, {len(ids)} HTTP requests, {repeats} repeated keys')
        print(f'{args.events} accepted and delivered, {metrics["orders"]} shop orders')
        print(f'Intake {accepted:.2f}s | drained {elapsed:.2f}s | {args.events/elapsed:.1f} unique orders/s')
        for q in (50,95,99):
            print(f'POST p{q} {times[math.ceil(len(times)*q/100)-1]:.2f} ms')
    finally:
        lab.shutdown()
