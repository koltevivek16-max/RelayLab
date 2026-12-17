"""SQLite outbox and independent consumer ledger. All times are Unix seconds."""
import json
import random
import sqlite3
import time
import uuid
from contextlib import contextmanager

MODES = ('healthy', 'lost', 'flaky', 'offline', 'rejected')
LEASE = 10
LIMIT = 4


class Conflict(Exception):
    pass


class Store:
    claim_lock = ""
    amount_sql = "json_extract(body,'$.amount')"
    recorded_sql = "EXISTS(SELECT 1 FROM orders WHERE event=events.id)"

    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        with self.transaction(False) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS events(
                    id TEXT PRIMARY KEY, idem TEXT UNIQUE, body TEXT, mode TEXT,
                    state TEXT, created REAL, due REAL, attempts INTEGER DEFAULT 0,
                    cycle INTEGER DEFAULT 0, token TEXT);
                CREATE INDEX IF NOT EXISTS schedule ON events(state,due);
                CREATE INDEX IF NOT EXISTS recent ON events(created DESC);
                CREATE TABLE IF NOT EXISTS history(
                    seq INTEGER PRIMARY KEY, event TEXT, at REAL, action TEXT);
                CREATE INDEX IF NOT EXISTS trace ON history(event,seq);
                CREATE TABLE IF NOT EXISTS orders(
                    event TEXT PRIMARY KEY, body TEXT, received REAL);
            """)

    @contextmanager
    def transaction(self, write=True):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
        finally:
            db.close()

    def record(self, db, uid, action):
        db.execute('INSERT INTO history(event,at,action) VALUES(?,?,?)',
                   (uid, self.clock(), action))

    def submit(self, key, mode, amount):
        if mode not in MODES or type(amount) is not int or not 1 <= amount <= 1000000:
            raise ValueError('Invalid scenario or order amount')
        with self.transaction() as db:
            uid = uuid.uuid4().hex
            body = json.dumps(dict(id=uid, amount=amount, currency='INR', type='order.created'))
            now = self.clock()
            inserted = db.execute("""INSERT INTO events(id,idem,body,mode,state,created,due)
                          VALUES(?,?,?,?,'queued',?,?) ON CONFLICT(idem) DO NOTHING""",
                          (uid, key, body, mode, now, now))
            if not inserted.rowcount:
                old = db.execute('SELECT * FROM events WHERE idem=?', (key,)).fetchone()
                if json.loads(old['body'])['amount'] != amount or old['mode'] != mode:
                    raise Conflict('Key already used for a different request')
                return old['id'], False
            self.record(db, uid, 'Accepted into durable queue')
            return uid, True

    def claim(self):
        with self.transaction() as db:
            now = self.clock()
            row = db.execute("""SELECT * FROM events WHERE state IN ('queued','retry','sending')
                                AND due<=? ORDER BY due,created LIMIT 1""" + self.claim_lock, (now,)).fetchone()
            if not row:
                return
            job = dict(row)
            uid = job['id']
            if job['state'] == 'sending':
                self.record(db, uid, 'Lease expired • previous outcome unknown')
                if job['attempts'] >= LIMIT:
                    db.execute("UPDATE events SET state='dead', token=NULL WHERE id=?", (uid,))
                    self.record(db, uid, 'Retry budget exhausted')
                    return
            job['attempts'] += 1
            job['token'] = uuid.uuid4().hex
            db.execute("""UPDATE events SET attempts=?,token=?,state='sending',due=? WHERE id=?""",
                       (job['attempts'], job['token'], now + LEASE, uid))
            self.record(db, uid, f"Attempt {job['attempts']} • sending signed POST")
            return job

    def finish(self, job, status):
        with self.transaction() as db:
            n = job['attempts']
            delay = 0
            reason = f'HTTP {status}' if status else 'Connection lost'
            if 200 <= status < 300:
                state = 'delivered'
            elif n >= LIMIT or (0 < status < 500 and status not in (408, 429)):
                state = 'dead'
            else:
                state = 'retry'
                delay = random.uniform(.75, 1.25) * 2 ** (n - 1)
                reason += f' • retry in {delay:.2f}s'
            changed = db.execute("""UPDATE events SET state=?, due=?, token=NULL
                                    WHERE id=? AND token=? AND state='sending'""",
                                 (state, self.clock()+delay, job['id'], job['token']))
            if changed.rowcount:
                self.record(db, job['id'], reason + ' → ' + state)
            return bool(changed.rowcount)

    def receive(self, body):
        uid = json.loads(body)['id']
        with self.transaction() as db:
            result = db.execute("""INSERT INTO orders VALUES(?,?,?)
                                  ON CONFLICT(event) DO NOTHING""", (uid, body, self.clock()))
            fresh = bool(result.rowcount)
            if not fresh:
                old = db.execute('SELECT body FROM orders WHERE event=?', (uid,)).fetchone()
                if old['body'] != body:
                    raise Conflict('Payload changed')
            self.record(db, uid, 'Shop recorded order' if fresh else 'Duplicate ignored')
            return fresh

    def replay(self, uid):
        with self.transaction() as db:
            changed = db.execute("""UPDATE events SET cycle=cycle+1,attempts=0,state='queued',due=?
                                    WHERE id=? AND state='dead'""", (self.clock(), uid))
            if not changed.rowcount:
                raise Conflict('Only dead letters can be replayed')
            self.record(db, uid, 'Operator restored shop and replayed event')

    def snapshot(self, uid=None, *, dead_only=False):
        with self.transaction(False) as db:
            query = f"""SELECT id,mode,state,created,due,attempts,cycle,
                       {self.amount_sql} amount, {self.recorded_sql} recorded FROM events """
            if uid:
                row = db.execute(query + 'WHERE id=?', (uid,)).fetchone()
                if not row:
                    return None
                trace = db.execute('SELECT at,action FROM history WHERE event=? ORDER BY seq', (uid,))
                return dict(row, trace=list(map(dict, trace)))
            counts = {r['state']: r['n'] for r in db.execute(
                'SELECT state,count(*) AS n FROM events GROUP BY state')}
            orders = db.execute('SELECT count(*) AS n FROM orders').fetchone()['n']
            if dead_only:
                query += " WHERE state='dead' "
            rows = db.execute(query + 'ORDER BY created DESC LIMIT 100')
            return dict(counts=counts, orders=orders, events=list(map(dict, rows)))

    def metrics(self):
        with self.transaction(False) as db:
            states = {row['state']: row['n'] for row in db.execute(
                'SELECT state, count(*) AS n FROM events GROUP BY state')}
            oldest = db.execute("""SELECT min(created) AS oldest FROM events
                                  WHERE state IN ('queued','retry','sending')""").fetchone()['oldest']
            stats = db.execute("""SELECT count(*) AS total,
                count(CASE WHEN action='Duplicate ignored' THEN 1 END) AS duplicates,
                count(CASE WHEN action LIKE 'Attempt %' THEN 1 END) AS attempts
                FROM history""").fetchone()
            orders = db.execute('SELECT count(*) AS n FROM orders').fetchone()['n']
            return dict(states=states, orders=orders, attempts=stats['attempts'],
                        duplicates=stats['duplicates'],
                        oldest_seconds=0 if oldest is None else max(0, self.clock()-oldest))
