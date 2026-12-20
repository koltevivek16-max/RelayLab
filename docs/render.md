# RelayLab hosting and recovery

The current service uses a direct Neon primary and a second Neon project for encrypted workspace archives. Render runs the app and cache. The old source is fenced against writes and detached. Its expiry no longer controls app startup. Never reconnect a stale source as a writable fallback.

## Existing migrated service

Keep RELAY_PRIMARY_URL and RELAY_BACKUP_URL private and on separate direct database endpoints. Leave RELAY_COPY_ONCE and DATABASE_URL unset after the switch. Preserve the original encryption root and store it separately from your backups. Changing OPERATOR_PASSWORD when it is also the encryption root makes existing data unreadable. Rotate the sign-in password through RELAY_VERIFIER instead.

Use /ready to check dependencies and /release-check for the current revision, signed receipt, backup and migration. The migration indicator requires a committed database marker and successful key check. A delivery record for an unchanged revision is historical. Deploy a new revision for a fresh signed round trip. The operator view at /workspaces reports the oldest overdue job and backup verification. Monitor /metrics with operator access. Investigate overdue work over 60 seconds, dead jobs and a zero backup verification gauge. The browser view cannot notify anyone when closed.

## New installation only

The Blueprint provisions a free web service and cache without creating a short-lived database. Supply DATABASE_URL for an empty dedicated external PostgreSQL database and RELAY_BACKUP_URL for a separate empty database at first setup. Both require trusted direct TLS connections. Use the original migration procedure only when copying an existing installation. Keep deployments manual. Check provider limits before deploying. Stop at any payment or upgrade prompt. Free hosting may sleep, interrupting workers until wake-up. There is no continuous delivery guarantee.

## Optional operator authenticator

Use a trusted private terminal to run python make_verifier.py for a new unique password. Store the output only in the service secret RELAY_VERIFIER with OPERATOR_NAME set. To add a second factor, run python make_verifier.py --authenticator locally and follow the prompts. Keep the recovery copy private. Add the tested seed as RELAY_TOTP_SECRET and redeploy. Sign in from a private window using your authenticator. Session sign-in requires Redis to reject code reuse. If the device is lost, use the secured Render account to replace the seed and rotate the verifier. Never put secrets in issues, chat, source code or URLs.

## Public demonstration data

When PUBLIC_STATUS is enabled, startup submits a synthetic ₹1,499 order with a reserved idempotency key. This is a single saved example across restarts. Its attempts and order count contribute to the operator totals. The read-only /example.json route accepts only a fixed list of scenario names and exposes relative times, actions, delivery state and counts. It accepts no event ID. Healthy, flaky, offline and rejected examples run once per server start in an isolated temporary SQLite lab with real loopback HTTP. These four traces are held in memory and do not affect operator totals. The animation uses a uniform step duration for readability. The timeline preserves measured timestamps. A page reload reads the saved trace and does not enqueue work.

## Hosted sessions and isolated tests

When RELAY_VERIFIER and OPERATOR_NAME are set, /console uses an expiring secure cookie. HTTP Basic is disabled in this mode. A sign-out invalidates the server session. Restarting this single service process also invalidates sessions. Keep this profile on HTTPS. Multiple replicas would need a shared session store. Never commit an operator name, password, verifier or cookie. Regenerate the verifier privately and restart the service to rotate access. The local Compose fallback uses a separate generated password.

The public test bench runs a fresh synthetic transaction in a temporary database. Trials cannot access operator rows or supply a destination. The limit is two simultaneous tests per process and twelve starts per minute across the service. The comparison baseline stays in the tab. A printed report reflects the selected trace, and timing varies with scheduling and retry jitter.
