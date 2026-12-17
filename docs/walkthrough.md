# Learn the code by changing it

## Three-minute interview demo

Start with a fresh database using `python -m relay --db interview.sqlite`. Open the dashboard and predict the outcome of a lost confirmation. Show the order trace and point to the shop write before the connection error. Explain why a timeout alone cannot tell you whether the shop committed. Press Resend same key. Contrast the API duplicate with the earlier network retry. Finish with Shop offline, inspect the dead letter, then replay.

## Reading order

1. In relay/static/app.js, follow submit to the HTTP request. Identify where the key comes from.
2. In relay/server.py, follow Handler.route, Store.submit and Lab.work. Notice that the API can respond before delivery.
3. In relay/store.py, trace claim, receive and finish. Draw the database state after each commit.
4. In tests/test_lab.py, run `python -m unittest tests.test_lab.QueueTests.test_recovery_and_stale_worker -v`. Find the fake clock and explain why the test needs no ten-second sleep.

## Questions worth practising

- Why not deduplicate by amount? Two people may place distinct orders of the same value.
- Why keep both a token and an event ID? A token identifies temporary ownership. The ID identifies the order across retries and replays.
- What if the service stops for a minute? Queued data survives on disk. Expired claims are eligible for recovery while budget remains. A paused worker can resume late, so its token is checked.
- Can the counters disagree? Yes. The shop can commit before the sender receives confirmation. The two dashboard requests can also observe slightly different instants.
- How does it scale? Indexes narrow due-event searches. Ordering across states may still require sorting. Grouped totals scan historical data. Measure the query plan and write contention before changing storage.

## Four first contributions to make yourself

| Week | Change | Acceptance test |
|---|---|---|
| 1 | Add a rejection reason to the event trace | HTTP 422 displays a consistent operator message |
| 2 | Show the queue-age metric on the dashboard | A fake clock advanced 15 seconds reports a 15-second wait |
| 3 | Add a bounded Retry-After policy | A 429 postpones the next claim, and invalid values fall back to jitter |
| 4 | Measure concurrent load | Compare 1, 4 and 8 producers across three runs, reporting failures and p95 |

Keep each change on a branch with a failing test first. Document what you wrote, what was AI-assisted and which results you reproduced. Use your own measurements when discussing the project.
