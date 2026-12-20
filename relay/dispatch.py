"""Durable multi-workspace queue, separate from the synthetic delivery lab."""
import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
import threading
from cryptography.fernet import Fernet
from . import outbound

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
 id text PRIMARY KEY, name text NOT NULL, target text NOT NULL, alert text NOT NULL,
 secret text NOT NULL, quota integer NOT NULL, paused integer DEFAULT 0);
CREATE TABLE IF NOT EXISTS members (
 id text PRIMARY KEY, team text REFERENCES teams(id), label text, role text,
 digest text UNIQUE, expires double precision, active integer);
CREATE TABLE IF NOT EXISTS jobs (
 id text PRIMARY KEY, team text REFERENCES teams(id), idem text, fingerprint text,
 body text, kind text, created double precision, due double precision,
 state text, tries integer DEFAULT 0, cycle integer DEFAULT 0, lease text,
 trace text DEFAULT '[]', UNIQUE(team,idem));
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(state,due);
CREATE INDEX IF NOT EXISTS jobs_team ON jobs(team,created);
CREATE TABLE IF NOT EXISTS usage_month (
 team text REFERENCES teams(id), period text, used integer, PRIMARY KEY(team,period));
CREATE TABLE IF NOT EXISTS receipts (
 id text PRIMARY KEY, team text REFERENCES teams(id), received double precision, body text);
"""


def uid():
    return secrets.token_hex(16)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(',',':'), allow_nan=False)


def signature(key, stamp, event, body):
    return hmac.new(key.encode(), f'{stamp}.{event}.'.encode()+body,'sha256').hexdigest()


class Queue:
    def __init__(self, store, master):
        self.store = store
        self.wake = threading.Event()
        self.last_poll = time.monotonic()
        self.box = Fernet(base64.urlsafe_b64encode(hmac.digest(master.encode(), b'relaylab/workspaces/v1','sha256')))
        with store.transaction() as db:
            if store.claim_lock:
                db.execute('SELECT pg_advisory_xact_lock(719685)')
            for stmt in SCHEMA.strip().rstrip(';').split(';'):
                db.execute(stmt)

    def seal(self, text):
        return self.box.encrypt(text.encode()).decode()

    def read(self, text):
        return self.box.decrypt(text.encode()).decode()

    def enqueue(self, db, team, idem, payload, kind='event'):
        body = encode(payload)
        now = time.time()
        job = uid()
        db.execute("""INSERT INTO jobs(id,team,idem,fingerprint,body,kind,created,due,state)
                      VALUES(?,?,?,?,?,?,?,?,'queued')""",
                   (job,team,idem,digest(body),self.seal(body),kind,now,now))
        self.wake.set()
        return job

    def step(self):
        now = time.time()
        lease = uid()
        with self.store.transaction() as db:
            row = db.execute("""SELECT j.*,t.target,t.alert,t.secret FROM jobs j
                JOIN teams t ON t.id=j.team WHERE t.paused=0 AND j.due<=?
                AND j.state IN ('queued','retry','sending') ORDER BY j.due LIMIT 1"""
                + self.store.claim_lock,(now,)).fetchone()
            self.last_poll = time.monotonic()
            if not row:
                return False
            db.execute("UPDATE jobs SET lease=?,due=?,state='sending' WHERE id=?",
                       (lease,now+60,row['id']))
        event = row['id']
        stamp = str(int(now))
        status = delay = 0
        try:
            url = self.read(row['target'] if row['kind']=='event' else row['alert'])
            body = self.read(row['body']).encode()
            headers = {'Content-Type':'application/json','User-Agent':'RelayLab/3',
                       'Relay-Id':event,'Relay-Timestamp':stamp,
                       'Relay-Signature':signature(self.read(row['secret']),stamp,event,body)}
            status, delay = outbound.send(url,body,headers)
        except Exception:
            logging.warning('Transport or encryption failure for job %s', event)
        attempt = row['cycle']+1
        state = 'dead'
        due = time.time()
        if 200<=status<300:
            state = 'delivered'
        elif attempt<4 and (status in (0,408,425,429) or status>=500 or (row['team']=='system-release' and status==404)):
            state = 'retry'
            due += max(delay,(5,30,120)[attempt-1]+secrets.randbelow(4))
        trace = json.loads(row['trace'])
        trace.append({'at':now,'status':status,'ms':round((time.time()-now)*1000)})
        with self.store.transaction() as db:
            changed = db.execute("""UPDATE jobs SET tries=tries+1,cycle=?,state=?,due=?,
                trace=?,lease=NULL WHERE id=? AND lease=?""",
                (attempt,state,due,encode(trace[-24:]),event,lease)).rowcount
            if changed and state=='dead' and row['kind']=='event' and row['alert']:
                self.enqueue(db,row['team'],'!'+uid(),{'type':'delivery.failed','event':event,
                             'status':status,'workspace':row['team']},'alert')
        return True

    def report(self, backups):
        now = time.time()
        with self.store.transaction(False) as db:
            totals = {r['state']:r['n'] for r in db.execute(
                "SELECT state,count(*) AS n FROM jobs WHERE team!='system-release' GROUP BY state")}
            oldest = db.execute('''SELECT min(j.due) AS due FROM jobs j JOIN teams t ON j.team=t.id
                WHERE t.paused=0 AND j.state IN ('retry','queued','sending')''').fetchone()['due']
        return dict(jobs=totals,overdue_seconds=max(0,int(now-oldest)) if oldest else 0,
                    backup=backups.status(),backup_at=backups.last,external=backups.external)

    def run(self, stop):
        clean = 0
        delay = .5
        while not stop.is_set():
            try:
                if time.time()>clean:
                    cutoff = time.time()-7*86400
                    with self.store.transaction() as db:
                        db.execute("DELETE FROM jobs WHERE created<? AND state IN ('dead','delivered') AND team!='system-release'",(cutoff,))
                        db.execute("DELETE FROM receipts WHERE received<? AND team!='system-release'",(cutoff,))
                        db.execute('DELETE FROM members WHERE expires>0 AND expires<?',(time.time(),))
                    clean = time.time()+3600
                self.wake.clear()
                if self.step():
                    delay = .5
                else:
                    self.wake.wait(delay)
                    delay = .5 if self.wake.is_set() else min(2,delay*1.5)
            except Exception:
                logging.error('Workspace queue unavailable, retrying in five seconds')
                stop.wait(5)
