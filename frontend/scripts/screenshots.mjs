// Capture the documentation screenshots from a locally running demo instance.
//
//   python scripts/demo-seed.py --data-dir /tmp/expenses-demo --force
//   cd backend
//   DATA_DIR=/tmp/expenses-demo STATIC_DIR="$PWD/static" BACKGROUND_TASKS=0 \
//     python -m uvicorn app.main:app --host 127.0.0.1 --port 8130
//   # in another shell, from the repository root:
//   node frontend/scripts/screenshots.mjs http://127.0.0.1:8130
//
// The images are synthetic and contain no personal data. Output goes to
// docs/screenshots/.
import { chromium } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = (process.argv[2] || 'http://127.0.0.1:8130').replace(/\/$/, '');
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const OUT = resolve(ROOT, 'docs/screenshots');

async function waitForApp() {
  for (let i = 0; i < 60; i++) {
    try {
      const res = await fetch(`${BASE}/api/health`);
      if (res.ok) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(`app did not become healthy at ${BASE}`);
}

async function main() {
  await mkdir(OUT, { recursive: true });
  await waitForApp();

  const browser = await chromium.launch();
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    locale: 'en-GB',
    timezoneId: 'Europe/Zurich',
    colorScheme: 'light',
    serviceWorkers: 'block',
  });
  const page = await context.newPage();

  async function shot(hash, file, waitFor) {
    await page.goto(`${BASE}/${hash}`, { waitUntil: 'networkidle' });
    if (waitFor) await page.getByText(waitFor, { exact: false }).first().waitFor();
    await page.screenshot({ path: resolve(OUT, file), fullPage: false });
    console.log(`wrote docs/screenshots/${file}`);
  }

  await shot('#/add', 'add-expense.png', 'Add expense');
  await shot('#/dashboard', 'dashboard.png', 'Dashboard');
  await shot('#/settings?tab=countries', 'settings-countries.png', 'Countries in the expense form');
  await shot('#/settings?tab=methods', 'settings-payment-methods.png', 'Payment methods');

  await browser.close();
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
