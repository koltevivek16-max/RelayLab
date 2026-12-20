"""Local-only webhook laboratory. Run with python -m relay."""
import hashlib
import hmac
import http.client
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .store import Conflict, Store

STATIC = Path(__file__).parent / 'static'
FILES = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
         '/style.css': ('style.css', 'text/css')}


def sign(secret, stamp, fault, body):
    data = f'{stamp}.{fault}.'.encode() + body
    return hmac.new(secret, data, hashlib.sha256).hexdigest()


def deliver(address, secret, job):
    fault = 'healthy' if job['cycle'] else job['mode']
    if (fault == 'lost' and job['attempts'] > 1) or (fault == 'flaky' and job['attempts'] > 2):
        fault = 'healthy'
    conn = http.client.HTTPConnection(*address, timeout=2)
    body = job['body'].encode()
    stamp = str(int(time.time()))
    try:
        conn.request('POST', '/shop', body, {
            'X-Time': stamp, 'X-Fault': fault,
            'X-Signature': sign(secret, stamp, fault, body)})
        return conn.getresponse().status
    except (OSError, http.client.HTTPException):
        return 0
    finally:
        conn.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, status, data, mime='application/json'):
        payload = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(payload)

    def handle_request(self):
        port = self.server.server_port
        hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if self.headers.get('Host') not in hosts or self.headers.get('Origin') not in (
                None, *['http://' + host for host in hosts]):
            return self.reply(403, {'error': 'Local clients only'})
        try:
            self.route()
        except Conflict as exc:
            self.reply(409, {'error': str(exc)})
        except (ValueError, KeyError, RecursionError):
            self.reply(400, {'error': 'Invalid request'})
        except sqlite3.Error:
            logging.exception('Database error')
            self.reply(503, {'error': 'Storage unavailable'})

    do_GET = do_POST = handle_request

    def route(self):
        store = self.server.store
        path = self.path
        if self.command == 'GET':
            if path in FILES:
                name, mime = FILES[path]
                return self.reply(200, (STATIC / name).read_bytes(), mime)
            if path == '/health':
                with store.transaction(False) as db:
                    db.execute('SELECT 1')
                return self.reply(200, {'status': 'ok'})
            if path in ('/api/events','/api/events?state=dead'):
                return self.reply(200, store.snapshot(dead_only=path.endswith('=dead')))
            if re.fullmatch('/api/events/[a-f0-9]{32}', path):
                event = store.snapshot(path.split('/')[-1])
                if event:
                    return self.reply(200, event)
        else:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 <= length <= 4096 or self.headers.get('Transfer-Encoding'):
                return self.reply(413, {'error': 'Invalid body size'})
            body = self.rfile.read(length)
            if path == '/shop':
                return self.shop(body)
            if self.headers.get_content_type() != 'application/json':
                return self.reply(415, {'error': 'Use application/json'})
            if path == '/api/events':
                key = self.headers.get('Idempotency-Key', '')
                data = json.loads(body)
                if not re.fullmatch('[a-zA-Z0-9_-]{1,80}', key) or not isinstance(data, dict) or set(data) != {'amount','mode'}:
                    raise ValueError()
                uid, fresh = store.submit(key, data['mode'], data['amount'])
                return self.reply(201 if fresh else 200, {'id': uid, 'fresh': fresh})
            if re.fullmatch('/api/events/[a-f0-9]{32}/replay', path):
                store.replay(path.split('/')[3])
                return self.reply(202, {'queued': True})
        self.reply(404, {'error': 'Unknown route'})

    def shop(self, body):
        stamp = self.headers.get('X-Time', '')
        fault = self.headers.get('X-Fault', '')
        signature = self.headers.get('X-Signature','')
        expected = sign(self.server.secret, stamp, fault, body)
        if (not re.fullmatch('[0-9]{1,12}', stamp) or abs(int(stamp)-time.time()) > 60
                or not signature.isascii() or not hmac.compare_digest(signature, expected)):
            return self.reply(401, {'error': 'Signature rejected'})
        if fault == 'rejected':
            return self.reply(422, {'error': 'Order rejected'})
        if fault in ('offline','flaky'):
            return self.reply(503, {'error': 'Shop offline'})
        fresh = self.server.store.receive(body.decode())
        if fault == 'lost':
            self.close_connection = True  # commit succeeded, then socket closes without a response
            return
        self.reply(200, {'created': fresh})


class Lab(ThreadingHTTPServer):
    def __init__(self, path=None, port=0, *, store=None):
        self.store = store if store is not None else Store(path)
        self.secret = secrets.token_bytes(32)
        self.stop = threading.Event()
        self.workers = []
        super().__init__(('127.0.0.1', port), Handler)

    def work(self):
        delay = .15
        while not self.stop.is_set():
            try:
                job = self.store.claim()
                if job:
                    delay = .15
                    status = deliver(self.server_address, self.secret, job)
                    self.store.finish(job, status)
                else:
                    self.stop.wait(delay)
                    if self.store.claim_lock:
                        delay = min(2,delay*1.6)
            except sqlite3.Error:
                logging.exception('Worker storage error')
                self.stop.wait(1)

    def start_workers(self, count=2):
        for _ in range(count):
            thread = threading.Thread(target=self.work, daemon=True)
            thread.start()
            self.workers.append(thread)

    def server_close(self):
        self.stop.set()
        for thread in self.workers:
            thread.join(timeout=3)
        super().server_close()
