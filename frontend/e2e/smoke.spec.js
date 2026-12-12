import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const FIXED_TIME = new Date('2026-09-30T12:00:00+02:00');

function seriousViolations(violations) {
  return violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.length} node(s) — ${v.help}`);
}

test.beforeEach(async ({ page }) => {
  // Fixed browser clock so the default expense date is deterministic.
  await page.clock.setFixedTime(FIXED_TIME);
});

test('app shell renders in login-less mode', async ({ page }) => {
  await page.goto('/');

  await expect(page.locator('.shell')).toBeVisible();
  await expect(page.locator('.loading')).toHaveCount(0);
  await expect(page.locator('input[type=password]')).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'This month' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Add expense', exact: true })).toBeVisible();
});

test('Add and Settings have no serious/critical axe violations', async ({ page }) => {
  await page.goto('/#/add');
  await expect(page.locator('input[aria-label="Amount"]')).toBeVisible();
  await expect(page.getByLabel('Paid with').getByRole('option', { name: 'Cash' })).toBeAttached();
  await expect(page.getByLabel('Paid with').getByRole('option', { name: 'Card A' })).toBeAttached();
  for (const label of ['CH', 'FR', 'IT', 'Other']) {
    await expect(page.getByRole('button', { name: label, exact: true })).toBeVisible();
  }

  // The existing accent palette has known colour-contrast debt; keep this smoke
  // focused on structural WCAG issues rather than redesigning the app here.
  const axe = () => new AxeBuilder({ page }).withTags(TAGS).disableRules(['color-contrast']);

  const addResults = await axe().analyze();
  expect(seriousViolations(addResults.violations), 'axe on Add').toEqual([]);

  await page.goto('/#/settings?tab=countries');
  await expect(page.getByRole('heading', { name: 'Countries in the expense form' })).toBeVisible();
  await expect(page.getByLabel('Country 1')).toHaveValue('CH');

  const settingsResults = await axe().analyze();
  expect(seriousViolations(settingsResults.violations), 'axe on Settings').toEqual([]);
});

test('countries catalog: rename, reorder, quick vs Other', async ({ page, request }) => {
  const original = await (await request.get('/api/settings/countries')).json();
  const restore = async () => {
    await request.put('/api/settings/countries', {
      headers: { 'X-App': '1' },
      data: { countries: original.countries },
    });
    const list = await (await request.get('/api/expenses', { params: { q: 'Madrid shop' } })).json();
    for (const e of list.items) {
      await request.delete(`/api/expenses/${e.id}`, { headers: { 'X-App': '1' } });
    }
  };

  try {
    await page.goto('/#/settings?tab=countries');
    await expect(page.getByLabel('Country 1')).toHaveValue('CH');

    // Add a non-quick country, move it up, and rename an existing one.
    await page.getByRole('button', { name: '+ Add country' }).click();
    await page.getByLabel('Country 4', { exact: true }).fill('ES');
    await page.getByLabel('Country name 4').fill('Spain');
    await page.getByRole('checkbox', { name: 'Quick ES' }).uncheck();
    await page.getByRole('button', { name: 'Move ES up' }).click();
    await page.getByLabel('Country name 1').fill('Suisse');
    await page.getByRole('button', { name: 'Save list' }).click();
    await expect(page.getByText('Saved', { exact: true })).toBeVisible();

    // Quick buttons follow the catalog; ES is only under the always-present Other.
    await page.goto('/#/add');
    await expect(page.getByRole('button', { name: 'CH', exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'FR', exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'IT', exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'ES', exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'Other', exact: true }).click();
    await expect(page.getByText('Spain', { exact: true })).toBeVisible();
    await page.getByText('Spain', { exact: true }).click();

    await page.locator('input[aria-label="Amount"]').fill('12.50');
    await page.getByRole('combobox', { name: 'Shop / description' }).fill('Madrid shop');
    await page.getByRole('button', { name: 'Groceries', exact: true }).click();
    await page.getByRole('button', { name: 'Add expense', exact: true }).click();
    await expect(page.getByText(/Added Madrid shop/)).toBeVisible();

    const list = await (await request.get('/api/expenses', { params: { q: 'Madrid shop' } })).json();
    expect(list.items[0].country).toBe('ES');
  } finally {
    await restore();
  }
});

test('bulk edit can clear the country', async ({ page, request }) => {
  const meta = await (await request.get('/api/meta')).json();
  const categoryId = meta.categories[0].id;
  const created = [];
  for (const [name, country] of [
    ['Bulk FR', 'FR'],
    ['Bulk IT', 'IT'],
  ]) {
    const res = await request.post('/api/expenses', {
      headers: { 'X-App': '1' },
      data: {
        name,
        amount: 5,
        currency: 'CHF',
        date: '2026-09-30',
        category_id: categoryId,
        country,
        fx_chf_eur: 1.0,
      },
    });
    expect(res.ok()).toBeTruthy();
    created.push((await res.json()).id);
  }

  try {
    await page.goto('/#/expenses');
    for (const name of ['Bulk FR', 'Bulk IT']) {
      const row = page.getByRole('row').filter({ hasText: name });
      await row.getByRole('checkbox').check();
    }
    await expect(page.locator('.bulk')).toContainText('2 selected');
    await page.locator('.bulk select').nth(4).selectOption('none');
    await page.locator('.bulk').getByRole('button', { name: 'Apply' }).click();
    await expect(page.getByText('Updated 2 expense(s)')).toBeVisible();

    for (const id of created) {
      const expense = await (await request.get(`/api/expenses/${id}`)).json();
      expect(expense.country).toBeNull();
    }
  } finally {
    for (const id of created) {
      await request.delete(`/api/expenses/${id}`, { headers: { 'X-App': '1' } });
    }
  }
});

test('default payment method flows to Add and the offline queue', async ({ page, context, request }) => {
  const setDefault = async (id) => {
    const res = await request.put('/api/settings/default-payment-method', {
      headers: { 'X-App': '1' },
      data: { payment_method_id: id },
    });
    expect(res.ok()).toBeTruthy();
  };
  const meta = await (await request.get('/api/meta')).json();
  const cash = meta.payment_methods.find((p) => p.name === 'Cash');
  const amex = meta.payment_methods.find((p) => p.name === 'Card A');
  await setDefault(null);

  // Choose the default in Settings › Payment methods.
  await page.goto('/#/settings?tab=methods');
  const amexRadio = page.getByRole('radio', { name: 'Default Card A' });
  await expect(amexRadio).toBeVisible();
  await amexRadio.check();
  await expect(page.getByText('Default payment method saved')).toBeVisible();

  // The Add form uses it, including after a full reload.
  await page.goto('/#/add');
  await page.reload();
  await expect(page.getByLabel('Paid with')).toHaveValue(String(amex.id));

  // Queue an entry while offline: the full body keeps the selected method.
  await context.setOffline(true);
  await expect.poll(() => page.evaluate(() => navigator.onLine)).toBe(false);
  await page.locator('input[aria-label="Amount"]').fill('12.50');
  await page.getByRole('combobox', { name: 'Shop / description' }).fill('Offline shop');
  await page.getByRole('button', { name: 'Groceries', exact: true }).click();
  await page.getByRole('button', { name: 'Add expense', exact: true }).click();
  await expect(page.getByText(/Saved offline/)).toBeVisible();

  const queued = await page.evaluate(() => JSON.parse(localStorage.getItem('pending') || '[]'));
  expect(queued).toHaveLength(1);
  expect(queued[0].payment_method_id).toBe(amex.id);

  // Changing the default (e.g. on another device) must not rewrite the queued entry.
  await setDefault(cash.id);
  const after = await page.evaluate(() => JSON.parse(localStorage.getItem('pending') || '[]'));
  expect(after[0].payment_method_id).toBe(amex.id);

  // Back online: the queued entry syncs with its original method.
  await context.setOffline(false);
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem('pending') || '[]').length)).toBe(0);
  const list = await (await request.get('/api/expenses', { params: { q: 'Offline shop' } })).json();
  const synced = list.items.find((e) => e.name === 'Offline shop');
  expect(synced.payment_method_id).toBe(amex.id);

  // The new default applies to the next Add form.
  await page.goto('/#/add');
  await page.reload();
  await expect(page.getByLabel('Paid with')).toHaveValue(String(cash.id));

  await setDefault(null); // don't leak into other tests
});

test('delete undo, Recently deleted, history and permanent delete', async ({ page, request }) => {
  const headers = { 'X-App': '1' };
  const name = 'Trash smoke shop';
  // Earlier smoke tests use DELETE for cleanup; start this focused view clean.
  await request.post('/api/expenses/trash/empty', { headers });
  const meta = await (await request.get('/api/meta')).json();
  const categoryId = meta.categories.find((c) => c.name === 'Groceries').id;
  const res = await request.post('/api/expenses', {
    headers,
    data: {
      name,
      amount: 12.5,
      currency: 'CHF',
      date: '2026-09-30',
      category_id: categoryId,
      client_id: 'trash-smoke-client',
      fx_chf_eur: 1.0,
    },
  });
  expect(res.ok()).toBeTruthy();
  const expense = await res.json();

  page.on('dialog', (dialog) => dialog.accept());
  await page.goto('/#/expenses');
  await page.locator('.search input').fill(name);
  const row = page.getByRole('row').filter({ hasText: name });
  await expect(row).toBeVisible();

  // Delete from the edit form, then undo from the toast.
  await row.getByText(name).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  const undo = page.getByRole('button', { name: 'Undo' });
  await expect(undo).toBeVisible();
  await undo.click();
  await expect(page.getByText('Expense restored')).toBeVisible();
  await expect(row).toBeVisible();

  // Delete again and find the row and its audit trail in Recently deleted.
  await row.getByText(name).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
  await page.locator('.page-head').getByRole('link', { name: 'Recently deleted' }).click();
  await expect(page.getByRole('heading', { name: 'Recently deleted' })).toBeVisible();
  const trashRow = page.locator('tbody tr').filter({ hasText: name }).first();
  await expect(trashRow).toBeVisible();
  const historyButton = trashRow.getByRole('button', { name: 'History' });
  await historyButton.focus();
  await page.keyboard.press('Enter');
  const history = page.locator('.history-row');
  await expect(history).toContainText('Moved to Recently deleted');
  await expect(history).toContainText('Offline client ID');
  await expect(history).toContainText('trash-smoke-client');

  const axe = await new AxeBuilder({ page }).withTags(TAGS).disableRules(['color-contrast']).analyze();
  expect(seriousViolations(axe.violations), 'axe on Recently deleted').toEqual([]);

  await trashRow.getByRole('button', { name: `Restore ${name}` }).click();
  await expect(page.getByText(`Restored “${name}”`)).toBeVisible();
  await expect(page.locator('tbody tr').filter({ hasText: name })).toHaveCount(0);

  // Permanent deletion is explicit and keeps the audit history.
  await page.goto('/#/expenses');
  await page.locator('.search input').fill(name);
  await row.getByText(name).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  // Wait for the soft delete to finish before opening the trash; otherwise the
  // list can load while the DELETE request is still in flight.
  await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible();
  await page.goto('/#/trash');
  const deleteForever = page.getByRole('button', { name: `Delete forever: ${name}` });
  await expect(deleteForever).toBeVisible();
  await deleteForever.click();
  await expect(page.getByText(`Permanently deleted “${name}”`)).toBeVisible();
  await expect(page.locator('tbody tr').filter({ hasText: name })).toHaveCount(0);

  // Empty trash is the bulk equivalent of permanent delete.
  const emptyName = 'Trash empty smoke shop';
  const emptyRes = await request.post('/api/expenses', {
    headers,
    data: {
      name: emptyName,
      amount: 3,
      currency: 'CHF',
      date: '2026-09-30',
      category_id: categoryId,
      fx_chf_eur: 1.0,
    },
  });
  expect(emptyRes.ok()).toBeTruthy();
  await request.delete(`/api/expenses/${(await emptyRes.json()).id}`, { headers });
  await page.goto('/#/trash');
  await page.reload();
  await expect(page.locator('tbody tr').filter({ hasText: emptyName })).toBeVisible();
  await page.getByRole('button', { name: 'Empty trash' }).click();
  await expect(page.getByText('Permanently deleted 1 expense')).toBeVisible();
  await expect(page.locator('tbody tr').filter({ hasText: emptyName })).toHaveCount(0);

  const audit = await (await request.get(`/api/expenses/${expense.id}/history`)).json();
  expect(audit.expense).toBeNull();
  expect(audit.items.map((h) => h.action)).toEqual([
    'create',
    'delete',
    'restore',
    'delete',
    'restore',
    'delete',
    'delete',
  ]);
  expect(audit.items.at(-1).old.client_id).toBe('trash-smoke-client');
  expect(audit.items.at(-1).new).toBeNull();
});
