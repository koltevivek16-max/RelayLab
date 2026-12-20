"""Public status only. No credentials or workspace data."""
import http.client
import json
import time


def get(path):
    connection = http.client.HTTPSConnection('relaylab.onrender.com', timeout=25)
    try:
        connection.request('GET',path,headers={'Accept':'application/json'})
        response = connection.getresponse()
        if response.status!=200:
            raise ValueError('Unexpected status')
        return json.loads(response.read(4096))
    finally:
        connection.close()


def check():
    if get('/ready').get('status')!='ready':
        return False
    status=get('/release-check')
    return all((status.get('state')=='delivered',bool(status.get('received')),
                status.get('backup')=='verified',status.get('separate_backup') is True,
                status.get('migration_complete') is True))


if __name__=='__main__':
    for delay in (0,15,30,45):
        time.sleep(delay)
        try:
            if check():
                print('Service ready. Signed release receipt, verified separate backup and migration present.')
                break
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass
    else:
        raise SystemExit('Availability or recovery check failed. Review the service and backup panel.')
