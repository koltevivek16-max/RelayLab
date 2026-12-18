#!/usr/bin/env bash
# Restore into a separate, empty database on the disposable CI cluster.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${COMPOSE_PROJECT_NAME:-}" == relayci ]]
backup=$(mktemp)
trap 'rm -f "$backup"' EXIT
docker compose exec -T db pg_dump -U relay -Fc relay > "$backup"
docker compose exec -T db createdb -U relay restore_check
docker compose exec -T db pg_restore --exit-on-error --no-owner -U relay -d restore_check < "$backup"
query="SELECT count(*), count(DISTINCT event), (SELECT count(*) FROM events), (SELECT count(*) FROM history) FROM orders"
original=$(docker compose exec -T db psql -U relay -d relay -Atc "$query")
restored=$(docker compose exec -T db psql -U relay -d restore_check -Atc "$query")
[[ "$restored" == "$original" && "$restored" == "62|62|62|"* ]]
test "$(docker compose exec -T db psql -U relay -d restore_check -Atc "SELECT count(*) FROM jobs JOIN usage_month USING(team) WHERE used=1")" = 1
echo "Restore verified. Orders, unique IDs, events and history rows: $restored"
docker compose exec -T db createdb -U relay migration_check
docker compose exec -T app python - <<'PY'
import os, sqlite3
from relay.transfer import migrate, TABLES, fingerprint
from relay.transfer import secure
from psycopg.conninfo import conninfo_to_dict
import ssl
config=conninfo_to_dict(secure("postgresql://example.org/db?sslmode=require"))
assert config["sslmode"]=="verify-full" and ssl.create_default_context(cafile=config["sslrootcert"]).get_ca_certs()
from relay.postgres import PostgresStore
from relay.backups import prepare
from relay.dispatch import Queue
from cryptography.fernet import InvalidToken
source=PostgresStore(os.environ['DATABASE_URL'])
target=PostgresStore(os.environ['DATABASE_URL'].rsplit('/',1)[0]+'/migration_check')
master=os.environ['OPERATOR_PASSWORD']
Queue(target,master)
prepare(target)
with source.transaction() as db:
    db.execute("UPDATE jobs SET state='dead' WHERE state='retry'")
try:
    migrate(source,target,'different-encryption-root')
    raise AssertionError('Expected encryption mismatch')
except InvalidToken:
    pass
with source.transaction() as db:
    assert db.execute('SELECT 1 FROM relay_snapshots').fetchone()
migrate(source,target,master)
migrate(source,target,master)
with source.pool.connection() as src, target.pool.connection() as dst:
    for table in TABLES:
        assert fingerprint(src,table)==fingerprint(dst,table),table
    assert dst.execute("SELECT count(*) AS n FROM members WHERE active=1").fetchone()['n']==1
try:
    with source.transaction():
        raise AssertionError('Source still accepts writes')
except sqlite3.OperationalError:
    pass
target.submit('after-cutover','healthy',1)
source.pool.close()
target.pool.close()
print('PASS: full data transfer, key mismatch, restart, old writer fencing and history sequence')
PY
