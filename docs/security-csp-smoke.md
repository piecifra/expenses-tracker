# Built-app CSP smoke test

The unit tests check the header values in `backend/tests/test_security.py`. This
smoke test proves the strict CSP does not break the real front end: the Svelte
bundle, lazy-loaded ECharts chunks, the PWA service worker and the offline
expense queue all run with the policy enabled.

## What it checks

1. The live response has the CSP and other security headers; a plain-HTTP
   response has no HSTS.
2. The login page and SPA shell load.
3. An expense can be added online through the normal form.
4. With the browser offline, an expense is queued in `localStorage`.
5. On reconnect the queue is flushed and the expense reaches the API.
6. The dashboard renders an ECharts `<canvas>` (the lazy chunk is allowed by
   `script-src 'self'`).
7. The `securitypolicyviolation` event never fires, no `Refused to ...` console
   message appears, and there are no page errors.

## Reproduce

```bash
# Build the front end outside the project tree (the output is git-ignored).
mkdir -p "$HOME/tmp/cer564/frontend"
cp -a frontend/. "$HOME/tmp/cer564/frontend/"
cd "$HOME/tmp/cer564/frontend"
npm ci --no-audit --no-fund
npm run build                                  # writes ../backend/static

# Playwright for Python + Chromium are development tools, not runtime
# dependencies of the app. Install them once if needed:
#   python3 -m pip install playwright
#   python3 -m playwright install chromium

cd -
LD_LIBRARY_PATH=$HOME/.local/lib \
  python3 scripts/csp_smoke.py \
  --static-dir "$HOME/tmp/cer564/backend/static" \
  --screenshot-dir "$HOME/tmp/cer564/csp-smoke"
```

The script starts Uvicorn against a temporary data directory and a real password,
so it does not touch an existing database or the project folder. It exits
non-zero on any violation.

## Result (2026-12-04)

Command run on the commit that added this note:

```
PASS: built-app CSP smoke test
  - security headers on the live HTTP response, no HSTS over plain HTTP
  - login page and SPA shell load under the CSP
  - online expense added through the SPA
  - expense queued in localStorage while offline
  - offline queue flushed on reconnect
  - ECharts canvas rendered (lazy import allowed by script-src 'self')
  - no CSP violations, page errors or 'Refused to' console messages
```

Artifacts:

- `$HOME/tmp/cer564/csp-smoke/smoke.log`
- `$HOME/tmp/cer564/csp-smoke/csp-smoke-home.png`
- `$HOME/tmp/cer564/csp-smoke/csp-smoke-dashboard.png`
