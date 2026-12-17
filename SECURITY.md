# Security and scope

RelayLab is a synthetic webhook laboratory. Run it on a machine you control. Do not process real orders, payment data, passwords or personally identifying information in it.

## Boundaries

- The quick start runs on loopback with no login. Any local process can read or change the lab.
- The Compose profile exposes only port 8080 on IPv4 loopback. It uses one HTTP Basic operator account. Browser credentials can remain cached after closing a tab. Use a private window on shared machines and close the entire private session after use.
- HTTP Basic requires TLS on any untrusted network. Do not expose the container port publicly. Do not use a shared password as the authorization model for multiple users.
- Redis limits authenticated writes. It does not limit password guesses. The database bootstrap role owns the cluster in this local Compose profile. Separate migration and runtime credentials before any remote deployment.
- The receiver accepts signed requests with a 60-second clock window. It is an internal demonstration endpoint. No caller-supplied outbound URLs are allowed.
- Protect .env, browser downloads, database files and backups. Never commit them or paste them into an issue. Keep Docker access restricted to trusted administrators.

## Reporting

Use GitHub private vulnerability reporting if the repository enables it. Otherwise open a minimal issue requesting a private contact channel. Do not disclose sensitive details publicly. Include the affected commit and a description of impact in the private report.
