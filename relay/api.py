"""Authenticated operator console. The demo receiver stays on a private loopback port."""
import os
import time
import secrets
import sqlite3
import threading
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field

from .server import Lab, STATIC
from .store import Conflict
from .examples import capture, public_trace, experiment
from .access import Access

BUDGET = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], 60) end
return {n, redis.call('TTL', KEYS[1])}
"""


class Submission(BaseModel):
    model_config = ConfigDict(extra='forbid')
    amount: int = Field(strict=True, ge=1, le=1000000)
    mode: Literal['healthy','lost','flaky','offline','rejected']


def create_app(store, cache, password, *, limit=120, public_status=False, access=None):
    if len(password) < 24 or not password.isascii():
        raise ValueError('Set an ASCII operator password of at least 24 characters')
    security = HTTPBasic(auto_error=False)
    trial_slots = threading.BoundedSemaphore(2)

    from .dispatch import Queue
    from .workspaces import install
    queue = Queue(store, os.getenv("RELAY_DATA_KEY") or password)

    @asynccontextmanager
    async def lifespan(app):
        with Lab(store=store) as lab:
            server = threading.Thread(target=lab.serve_forever, daemon=True)
            server.start()
            # A reserved, non-API key makes this a single synthetic order across restarts.
            if public_status:
                app.state.example, _ = store.submit('system:lost-ack:v1','lost',1499)
                app.state.samples = {}
                sampler = threading.Thread(target=capture, args=(app.state.samples, lab.stop), daemon=True)
                sampler.start()
            lab.start_workers()
            app.state.lab = lab
            worker = threading.Thread(target=queue.run,args=(lab.stop,),daemon=True)
            app.state.dispatch = worker
            worker.start()
            from .backups import Scheduler, prepare
            prepare(store)
            app.state.backups = Scheduler(queue)
            clock = threading.Thread(target=app.state.backups.run,args=(lab.stop,),daemon=True)
            app.state.backup_thread = clock
            clock.start()
            try:
                yield
            finally:
                lab.stop.set()
                queue.wake.set()
                worker.join(timeout=12)
                clock.join(timeout=12)
                lab.shutdown()
                server.join()
                if public_status:
                    sampler.join(timeout=4)
        cache.close()
        if hasattr(store, 'pool'):
            store.pool.close()

    app = FastAPI(title='RelayLab', version='2.0.0', lifespan=lifespan,
                  docs_url=None, redoc_url=None)

    def operator(request: Request, credentials: HTTPBasicCredentials = Depends(security)):
        if access:
            if not access.authenticated(request):
                raise HTTPException(401,'Sign in to continue.')
            return
        if credentials is None:
            raise HTTPException(401,'Operator login required',headers={'WWW-Authenticate':'Basic'})
        user_ok = secrets.compare_digest(credentials.username, 'operator')
        pass_ok = secrets.compare_digest(credentials.password, password)
        if not (user_ok and pass_ok):
            raise HTTPException(401, 'Invalid credentials', headers={'WWW-Authenticate':'Basic'})

    def write_access(_=Depends(operator)):
        try:
            used, ttl = cache.eval(BUDGET, 1, 'relay:operator:writes')
        except Exception:
            raise HTTPException(503, 'Rate limiter unavailable') from None
        if used > limit:
            raise HTTPException(429, 'Write limit exceeded', headers={'Retry-After':str(max(1,ttl))})

    @app.middleware('http')
    async def validate_request(request: Request, call_next):
        if request.method == 'POST':
            if request.headers.get('sec-fetch-site') in ('cross-site','same-site'):
                return JSONResponse({'error':'Use same origin'},403)
            if request.headers.get('content-type','').split(';')[0].strip() != 'application/json':
                return JSONResponse({'error':'Use application/json'},415)
            size = request.headers.get('content-length','')
            if not size.isdigit() or len(size)>5 or int(size)>4096 or 'transfer-encoding' in request.headers:
                return JSONResponse({'error':'Expected at most 4096 bytes'},413)
        return await call_next(request)

    @app.middleware('http')
    async def guard(request: Request, call_next):
        # Apply the same browser protections to early validation failures.
        response = await call_next(request)
        response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=(), payment=()'
        response.headers['X-Frame-Options']='DENY'
        if public_status:
            response.headers['Strict-Transport-Security'] = 'max-age=86400'
            response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Content-Security-Policy'] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'"
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({'error':'Invalid request'},400)

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse({'error':str(exc)},409)

    @app.exception_handler(sqlite3.Error)
    async def unavailable(request, exc):
        return JSONResponse({'error':'Database unavailable'},503)

    @app.get('/health')
    def health():
        return {'status':'ok'}

    def checks():
        workers = app.state.lab.workers
        result = dict(database=False, cache=False,
                      workers=time.monotonic()-queue.last_poll<90 and app.state.backup_thread.is_alive() and app.state.dispatch.is_alive() and bool(workers) and all(t.is_alive() for t in workers))
        try:
            with store.transaction(False) as db:
                db.execute('SELECT 1 FROM events LIMIT 1')
            result['database'] = True
        except Exception:
            pass
        try:
            result['cache'] = bool(cache.ping())
        except Exception:
            pass
        return result

    @app.get('/ready')
    def ready():
        if not all(checks().values()):
            raise HTTPException(503,'Dependency unavailable')
        return {'status':'ready'}

    if access:
        app.post('/auth/session',include_in_schema=False)(access.sign_in)
        app.post('/auth/logout',include_in_schema=False)(access.logout)

        @app.post('/auth/logout-all',include_in_schema=False)
        def revoke_all(response: Response, _=Depends(operator)):
            return access.revoke_all(response)

        @app.get('/auth/options',include_in_schema=False)
        def options():
            return {'authenticator':access.factor is not None}

        @app.get('/auth/me',include_in_schema=False)
        def identity(_=Depends(operator)):
            return {'username':access.name}

        @app.get('/login.js',include_in_schema=False)
        def login_script():
            return FileResponse(STATIC/'login.js',media_type='text/javascript')

    if public_status:
        @app.post('/trial')
        def trial(item: Submission):
            if not trial_slots.acquire(blocking=False):
                raise HTTPException(429,'Both test slots are busy. Try again in a few seconds.')
            try:
                try:
                    used, ttl = cache.eval(BUDGET,1,'relay:public:trials')
                except Exception:
                    raise HTTPException(503,'Live runs temporarily unavailable.') from None
                if used>12:
                    raise HTTPException(429,f'Try again in {max(1,ttl)} seconds.')
                try:
                    return experiment(item.mode,item.amount)
                except TimeoutError:
                    raise HTTPException(504,'The test timed out.') from None
            finally:
                trial_slots.release()

        @app.get('/', include_in_schema=False)
        def overview():
            return FileResponse(STATIC/'status.html')

        @app.get('/status.json', include_in_schema=False)
        def status():
            return checks()

        @app.get('/example.json', include_in_schema=False)
        def example(mode: Literal['lost','healthy','flaky','offline','rejected']='lost'):
            if mode != 'lost':
                saved = app.state.samples.get(mode)
                if saved is None:
                    return JSONResponse({'state':'capturing'}, status_code=202)
                return saved
            row = store.snapshot(app.state.example)
            if not row:
                raise HTTPException(503,'Example unavailable')
            # Only this server-selected diagnostic is visible. No IDs or payloads.
            return public_trace(row)

        @app.get('/status.css', include_in_schema=False)
        def status_css():
            return FileResponse(STATIC/'style.css')

        @app.get('/status.js', include_in_schema=False)
        def status_js():
            return FileResponse(STATIC/'status.js',media_type='text/javascript')

    if access:
        @app.get('/console',include_in_schema=False)
        def workspace(request: Request):
            page = 'index.html' if access.authenticated(request) else 'login.html'
            return FileResponse(STATIC/page)
    else:
        @app.get('/console' if public_status else '/', include_in_schema=False)
        def index(_=Depends(operator)):
            return FileResponse(STATIC/'index.html')

    @app.get('/app.js', include_in_schema=False)
    def javascript(_=Depends(operator)):
        return FileResponse(STATIC/'app.js', media_type='text/javascript')

    @app.get('/style.css', include_in_schema=False)
    def stylesheet(_=Depends(operator)):
        return FileResponse(STATIC/'style.css')

    @app.post('/api/events',status_code=201,responses={200:{'description':'Existing event'}})
    def submit(item: Submission, response: Response,
               idempotency_key: Annotated[str, Header(pattern=r'^[a-zA-Z0-9_-]{1,80}$')],
               _=Depends(write_access)):
        uid, fresh = store.submit(idempotency_key,item.mode,item.amount)
        if not fresh:
            response.status_code = 200
        return {'id':uid,'fresh':fresh}

    @app.get('/api/events')
    def events(state: Literal['dead'] | None = None, _=Depends(operator)):
        return store.snapshot(dead_only=state=='dead')

    @app.get('/api/events/{uid}')
    def event(uid: str, _=Depends(operator)):
        row = store.snapshot(uid)
        if not row:
            raise HTTPException(404,'Event not found')
        return row

    @app.post('/api/events/{uid}/replay',status_code=202)
    def replay(uid: str, _=Depends(write_access)):
        store.replay(uid)
        return {'queued':True}

    @app.get('/metrics',response_class=PlainTextResponse)
    def metrics(_=Depends(operator)):
        values = store.metrics()
        states = values.pop('states')
        lines = ['# TYPE relay_events gauge']
        for state in ('queued','retry','sending','delivered','dead'):
            lines.append(f'relay_events{{state="{state}"}} {states.get(state,0)}')
        for name, value in values.items():
            lines.extend([f'# TYPE relay_{name} gauge', f'relay_{name} {value}'])
        report = queue.report(app.state.backups)
        for state in ('queued','sending','retry','dead','delivered'):
            lines.append(f'relay_workspace_jobs{{state="{state}"}} {report["jobs"].get(state,0)}')
        lines.append(f'relay_workspace_overdue_seconds {report["overdue_seconds"]}')
        lines.append(f'relay_backup_verified {int(report["backup"]=="verified")}')
        lines.append(f'relay_backup_timestamp_seconds {report["backup_at"] or 0}')
        return '\n'.join(lines)+'\n'

    install(app,queue,operator,cache,BUDGET)
    from . import billing
    billing.install(app,cache,operator,write_access)
    return app


def factory():
    from redis import Redis
    from .transfer import select_store
    cache = Redis.from_url(os.environ['REDIS_URL'], socket_timeout=2, socket_connect_timeout=2)
    verifier = os.getenv('RELAY_VERIFIER')
    seed = os.getenv('RELAY_TOTP_SECRET')
    if seed is not None and not verifier:
        raise ValueError('Authenticator requires operator sessions')
    access = Access(os.environ['OPERATOR_NAME'],verifier,seed,cache) if verifier else None
    return create_app(select_store(os.environ),cache,os.environ['OPERATOR_PASSWORD'],
                      public_status=os.getenv('PUBLIC_STATUS') == '1',access=access)
