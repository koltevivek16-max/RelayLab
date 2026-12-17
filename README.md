# RelayLab

**A shop saves a ₹1,499 order. The connection dies before it can reply. Should the sender try again?**

RelayLab makes this failure reproducible on a laptop. Watch the shop commit an order, drop the HTTP response and recognise the retry. Inspect each step in the browser or query the API. All orders are synthetic. No cloud services, accounts or payment credentials are required.

## Run in two minutes

Use Python 3.12 or 3.13 with SQLite JSON support. From the extracted directory run `python -m relay` (on Windows, double-click `run.bat` or run `py -3 -m relay`). Open [the console](http://127.0.0.1:8765) in a modern browser. Stop with Ctrl+C. Use `python -m relay --port 9000 --db practice.sqlite` for a separate session.

## Try the experiment

1. Choose **Lost confirmation** and send an order. Within a few seconds the trace should show two attempts, one shop record and a duplicate ignored.
2. Press **Resend same key**. This repeats the last submission even if the form has changed. The event ID stays the same.
3. Choose **Shop offline** and send a new order. After four attempts the event becomes a dead letter. Select **Restore shop & replay**. The trace retains the old attempts, and the new cycle starts at one.
4. Try **Two temporary failures** and **Healthy delivery**. Expect three attempts and one attempt respectively.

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

The sender and shop use separate transactions in one SQLite file. Delivery can repeat. The ledger enforces at most one order per event ID. Bounded retries can end without a confirmed delivery. Read the [design and research](docs/design.md) for the consequences.

## API quick start

From a second terminal using Bash or Git Bash, run this twice.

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
| GET /api/events/{id} | One event including the full trace and shop record count |
| POST /api/events/{id}/replay | JSON body `{}`, 202 for a dead letter, otherwise 409 |
| GET /health | Database connectivity check |

Use integer rupees from 1 to 1,000,000. Allowed modes are `healthy`, `lost`, `flaky` and `offline`. Keys accept 1–80 ASCII letters, digits, underscores or hyphens. Use JSON up to 4096 bytes. The internal /shop route accepts signed deliveries only.

## Evidence and reproduction

| Command | Scope |
|---|---|
| `python -m unittest discover -v` | Queue, concurrency, signatures, API, crash recovery and real lost response |
| `python integration.py` | Runs dashboard handlers with a minimal DOM adapter against a temporary server. Requires Node 22+ |
| `python benchmark.py` | Sequential SQLite submissions, [sample output](docs/measurements.txt) |
| `python browser_check.py` | Optional Chromium walkthrough and mobile width check. Install with `python -m pip install playwright` and `python -m playwright install chromium` |

[GitHub Actions](.github/workflows/test.yml) defines Linux and Windows checks plus a Linux browser job. Check actual workflow results after pushing.

## Operating limits

Keep this lab on loopback. It has no user authentication. Anyone with local access can submit orders and replay failed events. Use synthetic data only. SQLite files stay in the working directory and grow until you archive them. Stop the server before backing up the database and its associated files together. See the [engineering walkthrough](docs/walkthrough.md) for experiments and next steps.
