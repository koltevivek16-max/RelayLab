# RelayLab

**[Open workspaces](https://relaylab.onrender.com/workspaces) · [Integration and recovery guide](docs/pilot.md)**
**[Operator setup in Hindi](docs/owner-hi.md) · [Billing sandbox (operator only)](https://relaylab.onrender.com/billing)**

The invite-only pilot supports signed HTTPS webhooks, per-company usage limits and delivery reports. The original test bench below stays isolated. Use non-sensitive events only on free hosting.

**[Live demonstration](https://relaylab.onrender.com)** · [Operator console](https://relaylab.onrender.com/console)

Explore five recorded deliveries in the animated explorer. Select a scenario, pause with Space, scrub through attempts or download a JSON trace. The console adds order submission, search, activity history, replay and manual refresh. It cannot submit orders. The hosted pilot uses Neon PostgreSQL with a separate encrypted backup destination. Render can sleep and delay retries. Check [release health](https://relaylab.onrender.com/release-check) before a demonstration.

[Render deployment guide](docs/render.md) · [Deploy to Render](https://render.com/deploy?repo=https://github.com/koltevivek16-max/RelayLab)

[![Reliability checks](https://github.com/koltevivek16-max/RelayLab/actions/workflows/test.yml/badge.svg)](https://github.com/koltevivek16-max/RelayLab/actions/workflows/test.yml)

[Operator guide](docs/operations.md) · [Architecture](docs/design.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)

**A shop saves a ₹1,499 order. The connection dies before it can reply. Should the sender try again?**

RelayLab makes this failure reproducible on a laptop. Watch the shop commit an order, drop the HTTP response and recognise the retry. Inspect each step in the browser or query the API. All orders are synthetic. No cloud services, accounts or payment credentials are required.

## Quick start · Python and SQLite

Use Python 3.12 or 3.13 with SQLite JSON support. From the extracted directory run `python -m relay` (on Windows, double-click `run.bat` or run `py -3 -m relay`). Open [the console](http://127.0.0.1:8765) in a modern browser. Stop with Ctrl+C. Use `python -m relay --port 9000 --db practice.sqlite` for a separate session.

## Service mode · FastAPI, PostgreSQL and Redis

Install Docker with Compose v2 and Python 3.12+. Clone the repository and enter the project directory. Run the configuration command once.

```sh
git clone https://github.com/koltevivek16-max/RelayLab.git
cd RelayLab
python configure.py
docker compose up --build -d --wait
```

Open [the operator console](http://127.0.0.1:8080) and sign in as **operator** with OPERATOR_PASSWORD from the generated .env file. Check [readiness](http://127.0.0.1:8080/ready), [API schema](http://127.0.0.1:8080/openapi.json) and [metrics](http://127.0.0.1:8080/metrics). Stop with `docker compose down`. Both profiles stay local and use separate data. Read the [operating limits](SECURITY.md) before changing network settings.

## Try the experiment

1. Choose **Lost confirmation** and send an order. Within a few seconds the trace should show two attempts, one shop record and a duplicate ignored.
2. Press **Resend same key**. This repeats the last submission even if the form has changed. The event ID stays the same.
3. Choose **Shop offline** and send a new order. After four attempts the event becomes a dead letter. Select **Restore shop & replay**. The trace retains the old attempts, and the new cycle starts at one.
4. Try **Two temporary failures** and **Healthy delivery**. Expect three attempts and one attempt respectively.

5. Choose **Permanent rejection**. HTTP 422 goes straight to the dead-letter list. Select **Save trace** to download the event timeline as JSON.

## How it works

```mermaid
flowchart TD
  A[Browser or API client] --> B[Validate request and key]
  B --> C[(SQLite events and history)]
  C --> D[Two workers claim due events]
  D --> E[Signed HTTP POST]
  E --> F{Shop outcome}
  F -->|Accepted| G[(Unique order ledger)]
  G -->|Confirmed| H[Delivered]
  G -->|Response lost| I[Schedule retry]
  F -->|Unavailable| I
  I -->|Budget left| C
  I -->|Exhausted| J[Dead letter]
  J -->|Manual replay| C
```

The sender and shop use separate transactions in one database. Delivery can repeat. The ledger enforces at most one order per event ID. Bounded retries can end without a confirmed delivery. Read the [design and research](docs/design.md) for the consequences.

## API quick start

In quick-start mode, run this twice in Bash or Git Bash. For Compose, change the port to 8080 and add `-u operator` to let curl prompt for the password.

```bash
curl -i http://127.0.0.1:8765/api/events \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: order-42' \
  -d '{"amount":1499,"mode":"lost"}'
```

| Route | Result |
|---|---|
| POST /api/events | 201 for new, 200 for a repeat, 409 for changed input under an existing key |
| GET /api/events | Latest 100 events, all-time counts and order count |
| GET /api/events?state=dead | Latest 100 dead letters, including failures outside the recent log |
| GET /api/events/{id} | One event including the full trace and shop record count |
| POST /api/events/{id}/replay | JSON body `{}`, 202 for a dead letter, otherwise 409 |
| GET /health | SQLite check in quick start, API liveness in Compose |

Use integer rupees from 1 to 1,000,000. Allowed modes are `healthy`, `lost`, `flaky` `rejected` and `offline`. Keys accept 1–80 ASCII letters, digits, underscores or hyphens. Use JSON up to 4096 bytes. The internal /shop route accepts signed deliveries only.

## Evidence and reproduction

One [local Linux run](docs/load-results.txt) sent 3,300 HTTP submissions through eight concurrent clients, including 300 repeated keys. Two workers delivered 3,000 unique orders in 9.58 seconds with 3,000 ledger entries. Submission p95 was 36.41 ms. This measures a synthetic healthy loopback workload on SQLite. It does not predict hosted throughput, tail latency during failures or PostgreSQL capacity.


| Command | Scope |
|---|---|
| `python -m unittest discover -v` | Queue, concurrency, signatures, API, crash recovery and real lost response |
| `python integration.py` | Runs dashboard handlers with a minimal DOM adapter against a temporary server. Requires Node 22+ |
| `python load_test.py --events 3000` | Concurrent HTTP intake, deduplication and draining the queue |
| `python benchmark.py` | Sequential SQLite submissions, [sample output](docs/measurements.txt) |
| `python browser_check.py` | Optional Chromium walkthrough and mobile width check. Install with `python -m pip install playwright` and `python -m playwright install chromium` |

[GitHub Actions](.github/workflows/test.yml) defines Linux and Windows checks plus Chromium automation and a Docker job covering concurrent submissions, restart, rate limits, Redis failure, recovery and restoring a PostgreSQL backup.

## Operating limits

Keep this lab on loopback. The quick start accepts local requests without authentication. Compose uses one operator account. Use synthetic data only. SQLite files stay in the working directory and grow until you archive them. Stop the server before backing up the database and its associated files together. See the [engineering walkthrough](docs/walkthrough.md) for experiments and next steps.
