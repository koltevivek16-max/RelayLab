"""Capture public examples in a disposable lab, separate from operator records."""
import logging
import tempfile
import threading
import time
from pathlib import Path

from .server import Lab

SCENARIOS = ('healthy', 'flaky', 'offline', 'rejected')


def public_trace(row):
    return {'attempts': row['attempts'], 'records': row['recorded'],
            'state': row['state'], 'trace': [
                {'ms': max(0,round((step['at']-row['created'])*1000)), 'action': step['action']}
                for step in row['trace']]}


def capture(samples, stop):
    try:
        with tempfile.TemporaryDirectory() as temp, Lab(Path(temp)/'examples.sqlite') as lab:
            server = threading.Thread(target=lab.serve_forever, daemon=True)
            server.start()
            try:
                pending = {mode:lab.store.submit(mode, mode, 1499)[0] for mode in SCENARIOS}
                lab.start_workers()
                deadline = time.monotonic()+35
                while pending and time.monotonic()<deadline and not stop.wait(.15):
                    for mode, uid in list(pending.items()):
                        row = lab.store.snapshot(uid)
                        if row['state'] in ('dead','delivered'):
                            samples[mode] = public_trace(row)
                            del pending[mode]
            finally:
                lab.stop.set()
                lab.shutdown()
                server.join()
    except Exception:
        logging.exception('Example capture unavailable')


def experiment(mode, amount):
    """Run one isolated signed delivery and discard all data after responding."""
    with tempfile.TemporaryDirectory() as temp, Lab(Path(temp)/'trial.sqlite') as lab:
        server = threading.Thread(target=lab.serve_forever, args=(.05,), daemon=True)
        server.start()
        try:
            uid, _ = lab.store.submit('trial',mode,amount)
            lab.start_workers(1)
            deadline = time.monotonic()+20
            while time.monotonic()<deadline:
                row = lab.store.snapshot(uid)
                if row['state'] in ('dead','delivered'):
                    return public_trace(row)
                time.sleep(.075)
            raise TimeoutError('Test timed out')
        finally:
            lab.stop.set()
            lab.shutdown()
            server.join()
