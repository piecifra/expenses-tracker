import { render, screen, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Expenses from './Expenses.svelte';
import { app } from '../lib/state.svelte.js';
import { route } from '../lib/router.svelte.js';
import { jsonResponse, makeMeta } from '../test-fixtures.js';

function setCurrencies(primary, secondary, mode = secondary ? 'dual' : 'single') {
  app.meta = makeMeta();
  app.meta.currencies = {
    ...app.meta.currencies,
    primary,
    secondary,
    mode,
    enabled: secondary ? [primary, secondary] : [primary],
  };
  app.ccy = primary;
}

function rows() {
  return [
    {
      id: 1,
      date: '2026-09-10',
      name: 'Coffee',
      category: 'Food',
      category_color: '#e17055',
      amount: 100,
      currency: 'USD',
      amount_display: 100,
      amount_alt: 90,
      payment_method: 'Cash',
      trip: null,
      notes: null,
    },
    {
      id: 2,
      date: '2026-09-11',
      name: 'Old euro shop',
      category: 'Groceries',
      category_color: '#00b894',
      amount: 50,
      currency: 'EUR',
      amount_display: 55,
      amount_alt: 54,
      payment_method: 'Card A',
      trip: null,
      notes: null,
    },
  ];
}

function stubApi(payload) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url) => {
      const path = String(url);
      if (path.startsWith('/api/settings/saved-expense-views')) return jsonResponse({ views: [] });
      if (path.startsWith('/api/expenses')) return jsonResponse({ items: rows(), total: 2, expenses: 2, ...payload });
      return jsonResponse({});
    }),
  );
}

beforeEach(() => {
  route.path = '/expenses';
  route.query = {};
  app.isMobile = false;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Expenses currency surfaces', () => {
  it('shows one primary amount column in single-currency mode', async () => {
    setCurrencies('USD', null);
    stubApi({ sum_display: 155, sum_alt: 155, period_sum_display: 0, period_sum_alt: 0 });
    render(Expenses);

    await waitFor(() => expect(screen.getByText('Coffee')).toBeInTheDocument());
    const headers = screen.getAllByRole('columnheader').map((th) => th.textContent.trim());
    expect(headers.filter((h) => h === 'Amount')).toHaveLength(1);
    expect(headers).not.toContain('USD');

    expect(document.body.textContent).toMatch(/155\.00\s*USD/);
    expect(document.body.textContent).not.toMatch(/155\.00\s*EUR/);
    // The historical EUR row keeps its recorded currency and original amount.
    expect(document.body.textContent).toMatch(/recorded 50\.00/);
    expect(screen.getByText('EUR')).toBeInTheDocument();
    expect(screen.queryByText(/CHF/)).not.toBeInTheDocument();
  });

  it('renders an em dash when the API total is unavailable', async () => {
    setCurrencies('USD', null);
    stubApi({ sum_display: null, sum_alt: null, period_sum_display: null, period_sum_alt: null });
    render(Expenses);

    await waitFor(() => expect(screen.getByText('Coffee')).toBeInTheDocument());
    const summary = document.querySelector('.summary');
    expect(summary.textContent).toContain('–');
    expect(summary.textContent).not.toMatch(/0\.00\s*USD/);
  });

  it('keeps the two-currency columns and configured pair totals in dual mode', async () => {
    setCurrencies('USD', 'GBP');
    stubApi({ sum_display: 155, sum_alt: 144, period_sum_display: 0, period_sum_alt: 0 });
    render(Expenses);

    await waitFor(() => expect(screen.getByText('Coffee')).toBeInTheDocument());
    const headers = screen.getAllByRole('columnheader').map((th) => th.textContent.trim());
    expect(headers).toContain('Amount');
    expect(headers).toContain('USD');
    expect(document.body.textContent).toMatch(/155\.00\s*USD/);
    expect(document.body.textContent).toMatch(/144\.00\s*GBP/);

    // Switching the display currency uses the API alt totals and row amounts.
    app.ccy = 'GBP';
    await tick();
    expect(document.body.textContent).toMatch(/144\.00\s*GBP/);
    expect(document.body.textContent).toMatch(/155\.00\s*USD/);
    expect(document.body.textContent).toContain('90.00');
  });
});
