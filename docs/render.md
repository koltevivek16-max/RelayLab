# Render preview deployment

The [Blueprint](../render.yaml) defines one Docker service, one PostgreSQL database and one Redis-compatible Key Value instance in Singapore. It selects Free on each resource, disables automatic application deploys, and denies direct external database and cache access.

## Cost boundary

Check [Render's Free plan](https://render.com/docs/free) and the workspace's Billing page first. Use a workspace without a payment method for a strict zero-spend preview. Do not continue if Render requests a card, an upgrade, any paid resource or a configuration with billable overages. Use a clean workspace so existing resources are not replaced. Free PostgreSQL expires after 30 days. The app can sleep after 15 idle minutes and retries pause during sleep. This profile is for evaluation with synthetic orders.

## Deployment and verification

1. Open [Deploy to Render](https://render.com/deploy?repo=https://github.com/koltevivek16-max/RelayLab) and review the three resource plans before applying. Never commit connection strings or passwords.
2. Open the assigned HTTPS origin. The public status page reads the database, pings Redis and checks worker threads. Check /ready for HTTP 200. The API, metrics and operator UI must require authentication.
3. Open /console as operator with the generated OPERATOR_PASSWORD in the web service Environment tab. Keep this value private. Use a private browser session. Submit the lost-confirmation scenario, confirm two attempts and one recorded order, and test the dead-letter replay.
4. Watch workspace usage and expiry. To remove the preview, delete its web service and, after preserving any required records, its dedicated Key Value instance and database. Never delete unrelated resources.

The receiver remains internal. Do not send real merchant data. For sustained deployment see [the operating guide](operations.md) and [security limits](../SECURITY.md).

## Public demonstration data

When PUBLIC_STATUS is enabled, startup submits a synthetic ₹1,499 order with a reserved idempotency key. This is a single saved example across restarts. Its attempts and order count contribute to the operator totals. The read-only /example.json route accepts only a fixed list of scenario names and exposes relative times, actions, delivery state and counts. It accepts no event ID. Healthy, flaky, offline and rejected examples run once per server start in an isolated temporary SQLite lab with real loopback HTTP. These four traces are held in memory and do not affect operator totals. The animation uses a uniform step duration for readability. The timeline preserves measured timestamps. A page reload reads the saved trace and does not enqueue work.

## Hosted sessions and isolated tests

When RELAY_VERIFIER and OPERATOR_NAME are set, /console uses an expiring secure cookie. HTTP Basic is disabled in this mode. A sign-out invalidates the server session. Restarting this single service process also invalidates sessions. Keep this profile on HTTPS. Multiple replicas would need a shared session store. Never commit an operator name, password, verifier or cookie. Regenerate the verifier privately and restart the service to rotate access. The local Compose fallback uses a separate generated password.

The public test bench runs a fresh synthetic transaction in a temporary database. Trials cannot access operator rows or supply a destination. The limit is two simultaneous tests per process and twelve starts per minute across the service. The comparison baseline stays in the tab. A printed report reflects the selected trace, and timing varies with scheduling and retry jitter.
