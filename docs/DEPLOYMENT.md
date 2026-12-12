# Deployment

Expenses is a single-container web app. This guide covers the supported
topologies, the full environment contract, PostgreSQL and TLS, the reverse-proxy
and security requirements, operations, one NAS example and publishing.

The short path for a local install is in the [README](../README.md). This page
is the reference for a real deployment.

## 1. Supported topologies

| Topology | When to use it | Compose file |
|---|---|---|
| One container + SQLite | Default. One household, one server, simplest backup (one file). | `docker-compose.yml` |
| One container + PostgreSQL | A remote/shared database, a larger history, or a server where PostgreSQL is already managed. | `docker-compose.postgres.yml` |
| Either + HTTPS overlay | Phone install/PWA, any untrusted network, or a hostname with a certificate. | add `docker-compose.https.yml` |
| Behind an existing proxy | You already run nginx, Caddy, Traefik, Tailscale Serve or a NAS reverse proxy. | base file only; terminate TLS at the proxy |

In every topology the app serves plain HTTP on port 8000 **inside** the
container. Publish it on a private LAN or Docker network; terminate TLS in front
of it. Do not expose the app port directly to the internet.

```
Internet / VPN
      │ HTTPS
┌─────▼──────────┐        ┌──────────────────────────────┐
│ reverse proxy  │───────▶│ expenses container :8000     │
│ TLS, headers   │  HTTP  │  FastAPI + SPA + background  │
└────────────────┘        │  /data (db, backups, exports)│
                          └──────────────┬───────────────┘
                                         │
                                ┌────────▼────────┐
                                │ SQLite file OR  │
                                │ PostgreSQL 16   │
                                └─────────────────┘
```

## 2. Compose files

Run Compose from the repository root; it reads `.env` automatically.

| File | What it starts | Notes |
|---|---|---|
| `docker-compose.yml` | `expenses` with SQLite | `expenses-data` named volume by default; set `DATA_VOLUME=./data` for a visible bind mount |
| `docker-compose.postgres.yml` | `expenses` + `db` (PostgreSQL 16) | Separate `expenses` and `expenses_fuel` databases; app waits for `db` health; `pgdata` volume |
| `docker-compose.https.yml` | adds Caddy 2.8 | Automatic Let's Encrypt certificates; requires `APP_DOMAIN`; proxies 80/443 to the app |

Common commands:

```bash
# SQLite
docker compose up -d --build
docker compose ps
docker compose logs -f expenses

# PostgreSQL
docker compose -f docker-compose.postgres.yml up -d --build

# HTTPS overlay (either backend)
docker compose -f docker-compose.yml -f docker-compose.https.yml up -d --build
docker compose -f docker-compose.postgres.yml -f docker-compose.https.yml up -d --build
```

The app image can also be run directly; the compose files are the supported
packaging and already set the environment, user, volume and health check.
Publishing an image to a registry is optional and disabled by default — see
[`PUBLISHING.md`](PUBLISHING.md).

## 3. Environment reference

The app reads the variables below from the process environment. The bundled
compose files pass the common ones from `.env`; a bare `docker run` or a source
checkout can set them directly. The data and static paths are fixed inside the
image/compose files. Defaults are the values used when the variable is unset.

### Application and data

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `/data` | Directory for the database, backups, exports, reports and `secret.key`. |
| `DATABASE_URL` | `sqlite:///<DATA_DIR>/expenses.db` | Main database URL. `sqlite:` or `postgresql:`; see below. |
| `FUEL_DATABASE_URL` | `sqlite:///<DATA_DIR>/gas.db` | Fuel database URL. Same schemes. |
| `DB_PATH` / `GAS_DB_PATH` | derived | Legacy SQLite paths, honoured only when the matching `*_DATABASE_URL` is unset. Prefer the URLs. |
| `DB_CONNECT_TIMEOUT` | `10` | Seconds to wait for a database connection. |
| `PGSSLMODE` | unset (`disable` in the PostgreSQL compose) | libpq TLS mode: `disable`, `require`, `verify-ca`, `verify-full`. The URL's `sslmode` wins when both are set. |
| `STATIC_DIR` | `backend/static` (image: `/app/static`) | Built front end. Normally only changed by packagers. |
| `BACKUP_DIR` | `<DATA_DIR>/backups` | Nightly and pre-migration backups. |
| `EXPORTS_DIR` | `<DATA_DIR>/exports` | CSV exports. |
| `REPORTS_DIR` | `<DATA_DIR>/reports` | Monthly HTML reports. |
| `SECRET_KEY` | generated in `<DATA_DIR>/secret.key` | Session signing key. Set it explicitly if sessions must survive a data-volume reset. |
| `APP_VERSION` | `dev` or `VERSION` | Reported by `/api/health` and stored in image labels. Set by the build/compose. |

### Login and sessions

| Variable | Default | Meaning |
|---|---|---|
| `APP_PASSWORD` | unset | Plain login password. Empty/unset disables login when no hash is set. |
| `APP_PASSWORD_HASH` | unset | PBKDF2-SHA256 hash; preferred over the plain password. Both empty = no login. |
| `SESSION_DAYS` | `90` | Session cookie lifetime in days. |
| `HSTS_ENABLED` | `true` | Send HSTS on HTTPS requests only. |
| `HSTS_MAX_AGE` | `15552000` | HSTS `max-age` in seconds (180 days). `includeSubDomains` is not sent. |
| `LOGIN_MAX_ATTEMPTS` | `5` | Failed logins per IP in the window before a lock. |
| `LOGIN_WINDOW_SECONDS` | `900` | Rolling failure window (15 minutes). |
| `LOGIN_BACKOFF_SECONDS` | `60` | First lock duration; later failures double it, capped at the window. |

Generate a hash without putting the password in shell history:

```bash
docker compose run --rm expenses python -m app.auth 'your password'
```

The tool prints a `pbkdf2_sha256:...` value; put it in `APP_PASSWORD_HASH` and
leave `APP_PASSWORD` empty.

### Background jobs, FX, mail

| Variable | Default | Meaning |
|---|---|---|
| `BACKGROUND_TASKS` | `1` | Nightly backup/export/report and FX refresh. Set `0` for tests/smoke runs. |
| `BACKUP_HOUR` | `3` | Local hour of the nightly backup (0–23). |
| `BACKUP_KEEP` | `14` | Rolling backups kept per database. Pre-migration/pre-restore files are never pruned. |
| `EXPORT_KEEP` | `BACKUP_KEEP` | Daily CSV export folders kept. |
| `TZ` | `Europe/Zurich` | Local timezone for backup hour, report month and background jobs. |
| `FX_URL` | `https://api.frankfurter.dev/v1` | Exchange-rate provider (ECB data via Frankfurter) for every supported pair. Currencies are chosen in Settings › Currencies. |
| `FX_ENABLED` | `1` | Set `0` to make no network calls; conversions use stored or nearest rates, and a generic pair with neither is shown as unavailable (never 1:1). |
| `DEFAULT_FX` | `1.07` | Last-resort rate in EUR per 1 CHF (1 CHF = 1.07 EUR) for the historical CHF/EUR series. It is not applied to generic pairs, which are reported unavailable when no rate exists. |
| `SMTP_HOST` | unset | SMTP server for the monthly report. Unset = report saved, not e-mailed. |
| `SMTP_PORT` | `587` | SMTP port. |
| `SMTP_USER` | unset | SMTP username. |
| `SMTP_PASSWORD` | unset | SMTP password or app password. |
| `SMTP_FROM` | `SMTP_USER` | From address. |
| `SMTP_SSL` | `0` | `1` for implicit TLS (usually port 465); `0` uses STARTTLS. |
| `REPORT_EMAIL` | unset | Recipient of the monthly report. |

A missing generic rate is a visible state, not a number: the row keeps its
original amount and currency, converted values are returned as `null` with
`fx_missing`/`fx_unavailable` metadata, and converted totals exclude it. The UI
offers Retry (`POST /api/fx/retry`), which re-fetches the rates when FX is
enabled and repairs the stored conversion; with `FX_ENABLED=0` no network call
is made, so enable FX or seed a rate first. CHF/EUR keeps its existing
`DEFAULT_FX` fallback and historical numbers.

Gmail requires an app password, not the account password. Do not put trailing
comments on `.env` values.

### Compose and container

These variables are read by the compose files, not by the Python app.

| Variable | Default | Meaning |
|---|---|---|
| `PUID` / `PGID` | `10001` / `10001` | UID/GID the container runs as. Match the owner of a bind-mounted `./data`. |
| `DATA_VOLUME` | `expenses-data` | Named volume or host path mounted at `/data`. Set `./data` for a visible folder. |
| `PORT` | `8090` | Host port published for the app. |
| `BIND_ADDR` | `0.0.0.0` | Host address the app port binds to. Set `127.0.0.1` when using a local TLS proxy. |
| `IMAGE_NAME` | `expenses-app:local` | Local image tag (or a registry name when publishing is enabled). |
| `CONTAINER_NAME` | `expenses` | App container name (`expenses-pg` for the PostgreSQL file). |
| `APP_DOMAIN` | required for HTTPS | Hostname Caddy obtains a certificate for. DNS must point at this host. |
| `HTTP_PORT` / `HTTPS_PORT` | `80` / `443` | Host ports published by the Caddy overlay. |
| `CADDY_CONTAINER_NAME` | `expenses-caddy` | Caddy container name. |
| `POSTGRES_USER` | `expenses` | PostgreSQL role. |
| `POSTGRES_PASSWORD` | required | PostgreSQL password. Use only letters, digits, `-`, `_`, `.` — it is embedded in both URLs. |
| `POSTGRES_DB` / `POSTGRES_FUEL_DB` | `expenses` / `expenses_fuel` | Main and fuel databases created by the PostgreSQL service. |
| `POSTGRES_CONTAINER_NAME` | `expenses-db` | PostgreSQL container name. |

## 4. Database URLs and PostgreSQL

The app accepts:

```text
sqlite:////absolute/path/to/expenses.db
postgresql://user:password@host:5432/database?sslmode=require
```

A relative SQLite URL (`sqlite:///./data/expenses.db`) is resolved from the
working directory; the image uses absolute paths under `/data`. Keep the main
and fuel databases distinct. The PostgreSQL compose creates both:

```dotenv
DATABASE_URL=postgresql://expenses:change-me-too@db:5432/expenses?sslmode=disable
FUEL_DATABASE_URL=postgresql://expenses:change-me-too@db:5432/expenses_fuel?sslmode=disable
```

For a remote server:

- Put credentials in `.env` or a mounted secret file, never in the repository.
- Use `sslmode=require` at minimum; `verify-full` with a mounted CA is stronger.
  The CA can be mounted into the container and referenced with libpq variables
  such as `PGSSLROOTCERT`; the app does not write certificates anywhere.
- The image includes `pg_dump`/`pg_restore` **16** for pre-migration backups.
  They work with PostgreSQL 16. If the external server is newer, mount a
  matching client or run the backup with matching tools; otherwise the verified
  pre-migration backup fails and the app refuses to migrate.
- Open only the app→database port; do not expose PostgreSQL to the internet.
- `DB_CONNECT_TIMEOUT` bounds the startup probe. Readiness stays 503 while the
  database is unreachable, so a health-gated proxy will not route traffic to a
  broken app.

The PostgreSQL data directory is the `pgdata` volume. The app's `/data` volume
still holds backups (including `*.dump`), exports, reports and `secret.key`.
Back up both: a database dump plus `secret.key` is enough to rebuild.

For a database conversion from SQLite, see
[`UPGRADE.md`](UPGRADE.md#8-moving-sqlite--postgresql-with-dbcopy).

## 5. HTTPS and reverse proxies

Browsers only allow "install on home screen" and offline mode over HTTPS. Pick
one of the following.

### Caddy overlay (automatic certificates)

```dotenv
# .env
APP_DOMAIN=expenses.example.com
BIND_ADDR=127.0.0.1     # optional: app only reachable through Caddy
```

```bash
docker compose -f docker-compose.yml -f docker-compose.https.yml up -d --build
```

Caddy publishes 80/443, obtains a Let's Encrypt certificate for `APP_DOMAIN`
and proxies to the app. The Caddyfile is `docker/caddy/Caddyfile`. Caddy
terminates TLS and adds its own HSTS header; verify the forwarded headers with
the curl checks below. The app requires the proxy to overwrite
`X-Forwarded-For` with the real client address (see the contract below); add
`header_up X-Forwarded-For {remote_host}` to the Caddyfile if your Caddy
version appends to a client-supplied value. Ports 80 and 443 must be reachable
from the internet for the ACME challenge (unless you use a DNS challenge or a
private CA).

### Tailscale Serve

Useful when the app should be reachable only through a tailnet:

```bash
sudo tailscale serve --bg 8090
```

Enable MagicDNS and HTTPS certificates in the Tailscale admin console. The app
is then at `https://<host>.<tailnet>.ts.net`. Tailscale terminates TLS and
forwards the original host/proto headers; verify HSTS with the curl check below.
If your Tailscale version lacks `serve`, use the DSM or nginx proxy instead.

### DSM reverse proxy (Synology example)

1. Control Panel › Login Portal › Advanced › **Reverse Proxy** › Create.
2. Source: `HTTPS`, your hostname, port `443`.
3. Destination: `HTTP`, `localhost`, port `8090`.
4. Assign a certificate in Control Panel › Security › Certificate.
5. Keep the app port on the LAN; open 443 only if you really want internet
   access (a VPN is safer).

### Generic nginx

```nginx
server {
    listen 443 ssl;
    server_name expenses.example.com;

    ssl_certificate     /etc/letsencrypt/live/expenses.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/expenses.example.com/privkey.pem;

    location / {
        proxy_pass         http://127.0.0.1:8090;
        proxy_set_header   Host              $host;
        proxy_set_header   X-Forwarded-Proto $scheme;
        # MUST be $remote_addr, not $proxy_add_x_forwarded_for:
        proxy_set_header   X-Forwarded-For   $remote_addr;
        proxy_read_timeout 120s;
    }
}
```

### Reverse proxy contract

- Terminate TLS at the proxy and forward to `http://<host>:8090`.
- Forward the original `Host` header.
- Set `X-Forwarded-Proto: https` when the client used HTTPS. The image starts
  Uvicorn with `--proxy-headers --forwarded-allow-ips *`, so this header decides
  whether the session cookie is marked `Secure` and whether HSTS is sent.
- **Overwrite/sanitize `X-Forwarded-For` with the real client address.** Uvicorn
  trusts the first hop of the header. A proxy that appends to a client-supplied
  value (nginx's default `$proxy_add_x_forwarded_for`) lets a client choose its
  own throttling bucket. Use `$remote_addr` or the equivalent on DSM/Tailscale.
- Keep the app port on the private LAN or Docker network. The image trusts
  forwarded headers from whatever connects to it, which is only safe when that
  is your proxy.
- WebSocket upgrades are not used; a plain HTTP proxy is enough.
- If the proxy cannot overwrite `X-Forwarded-For`, add a login rate limit at
  the proxy as well (see [Single-process limitation](#single-process-limitation)).

## 6. Browser security headers

Every API, HTML page and static asset response carries:

| Header | Value |
|---|---|
| `Content-Security-Policy` | `default-src 'self'`; scripts only from this origin (no inline scripts, no `eval`); inline styles allowed for Svelte/ECharts; `frame-ancestors 'none'`; `object-src 'none'` |
| `X-Frame-Options` | `DENY` (older-browser fallback for `frame-ancestors`) |
| `X-Content-Type-Options` | `nosniff` |
| `Referrer-Policy` | `no-referrer` |
| `Permissions-Policy` | camera, microphone, geolocation, payment and USB denied |
| `Strict-Transport-Security` | only on HTTPS requests; see below |

The CSP is part of the compatibility contract with the front end:

- The Vite build emits external module files, so `script-src 'self'` is enough.
- Svelte style attributes and ECharts tooltips need `style-src 'unsafe-inline'`.
- The PWA service worker needs `worker-src 'self'`; manifest icons use
  `img-src 'self' data: blob:`; all API calls are same-origin, so
  `connect-src 'self'` is enough.

If a front-end change introduces an inline `<script>`, a third-party origin or
`eval`, the browser blocks it. Update the CSP deliberately and run the
built-app smoke test (`docs/security-csp-smoke.md`) before merging.

### HSTS

HSTS is enabled by default but **only sent when the request actually arrived
over HTTPS** (direct TLS or `X-Forwarded-Proto: https`). A plain-HTTP LAN
install never receives it, so it cannot get pinned to a scheme the app does not
serve.

| Variable | Default | Meaning |
|---|---|---|
| `HSTS_ENABLED` | `true` | Set `false` to omit the header even on HTTPS. |
| `HSTS_MAX_AGE` | `15552000` (180 days) | `max-age` in seconds. `includeSubDomains` is deliberately not sent. |

HSTS is hard for a browser to forget. If you enable it while testing with a
self-signed certificate, use a throwaway hostname or clear the browser's HSTS
entry for that host afterwards.

## 7. Login throttling

Throttling runs only when password login is enabled (`APP_PASSWORD` or
`APP_PASSWORD_HASH`). With no password configured, the login endpoint is a no-op
and this code is never reached.

Failed attempts are counted per client IP. The counter is a bounded, in-memory
map: the oldest IP bucket is evicted when 4096 addresses are tracked.

| Variable | Default | Meaning |
|---|---|---|
| `LOGIN_MAX_ATTEMPTS` | `5` | Failed attempts allowed inside the window before login is locked. |
| `LOGIN_WINDOW_SECONDS` | `900` (15 min) | Rolling window in which failures count. |
| `LOGIN_BACKOFF_SECONDS` | `60` | First lock duration. Each further failure while old ones remain doubles it, capped at the window length. |

When an IP is locked, `/api/auth/login` returns `429` with a `Retry-After`
header in seconds. A correct password is refused until the wait expires; a
successful login or a quiet window resets the counter. A warning is logged:

```
WARNING expenses.auth: Login throttled for 192.0.2.10 after 5 failed attempts; retry after 60s
```

The client IP is the one Uvicorn resolves from the proxy headers. The
application does not read `X-Forwarded-For` itself, but that does not make it
trustworthy: with `--forwarded-allow-ips *` Uvicorn trusts the first hop of the
header. The reverse proxy **must overwrite/sanitize** it with the real client
address, as described above. Keep the app behind such a proxy, and add a
proxy-level login rate limit if it cannot overwrite the header.

### Single-process limitation

The counters live in the process memory. The default Docker deployment runs one
Uvicorn worker, so throttling works as documented. It is **not shared** between
multiple workers or replicas, and a restart clears it. If you scale beyond one
process, add a login rate limit at the reverse proxy as well (for example nginx
`limit_req`); the in-app limit remains a useful second layer.

## 8. Supported platforms and multi-arch builds

The image is built from one Dockerfile for two platforms:

| Platform | Typical hosts | Notes |
|---|---|---|
| `linux/amd64` | x86 NAS/mini-PCs/cloud servers | Native build on the deploy host. |
| `linux/arm64` | Raspberry Pi 4/5 (64-bit OS), ARM NAS boards, Apple Silicon | Native on ARM; emulated on amd64 build hosts. |

`docker compose up -d --build` builds for the host architecture automatically,
and a multi-arch tag resolves to the right manifest when one is published.

### Build and run locally

```bash
docker buildx create --name expenses-builder --use   # once per machine
docker buildx build --platform linux/amd64 --load -t expenses-app:local .
docker run --rm --platform linux/amd64 -p 8090:8000 \
  -e APP_PASSWORD='change-me' -v expenses-data:/data expenses-app:local
```

On ARM use `linux/arm64` (or omit `--platform`). One multi-arch image index
(both platforms in a single manifest, no registry push):

```bash
VERSION="$(cat VERSION)"
docker buildx build \
  --platform linux/amd64,linux/arm64 \
  --build-arg APP_VERSION="$VERSION" \
  --output type=oci,dest=/tmp/expenses-multiarch.tar,oci-mediatypes=true \
  -t "expenses-app:$VERSION" .
python3 scripts/ci/check-oci-index.py \
  /tmp/expenses-multiarch.tar linux/amd64 linux/arm64
```

`docker buildx build --load` accepts one platform. A multi-platform result must
go to an OCI layout (above) or a registry; publishing is documented in
[`PUBLISHING.md`](PUBLISHING.md) and stays disabled until maintainers approve it.

### CI coverage

The `docker-multiarch` job (`.github/workflows/ci.yml`)
registers QEMU arm64, builds and loads both platforms, assembles one OCI index,
verifies that it lists both platforms, and runs
`scripts/ci/multiarch-smoke.sh` on each: container starts, `/api/ready` 200,
login and an add/edit/list API round-trip, the running architecture matches, and
the process is non-root. The job prints image size and build time per platform.
It has no registry login and no `--push`.

The runner needs buildx and permission to start a privileged container for the
binfmt/QEMU registration. GitHub-hosted `ubuntu-latest` runners provide both; a
self-hosted Gitea runner must install `docker-buildx-plugin` and allow
privileged containers, or run this job on a dedicated build host. The other CI
jobs do not need that permission.

## 9. Operations

### Health, readiness and logs

```bash
docker compose ps
docker compose logs -f --tail=200 expenses
curl -fsS http://127.0.0.1:8090/api/health   # {"ok":true,"version":"…"}
curl -fsS http://127.0.0.1:8090/api/ready    # 200 only when DBs are ready
```

`/api/health` is liveness plus the version. `/api/ready` checks both databases,
the migration state and refuse-newer; it returns 503 with a generic reason (no
connection strings) when something is wrong. The Docker health check uses
`/api/ready`, with a 60 s start period for a first migration.

### Volume, permissions and persistence

- SQLite: `expenses.db` and `gas.db` live on `/data`. PostgreSQL: the database
  lives in the `pgdata` volume; `/data` still needs backups/exports/reports.
- The image runs as UID/GID `10001`. For a bind mount, set `PUID`/`PGID` to the
  folder owner and `chown` the folder; otherwise the app cannot write backups
  or the database.
- Restarting the container preserves data (`restart: unless-stopped`).
  Recreating it with the same volume also preserves data. Changing
  `DATA_VOLUME` to a new path/name does not: it starts an empty database.
- Keep `data/secret.key` with your backups if sessions should survive a
  restore. Without it, users log in again; data is unchanged.
- The app does not need a writable current directory. The only state is
  `/data` (and the external PostgreSQL, if used).

### Backups and off-site copies

The app writes nightly backups and CSV exports to `/data` (see
`docs/ARCHITECTURE.md`). Point Hyper Backup, Cloud Sync, restic or another
tool at the data folder. Encrypt off-site copies: the CSV exports are plain
text. Do not exclude the whole folder just because `*.db-wal`/`-shm` files are
temporary; exclude those two patterns only if your sync tool has no SQLite
snapshot support, and rely on the nightly consistent copy for the restorable
backup.

### Resource expectations

The app is a small FastAPI process with one background thread; SQLite needs a
few MB for the database plus the front-end assets. Do not size a host from a
number in this document — measure with `docker stats` on your own data. A
large history, reports or Playwright are the usual reasons to want more RAM.
There is no fixed minimum in the project.

## 10. NAS example (Synology DS923+)

This is one example, not the identity of the project. Any Docker host works.

1. Install Container Manager. Create a shared folder such as
   `/volume1/docker/expenses`.
2. Upload the repository contents there; create `data/` next to the compose
   file.
3. Copy `.env.example` to `.env`, set `APP_PASSWORD`, `PUID`/`PGID` for your DSM
   user and `DATA_VOLUME=./data`. Run
   `sudo chown -R <uid>:<gid> /volume1/docker/expenses/data`.
4. Container Manager › **Project** › **Create**, project name `expenses`, path
   `/volume1/docker/expenses`, source *Use the existing docker-compose.yml*.
5. Open `http://<nas-ip>:8090` and log in.
6. For phone install/offline use, put it behind HTTPS: DSM reverse proxy or
   Tailscale Serve, as described in section 5.
7. Include `/volume1/docker/expenses/data` in Hyper Backup or Cloud Sync, with
   client-side encryption. Keep the password safe.

The DS923+ is x86-64, so the standard `linux/amd64` image works. On an ARM NAS
or Raspberry Pi use the `linux/arm64` image; no compose change is needed.

## 11. Publishing images (disabled pending maintainer approval)

`docs/PUBLISHING.md` documents the GHCR/Docker Hub names, tags, multi-arch
manifest and the release checklist. The project does **not** publish an image
and CI holds no registry credentials. Do not add a registry login or a `--push`
to the pipeline without explicit maintainer approval. Until then, build locally with
`docker compose up -d --build` or the buildx command above.

## 12. Verify a deployment

```bash
# Health and readiness.
curl -fsS "http://127.0.0.1:${PORT:-8090}/api/health"
curl -fsS "http://127.0.0.1:${PORT:-8090}/api/ready"

# Security headers: present on plain HTTP; HSTS only on HTTPS.
curl -sI https://expenses.example.com/api/health

# Readiness failure must be visible, not a hung port:
docker compose stop db          # PostgreSQL stack only
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/api/ready
docker compose start db

# Login throttling (first wrong attempt 401, then 429 on the configured limit):
for i in 1 2 3 4 5; do
  curl -s -o /dev/null -w '%{http_code}\n' \
    -H 'X-App: 1' -H 'Content-Type: application/json' \
    -d '{"password":"wrong"}' https://expenses.example.com/api/auth/login
done
```

Do not size a production limit from this loop: `LOGIN_MAX_ATTEMPTS` is meant to
be small (the default is 5), and `Retry-After` tells you how long the test host
is locked. A successful restart clears the in-memory counter.
