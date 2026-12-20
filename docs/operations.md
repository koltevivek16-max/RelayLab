# Operator guide

## Choose the right mode

| | Quick start | Compose |
|---|---|---|
| Start | `python -m relay` | `python configure.py` once, then `docker compose up --build -d --wait` |
| Address | http://127.0.0.1:8765 | http://127.0.0.1:8080 |
| Data | Local SQLite | Named PostgreSQL volume |
| Operator access | Local processes | HTTP Basic |
| Dependencies | Python and SQLite | Python for initial setup, Docker with Compose v2 |
| Stop | Ctrl+C | `docker compose down` |

Each mode has its own data. There is no automatic migration between them. The launcher generates independent random secrets in .env and refuses to replace a previous file. Keep this file private and backed up separately. On Windows, enable showing hidden files if necessary. Use the username **operator** with the OPERATOR_PASSWORD value. The DB_PASSWORD belongs only to PostgreSQL. Changing that value in .env alone does not change an existing database role's password.

## Components

```mermaid
flowchart TD
  C[Operator] --> A[FastAPI on loopback]
  A -->|Write quota| R[(Redis)]
  A -->|Create or replay| P[(PostgreSQL)]
  P -->|Lease| W[Two worker threads]
  W -->|Signed HTTP| S[Internal shop]
  S -->|Unique order| P
  W -->|Outcome| P
  A -->|Read| M[Metrics and event traces]
```

The application starts the internal shop and workers in the same process. PostgreSQL coordinates claims with row locks and SKIP LOCKED. Two workers can claim different eligible rows without holding locks during HTTP calls. The connection pool allows 12 connections per app process. The initial schema migration takes an advisory lock. Read snapshots use repeatable read. The two unique keys protect separate boundaries at submission and acceptance.

Redis uses an atomic Lua counter with a 60-second lifetime starting on the first write. The limit is 120 authenticated write requests per window, including repeated keys. A 429 includes Retry-After. Redis restart resets this counter. Orders and queue state live in PostgreSQL.

## Checks and troubleshooting

- **GET /health** checks that the API responds. **GET /ready** checks database access, Redis and worker liveness. Both are public on the local port. **GET /openapi.json** provides the schema.
- **GET /metrics** requires operator access and returns Prometheus text. Inspect relay_events by state, relay_orders, relay_attempts, relay_duplicates and relay_oldest_seconds. Counters reflect rows currently retained. Oldest age is measured from original submission, including replays. Scraping traverses history, so start with 30-second intervals.
- **401** means credentials were missing or rejected. Check your local .env. **429** means wait for the quota window. **503** means inspect readiness and dependency status. The application rejects writes when Redis is unavailable. A database outage also stops claims until connectivity recovers.
- Run `docker compose ps` and `docker compose logs --tail 100 app`. If Redis stopped, run `docker compose start cache`. If a worker thread exited, check logs before restarting the app with `docker compose restart app`. Pending work can resume after its lease expires.
- **Dead letters** can already have a shop record. Inspect the trace before replay. The replay button simulates repair only for the selected event. Select **Save trace** for a JSON copy.
- To replace the operator password, edit only OPERATOR_PASSWORD in .env using a fresh long random ASCII value, then run `docker compose up -d --force-recreate app`. Verify a new session and invalidate old credentials.

## Backup and recovery drill

The following Bash commands use a separate restore database. Choose a new name each time. The redirected binary archive must be kept outside Git. On Windows use WSL or Git Bash for binary redirection.

```bash
umask 077
backup="$HOME/relay-$(date +%Y%m%d-%H%M%S).dump"
docker compose exec -T db pg_dump -U relay -Fc relay > "$backup"
docker compose exec -T db createdb -U relay relay_verify
docker compose exec -T db pg_restore --exit-on-error --no-owner -U relay -d relay_verify < "$backup"
docker compose exec -T db psql -U relay -d relay_verify -c 'SELECT state,count(*) FROM events GROUP BY state'
```

Verify the restored orders, history and schema against the backup point before considering a cutover. The CI drill compares row counts in a disposable cluster. Store encrypted off-host backups separately. Compose down preserves data by default. Adding the volume removal flag deletes the database.

## Before external deployment

Use a hosting environment with persistent PostgreSQL, Redis and support for long-running Python processes. Terminate TLS, add identity-based access and ingress throttling, isolate the internal receiver, restrict database roles, configure secret rotation and define backup retention. Add an external readiness monitor, alert on sustained queue age and dead letters, and validate workload-specific targets. A static host cannot run this stack. Dependencies have version ranges, so capture and review a locked build and image digests for a release.

## Availability, gateway and review scope

The public monitor runs every six hours and can also be started manually from Actions.
It checks readiness, response protections, the existing release receipt and backup status.
It retries cold starts and reports which checks failed. It never sends a customer event.
A receipt proves delivery for the release, not continued uptime. Free instances can sleep,
which also delays background retries until the service wakes.

The runtime dependency workflow checks fresh Python 3.12 resolutions against published
advisories weekly and when the dependency configuration changes. It reads package names
and versions only. It does not inspect the deployed container, host OS or customer data.
Review failures in Actions. Arrange a separate independent review before handling paid traffic.

The source security workflow uses GitHub CodeQL for Python and JavaScript on source
changes and weekly. It publishes findings to the repository security tab with only
code-scanning report permissions. No application credentials or workspace records
are used. Review the actual findings as well as the workflow status; a completed
scan does not guarantee that there are no security issues.

In the private billing panel use Razorpay test credentials only. Set RAZORPAY_TEST_KEY_ID
and RAZORPAY_TEST_KEY_SECRET in the service environment and configure a matching
RAZORPAY_TEST_MONTHLY_PLAN or RAZORPAY_TEST_YEARLY_PLAN. Verify the plan, create a
test subscription, get its checkout link and confirm the test indicator on Razorpay.
Use only synthetic test details. Refresh status after authorization. If a link is missing
or a request times out, reconcile through the provider test dashboard before retrying.
The local link disappears after 60 seconds, which does not revoke the provider URL.
No checkout result grants workspace access. Live billing is disabled.

Gateway references and test subscription status remain in Redis without the simulator's
24-hour expiry. Before each create request, RelayLab records a random correlation reference
and includes it in the Razorpay test subscription notes. If the remote response is lost,
the billing panel shows an uncertain creation and blocks further creates. In the Razorpay
test dashboard, locate the matching subscription by its notes. Enter its subscription ID
to recover the status. RelayLab verifies the ID, plan, amount/interval, quantity, billing
cycle count and correlation reference. Dismiss only after confirming no matching test
subscription exists. Redis can reset on the free plan, so the provider dashboard remains
the source of truth. No actual customer records or payments are involved.
