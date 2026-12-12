# Screenshots

These images are used by the top-level README. They are generated from a
disposable database with **synthetic** data — generic merchants, round amounts,
no real names, accounts, hosts or financial information. Do not replace them
with screenshots from a real installation.

| File | View |
|---|---|
| `add-expense.png` | Add expense, desktop |
| `dashboard.png` | Dashboard, desktop |
| `settings-countries.png` | Settings › Countries |
| `settings-payment-methods.png` | Settings › Payment methods |

## Regenerate

From the repository root, with the front end built and Playwright installed
(`cd frontend && npm ci && npx playwright install --with-deps chromium`):

```bash
python scripts/demo-seed.py --data-dir /tmp/expenses-demo --force

cd backend
DATA_DIR=/tmp/expenses-demo \
STATIC_DIR="$PWD/static" \
BACKGROUND_TASKS=0 FX_ENABLED=0 \
python -m uvicorn app.main:app --host 127.0.0.1 --port 8130
```

In a second shell, from the repository root:

```bash
node frontend/scripts/screenshots.mjs http://127.0.0.1:8130
```

The script writes a 1440×900 light-theme image per view. Check every image for
unexpected data after regeneration, and keep each PNG under ~300 KB. If the UI
changes, update the script's selectors and the alt text in `README.md`.
