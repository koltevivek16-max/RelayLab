# Research and design decisions

This document explains the original zero-dependency engine. For the PostgreSQL and Redis implementation see the [service architecture](operations.md).

## Why this problem

An [Amazon university SDE listing](https://www.amazon.jobs/en-gb/jobs/10453457/software-dev-engineer-i-amazon-university-talent-acquisition) identifies algorithms, data structures and software design fundamentals, and mentions distributed systems and relational databases. This is one hiring signal. It cannot establish a compensation outcome. The project makes concurrency, consistency and recovery visible in a short demonstration.

| Candidate | Strong demonstration | Constraint |
|---|---|---|
| Course registration system | Transactional seat limits | Needs realistic registration races to show depth |
| Document search engine | Ranking and query performance | Relevance comparisons need a labelled dataset |
| Webhook reliability lab | Ambiguous outcomes, recovery and measurable duplicate suppression | A local simulation cannot validate multi-host availability |

The lab was selected because it produces a repeatable failure with a checkable answer on one machine.

## Decisions grounded in external references

- [Stripe webhook guidance](https://docs.stripe.com/webhooks) describes duplicate delivery and uncertain ordering. The lab uses immutable event IDs, and orders are independent. A future order-update stream would need entity versions to avoid stale changes.
- [AWS on safe retries](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) motivated a caller key separate from the event ID. Two identical orders with different keys represent different intentions. Reusing one key with a changed amount or scenario produces a conflict.
- [AWS on timeouts and jitter](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/) motivates spreading retries to reduce simultaneous load. The lab uses a two-second socket timeout, four attempts per cycle, and delays of 1, 2 and 4 seconds multiplied by a random factor between 0.75 and 1.25. These short intervals suit a demo. Measure latency before choosing production values.
- [SQLite WAL](https://sqlite.org/wal.html) permits concurrent readers and a single writer. BEGIN IMMEDIATE serializes claim selection and update. A worker releases its write lock before network I/O. Idle workers poll every 150 ms. Polling and a single writer eventually limit throughput.
- [Python HTTP server guidance](https://docs.python.org/3/library/http.server.html) limits this server to development. Loopback binding and a fixed destination keep the experiment local. The HMAC covers timestamp, fault mode and raw body. The process generates a fresh key at startup. A 60-second window limits stale messages. Within that window the order constraint still handles repeat delivery. This is a custom demonstration protocol.

## Correctness under failure

| Failure point | Recovery | Remaining risk |
|---|---|---|
| Client loses create response | Submit the same key and fields | Browser forgets its last key on reload |
| Worker exits after claim | Reclaim after the 10-second lease | Each claim spends one attempt |
| Shop commits before connection drops | Retry using the same ID | A dead letter can already have a shop record |
| Old worker reports after reassignment | Finish matches a unique lease token | A stale network request can still reach the shop |
| Two operators replay one failure | Conditional transition from dead to queued | Replay simulates a repaired shop for this event only |

The consumer records the order and trace in a single transaction. The unique order key protects only that local effect. Sending an email or charging a card outside that transaction would require its own deduplication strategy. Exactly-once network delivery is not promised.

## Measurement boundaries

The sample in measurements.txt used one process, one temporary database and 1,000 sequential new keys followed by 1,000 submissions of key 0. Each timing includes opening a connection and committing. Percentiles use ordered samples at ranks 950 and 990. No worker, browser, HTTP latency or durability under power loss is measured. Disk type and cache state affect the result. For capacity planning, repeat under concurrent producers and report queue age and end-to-end latency during failures.

## Remaining work for an internet-facing service

1. Split the HTTP and worker processes. Use the FastAPI entry point, add TLS, user authentication, authorization by tenant, rate limits, managed secrets and audit records. Scope every unique key to a tenant.
2. Exercise the existing PostgreSQL row locks and recovery process across multiple hosts. Add upgrade tests for future schema versions.
3. Add per-destination retry budgets, Retry-After support, circuit breakers and an explicit retention policy. Keep deduplication records at least as long as the replay window.
4. Monitor oldest pending age, dead-letter rate, duplicates suppressed, worker heartbeats and delivery latency. Test an outage and recovery with a controlled load before publishing service objectives.
