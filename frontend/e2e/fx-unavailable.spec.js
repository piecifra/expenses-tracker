import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const HEADERS = { 'X-App': '1' };
const FIXED_TIME = new Date('2026-09-30T12:00:00+02:00');
const EXPENSE_DATE = '2026-09-15';

function seriousViolations(violations) {
  return violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.length} node(s) — ${v.help}`);
}

test.describe('missing FX rate', () => {
  let originalCurrencies;
  let expenseId = null;
  const name = `E2E missing USD rate ${Date.now()}`;

  test.beforeEach(async ({ page, request }) => {
    // Fixed browser clock: keep the dashboard period on September 2026.
    await page.clock.setFixedTime(FIXED_TIME);

    originalCurrencies = await (await request.get('/api/settings/currencies')).json();
    const currencies = await request.put('/api/settings/currencies', {
      headers: HEADERS,
      data: { primary: 'CHF', secondary: 'USD' },
    });
    expect(currencies.ok(), await currencies.text()).toBeTruthy();

    // The e2e server runs with FX_ENABLED=0, so a generic USD/CHF rate is
    // genuinely unavailable. Fail clearly if the server has a cached rate.
    const fx = await (
      await request.get('/api/fx', {
        params: { date: EXPENSE_DATE, base: 'USD', quote: 'CHF' },
      })
    ).json();
    expect(fx.available, 'FX_ENABLED=0 must leave USD/CHF unavailable').toBe(false);
    expect(fx.rate).toBeNull();

    const meta = await (await request.get('/api/meta')).json();
    const category = meta.categories.find((c) => c.name === 'Groceries');
    const created = await request.post('/api/expenses', {
      headers: HEADERS,
      data: {
        name,
        amount: 1_000_000,
        currency: 'USD',
        date: EXPENSE_DATE,
        category_id: category.id,
      },
    });
    expect(created.ok(), await created.text()).toBeTruthy();
    const expense = await created.json();
    expenseId = expense.id;
    // Original amount is preserved; the canonical conversion is stored as NULL.
    expect(expense.amount).toBe(1_000_000);
    expect(expense.currency).toBe('USD');
    expect(expense.amount_chf).toBeNull();
    expect(expense.amount_eur).toBeNull();
  });

  test.afterEach(async ({ request }) => {
    if (expenseId !== null) {
      await request.delete(`/api/expenses/${expenseId}`, { headers: HEADERS });
      expenseId = null;
    }
    if (originalCurrencies) {
      await request.put('/api/settings/currencies', {
        headers: HEADERS,
        data: {
          primary: originalCurrencies.primary,
          secondary: originalCurrencies.secondary || null,
        },
      });
    }
  });

  test('list shows the original amount, unavailable conversion, retry and incomplete total', async ({ page }) => {
    await page.goto(`/#/expenses?q=${encodeURIComponent(name)}`);
    await expect(page.locator('.shell')).toBeVisible();

    const row = page.getByRole('row').filter({ hasText: name });
    await expect(row).toBeVisible();

    // Original amount and currency stay visible.
    await expect(row).toContainText(/1(?:['’′.]?000){2}(?:\.00)?\s*USD/);
    // The converted value is an em dash, never a fabricated 1:1 number.
    await expect(row).toContainText('–');
    await expect(row).toContainText(/rate unavailable/i);

    // The total excludes the row and is labelled incomplete with the count.
    const summary = page.locator('.summary').first();
    await expect(summary).toContainText(/incomplete/i);
    await expect(page.getByText(/1\s+amount/i).first()).toBeVisible();
    // The original USD amount stays visible; only a fabricated CHF total is
    // forbidden (the old assertion also matched the preserved USD amount).
    expect(await summary.textContent()).not.toMatch(/1(?:['’′.]?000){2}(?:\.00)?\s*CHF/);

    // No fabricated converted total anywhere on the page (e.g. 1,000,000 CHF).
    const bodyText = await page.locator('body').innerText();
    expect(bodyText).not.toMatch(/1(?:['’′.]?000){2}(?:\.00)?\s*CHF/);
    expect(bodyText).not.toMatch(/\b1\.00\s*CHF\b/);

    // The Retry path exists and posts to /api/fx/retry; the view then reloads
    // and still shows the unavailable state because no rate was fetched.
    const retry = page.getByRole('button', { name: /retry/i }).first();
    await expect(retry).toBeVisible();
    const [retryResponse] = await Promise.all([
      page.waitForResponse((r) => r.url().includes('/api/fx/retry') && r.request().method() === 'POST'),
      retry.click(),
    ]);
    expect(retryResponse.ok()).toBeTruthy();
    await expect(row).toBeVisible();
    await expect(row).toContainText('–');
    await expect(page.getByText(/1\s+amount/i).first()).toBeVisible();

    // Same axe helper/tags as smoke.spec.js (colour-contrast debt is excluded).
    const axe = await new AxeBuilder({ page }).withTags(TAGS).disableRules(['color-contrast']).analyze();
    expect(seriousViolations(axe.violations), 'axe on missing-rate expenses').toEqual([]);
  });

  test('dashboard shows the incomplete-data note and excludes the amount', async ({ page }) => {
    await page.goto('/#/dashboard');
    await expect(page.locator('.shell')).toBeVisible();

    // The September 2026 expense falls inside the default (last 12 months) range.
    // The banner names the affected count; the exact number also includes the
    // seeded CHF row whose USD secondary conversion is unavailable.
    await expect(page.getByText(/exchange rate unavailable/i).first()).toBeVisible();
    await expect(page.getByText(/\d+\s+amounts? not converted/i).first()).toBeVisible();

    const bodyText = await page.locator('body').innerText();
    expect(bodyText).not.toMatch(/1(?:['’′.]?000){2}(?:\.00)?\s*CHF/);
    // The seeded 12.34 CHF expense is still included, so the impossible
    // 1:1 total (1,000,012.34) must not appear either.
    expect(bodyText).not.toMatch(/1(?:['’′.]?000){2}['’′,.]?012/);
  });
});
