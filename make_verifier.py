"""Run privately in a trusted local terminal. Never commit the output."""
import getpass
import secrets
from relay.access import derive

if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--authenticator']:
        import base64
        import time
        from cryptography.hazmat.primitives.twofactor.totp import TOTP
        from cryptography.hazmat.primitives.hashes import SHA1
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise SystemExit('Use a private interactive terminal')
        key=secrets.token_bytes(20)
        print('Enter this private setup key into your authenticator (time-based, SHA1, 6 digits, 30 seconds).')
        print(base64.b32encode(key).decode())
        code=getpass.getpass('Confirm the current six-digit code: ')
        if not secrets.compare_digest(TOTP(key,6,SHA1(),30).generate(int(time.time())),code.encode()):
            raise SystemExit('Verification failed. Discard the setup key.')
        print('Confirmed. Store that key securely and set RELAY_TOTP_SECRET on the service.')
        raise SystemExit()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit('Run in a private interactive terminal.')
    password=getpass.getpass('New operator password: ')
    if password!=getpass.getpass('Repeat new password: '):
        raise SystemExit('Passwords did not match. No change made.')
    if len(password)>256:
        raise SystemExit('Use at most 256 characters.')
    if len(password)<15:
        raise SystemExit('Use at least 15 characters.')
    salt=secrets.token_bytes(16)
    print(salt.hex()+'.'+derive(password,salt).hex())
