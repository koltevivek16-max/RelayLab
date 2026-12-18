"""Authenticated, bounded-memory workspace snapshots. Restore offline only."""
import hashlib
import json
import os
import time
from .dispatch import uid, encode

TABLES = {
    'teams': 'id name target alert secret quota paused',
    'members': 'id team label role digest expires active',
    'jobs': 'id team idem fingerprint body kind created due state tries cycle lease trace',
    'usage_month': 'team period used',
    'receipts': 'id team received body',
}


def snapshot(queue):
    # One consistent transaction. A missing or reordered frame invalidates the archive.
    tag = uid()
    checksum = hashlib.sha256()
    with queue.store.transaction(False) as db:
        header = queue.seal(encode(['relay-v1',tag,time.time()])).encode()
        checksum.update(header)
        yield header+b'\n'
        for table, names in TABLES.items():
            fields = names.split()
            key = 'id' if table=='teams' else 'team'
            # Bound the buffered result on both psycopg and sqlite.
            order = 'team,period' if table=='usage_month' else 'id'
            offset = 0
            while True:
                rows = db.execute(f"SELECT {','.join(fields)} FROM {table} WHERE {key}!='system-release' "
                                  f"ORDER BY {order} LIMIT 128 OFFSET ?",(offset,)).fetchall()
                if not rows:
                    break
                frame = queue.seal(encode([tag,table,[[row[k] for k in fields] for row in rows]])).encode()
                checksum.update(frame)
                yield frame+b'\n'
                offset += len(rows)
                if len(rows)<128:
                    break
        yield queue.seal(encode([tag,'end',checksum.hexdigest()])).encode()+b'\n'


def restore(queue, stream, verify_only=False):
    header = stream.readline().strip()
    version,tag,created = json.loads(queue.read(header.decode()))
    if version!='relay-v1':
        raise ValueError('Unknown archive')
    checksum = hashlib.sha256(header)
    count = 0
    with queue.store.transaction() as db:
        if not verify_only and db.execute('SELECT 1 FROM teams LIMIT 1').fetchone():
            raise ValueError('Restore requires an empty workspace database')
        for line in stream:
            data = line.strip()
            frame,table,rows = json.loads(queue.read(data.decode()))
            if frame!=tag:
                raise ValueError('Mixed archives')
            if table=='end':
                if rows!=checksum.hexdigest() or stream.read(1):
                    raise ValueError('Archive integrity failure')
                return {'created':created,'rows':count}
            checksum.update(data)
            fields = TABLES[table].split()
            for values in rows:
                item = dict(zip(fields,values,strict=True))
                # Prevent duplicate sends and reinstatement of since-revoked credentials.
                if table=='teams':
                    item['paused'] = 1
                if table=='members':
                    item['active'] = 0
                if table=='jobs' and item['state']=='sending':
                    item.update(state='dead',lease=None)
                if not verify_only:
                    marks = ','.join('?' for _ in fields)
                    db.execute(f"INSERT INTO {table}({','.join(fields)}) VALUES({marks})",tuple(item.values()))
                count += 1
        raise ValueError("Missing archive footer")


if __name__=='__main__':
    import argparse
    import getpass
    from .dispatch import Queue
    from .store import Store
    import tempfile
    parser = argparse.ArgumentParser(description='Verify a snapshot or restore to an empty PostgreSQL database')
    parser.add_argument('archive')
    parser.add_argument('--restore',action='store_true')
    args = parser.parse_args()
    master = os.getenv('RELAY_DATA_KEY') or getpass.getpass('Original encryption root: ')
    with tempfile.TemporaryDirectory() as tmp, open(args.archive,'rb') as source:
        if args.restore:
            from .postgres import PostgresStore
            store = PostgresStore(os.environ['DATABASE_URL'])
        else:
            store = Store(os.path.join(tmp,'check.sqlite'))
        try:
            print(restore(Queue(store,master),source,verify_only=not args.restore))
        finally:
            if hasattr(store,'pool'):
                store.pool.close()
