"""Single-operator authentication for the hosted console."""
import hashlib
import secrets
import threading
import time
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

COOKIE = '__Host-relay'
LIFETIME = 3600


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=131072, r=8, p=1,
                          maxmem=192*1024*1024, dklen=32)


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: SecretStr


class Access:
    """Only opaque tokens enter cookies. Sessions expire on restart or sign-out."""
    def __init__(self, name, verifier):
        self.name = name
        self.salt, self.digest = map(bytes.fromhex, verifier.split('.'))
        if len(self.salt)!=16 or len(self.digest)!=32 or not name:
            raise ValueError('Invalid operator configuration')
        self.lock = threading.Lock()
        self.login_slot = threading.BoundedSemaphore(1)
        self.sessions = {}
        self.failures = []

    def authenticated(self, request):
        token = request.cookies.get(COOKIE,'')
        with self.lock:
            return self.sessions.get(hashlib.sha256(token.encode()).digest(),0) > time.monotonic()

    def sign_in(self, data: Login, response: Response):
        if not self.login_slot.acquire(blocking=False):
            raise HTTPException(429,'Sign-in busy. Try again shortly.',headers={'Retry-After':'3'})
        try:
            now = time.monotonic()
            self.failures = [stamp for stamp in self.failures if now-stamp<60]
            if len(self.failures)>=8:
                raise HTTPException(429,'Wait a minute before trying again.',headers={'Retry-After':'60'})
            match = secrets.compare_digest(derive(data.password.get_secret_value(),self.salt),self.digest)
            if not (secrets.compare_digest(data.username.encode(),self.name.encode()) and match):
                self.failures.append(now)
                raise HTTPException(401,'Incorrect username or password.')
            self.failures.clear()
            token = secrets.token_hex(32)
            with self.lock:
                self.sessions = {k:v for k,v in self.sessions.items() if v>now}
                if len(self.sessions)>=10:
                    del self.sessions[min(self.sessions,key=self.sessions.get)]
                self.sessions[hashlib.sha256(token.encode()).digest()] = now+LIFETIME
            response.set_cookie(COOKIE,token,max_age=LIFETIME,httponly=True,secure=True,
                                samesite='strict',path='/')
            return {'username':self.name}
        finally:
            self.login_slot.release()

    def logout(self, request: Request, response: Response):
        token = request.cookies.get(COOKIE,'')
        with self.lock:
            self.sessions.pop(hashlib.sha256(token.encode()).digest(),None)
        response.delete_cookie(COOKIE,path='/',secure=True,httponly=True,samesite='strict')
        return {'signed_out':True}
