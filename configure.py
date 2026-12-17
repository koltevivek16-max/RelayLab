"""Generate local credentials once, without printing them or replacing existing ones."""
import os
import secrets

if __name__ == '__main__':
    try:
        fd = os.open('.env', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise SystemExit('Existing .env preserved. Use its OPERATOR_PASSWORD.')
    with os.fdopen(fd, 'w') as out:
        for key in ('DB_PASSWORD', 'OPERATOR_PASSWORD'):
            print(f'{key}={secrets.token_hex(24)}',file=out)
    print('Created .env. Sign in as operator with OPERATOR_PASSWORD from that file.')
