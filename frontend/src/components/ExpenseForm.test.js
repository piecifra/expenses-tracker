import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ExpenseForm from './ExpenseForm.svelte';
import { app, pendingItems } from '../lib/state.svelte.js';
import { jsonResponse, makeMeta } from '../test-fixtures.js';

beforeEach(() => {
  app.meta = makeMeta();
  app.online = false;
  app.isMobile = false;
});

describe('ExpenseForm currencies', () => {
  it('hides the selector and FX UI and saves in primary in single mode', async () => {
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'CHF',
      secondary: null,
      mode: 'single',
      enabled: ['CHF'],
    };
    app.meta.defaults.currency = 'EUR'; // stale default must not leak into a new entry
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('offline');
      }),
    );
    render(ExpenseForm);

    expect(screen.queryByRole('button', { name: 'EUR', exact: true })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Currency: CHF')).toBeInTheDocument();

    await fireEvent.click(screen.getByRole('button', { name: /Notes, spread over days/ }));
    expect(screen.queryByText(/Exchange rate override/)).not.toBeInTheDocument();

    await fireEvent.input(screen.getByLabelText('Amount'), { target: { value: '12.50' } });
    await fireEvent.input(screen.getByLabelText('Shop / description'), { target: { value: 'Single shop' } });
    await fireEvent.click(screen.getByRole('button', { name: /Groceries/ }));
    await fireEvent.click(screen.getByRole('button', { name: 'Add expense' }));

    await waitFor(() => expect(pendingItems()).toHaveLength(1));
    expect(pendingItems()[0].currency).toBe('CHF');
  });

  it('shows the configured pair and labels the manual rate in dual mode', async () => {
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: 'GBP',
      mode: 'dual',
      enabled: ['USD', 'GBP'],
    };
    app.meta.defaults.currency = 'GBP';
    render(ExpenseForm);

    expect(screen.getByRole('button', { name: 'USD', exact: true })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'GBP', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    await fireEvent.click(screen.getByRole('button', { name: /Notes, spread over days/ }));
    expect(screen.getByText('Exchange rate override (GBP per USD, optional)')).toBeInTheDocument();
  });
});

describe('ExpenseForm unavailable FX', () => {
  function missingRateMeta() {
    const meta = makeMeta();
    meta.currencies = {
      ...meta.currencies,
      primary: 'CHF',
      secondary: 'USD',
      mode: 'dual',
      enabled: ['CHF', 'USD'],
    };
    meta.defaults.currency = 'CHF';
    return meta;
  }

  it('shows the unavailable conversion preview and still allows saving', async () => {
    app.meta = missingRateMeta();
    app.online = true;
    const fetchSpy = vi.fn(async (url) => {
      if (String(url).includes('/api/fx')) {
        return jsonResponse({
          date: '2026-09-30',
          base: 'CHF',
          quote: 'USD',
          rate: null,
          source: 'unavailable',
          available: false,
        });
      }
      return jsonResponse({
        id: 42,
        name: 'No rate shop',
        amount: 100,
        currency: 'CHF',
        fx_unavailable: true,
      });
    });
    vi.stubGlobal('fetch', fetchSpy);
    render(ExpenseForm);

    await fireEvent.input(screen.getByLabelText('Amount'), { target: { value: '100' } });
    await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
    expect(await screen.findByText(/Exchange rate unavailable/i)).toBeInTheDocument();

    await fireEvent.input(screen.getByLabelText('Shop / description'), {
      target: { value: 'No rate shop' },
    });
    await fireEvent.click(screen.getByRole('button', { name: /Groceries/ }));
    await fireEvent.click(screen.getByRole('button', { name: 'Add expense' }));

    await waitFor(() => expect(app.toast?.kind).toBe('warn'));
    expect(app.toast?.msg).toMatch(/conversion pending/i);
  });

  it('shows the unavailable state when editing an affected row', () => {
    app.meta = missingRateMeta();
    app.online = false;
    render(ExpenseForm, {
      props: {
        expense: {
          id: 7,
          name: 'Old no-rate shop',
          amount: 1000000,
          currency: 'USD',
          date: '2026-09-15',
          category_id: 1,
          payment_method_id: 1,
          country: 'CH',
          notes: '',
          days: null,
          covers_from: null,
          home_trip: 0,
          trip_id: null,
          fx_chf_eur: null,
          fx_unavailable: true,
          amount_display: null,
          amount_alt: null,
          amount_display_unavailable: true,
          amount_alt_unavailable: true,
        },
      },
    });

    expect(screen.getByText('Exchange rate unavailable')).toBeInTheDocument();
  });
});

describe('ExpenseForm country catalog', () => {
  it('shows quick buttons and always offers Other', () => {
    render(ExpenseForm);
    for (const code of ['CH', 'FR', 'IT']) {
      expect(screen.getByRole('button', { name: code, exact: true })).toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: 'Other', exact: true })).toBeInTheDocument();
  });

  it('lists non-quick catalog countries in the Other panel with free text', async () => {
    app.meta.country_catalog = [
      { code: 'CH', name: 'Switzerland', quick: true },
      { code: 'ES', name: 'Spain', quick: false },
    ];
    app.meta.known_countries = ['CH'];
    render(ExpenseForm);

    expect(screen.queryByRole('button', { name: 'ES', exact: true })).not.toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: 'Other', exact: true }));

    expect(screen.getByText('ES')).toBeInTheDocument();
    expect(screen.getByText('Spain')).toBeInTheDocument();
    expect(screen.getByLabelText('Other country')).toBeInTheDocument();
  });

  it('keeps historical/non-catalog values visible and editable under Other', () => {
    render(ExpenseForm, {
      props: {
        expense: {
          id: 1,
          name: 'Shop',
          amount: 10,
          currency: 'CHF',
          date: '2026-09-30',
          category_id: 1,
          payment_method_id: 1,
          country: 'DK',
          notes: '',
          days: null,
          covers_from: null,
          home_trip: 0,
          trip_id: null,
          fx_chf_eur: 1.07,
        },
      },
    });

    expect(screen.getByRole('button', { name: 'Other', exact: true })).toHaveClass('on');
    expect(screen.getByLabelText('Other country')).toHaveValue('DK');
  });
});
