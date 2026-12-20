"""Bounded public checks. No credentials, private pages or workspace writes."""
import http.client
import json
import time


def get(path):
    connection = http.client.HTTPSConnection('relaylab.onrender.com', timeout=15)
    try:
        connection.request('GET',path,headers={'Accept':'application/json'})
        response=connection.getresponse()
        if (response.status!=200 or response.getheader('Content-Type','').split(';')[0]!='application/json'
                or response.getheader('X-Content-Type-Options')!='nosniff'
                or response.getheader('X-Frame-Options')!='DENY'
                or 'no-store' not in response.getheader('Cache-Control','')):
            raise ValueError('Unexpected status or response headers')
        data=json.loads(response.read(4096))
        if not isinstance(data,dict):
            raise ValueError('Unexpected status document')
        return data
    finally:
        connection.close()


def report():
    if get('/ready').get('status')!='ready':
        return ['readiness']
    status=get('/release-check')
    checks={
        'delivery receipt':status.get('state')=='delivered' and bool(status.get('received')),
        'backup verification':status.get('backup')=='verified',
        'separate backup':status.get('separate_backup') is True,
        'migration':status.get('migration_complete') is True,
    }
    return [label for label,ok in checks.items() if not ok]


def check():
    return not report()


def monitor():
    for attempt,delay in enumerate((0,10,25,40),1):
        time.sleep(delay)
        start=time.monotonic()
        try:
            failures=report()
        except (OSError,ValueError,AttributeError,http.client.HTTPException):
            failures=['connection, response format or browser protections']
        elapsed=time.monotonic()-start
        if not failures:
            print(f'Attempt {attempt} passed in {elapsed:.1f}s. Ready, receipt confirmed, separate backup verified and migration complete.')
            return True
        print(f'Attempt {attempt} after {elapsed:.1f}s. Check '+', '.join(failures))
    return False


if __name__=='__main__' and not monitor():
    raise SystemExit('Availability or recovery check failed. Review the service and backup panel.')
