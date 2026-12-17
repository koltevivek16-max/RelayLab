"""Local microbenchmark. Times include connection open, commit and close."""
import platform
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path
from relay.store import Store

with tempfile.TemporaryDirectory() as folder:
    store = Store(Path(folder)/'bench.sqlite')
    print(platform.system(), platform.machine(), platform.python_version(), sqlite3.sqlite_version)
    for label, operation in [('unique', lambda i: str(i)), ('duplicate',lambda i: '0')]:
        samples = []
        for i in range(1000):
            start = time.perf_counter_ns()
            store.submit(operation(i),'healthy',500)
            samples.append((time.perf_counter_ns()-start)/1e6)
        samples.sort()
        print(label, 'n=1000 | median %.3f ms | p95 %.3f ms | p99 %.3f ms' %
              (statistics.median(samples), samples[949], samples[989]))
    assert store.snapshot()['counts']=={'queued':1000}
