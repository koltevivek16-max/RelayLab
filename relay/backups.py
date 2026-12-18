"""Daily encrypted snapshots with read-back verification and bounded storage."""
import io
import logging
import os
import time
from .archive import snapshot, restore

MAX_BYTES = 16*1024*1024
SCHEMA = """CREATE TABLE IF NOT EXISTS relay_snapshots (
 day integer PRIMARY KEY, created double precision NOT NULL, archive bytea NOT NULL)"""


def prepare(store):
    with store.transaction() as db:
        db.execute(SCHEMA)


def latest(store):
    with store.transaction(False) as db:
        row = db.execute('SELECT max(created) AS stamp FROM relay_snapshots').fetchone()
        return row['stamp']


def daily(queue, destination, now=None):
    stamp = time.time() if now is None else now
    day = int(stamp//86400)
    previous = latest(destination)
    if previous and previous//86400 >= day:
        return False
    content = io.BytesIO()
    for frame in snapshot(queue):
        if content.tell()+len(frame)>MAX_BYTES:
            raise ValueError('Snapshot exceeds the pilot storage limit')
        content.write(frame)
    content.seek(0)
    restore(queue,content,verify_only=True)
    with destination.transaction() as db:
        inserted = db.execute("""INSERT INTO relay_snapshots(day,created,archive) VALUES(?,?,?)
                              ON CONFLICT(day) DO NOTHING""",(day,stamp,content.getvalue()))
        if not inserted.rowcount:
            return False
        saved = db.execute('SELECT archive FROM relay_snapshots WHERE day=?',(day,)).fetchone()
        if bytes(saved['archive'])!=content.getvalue():
            raise ValueError('Snapshot failed read-back')
        db.execute('''DELETE FROM relay_snapshots WHERE day NOT IN
                      (SELECT day FROM relay_snapshots ORDER BY day DESC LIMIT 7)''')
    return True


class Scheduler:
    def __init__(self,queue):
        self.queue = queue
        self.external = bool(os.getenv('RELAY_BACKUP_URL'))
        self.destination = None
        self.failed = False
        self.last = None

    def save_local(self):
        prepare(self.queue.store)
        daily(self.queue,self.queue.store)

    def run(self,stop):
        try:
            while not stop.is_set():
                try:
                    if self.external:
                        self.save_local()
                    if self.destination is None:
                        if self.external:
                            from .postgres import PostgresStore
                            from .transfer import secure
                            self.destination = PostgresStore(secure(os.environ['RELAY_BACKUP_URL']),backup_only=True)
                        else:
                            self.destination = self.queue.store
                    prepare(self.destination)
                    daily(self.queue,self.destination)
                    self.last = latest(self.destination)
                    self.failed = False
                except Exception:
                    self.failed = True
                    logging.error('Automatic backup unavailable. Retrying in five minutes.')
                # Avoid waking a sleeping backup database after today's verified write.
                remaining = 86400 - (time.time() % 86400)
                stop.wait(300 if self.failed else max(1,remaining))
        finally:
            if self.external and self.destination:
                self.destination.pool.close()
