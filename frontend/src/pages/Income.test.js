import { render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Income from './Income.svelte';
import { app } from '../lib/state.svelte.js';
import { jsonResponse, makeMeta } from '../test-fixtures.js';

beforeEach(() => {
  app.meta = makeMeta();
  app.meta.currencies = {
    ...app.meta.currencies,
    primary: 'USD',
    secondary: null,
    mode: 'single',
    enabled: ['USD'],
  };
  app.ccy = 'USD';
  app.isMobile = false;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Income unavailable FX', () => {
  it('shows an em dash for a month total when every income row is unavailable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url) => {
        const path = String(url);
        if (path.startsWith('/api/income')) {
          return jsonResponse({
            items: [
              {
                id: 1,
                name: 'Salary',
                amount: 1000,
                currency: 'EUR',
                date: '2026-09-25',
                notes: null,
                amount_display: null,
                amount_alt: null,
                amount_display_unavailable: true,
                amount_alt_unavailable: true,
              },
            ],
            names: ['Salary'],
            fx_unavailable: { count: 1, rows: [] },
          });
        }
        if (path.startsWith('/api/stats/overview')) return jsonResponse({ empty: true });
        return jsonResponse({});
      }),
    );

    render(Income);

    await waitFor(() => expect(screen.getByText('Salary')).toBeInTheDocument());
    expect(screen.getByText(/1 amount not converted — exchange rate unavailable/i)).toBeInTheDocument();
    const head = document.querySelector('.day-head');
    expect(head).toBeTruthy();
    expect(head.textContent).toContain('–');
    expect(head.textContent).not.toMatch(/0\.00/);
  });
});