"""PostgreSQL transaction boundary for the shared delivery state machine."""
import sqlite3
import time
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from .store import Store


class Session:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, statement, args=()):
        # All shared statements use positional parameters, never string interpolation.
        if not args:
            return self.conn.execute(statement)
        return self.conn.execute(statement.replace('?', '%s'), args)


class PostgresStore(Store):
    claim_lock = ' FOR UPDATE SKIP LOCKED'
    amount_sql = "(body::jsonb->>'amount')::integer"
    recorded_sql = "(EXISTS(SELECT 1 FROM orders WHERE event=events.id))::integer"

    def __init__(self, dsn, clock=time.time, backup_only=False):
        self.clock = clock
        self.backup_only = backup_only
        self.pool = ConnectionPool(dsn, min_size=0 if backup_only else 2,
                                   max_size=2 if backup_only else 12, timeout=16,
                                   max_idle=60 if backup_only else 600,
                                   check=ConnectionPool.check_connection if backup_only else None,
                                   kwargs={'row_factory': dict_row, 'connect_timeout': 12,
                                           'options': '-c statement_timeout=4500'}, open=False)
        self.pool.open(wait=True, timeout=20)
        if backup_only:
            return
        try:
            with self.pool.connection() as conn:
                conn.execute('SELECT pg_advisory_xact_lock(719684)')
                conn.execute('CREATE TABLE IF NOT EXISTS relay_gate(id integer PRIMARY KEY, frozen integer NOT NULL)')
                conn.execute('INSERT INTO relay_gate VALUES(1,0) ON CONFLICT DO NOTHING')
                conn.execute('CREATE TABLE IF NOT EXISTS migrations(version integer PRIMARY KEY)')
                if not conn.execute('SELECT 1 FROM migrations WHERE version=1').fetchone():
                    conn.execute("""
                        CREATE TABLE events(
                            id text PRIMARY KEY, idem text UNIQUE NOT NULL, body text NOT NULL,
                            mode text NOT NULL, state text NOT NULL, created double precision NOT NULL,
                            due double precision NOT NULL, attempts integer NOT NULL DEFAULT 0,
                            cycle integer NOT NULL DEFAULT 0, token text);
                        CREATE INDEX schedule ON events(due,created)
                            WHERE state IN ('queued','retry','sending');
                        CREATE INDEX recent ON events(created DESC);
                        CREATE TABLE history(
                            seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                            event text REFERENCES events(id), at double precision, action text);
                        CREATE INDEX trace ON history(event,seq);
                        CREATE TABLE orders(event text PRIMARY KEY REFERENCES events(id),
                            body text NOT NULL, received double precision);
                        INSERT INTO migrations VALUES(1);
                    """)
        except Exception:
            self.pool.close()
            raise

    @contextmanager
    def transaction(self, write=True):
        try:
            with self.pool.connection() as conn:
                if not write:
                    conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                elif not self.backup_only:
                    if conn.execute('SELECT frozen FROM relay_gate WHERE id=1 FOR SHARE').fetchone()['frozen']:
                        raise sqlite3.OperationalError('Migration in progress')
                yield Session(conn)
        except (psycopg.Error, PoolTimeout) as exc:
            raise sqlite3.OperationalError('PostgreSQL unavailable') from exc
