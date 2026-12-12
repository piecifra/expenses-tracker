import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const FIXED_TIME = new Date('2026-09-30T12:00:00+02:00');
const HEADERS = { 'X-App': '1' };

function seriousViolations(violations) {
  return violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.length} node(s) — ${v.help}`);
}

let categoryIds = [];
let expenseIds = [];

async function makeCategory(request, name, color) {
  const res = await request.post('/api/categories', { headers: HEADERS, data: { name, color } });
  expect(res.ok()).toBeTruthy();
  return (await res.json()).id;
}

async function makeExpense(request, name, amount, date, categoryId) {
  const res = await request.post('/api/expenses', {
    headers: HEADERS,
    data: { name, amount, currency: 'CHF', date, category_id: categoryId, fx_chf_eur: 1.0 },
  });
  expect(res.ok()).toBeTruthy();
  return (await res.json()).id;
}

async function seed(request) {
  const a = await makeCategory(request, 'E2E Compare A', '#4f6ef7');
  const b = await makeCategory(request, 'E2E Compare B', '#e17055');
  categoryIds = [a, b];
  expenseIds = [
    await makeExpense(request, 'E2E Sep A', 100, '2026-09-05', a),
    await makeExpense(request, 'E2E Sep B', 40, '2026-09-10', b),
    await makeExpense(request, 'E2E Oct A', 150, '2026-10-05', a),
    await makeExpense(request, 'E2E Oct B', 20, '2026-10-10', b),
  ];
}

async function cleanup(request) {
  for (const id of expenseIds) {
    await request.delete(`/api/expenses/${id}`, { headers: HEADERS });
  }
  // DELETE /expenses is a soft delete, so the category is still referenced;
  // move those rows to a built-in category before deleting the test one.
  const meta = await (await request.get('/api/meta')).json();
  const target = meta.categories.find((c) => c.name === 'Groceries')?.id;
  for (const id of categoryIds) {
    await request.delete(`/api/categories/${id}`, {
      headers: HEADERS,
      params: target ? { move_to: target } : undefined,
    });
  }
  expenseIds = [];
  categoryIds = [];
}

const compareURL = (params = {}) => {
  const q = new URLSearchParams({ tab: 'compare', mode: 'month', a: '2026-09', b: '2026-10', ...params });
  return `/#/dashboard?${q.toString()}`;
};

test.beforeEach(async ({ page, request }) => {
  await page.clock.setFixedTime(FIXED_TIME);
  await seed(request);
});

test.afterEach(async ({ request }) => {
  await cleanup(request);
});

test('Compare is linkable and shows KPI, waterfall and dumbbell data', async ({ page }) => {
  await page.goto(compareURL());
  await expect(page.locator('.shell')).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Compare' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('heading', { name: 'Key figures' })).toBeVisible();

  const kpis = page.locator('table.kpis');
  await expect(kpis).toContainText('Total');
  await expect(kpis).toContainText('Per day');
  await expect(kpis).toContainText('Payments');
  await expect(kpis).toContainText('Average ticket');
  await expect(kpis).toContainText('30 days');
  await expect(kpis).toContainText('31 days');
  await expect(kpis).toContainText('A · September 2026');
  await expect(kpis).toContainText('B · October 2026');

  const waterfall = page.locator('.card').filter({ has: page.getByRole('heading', { name: 'What changed' }) });
  await expect(waterfall).toContainText('E2E Compare A');
  await expect(waterfall).toContainText('E2E Compare B');
  await expect(waterfall).toContainText('The bridge reconciles exactly in cents');
  await expect(waterfall.getByRole('img', { name: /Waterfall from September 2026 to October 2026/ })).toBeVisible();

  const dumbbell = page.locator('.card').filter({ has: page.getByRole('heading', { name: 'Category comparison' }) });
  await expect(dumbbell.getByRole('img', { name: /Dumbbell chart/ })).toBeVisible();
  const names = await dumbbell.locator('tbody tr td:first-child').allTextContents();
  expect(names.findIndex((n) => n.includes('E2E Compare A'))).toBeLessThan(
    names.findIndex((n) => n.includes('E2E Compare B')),
  );
  await expect(dumbbell).toContainText('All categories, sorted by absolute change');
});

test('period selection, presets, match-length and validation are URL-driven', async ({ page }) => {
  await page.goto(compareURL());
  await expect(page.getByRole('tab', { name: 'Compare' })).toHaveAttribute('aria-selected', 'true');

  await page.getByRole('button', { name: 'Last 30 days vs previous 30' }).click();
  await expect(page).toHaveURL(/mode=custom/);
  await expect(page).toHaveURL(/a_start=2026-09-01/);
  await expect(page).toHaveURL(/a_end=2026-09-30/);
  await expect(page).toHaveURL(/b_start=2026-08-02/);
  await expect(page).toHaveURL(/b_end=2026-08-31/);
  await expect(page.locator('.controls').getByText('30 days', { exact: true })).toHaveCount(2);

  await page.goto(
    compareURL({
      mode: 'custom',
      a: '',
      b: '',
      a_start: '2026-09-01',
      a_end: '2026-09-30',
      b_start: '2026-10-01',
      b_end: '2026-10-05',
    }),
  );
  await page.getByRole('button', { name: "Match B to A's length" }).click();
  await expect(page).toHaveURL(/b_end=2026-10-30/);
  await expect(page.locator('.controls').getByText('30 days', { exact: true })).toHaveCount(2);

  await page.getByRole('button', { name: 'Same dates last year' }).click();
  await expect(page).toHaveURL(/mode=yoy/);
  await expect(page).toHaveURL(/a_start=2026-09-01/);
  await expect(page).toHaveURL(/a_end=2026-09-30/);
  await expect(page.locator('.yoy-b').getByText('1–30 Sep 2025')).toBeVisible();

  await page.goto(
    '/#/dashboard?tab=compare&mode=custom&a_start=2026-10-31&a_end=2026-10-01&b_start=2026-10-01&b_end=2026-10-31',
  );
  await expect(page.getByRole('alert')).toContainText('Period A start must be on or before its end');
  await expect(page.locator('.loading')).toHaveCount(0);

  await page.goto('/#/dashboard?tab=compare&mode=custom');
  await expect(page.getByRole('alert')).toContainText('Period A start is required');
  await expect(page.getByRole('alert')).toContainText('Period B end is required');
});

test('Home What changed card links into Compare', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.shell')).toBeVisible();
  const card = page.locator('.card').filter({ has: page.getByRole('heading', { name: /What changed vs/ }) });
  await expect(card).toBeVisible();
  await card.getByRole('link', { name: 'Compare' }).click();
  await expect(page).toHaveURL(/#\/dashboard\?tab=compare&mode=month&a=2026-09&b=2026-08/);
  await expect(page.getByRole('tab', { name: 'Compare' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('table.kpis')).toContainText('A · September 2026');
});

test('table drill-down preserves category, dates, basis and exclusions; keyboard works', async ({ page }) => {
  await page.goto(compareURL({ excl_travel: '1', excl_rent: '1' }));
  const dumbbell = page.locator('.card').filter({ has: page.getByRole('heading', { name: 'Category comparison' }) });
  const row = dumbbell.locator('tbody tr').filter({ hasText: 'E2E Compare A' });
  const openB = row.getByRole('button', { name: 'Period B expenses: E2E Compare A' });
  await expect(openB).toBeVisible();
  await openB.focus();
  await page.keyboard.press('Enter');

  await expect(page).toHaveURL(/#\/expenses\?/);
  await expect(page).toHaveURL(/category_id=\d+/);
  await expect(page).toHaveURL(/start=2026-10-01/);
  await expect(page).toHaveURL(/end=2026-10-31/);
  await expect(page).toHaveURL(/basis=spread/);
  await expect(page).toHaveURL(/excl_travel=1/);
  await expect(page).toHaveURL(/excl_rent=1/);

  await expect(page.getByText('Comparison drill-down')).toBeVisible();
  await expect(page.getByText(/Spread basis: dates are allocation days/)).toBeVisible();
  await expect(page.getByText('Travel & trips excluded')).toBeVisible();
  await expect(page.getByText('Rent excluded')).toBeVisible();
  await expect(page.getByText('E2E Oct A')).toBeVisible();
  await expect(page.getByText('E2E Sep A')).toHaveCount(0);
  await expect(page.getByText('E2E Oct B')).toHaveCount(0);
  await expect(page.getByText(/full payment amount/)).toBeVisible();
});

test('mobile layout has no overflow and Compare has no serious axe violations', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(compareURL());
  await expect(page.locator('.shell.mobile')).toBeVisible();
  await expect(page.locator('.bottom-nav')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Key figures' })).toBeVisible();
  await expect(page.getByRole('img', { name: /Dumbbell chart/ })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Category comparison' })).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
    .toBe(true);

  const results = await new AxeBuilder({ page }).withTags(TAGS).disableRules(['color-contrast']).analyze();
  expect(seriousViolations(results.violations), 'axe on mobile Compare').toEqual([]);
});

test('desktop Compare has no serious axe violations', async ({ page }) => {
  await page.goto(compareURL());
  await expect(page.getByRole('heading', { name: 'Key figures' })).toBeVisible();
  await expect(page.locator('canvas').first()).toBeVisible();
  const results = await new AxeBuilder({ page }).withTags(TAGS).disableRules(['color-contrast']).analyze();
  expect(seriousViolations(results.violations), 'axe on desktop Compare').toEqual([]);
});
