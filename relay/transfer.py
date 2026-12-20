"""One-time verified PostgreSQL cutover. Only enabled by explicit server configuration."""
import certifi
import hashlib
import json
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from .dispatch import Queue
from .backups import prepare
from .postgres import PostgresStore

TABLES = ('events','history','orders','teams','members','jobs','usage_month','receipts','relay_snapshots')


def secure(url):
    # Direct endpoints only. Validate the server certificate and hostname.
    config = conninfo_to_dict(url)
    if not config.get('host') or config['host'].startswith('/') or '-pooler.' in config['host']:
        raise ValueError('Use a direct TLS database endpoint')
    return make_conninfo(url,sslmode='verify-full',sslrootcert=certifi.where())


def fingerprint(conn,table):
    check = hashlib.sha256()
    with conn.cursor(name='verify_rows') as cur:
        cur.execute(f'SELECT * FROM {table} ORDER BY 1,2')
        for row in cur:
            if table=='relay_snapshots':
                row['archive'] = hashlib.sha256(row['archive']).hexdigest()
            check.update(json.dumps(row,sort_keys=True,allow_nan=False).encode()+b'\n')
    return check.digest()


def migrate(source,target,master):
    # Both schemas have been prepared, but no workers run on the target yet.
    with target.pool.connection() as dst:
        dst.execute("SET LOCAL statement_timeout='60s'")
        dst.execute("SELECT pg_advisory_xact_lock(729502)")
        dst.execute('CREATE TABLE IF NOT EXISTS relay_cutover(id integer PRIMARY KEY)')
        if dst.execute('SELECT 1 FROM relay_cutover WHERE id=1').fetchone():
            return
        for table in TABLES:
            if dst.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
                raise ValueError('Destination already contains data')
        with source.pool.connection() as src:
            src.execute("SET LOCAL statement_timeout='60s'")
            src.execute('SELECT frozen FROM relay_gate WHERE id=1 FOR UPDATE')
            if src.execute("""SELECT 1 FROM jobs WHERE state='sending' UNION ALL
                              SELECT 1 FROM events WHERE state='sending' LIMIT 1""").fetchone():
                raise ValueError('Allow in-flight deliveries to finish before cutover')
            # Ensure the target process has the correct encryption root.
            from cryptography.fernet import Fernet
            import base64
            import hmac
            cipher = Fernet(base64.urlsafe_b64encode(hmac.digest(master.encode(),b'relaylab/workspaces/v1','sha256')))
            for row in src.execute('SELECT secret FROM teams'):
                cipher.decrypt(row['secret'].encode())
            for table in TABLES:
                with src.cursor().copy(f'COPY {table} TO STDOUT') as reader:
                    with dst.cursor().copy(f'COPY {table} FROM STDIN') as writer:
                        for block in reader:
                            writer.write(block)
                if fingerprint(src,table)!=fingerprint(dst,table):
                    raise ValueError('Table verification failed')
            dst.execute("""SELECT setval(pg_get_serial_sequence('history','seq'),
                        COALESCE(MAX(seq),1),COUNT(*)>0) FROM history""")
            dst.execute('INSERT INTO relay_cutover VALUES(1)')
            # Source commits first. A target commit failure requires a retry with
            # the same source and destination. Never admit writes on both sides.
            src.execute('UPDATE relay_gate SET frozen=1 WHERE id=1')


def select_store(env):
    url = env.get('RELAY_PRIMARY_URL')
    if not url:
        source = env['DATABASE_URL']
        if env.get('RENDER_EXTERNAL_HOSTNAME'):
            source = secure(source)
        return PostgresStore(source)
    master = env.get('RELAY_DATA_KEY') or env['OPERATOR_PASSWORD']
    target = PostgresStore(secure(url))
    try:
        # Never return a marked target with an unrelated encryption root.
        queue = Queue(target,master)
        prepare(target)
        with target.pool.connection() as db:
            if db.execute("SELECT to_regclass('relay_cutover') AS name").fetchone()['name']:
                if db.execute('SELECT 1 FROM relay_cutover WHERE id=1').fetchone():
                    for row in db.execute('SELECT secret FROM teams'):
                        queue.read(row['secret'])
                    target.cutover_verified = True
                    return target
        if env.get('RELAY_COPY_ONCE')!='1':
            raise ValueError('Fresh migration requires explicit approval')
        source = PostgresStore(env['DATABASE_URL'])
        try:
            migrate(source,target,master)
            target.cutover_verified = True
        finally:
            source.pool.close()
        return target
    except Exception:
        target.pool.close()
        raise
