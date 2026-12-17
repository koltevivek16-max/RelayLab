"""Run dashboard handlers against a disposable lab. Requires Node 22+."""
import threading
import tempfile
import subprocess
from pathlib import Path
from relay.server import Lab

with tempfile.TemporaryDirectory() as tmp, Lab(Path(tmp)/'test.sqlite') as lab:
    threading.Thread(target=lab.serve_forever,daemon=True).start()
    lab.start_workers()
    try:
        subprocess.run(['node','tests/dashboard.mjs',str(lab.server_port)],check=True,timeout=60)
    finally:
        lab.shutdown()
