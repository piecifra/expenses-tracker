import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const HEADERS = { 'X-App': '1' };

function seriousViolations(violations) {
  return violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.length} node(s) — ${v.help}`);
}

async function putViews(request, views) {
  const res = await request.put('/api/settings/saved-expense-views', {
    headers: HEADERS,
    data: { views },
  });
  expect(res.ok(), await res.text()).toBeTruthy();
}

async function createRef(request, path, data) {
  const res = await request.post(path, { headers: HEADERS, data });
  expect(res.ok(), await res.text()).toBeTruthy();
  return res.json();
}

async function openViews(page) {
  const panel = page.getByRole('region', { name: 'Saved views' });
  if (!(await panel.isVisible())) {
    await page.getByRole('button', { name: /^Views/ }).click();
  }
  await expect(panel).toBeVisible();
}

test('saved expense views: save, apply, rename, reorder, delete and stale references', async ({ page, request }) => {
  await putViews(request, []);
  const suffix = Date.now();
  const categoryName = `Views category ${suffix}`;
  const paymentName = `Views card ${suffix}`;
  const tripName = `Views trip ${suffix}`;
  const expenseName = `Views shop ${suffix}`;

  const meta = await (await request.get('/api/meta')).json();
  const groceries = meta.categories.find((c) => c.name === 'Groceries');
  const category = await createRef(request, '/api/categories', { name: categoryName, color: '#123456' });
  const payment = await createRef(request, '/api/payment_methods', {
    name: paymentName,
    is_card: true,
    currency: 'CHF',
  });
  const trip = await createRef(request, '/api/trips', { name: tripName, country: 'IT' });
  const expenseRes = await request.post('/api/expenses', {
    headers: HEADERS,
    data: {
      name: expenseName,
      amount: 12.5,
      currency: 'CHF',
      date: '2026-06-15',
      category_id: category.id,
      payment_method_id: payment.id,
      trip_id: trip.id,
      home_trip: true,
      country: 'IT',
      fx_chf_eur: 1.0,
    },
  });
  expect(expenseRes.ok(), await expenseRes.text()).toBeTruthy();
  const expense = await expenseRes.json();

  try {
    await page.goto('/#/expenses');
    await expect(page.locator('.shell')).toBeVisible();
    const groupToggle = page.getByRole('checkbox', { name: 'One line per trip' });
    await groupToggle.uncheck();
    await expect(page.getByRole('row').filter({ hasText: expenseName })).toBeVisible();

    // Capture dates, references, country, search, sort and grouping.
    await page.getByLabel('From').fill('2026-01-01');
    await page.getByLabel('To').fill('2026-12-31');
    await page.getByLabel('Category', { exact: true }).selectOption(String(category.id));
    await page.getByLabel('Payment method', { exact: true }).selectOption(String(payment.id));
    await page.getByLabel('Trip', { exact: true }).selectOption(String(trip.id));
    await page.getByLabel('Country', { exact: true }).selectOption('IT');
    await page.getByLabel('Search shop or notes').fill(expenseName);
    const amountHeader = page.locator('th.sortable').filter({ hasText: 'Amount' });
    await amountHeader.click();
    await amountHeader.click(); // amount ascending
    await expect(amountHeader).toContainText('▲');
    await groupToggle.check();
    await expect(groupToggle).toBeChecked();

    await openViews(page);
    await page.getByRole('button', { name: 'Save current view' }).click();
    const saveDialog = page.getByRole('dialog', { name: 'Save view' });
    await expect(saveDialog).toBeVisible();
    await saveDialog.getByLabel('Name').fill('  Italy 2026  ');
    await saveDialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText('Saved “Italy 2026”')).toBeVisible();
    await expect(page.getByRole('button', { name: /^Views/ })).toContainText('Views (1)');

    // Server-side persistence: the view is back after a full reload.
    await page.reload();
    await openViews(page);
    await expect(page.getByRole('button', { name: 'Italy 2026', exact: true })).toBeVisible();

    // Change the live state, then apply the view and check every restored field.
    await page.getByRole('button', { name: 'Clear filters' }).click();
    await page.getByLabel('Search shop or notes').fill('');
    await groupToggle.uncheck();
    await openViews(page);
    await page.getByRole('button', { name: 'Italy 2026', exact: true }).click();

    await expect.poll(() => page.url()).toContain(`category_id=${category.id}`);
    expect(page.url()).toContain(`payment_method_id=${payment.id}`);
    expect(page.url()).toContain(`trip_id=${trip.id}`);
    expect(page.url()).toContain('start=2026-01-01');
    expect(page.url()).toContain('end=2026-12-31');
    expect(page.url()).toContain('country=IT');
    await expect(page.getByLabel('From')).toHaveValue('2026-01-01');
    await expect(page.getByLabel('To')).toHaveValue('2026-12-31');
    await expect(page.getByLabel('Category', { exact: true })).toHaveValue(String(category.id));
    await expect(page.getByLabel('Payment method', { exact: true })).toHaveValue(String(payment.id));
    await expect(page.getByLabel('Trip', { exact: true })).toHaveValue(String(trip.id));
    await expect(page.getByLabel('Country', { exact: true })).toHaveValue('IT');
    await expect(page.getByLabel('Search shop or notes')).toHaveValue(expenseName);
    await expect(groupToggle).toBeChecked();
    await expect(amountHeader).toContainText('▲');
    await expect(page.getByRole('row').filter({ hasText: expenseName })).toBeVisible();

    // A second view lets us exercise keyboard-operable reordering.
    await putViews(request, [
      {
        name: 'Italy 2026',
        filters: {
          start: '2026-01-01',
          end: '2026-12-31',
          category_id: category.id,
          payment_method_id: payment.id,
          trip_id: trip.id,
          country: 'IT',
        },
        search: expenseName,
        sort: 'amount',
        dir: 'asc',
        group_trips: true,
      },
      { name: 'Second view', filters: { start: '2026-02-01' } },
    ]);
    await page.reload();
    await openViews(page);
    const rows = page.locator('.views-list li');
    await expect(rows.nth(0)).toContainText('Italy 2026');
    await expect(rows.nth(1)).toContainText('Second view');
    const moveUp = page.getByRole('button', { name: 'Move Second view up' });
    await moveUp.focus();
    await page.keyboard.press('Enter');
    await expect(rows.nth(0)).toContainText('Second view');
    await expect(rows.nth(1)).toContainText('Italy 2026');

    // Reorder persists across reload.
    await page.reload();
    await openViews(page);
    await expect(rows.nth(0)).toContainText('Second view');
    await expect(rows.nth(1)).toContainText('Italy 2026');

    // Rename from the row.
    const italyRow = page.locator('.views-list li').filter({ hasText: 'Italy 2026' });
    await italyRow.getByRole('button', { name: 'Rename' }).click();
    const renameDialog = page.getByRole('dialog', { name: 'Rename view' });
    await expect(renameDialog.getByLabel('Name')).toHaveValue('Italy 2026');
    await renameDialog.getByLabel('Name').fill('Italy renamed');
    await renameDialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText('Renamed to “Italy renamed”')).toBeVisible();
    await page.reload();
    await openViews(page);
    await expect(page.getByRole('button', { name: 'Italy renamed', exact: true })).toBeVisible();

    // Delete with confirmation.
    const secondRow = page.locator('.views-list li').filter({ hasText: 'Second view' });
    await secondRow.getByRole('button', { name: 'Delete' }).click();
    const deleteDialog = page.getByRole('dialog', { name: 'Delete saved view' });
    await expect(deleteDialog).toContainText('Second view');
    await deleteDialog.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(page.getByText('Deleted “Second view”')).toBeVisible();
    await openViews(page);
    await expect(page.locator('.views-list li')).toHaveCount(1);

    // Delete the referenced rows behind the view's back, then apply it.
    const deleteCategory = await request.delete(`/api/categories/${category.id}?move_to=${groceries.id}`, {
      headers: HEADERS,
    });
    expect(deleteCategory.ok(), await deleteCategory.text()).toBeTruthy();
    const deletePayment = await request.delete(`/api/payment_methods/${payment.id}`, {
      headers: HEADERS,
    });
    expect(deletePayment.ok(), await deletePayment.text()).toBeTruthy();
    const deleteTrip = await request.delete(`/api/trips/${trip.id}`, { headers: HEADERS });
    expect(deleteTrip.ok(), await deleteTrip.text()).toBeTruthy();

    await page.reload();
    await openViews(page);
    await page.getByRole('button', { name: 'Italy renamed', exact: true }).click();
    const notice = page.locator('.banner');
    await expect(notice).toContainText(`category #${category.id}`);
    await expect(notice).toContainText(`payment method #${payment.id}`);
    await expect(notice).toContainText(`trip #${trip.id}`);
    await expect(notice).toContainText('rest of the view was applied');
    await expect.poll(() => page.url()).not.toContain('category_id=');
    await expect.poll(() => page.url()).not.toContain('payment_method_id=');
    await expect.poll(() => page.url()).not.toContain('trip_id=');
    // The list remains usable with the remaining valid filters.
    await expect(page.locator('table')).toBeVisible();
    await expect(page.getByLabel('Search shop or notes')).toHaveValue(expenseName);
    await notice.getByRole('button', { name: 'Dismiss' }).click();
    await expect(notice).toHaveCount(0);
  } finally {
    await putViews(request, []);
    await request.delete(`/api/expenses/${expense.id}`, { headers: HEADERS });
    await request.delete(`/api/categories/${category.id}`, { headers: HEADERS });
    await request.delete(`/api/payment_methods/${payment.id}`, { headers: HEADERS });
    await request.delete(`/api/trips/${trip.id}`, { headers: HEADERS });
  }
});

test('saved view name validation and the 20-view cap show inline errors', async ({ page, request }) => {
  await putViews(request, [{ name: 'Existing', filters: {} }]);
  try {
    await page.goto('/#/expenses');
    await openViews(page);
    await page.getByRole('button', { name: 'Save current view' }).click();
    const dialog = page.getByRole('dialog', { name: 'Save view' });
    const name = dialog.getByLabel('Name');

    await name.fill('Existing');
    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByRole('alert')).toContainText('already exists');

    await name.fill('x'.repeat(41));
    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByRole('alert')).toContainText('at most 40');

    await name.fill('   ');
    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByRole('alert')).toContainText('Enter a name');
    await dialog.getByRole('button', { name: 'Cancel' }).click();

    await putViews(
      request,
      Array.from({ length: 20 }, (_, i) => ({ name: `View ${i + 1}`, filters: {} })),
    );
    await page.reload();
    await openViews(page);
    await page.getByRole('button', { name: 'Save current view' }).click();
    await dialog.getByLabel('Name').fill('One too many');
    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(dialog.getByRole('alert')).toContainText('at most 20 views');
  } finally {
    await putViews(request, []);
  }
});

test.describe('mobile Views UI', () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test('is usable in a phone viewport and has no serious/critical axe violations', async ({ page, request }) => {
    await putViews(request, [{ name: 'Phone view', filters: { start: '2026-01-01' } }]);
    try {
      await page.goto('/#/expenses');
      await expect(page.locator('.shell.mobile')).toBeVisible();
      await openViews(page);
      const panel = page.getByRole('region', { name: 'Saved views' });
      const box = await panel.boundingBox();
      expect(box).not.toBeNull();
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(390);
      await expect(page.getByRole('button', { name: 'Phone view', exact: true })).toBeVisible();

      const axe = () => new AxeBuilder({ page }).withTags(TAGS).disableRules(['color-contrast']);
      const panelResults = await axe().include('#saved-views-panel').analyze();
      expect(seriousViolations(panelResults.violations), 'axe on Views panel').toEqual([]);

      await page.getByRole('button', { name: 'Save current view' }).click();
      await expect(page.getByRole('dialog', { name: 'Save view' })).toBeVisible();
      const dialogResults = await axe().include('.modal').analyze();
      expect(seriousViolations(dialogResults.violations), 'axe on Save view dialog').toEqual([]);

      await page.getByLabel('Name').fill('Phone saved');
      await page.getByRole('button', { name: 'Save', exact: true }).click();
      await expect(page.getByText('Saved “Phone saved”')).toBeVisible();
      await openViews(page);
      await expect(page.getByRole('button', { name: 'Phone saved', exact: true })).toBeVisible();
    } finally {
      await putViews(request, []);
    }
  });
});
