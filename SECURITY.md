# Security policy

## Supported versions

This project is pre-1.0. Security fixes are made on the current `main` branch
and in the latest tagged release, if there is one. Older snapshots are not
maintained.

| Version | Supported |
| ------- | --------- |
| `main` / latest release | Yes |
| Older commits | No |

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately through the repository host's security advisory feature
(for example, GitHub's "Report a vulnerability") or contact a maintainer
through a private channel. Include:

- the affected version or commit;
- how the app is deployed (Docker, SQLite/PostgreSQL, reverse proxy, auth mode);
- steps to reproduce and the impact you expect;
- any relevant log lines, **with secrets and personal financial data removed**.

Never send real database files, `.env` files, passwords, API tokens, session
cookies, or another person's financial records. A minimal synthetic example is
enough.

We will acknowledge a report as soon as practical, investigate it, and agree on
a disclosure timeline with you. Please give us a reasonable chance to fix the
issue before publishing details. Security fixes are noted in `CHANGELOG.md`
without exposing exploit details before users can upgrade.

## Built-in protections

The app is designed for one container behind an HTTPS reverse proxy or VPN. It
adds these protections itself, so they also apply when the app is reached
directly on a trusted LAN:

- **Security headers on API and static responses:** a strict
  `Content-Security-Policy` (`script-src 'self'`, no `unsafe-eval`; inline
  styles allowed because Svelte and ECharts use them), `frame-ancestors 'none'`,
  `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer` and a minimal `Permissions-Policy` that denies
  camera, microphone, geolocation, payment and USB.
- **HSTS only over HTTPS:** `Strict-Transport-Security` is sent when the request
  is HTTPS, including `X-Forwarded-Proto: https` from the reverse proxy. It is
  never sent on a plain-HTTP request, so a LAN install is not pinned to a scheme
  it does not serve. `HSTS_ENABLED` and `HSTS_MAX_AGE` control it; see
  [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).
- **Login throttling in password mode:** failed logins are counted per client IP.
  The IP comes from the proxy's forwarded headers, so the reverse proxy must
  overwrite `X-Forwarded-For` with the real client address; otherwise a client
  can choose its throttle bucket. See
  [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md#reverse-proxy-contract).
  Once `LOGIN_MAX_ATTEMPTS` failures fall inside `LOGIN_WINDOW_SECONDS`, the
  endpoint returns `429` with `Retry-After`. The first lock lasts
  `LOGIN_BACKOFF_SECONDS` and doubles for further failures while the window still
  contains old ones, capped at the window length. A successful login, or a quiet
  window, resets the counter. A clear warning line names the IP and the wait.
  No-password mode never calls this code and is unaffected.
- **State is in memory and per process.** This is intentional: the default
  Docker deployment runs one Uvicorn process. If you run multiple workers or
  replicas, each has its own counters; put login rate limiting at the reverse
  proxy as well. Restarting the container clears the counters.

The CSP is checked against the built Svelte app, ECharts and the PWA/offline
queue. The reproducible smoke test is described in
[`docs/security-csp-smoke.md`](docs/security-csp-smoke.md). Existing auth and
optional-login tests remain in the normal pytest suite (`backend/tests/test_security.py`
adds the header and throttle cases).

## Scope

In scope:

- authentication, sessions, CSRF and proxy-header handling;
- the API, import/export paths, backups, restore and migration logic;
- the Docker image and its default configuration;
- handling of secrets and personal data by the application;
- dependency vulnerabilities that affect a supported deployment.

Out of scope:

- a deliberately misconfigured instance that exposes an unauthenticated app to
  the internet;
- problems that require control of a user's device, browser or hosting
  account;
- social engineering and physical access;
- reports that only reproduce on an unsupported, modified fork.

## Secrets and personal data in the repository

The repository must never contain real financial data, real database files,
`.env` files, private keys, API tokens, session cookies, or personal names and
addresses. Test fixtures are synthetic. If you find a leaked secret in the
repository or its history, report it privately and assume it is compromised;
rotate it rather than only deleting the file.

CI runs gitleaks over the working tree and repository history. Image
publishing is covered by [`docs/PUBLISHING.md`](docs/PUBLISHING.md).
