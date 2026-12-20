# RelayLab private pilot

## First connection

1. Sign in at /console and open Manage teams. Use /workspaces directly with local Docker Compose and the configured operator credentials.
2. Create a workspace with an approved HTTPS URL. On the hosted service, leave it blank to use the built-in signed inbox. An optional second URL receives failure notifications. Never paste credentials into the URL. Verify permission with the endpoint owner first.
3. Redeem the owner invitation in Accept invitation within 24 hours. Save your personal key in a password manager. The Lock button forgets it on this device. Operator Reset access revokes all workspace credentials except the webhook signing key. Create a new route if the signing key leaks. Pause the old workspace first. In-flight deliveries may still finish.
4. Invite viewers for logs, editors for submission and replay, or issue a publish-only API key to a backend. Only the owner can reveal the receiver signing key. Keep it separate from bearer keys. Revoke unused access.
5. Run the sample on /workspaces from your backend. Change the reference for each distinct business event. A 202 acknowledges queueing. Check the delivery log for actual outcomes.

## Example producer

Set RELAY_KEY privately in the environment. This sends your current Git commit as JSON to your approved route. Only run in a repository you intend to identify by commit.

```sh
revision=$(git rev-parse HEAD) || exit 1
curl --fail-with-body https://relaylab.onrender.com/v1/events \
  -H "Authorization: Bearer $RELAY_KEY" \
  -H "Idempotency-Key: deploy-$revision" \
  -H 'Content-Type: application/json' \
  -d "{\"type\":\"deployment.completed\",\"revision\":\"$revision\"}"
```

Send a nonempty JSON object, up to 4096 bytes including canonical encoding. Reusing a key for another payload returns 409. Duplicate submissions consume one quota unit during the retention window. Usage resets by UTC calendar month. A team shares 180 API requests per minute. The dashboard returns metadata for the last 100 jobs. The server purges terminal records older than seven days hourly. Maintain your own durable ledger.

## Verify deliveries

Compute the signature on exact bytes before parsing. Reject stale signatures, persist Relay-Id with a unique constraint in the same transaction as your side effect, and return 2xx for already completed IDs. Delivery is at least once. Failure alerts use the same signature format and carry an event ID, workspace ID and HTTP status without payload contents.

```python
import hashlib, hmac, time

def valid(headers, raw, signing_key):
    stamp, event = headers['Relay-Timestamp'], headers['Relay-Id']
    if len(stamp)!=10 or not stamp.isascii() or not stamp.isdigit() or abs(time.time()-int(stamp))>300:
        return False
    signed = f'{stamp}.{event}.'.encode()+raw
    expected = hmac.new(signing_key.encode(),signed,hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected,headers['Relay-Signature'])
```

Use a public IPv4 HTTPS endpoint on port 443. Redirects are never followed. The worker retries transport failures, 408, 425, 429 and server errors after approximately 5, 30 and 120 seconds. Replay creates another delivery cycle under the same event ID, up to 12 attempts. A dead event queues a separate alert if configured. Inspect dead alerts manually.

## Recovery and operations

Use a dedicated persistent random RELAY_DATA_KEY before first use on a new installation. Otherwise the original generated OPERATOR_PASSWORD seeds encryption. Preserve the exact key independently of PostgreSQL. Never change it without migrating ciphertext. The hosted login verifier is separate. Encrypt backups, restrict access and test restores. From a trusted machine with database access use a protected PostgreSQL service file and environment, never secrets in shell history.

```sh
umask 077
PGSERVICE=relay_source pg_dump -Fc -f relay.dump
PGSERVICE=relay_empty_restore pg_restore --exit-on-error --no-owner -d "service=relay_empty_restore" relay.dump
PGSERVICE=relay_empty_restore psql -c 'SELECT state,count(*) FROM jobs GROUP BY state'
```

Restore into an isolated empty database with worker egress disabled. Reconcile receipts with customers before starting workers. CI exercises a disposable database restore. Hosted automatic backups, high availability and disaster recovery are not provisioned. Check /ready for dependency health and /release-check for the most recent deployment canary. A successful canary proves a signed self-delivery, not an external customer's integration. Free instances sleep. Use only non-sensitive events. No availability guarantee.

## Revenue experiments

Start with three design partners using their own staging routes. Measure unique events, failed deliveries recovered and time saved debugging. Ask whether they would pay for monitoring and support. A proposed free tier includes 500 events per month. Test interest in a 5,000-event tier at ₹499/month and a 10,000-event tier at ₹999/month. These are hypotheses. No payment processor, subscription collection or charges are enabled. Do not sell service commitments until backups, uptime monitoring, external receiver testing, capacity, support, privacy terms and billing are in place.

## Workspace backups

Sign in as operator, choose **Manage teams**, then **Download encrypted backup** before connecting with a personal key. This is a manual snapshot of all company workspaces, member records, usage, retained jobs, and receipts. It excludes the lab, system check, Redis state, environment settings, and operator sessions. It cannot recover expired records or later changes. The operator endpoint permits two downloads per minute. Keep two private copies and verify them regularly.

Keep the original RELAY_DATA_KEY separately in a password manager. If unset, the required key is the original generated OPERATOR_PASSWORD in the server environment, distinct from the sign-in password. Never send these values over chat or commit them. Losing this key makes recovery impossible. No automatic off-site copies are created.

From a trusted checkout with requirements installed, use the following command to authenticate the archive locally. It prompts for the original encryption root if RELAY_DATA_KEY is absent.

```sh
python -m relay.archive path/to/snapshot.rlbackup
```

For disaster recovery, stop workers and set DATABASE_URL privately to a **new, empty** PostgreSQL instance. Use the same encryption root in the CLI and the restored service. Keep the original service stopped during cutover.

```sh
python -m relay.archive path/to/snapshot.rlbackup --restore
```

The command rejects populated workspace databases, modified files and missing archive trailers. Restored teams start paused with all memberships disabled. In-flight deliveries are marked dead for review. Inspect destinations, reconcile pending jobs against receiver records and check the signing keys before resuming. If the hostname changes, built-in inbox addresses still refer to the original deployment. Do not resume them until the route is migrated. Use operator **Reset access** to issue new invitations. Rotate publishing keys. Reconcile data created after the snapshot separately.

## Delivery operations

Filter Recent deliveries by failed or awaiting retry to find up to 100 matching records. The earliest retry time includes any valid receiver Retry-After interval or HTTP date, capped at 24 hours. A sleeping service or busy worker can cause later delivery. Long-term storage, monitoring, and a scheduled independent backup target remain necessary for commercial use.

## Automatic snapshots and PostgreSQL migration

The running application saves one encrypted workspace snapshot per UTC day, catches up on waking, and retains the latest seven successful days. It runs at startup and at UTC midnight while awake, and retries failures after five minutes. With a separate destination it also keeps a local copy. It authenticates and reads back each new copy. On startup and after the daily run it restores the latest configured destination archive into isolated in-memory SQLite, with no workers or network delivery. It checks foreign keys, encrypted fields, payload fingerprints, disabled access and paused delivery. The release check reports verified only for the current UTC day. A failed rehearsal leaves the existing archive in place. This check covers the workspace archive. A separate PostgreSQL recovery exercise is still needed. Limit 16 MiB per archive. If the limit is reached, existing backups remain available. The operator can download dated files from Manage teams. These are workspace archives with the recovery safeguards above, not full database dumps.

Without RELAY_BACKUP_URL the archives are in the same database and disappear with it. Use a separate empty PostgreSQL project with a direct TLS URL in RELAY_BACKUP_URL for independent storage. Keep offline downloads and the original encryption root separately. Never put URLs or keys in git. Ensure the free storage, compute and transfer allowances are sufficient. Do not enable automatic paid upgrades.

For live transfer use the same application version on both sides. Deploy the write gate on the source first. Check the signed delivery and backup status. Freeze incoming producers, allow active deliveries to drain and keep a separate copy. Use a fresh dedicated target, direct PostgreSQL URL with trusted TLS certificates and the same encryption root. Configure RELAY_PRIMARY_URL and RELAY_COPY_ONCE=1 in the private server environment. Leave DATABASE_URL pointing at the source during the migration. Do not change OPERATOR_PASSWORD, RELAY_DATA_KEY or the operator verifier.

On startup the application checks the encryption root and copies all nine data tables including historical snapshots. It compares ordered row digests, advances the identity sequence and fences the old writers. It refuses to import into populated tables. The migration marker permits a restart without recopying. If a failure occurs between the source freeze and the destination commit, retry with the exact same endpoints. Never unfreeze an old database while another may accept writes. After verification, remove RELAY_COPY_ONCE and decouple the legacy database binding before expiry. Keep RELAY_PRIMARY_URL set. Confirm tenant counts, member access and signed delivery, then resume producers. The original database must remain offline for writes. Redis and operator browser sessions are separate from PostgreSQL.
