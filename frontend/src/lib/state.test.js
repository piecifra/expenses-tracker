import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  app,
  createExpense,
  enabledCurrencies,
  flushQueue,
  inCcy,
  inCcyUnavailable,
  isSingle,
  loadMeta,
  otherCcy,
  pendingItems,
  setCcy,
  toggleCcy,
} from './state.svelte.js';
import { jsonResponse, makeMeta } from '../test-fixtures.js';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('currency state', () => {
  it('toggles between configured currencies in dual mode', () => {
    localStorage.clear();
    app.meta = makeMeta();
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: 'GBP',
      mode: 'dual',
      enabled: ['USD', 'GBP'],
    };
    app.ccy = 'USD';

    expect(isSingle()).toBe(false);
    expect(enabledCurrencies()).toEqual(['USD', 'GBP']);
    expect(otherCcy()).toBe('GBP');
    expect(setCcy('GBP')).toBe(true);
    expect(app.ccy).toBe('GBP');
    expect(JSON.parse(localStorage.getItem('ccy'))).toBe('GBP');
    toggleCcy();
    expect(app.ccy).toBe('USD');
    expect(setCcy('EUR')).toBe(false);
    expect(app.ccy).toBe('USD');
  });

  it('forces primary and makes the toggle a no-op in single mode', () => {
    localStorage.clear();
    app.meta = makeMeta();
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: null,
      mode: 'single',
      enabled: ['USD'],
    };
    app.ccy = 'EUR';

    expect(isSingle()).toBe(true);
    expect(otherCcy()).toBe(null);
    expect(setCcy('EUR')).toBe(false);
    app.ccy = 'USD';
    toggleCcy();
    expect(app.ccy).toBe('USD');
  });

  it('uses API display amounts first and falls back to canonical fields', () => {
    app.meta = makeMeta();
    app.ccy = 'CHF';
    expect(inCcy({ amount_display: 12, amount_alt: 11, amount_chf: 10, amount_eur: 9 })).toBe(12);
    app.ccy = 'EUR';
    expect(inCcy({ amount_display: 12, amount_alt: 11, amount_chf: 10, amount_eur: 9 })).toBe(11);
    expect(inCcy({ amount_chf: 10, amount_eur: 9 })).toBe(9);
    app.ccy = 'CHF';
    expect(inCcy({ amount_chf: 10, amount_eur: 9 })).toBe(10);
  });

  it('returns null when the selected converted field is present but unavailable', () => {
    app.meta = makeMeta();
    app.ccy = 'CHF';
    expect(inCcy({ amount_display: null, amount_alt: 11, amount_chf: 10, amount_eur: 9 })).toBe(null);
    expect(inCcyUnavailable({ amount_display: null, amount_display_unavailable: true })).toBe(true);

    app.ccy = 'EUR';
    expect(inCcy({ amount_display: 12, amount_alt: null, amount_chf: 10, amount_eur: 9 })).toBe(null);
    expect(inCcyUnavailable({ amount_alt: null, amount_alt_unavailable: true })).toBe(true);
  });

  it('only falls back to legacy canonical amounts when the display field is absent', () => {
    app.meta = makeMeta();
    app.ccy = 'CHF';
    expect(inCcy({ amount_chf: 10, amount_eur: 9 })).toBe(10);
    app.ccy = 'EUR';
    expect(inCcy({ amount_chf: 10, amount_eur: 9 })).toBe(9);
    // A present-but-null value must never be replaced by the other canonical
    // amount, even when the API did not add the explicit flag.
    expect(inCcy({ amount_alt: null, amount_chf: 10, amount_eur: 9 })).toBe(null);
  });

  it('marks a legacy canonical null as unavailable when display fields are absent', () => {
    app.meta = makeMeta();
    app.ccy = 'CHF';
    expect(inCcy({ amount_chf: null, amount_eur: null })).toBe(null);
    expect(inCcyUnavailable({ amount_chf: null, amount_eur: 9 })).toBe(true);
    expect(inCcyUnavailable({ amount_chf: 10, amount_eur: 9 })).toBe(false);

    app.ccy = 'EUR';
    expect(inCcyUnavailable({ amount_chf: 10, amount_eur: null })).toBe(true);
    expect(inCcyUnavailable({ amount_chf: 10, amount_eur: 9 })).toBe(false);
    // Rows with no canonical fields at all are not "unavailable".
    expect(inCcyUnavailable({ amount: 10, currency: 'CHF' })).toBe(false);
  });

  it('reconciles a persisted disabled currency to primary after loading meta', async () => {
    localStorage.clear();
    localStorage.setItem('ccy', JSON.stringify('EUR'));
    app.ccy = 'EUR';
    const meta = makeMeta();
    meta.currencies = {
      ...meta.currencies,
      primary: 'USD',
      secondary: null,
      mode: 'single',
      enabled: ['USD'],
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse(meta)),
    );

    await loadMeta();

    expect(app.ccy).toBe('USD');
    expect(JSON.parse(localStorage.getItem('ccy'))).toBe('USD');
  });
});

describe('offline queue', () => {
  it('keeps the full body, including the selected payment method', async () => {
    localStorage.clear();
    app.meta = makeMeta();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('offline');
      }),
    );
    const payload = {
      name: 'Offline shop',
      amount: 12.5,
      currency: 'CHF',
      date: '2026-09-30',
      category_id: 1,
      payment_method_id: 2,
    };

    const { queued } = await createExpense(payload);
    expect(queued).toBe(true);
    const [body] = pendingItems();
    expect(body).toMatchObject(payload);
    expect(body.client_id).toBeTruthy();

    // Changing the default later must not rewrite the queued entry.
    app.meta.defaults.payment_method_id = 1;
    expect(pendingItems()[0].payment_method_id).toBe(2);
  });

  it('syncs the queued body unchanged', async () => {
    localStorage.clear();
    const sent = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url, opts) => {
        sent.push({ url: String(url), body: JSON.parse(opts.body) });
        return jsonResponse({ id: 1, name: 'Offline shop' });
      }),
    );
    localStorage.setItem(
      'pending',
      JSON.stringify([{ name: 'Offline shop', amount: 5, payment_method_id: 2, client_id: 'queued-1' }]),
    );
    app.pending = 1;

    await flushQueue();

    expect(sent).toHaveLength(1);
    expect(sent[0].url).toBe('/api/expenses');
    expect(sent[0].body.payment_method_id).toBe(2);
    expect(pendingItems()).toEqual([]);
  });

  it('treats a queued save with an unavailable conversion as synced, not failed', async () => {
    localStorage.clear();
    app.meta = makeMeta();
    app.toast = null;
    const entry = {
      name: 'Offline no-rate shop',
      amount: 7.5,
      currency: 'CHF',
      date: '2026-09-30',
      category_id: 1,
      client_id: 'queued-fx',
    };
    localStorage.setItem('pending', JSON.stringify([entry]));
    app.pending = 1;
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ id: 9, fx_unavailable: true })),
    );

    await flushQueue();

    expect(pendingItems()).toEqual([]);
    expect(JSON.parse(localStorage.getItem('failed') || '[]')).toEqual([]);
    expect(app.toast?.kind).toBe('warn');
    expect(app.toast?.msg).toMatch(/saved; exchange rate unavailable, conversion pending/i);
  });

  it('moves an offline entry whose currency became disabled to the failed list unchanged', async () => {
    localStorage.clear();
    app.meta = makeMeta();
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: null,
      mode: 'single',
      enabled: ['USD'],
    };
    const entry = {
      name: 'Old currency shop',
      amount: 7.5,
      currency: 'EUR',
      date: '2026-09-30',
      category_id: 1,
      client_id: 'queued-old',
    };
    localStorage.setItem('pending', JSON.stringify([entry]));
    app.pending = 1;
    const fetchSpy = vi.fn(async () => jsonResponse({ id: 1 }));
    vi.stubGlobal('fetch', fetchSpy);

    await flushQueue();

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(pendingItems()).toEqual([]);
    const failed = JSON.parse(localStorage.getItem('failed'));
    expect(failed).toHaveLength(1);
    expect(failed[0]).toMatchObject(entry);
    expect(failed[0].error).toMatch(/no longer enabled/i);
    expect(app.toast?.kind).toBe('err');
  });
});
