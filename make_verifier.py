"""Run privately in a trusted local terminal. Never commit the output."""
import getpass
import secrets
from relay.access import derive

if __name__=='__main__':
    password=getpass.getpass('New operator password: ')
    if len(password)<15:
        raise SystemExit('Use at least 15 characters.')
    salt=secrets.token_bytes(16)
    print(salt.hex()+'.'+derive(password,salt).hex())
