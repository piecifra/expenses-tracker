import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Settings from './Settings.svelte';
import { app } from '../lib/state.svelte.js';
import { route } from '../lib/router.svelte.js';
import { jsonResponse, makeMeta } from '../test-fixtures.js';

beforeEach(() => {
  app.meta = makeMeta();
  app.isMobile = false;
  route.path = '/settings';
  route.query = { tab: 'countries' };
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Settings countries tab', () => {
  it('renders the configured countries and can add a row', async () => {
    render(Settings, { props: { onlogout: vi.fn() } });

    expect(await screen.findByRole('heading', { name: 'Countries in the expense form' })).toBeInTheDocument();
    expect(screen.getByLabelText('Country 1')).toHaveValue('CH');
    expect(screen.getByLabelText('Country 2')).toHaveValue('FR');
    expect(screen.getByLabelText('Country 3')).toHaveValue('IT');

    await fireEvent.click(screen.getByRole('button', { name: '+ Add country' }));
    expect(screen.getByLabelText('Country 4')).toHaveValue('');
  });

  it('renames, reorders and toggles quick, then saves the full catalog', async () => {
    const puts = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url, opts = {}) => {
        const path = String(url);
        if (path === '/api/meta') return jsonResponse(app.meta);
        if (path === '/api/settings/countries' && (opts.method || 'GET') === 'PUT') {
          const body = JSON.parse(opts.body);
          puts.push(body);
          app.meta = {
            ...app.meta,
            country_catalog: body.countries,
            known_countries: body.countries.filter((c) => c.quick).map((c) => c.code),
          };
          return jsonResponse({ countries: body.countries });
        }
        return jsonResponse({});
      }),
    );
    render(Settings, { props: { onlogout: vi.fn() } });

    await fireEvent.input(screen.getByLabelText('Country name 1'), { target: { value: 'Suisse' } });
    await fireEvent.click(screen.getByLabelText('Quick FR'));
    await fireEvent.click(screen.getByRole('button', { name: 'Move IT up' }));
    await fireEvent.click(screen.getByRole('button', { name: 'Move IT up' }));

    expect(screen.getByLabelText('Country 1')).toHaveValue('IT');
    expect(screen.getByLabelText('Country 2')).toHaveValue('CH');
    expect(screen.getByLabelText('Country 3')).toHaveValue('FR');
    expect(screen.getByText('Always available: non-quick countries and free text.')).toBeInTheDocument();

    await fireEvent.click(screen.getByRole('button', { name: 'Save list' }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0].countries).toEqual([
      { code: 'IT', name: 'Italy', quick: true },
      { code: 'CH', name: 'Suisse', quick: true },
      { code: 'FR', name: 'France', quick: false },
    ]);
  });
});

describe('Settings currencies', () => {
  function stubApi() {
    const puts = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url, opts = {}) => {
        const path = String(url);
        if (path === '/api/meta') return jsonResponse(app.meta);
        if (path === '/api/settings/currencies' && (opts.method || 'GET') === 'PUT') {
          const body = JSON.parse(opts.body);
          puts.push(body);
          const enabled = body.secondary ? [body.primary, body.secondary] : [body.primary];
          app.meta = {
            ...app.meta,
            currencies: {
              ...app.meta.currencies,
              primary: body.primary,
              secondary: body.secondary,
              mode: body.secondary ? 'dual' : 'single',
              enabled,
            },
          };
          return jsonResponse(app.meta.currencies);
        }
        return jsonResponse({});
      }),
    );
    return puts;
  }

  beforeEach(() => {
    route.query = { tab: 'currencies' };
    app.ccy = 'EUR';
  });

  it('lists supported currency names and saves primary with None as single mode', async () => {
    const puts = stubApi();
    render(Settings, { props: { onlogout: vi.fn() } });

    expect(await screen.findByRole('heading', { name: 'Currencies' })).toBeInTheDocument();
    expect(screen.getAllByRole('option', { name: 'USD — United States dollar' }).length).toBeGreaterThan(0);
    expect(screen.getByText(/Current mode:/)).toHaveTextContent('Two currencies');

    await fireEvent.change(screen.getByLabelText('Primary currency'), { target: { value: 'USD' } });
    await fireEvent.change(screen.getByLabelText('Secondary currency'), { target: { value: '' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save currencies' }));

    await waitFor(() => expect(puts).toEqual([{ primary: 'USD', secondary: null }]));
    await waitFor(() => expect(app.ccy).toBe('USD'));
    expect(await screen.findByText(/Current mode:/)).toHaveTextContent('Single currency');
    expect(app.toast?.msg).toContain('Currencies saved');
  });

  it('rejects a secondary currency equal to the primary', async () => {
    const puts = stubApi();
    render(Settings, { props: { onlogout: vi.fn() } });

    await screen.findByRole('heading', { name: 'Currencies' });
    await fireEvent.change(screen.getByLabelText('Primary currency'), { target: { value: 'EUR' } });
    await fireEvent.change(screen.getByLabelText('Secondary currency'), { target: { value: 'EUR' } });

    expect(screen.getByText('Primary and secondary currencies must be different.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save currencies' })).toBeDisabled();
    expect(puts).toEqual([]);
  });
});

describe('Settings payment methods default', () => {
  // Mock the small settings/meta API surface used by the tab.
  function stubApi(configuredId) {
    const puts = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url, opts = {}) => {
        const path = String(url);
        if (path === '/api/meta') return jsonResponse(app.meta);
        if (path === '/api/settings/default-payment-method') {
          if ((opts.method || 'GET') === 'PUT') {
            const body = JSON.parse(opts.body);
            puts.push(body);
            app.meta = {
              ...app.meta,
              defaults: {
                ...app.meta.defaults,
                payment_method_id: body.payment_method_id,
                payment_method_is_explicit: body.payment_method_id != null,
              },
            };
            return jsonResponse({ payment_method_id: body.payment_method_id });
          }
          return jsonResponse({ payment_method_id: configuredId });
        }
        return jsonResponse({});
      }),
    );
    return puts;
  }

  beforeEach(() => {
    app.meta.defaults = { payment_method_id: 2, payment_method_is_explicit: true, currency: 'CHF' };
    route.query = { tab: 'methods' };
  });

  it('shows the explicit default and can switch to last used', async () => {
    const puts = stubApi(2);
    render(Settings, { props: { onlogout: vi.fn() } });

    expect(await screen.findByRole('radio', { name: 'Default Card A' })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'Use last used' })).not.toBeChecked();

    await fireEvent.click(screen.getByRole('radio', { name: 'Use last used' }));
    await waitFor(() => expect(puts).toContainEqual({ payment_method_id: null }));
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Use last used' })).toBeChecked());
    await waitFor(() => expect(app.toast?.msg).toContain('using last used'));
  });

  it('explains when the configured default is archived', async () => {
    app.meta.payment_methods[1].archived = 1;
    app.meta.defaults = { payment_method_id: 1, payment_method_is_explicit: false, currency: 'CHF' };
    const puts = stubApi(2);
    render(Settings, { props: { onlogout: vi.fn() } });

    expect(
      await screen.findByText(/is archived, so the Add form uses the last used payment method/),
    ).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Use last used' })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'Default Card A' })).toBeDisabled();

    // The effective mode is already "last used", but the stale setting can still be cleared.
    await fireEvent.click(screen.getByRole('radio', { name: 'Use last used' }));
    await waitFor(() => expect(puts).toContainEqual({ payment_method_id: null }));
    await waitFor(() =>
      expect(screen.queryByText(/is archived, so the Add form uses the last used/)).not.toBeInTheDocument(),
    );
  });
});
