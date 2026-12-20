"""Invite-only customer API. Tokens are disclosed once and stored by digest."""
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .dispatch import digest, encode, signature, uid
from .outbound import validate
from .server import STATIC

Name = Annotated[str, Field(min_length=1,max_length=60,pattern=r'^[\w .-]+$')]
Token = Annotated[str, Field(min_length=32,max_length=100)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)


class Team(Input):
    name: Name
    target: str = Field(default='',max_length=512)
    alert: str = Field(default='',max_length=512)
    quota: int = Field(default=500,ge=1,le=10000)


class Plan(Input):
    paused: bool
    quota: int = Field(ge=1,le=10000)


class Signup(Input):
    code: Token
    name: Name


class Grant(Input):
    label: Name
    role: Literal['viewer','editor','publish']


def month():
    return datetime.now(timezone.utc).strftime('%Y-%m')


def issue(db, team, role, label, invite=True):
    token = ('invite_' if invite else 'rl_')+secrets.token_urlsafe(32)
    db.execute('INSERT INTO members(id,team,label,role,digest,expires,active) VALUES(?,?,?,?,?,?,1)',
               (uid(),team,label,role,digest(token),time.time()+86400 if invite else 0))
    return {'token':token,'role':role}


def install(app, queue, operator, cache, budget):
    tx = queue.store.transaction
    lock = ' FOR UPDATE' if queue.store.claim_lock else ''
    host = os.getenv('RENDER_EXTERNAL_HOSTNAME','')

    def limit(key, maximum=60):
        try:
            used, ttl = cache.eval(budget,1,'relay:team:'+key)
        except Exception:
            raise HTTPException(503,'Rate limiter unavailable') from None
        if used>maximum:
            raise HTTPException(429,'Too many requests',headers={'Retry-After':str(max(1,ttl))})

    def member(authorization: str = Header(default='')):
        if not authorization.startswith('Bearer rl_') or len(authorization)>100:
            raise HTTPException(401,'Use your workspace key')
        with tx(False) as db:
            row = db.execute('SELECT * FROM members WHERE digest=? AND active=1 AND expires=0',
                             (digest(authorization[7:]),)).fetchone()
        if not row:
            raise HTTPException(401,'Invalid or revoked key')
        limit(row['team'],180)
        return dict(row)

    def owner(user=Depends(member)):
        if user['role']!='owner':
            raise HTTPException(403,'Owner only')
        return user

    def summary(db, team):
        record = db.execute('SELECT used FROM usage_month WHERE team=? AND period=?',
                            (team['id'],month())).fetchone()
        return dict(id=team['id'],name=team['name'],quota=team['quota'],paused=bool(team['paused']),
                    used=record['used'] if record else 0,period=month(),
                    destination=validate(queue.read(team['target'])),alerts=bool(team['alert']))

    @app.get('/workspaces')
    def page():
        return FileResponse(STATIC/'workspaces.html')

    @app.get('/workspaces.js')
    def js():
        return FileResponse(STATIC/'workspaces.js',media_type='text/javascript')

    @app.get('/workspaces.css')
    def css():
        return FileResponse(STATIC/'workspaces.css')

    @app.get('/manage/usage')
    def usage(_=Depends(operator)):
        with tx(False) as db:
            return [dict(r) for r in db.execute('''SELECT team,period,used FROM usage_month
                    WHERE team!='system-release' ORDER BY period DESC,team''')]

    @app.get('/manage/operations')
    def operations(_=Depends(operator)):
        return queue.report(app.state.backups)

    @app.get('/manage/backups')
    def list_archives(_=Depends(operator)):
        scheduler = app.state.backups
        dates = []
        if scheduler.last:
            with scheduler.destination.transaction(False) as db:
                dates = [dict(r) for r in db.execute(
                    'SELECT day,created FROM relay_snapshots ORDER BY day DESC')]
        return {'archives':dates,'external':scheduler.external,'failed':scheduler.failed}

    @app.post('/manage/backups/{day}')
    def archived(day: int,_=Depends(operator)):
        from fastapi.responses import Response
        limit('archive-download',10)
        scheduler = app.state.backups
        if not scheduler.last:
            raise HTTPException(503,'Backups unavailable')
        with scheduler.destination.transaction(False) as db:
            row = db.execute('SELECT archive FROM relay_snapshots WHERE day=?',(day,)).fetchone()
            if not row:
                raise HTTPException(404,'Archive not found')
            return Response(bytes(row['archive']),media_type='application/octet-stream')

    @app.post('/manage/snapshot')
    def backup(_=Depends(operator)):
        from fastapi.responses import StreamingResponse
        from .archive import snapshot
        limit('snapshots',2)
        from tempfile import SpooledTemporaryFile
        from starlette.background import BackgroundTask
        archive = SpooledTemporaryFile(max_size=2**20)
        try:
            archive.writelines(snapshot(queue))
            size = archive.tell()
            archive.seek(0)
        except Exception:
            archive.close()
            raise
        return StreamingResponse(iter(lambda: archive.read(65536),b''),background=BackgroundTask(archive.close),media_type='application/octet-stream',
            headers={'Content-Length':str(size),'Content-Disposition':'attachment; filename="relaylab.rlbackup"'})

    @app.get('/manage/teams')
    def teams(_=Depends(operator)):
        with tx(False) as db:
            return [summary(db,t) for t in db.execute('SELECT * FROM teams WHERE id!=? ORDER BY name',('system-release',)).fetchall()]

    @app.post('/manage/teams')
    def create(item: Team,_=Depends(operator)):
        team = uid()
        target = item.target or (f'https://{host}/inbox/{team}' if host else '')
        try:
            validate(target)
            if item.alert:
                validate(item.alert)
        except ValueError:
            raise HTTPException(400,'Provide a public HTTPS URL on port 443 without credentials or fragments.')
        with tx() as db:
            db.execute('INSERT INTO teams(id,name,target,alert,secret,quota) VALUES(?,?,?,?,?,?)',
                       (team,item.name,queue.seal(target),queue.seal(item.alert) if item.alert else '',
                        queue.seal(secrets.token_urlsafe(32)),item.quota))
            return {'id':team,**issue(db,team,'owner','Owner invitation')}

    @app.post('/manage/teams/{team}/plan')
    def plan(team: str, item: Plan,_=Depends(operator)):
        if team=="system-release": raise HTTPException(404,"Unknown workspace")
        with tx() as db:
            if not db.execute('UPDATE teams SET quota=?,paused=? WHERE id=?',
                              (item.quota,int(item.paused),team)).rowcount:
                raise HTTPException(404,'Unknown workspace')
        return {'updated':True}

    @app.post('/manage/teams/{team}/reset')
    def reset(team: str,_=Depends(operator)):
        if team=="system-release": raise HTTPException(404,"Unknown workspace")
        with tx() as db:
            if not db.execute('SELECT id FROM teams WHERE id=?'+lock,(team,)).fetchone():
                raise HTTPException(404,'Unknown workspace')
            db.execute('UPDATE members SET active=0 WHERE team=?',(team,))
            return issue(db,team,'owner','Replacement owner')

    @app.post('/v1/register')
    def register(item: Signup):
        limit('registration',30)
        with tx() as db:
            invite = db.execute('SELECT team,role FROM members WHERE digest=? AND active=1 AND expires>?',
                                (digest(item.code),time.time())).fetchone()
            if not invite:
                raise HTTPException(401,'Invalid or expired invitation')
            db.execute('SELECT id FROM teams WHERE id=?'+lock,(invite['team'],))
            if not db.execute('DELETE FROM members WHERE digest=? AND active=1 AND expires>?',
                              (digest(item.code),time.time())).rowcount:
                raise HTTPException(401,'Already redeemed')
            return issue(db,invite['team'],invite['role'],item.name,False)

    def require_active(db,user):
        # Recheck after serializing writes with revocation and operator reset.
        if not db.execute('SELECT id FROM members WHERE id=? AND team=? AND active=1',
                          (user['id'],user['team'])).fetchone():
            raise HTTPException(403,'Revoked')

    @app.post('/v1/grants')
    def grant(item: Grant,user=Depends(owner)):
        with tx() as db:
            db.execute('SELECT id FROM teams WHERE id=?'+lock,(user['team'],))
            require_active(db,user)
            if db.execute('SELECT count(*) AS n FROM members WHERE team=? AND active=1',
                          (user['team'],)).fetchone()['n']>=30:
                raise HTTPException(409,'Revoke an unused grant first')
            return issue(db,user['team'],item.role,item.label,item.role!='publish')

    @app.post('/v1/revoke/{key}')
    def revoke(key: str,user=Depends(owner)):
        with tx() as db:
            db.execute('SELECT id FROM teams WHERE id=?'+lock,(user['team'],))
            require_active(db,user)
            if not db.execute("UPDATE members SET active=0 WHERE id=? AND team=? AND role!='owner' AND active=1",
                              (key,user['team'])).rowcount:
                raise HTTPException(404,'Grant not found')
        return {'revoked':True}

    @app.get('/v1/signing-key')
    def signing_key(user=Depends(owner)):
        with tx(False) as db:
            require_active(db,user)
            return {'key':queue.read(db.execute('SELECT secret FROM teams WHERE id=?',
                                                 (user['team'],)).fetchone()['secret'])}

    @app.get('/v1/dashboard')
    def dashboard(state: Literal['all','dead','retry','delivered']='all',user=Depends(member)):
        if user['role']=='publish':
            raise HTTPException(403,'Publish-only key')
        team = user['team']
        with tx(False) as db:
            require_active(db,user)
            data = summary(db,db.execute('SELECT * FROM teams WHERE id=?',(team,)).fetchone())
            data.update(role=user['role'],user=user['label'])
            data['stats'] = {r['state']:r['n'] for r in db.execute(
                "SELECT state,count(*) AS n FROM jobs WHERE team=? AND kind='event' GROUP BY state",(team,))}
            data['jobs'] = [dict(r) for r in db.execute("""SELECT id,kind,state,created,due,tries,trace,
                EXISTS(SELECT 1 FROM receipts r WHERE r.team=jobs.team AND r.id=jobs.id) AS received
                FROM jobs WHERE team=? AND (?='all' OR state=?) ORDER BY created DESC LIMIT 100""",(team,state,state))]
            if user['role']=='owner':
                data['members'] = [dict(r) for r in db.execute(
                    'SELECT id,label,role,expires FROM members WHERE team=? AND active=1',(team,))]
            return data

    @app.post('/v1/events',status_code=202)
    def submit(payload: dict, idempotency_key: Annotated[str,Header(pattern=r'^[a-zA-Z0-9_-]{1,80}$')],
               user=Depends(member)):
        if user['role']=='viewer':
            raise HTTPException(403,'Read only')
        try:
            body = encode(payload)
        except (ValueError,RecursionError):
            raise HTTPException(400,'Invalid JSON')
        if not payload or len(body)>4096:
            raise HTTPException(400,'Send a nonempty JSON object up to 4096 bytes')
        team = user['team']
        with tx() as db:
            config = db.execute('SELECT * FROM teams WHERE id=?'+lock,(team,)).fetchone()
            require_active(db,user)
            if config['paused']:
                raise HTTPException(409,'Workspace paused')
            old = db.execute('SELECT id,fingerprint FROM jobs WHERE team=? AND idem=?',
                             (team,idempotency_key)).fetchone()
            if old:
                if old['fingerprint']!=digest(body):
                    raise HTTPException(409,'Key already used for different content')
                return {'id':old['id'],'fresh':False}
            updated = db.execute("""INSERT INTO usage_month(team,period,used) VALUES(?,?,1)
                ON CONFLICT(team,period) DO UPDATE SET used=usage_month.used+1 WHERE usage_month.used<?""",
                (team,month(),config['quota']))
            if not updated.rowcount:
                raise HTTPException(429,'Monthly event limit reached')
            return {'id':queue.enqueue(db,team,idempotency_key,payload),'fresh':True}

    @app.post('/v1/events/{event}/replay',status_code=202)
    def replay(event: str,user=Depends(member)):
        if user['role'] not in ('editor','owner'):
            raise HTTPException(403,'Editor required')
        with tx() as db:
            db.execute('SELECT id FROM teams WHERE id=?'+lock,(user['team'],))
            require_active(db,user)
            if not db.execute("""UPDATE jobs SET state='queued',due=?,cycle=0
                 WHERE team=? AND id=? AND state='dead' AND tries<12 AND kind='event'
                 AND EXISTS(SELECT 1 FROM teams WHERE id=? AND paused=0)""",
                 (time.time(),user['team'],event,user['team'])).rowcount:
                raise HTTPException(409,'Replay unavailable')
        queue.wake.set()
        return {'queued':True}

    @app.post('/inbox/{team}')
    async def inbox(team: str,request: Request,relay_id: str=Header(pattern='^[a-f0-9]{32}$'),
                    relay_timestamp: str=Header(pattern='^[0-9]{10}$'),
                    relay_signature: str=Header(pattern='^[a-f0-9]{64}$')):
        from starlette.concurrency import run_in_threadpool
        raw = await request.body()
        return await run_in_threadpool(receive,team,relay_id,relay_timestamp,relay_signature,raw)

    def receive(team,event,stamp,sig,raw):
        with tx() as db:
            row = db.execute("""SELECT t.secret,j.fingerprint FROM teams t JOIN jobs j ON t.id=j.team
                                WHERE t.id=? AND j.id=?""",(team,event)).fetchone()
            if (not row or abs(time.time()-int(stamp))>300 or
                not hmac.compare_digest(signature(queue.read(row['secret']),stamp,event,raw),sig)
                or digest(raw.decode('ascii'))!=row['fingerprint']):
                raise HTTPException(403,'Invalid delivery')
            db.execute('INSERT INTO receipts(id,team,received,body) VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING',
                       (event,team,time.time(),queue.seal(raw.decode('ascii'))))
        return {'accepted':True}

    # Deliver only the public build identifier to this release's own HTTPS inbox.
    import re
    commit = os.getenv('RENDER_GIT_COMMIT','')
    proof = 'system-release'
    if host=='relaylab.onrender.com' and re.fullmatch('[a-f0-9]{40}',commit):
        with tx() as db:
            db.execute("""INSERT INTO teams(id,name,target,alert,secret,quota) VALUES(?,?,?,?,?,?)
                          ON CONFLICT(id) DO NOTHING""",
                       (proof,'Release check',queue.seal(f'https://{host}/inbox/{proof}'),'',
                        queue.seal(secrets.token_urlsafe(32)),1))
            db.execute('SELECT id FROM teams WHERE id=?'+lock,(proof,))
            if not db.execute('SELECT id FROM jobs WHERE team=? AND idem=?',(proof,commit)).fetchone():
                queue.enqueue(db,proof,commit,{'type':'release.started','commit':commit})

    @app.get('/release-check')
    def check_release():
        with tx(False) as db:
            row = db.execute("""SELECT j.state,j.tries,r.received FROM jobs j
               LEFT JOIN receipts r ON j.id=r.id AND j.team=r.team WHERE j.team=? AND j.idem=?""",
               (proof,commit)).fetchone()
            backup = app.state.backups
            status = backup.status()
            return {'commit':commit[:7],**dict(row),'backup':status,
                    'separate_backup':backup.external,
                    'migration_complete':getattr(queue.store,'cutover_verified',False)} if row else {'state':'unavailable'}
