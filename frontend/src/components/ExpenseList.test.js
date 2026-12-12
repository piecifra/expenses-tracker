import { render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it } from 'vitest';
import ExpenseList from './ExpenseList.svelte';
import { app } from '../lib/state.svelte.js';
import { makeMeta } from '../test-fixtures.js';

function setSingle(primary = 'USD') {
  app.meta = makeMeta();
  app.meta.currencies = {
    ...app.meta.currencies,
    primary,
    secondary: null,
    mode: 'single',
    enabled: [primary],
  };
  app.ccy = primary;
}

beforeEach(() => {
  app.isMobile = true;
});

describe('ExpenseList currency display', () => {
  it('shows the primary amount with the recorded original for a foreign historical row', () => {
    setSingle('USD');
    render(ExpenseList, {
      props: {
        items: [
          {
            id: 1,
            date: '2026-09-10',
            name: 'Old euro shop',
            category: 'Groceries',
            amount: 50,
            currency: 'EUR',
            amount_display: 55,
            amount_alt: 55,
          },
        ],
      },
    });

    expect(document.body.textContent).toMatch(/55\.00\s*USD/);
    expect(document.body.textContent).toMatch(/50\.00\s*EUR/);
    expect(screen.queryByText(/CHF/)).not.toBeInTheDocument();
  });

  it('keeps the recorded amount and converted amount in dual mode', () => {
    app.meta = makeMeta();
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: 'GBP',
      mode: 'dual',
      enabled: ['USD', 'GBP'],
    };
    app.ccy = 'GBP';
    render(ExpenseList, {
      props: {
        items: [
          {
            id: 1,
            date: '2026-09-10',
            name: 'Dollar shop',
            category: 'Food',
            amount: 100,
            currency: 'USD',
            amount_display: 100,
            amount_alt: 90,
          },
        ],
      },
    });

    expect(document.body.textContent).toMatch(/100\.00\s*USD/);
    expect(document.body.textContent).toMatch(/90\.00\s*GBP/);
  });

  it('renders an em dash for a day total when every row is unavailable', () => {
    setSingle('USD');
    render(ExpenseList, {
      props: {
        items: [
          {
            id: 1,
            date: '2026-09-10',
            name: 'No-rate shop',
            category: 'Food',
            amount: 500,
            currency: 'EUR',
            amount_chf: null,
            amount_eur: null,
          },
          {
            id: 2,
            date: '2026-09-10',
            name: 'Another no-rate shop',
            category: 'Food',
            amount: 20,
            currency: 'EUR',
            amount_chf: null,
            amount_eur: null,
          },
        ],
      },
    });

    const head = document.querySelector('.day-head');
    expect(head).toBeTruthy();
    expect(head.textContent).toContain('–');
    expect(head.textContent).not.toMatch(/0\.00/);
    expect(screen.getByText(/incomplete/i)).toBeInTheDocument();
  });

  it('keeps the original amount, marks the row and excludes it from the day total', () => {
    app.meta = makeMeta();
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'CHF',
      secondary: 'USD',
      mode: 'dual',
      enabled: ['CHF', 'USD'],
    };
    app.ccy = 'CHF';
    render(ExpenseList, {
      props: {
        items: [
          {
            id: 1,
            date: '2026-09-10',
            name: 'No-rate shop',
            category: 'Food',
            amount: 500,
            currency: 'USD',
            amount_display: null,
            amount_alt: null,
            amount_display_unavailable: true,
            amount_alt_unavailable: true,
          },
          {
            id: 2,
            date: '2026-09-10',
            name: 'Normal shop',
            category: 'Food',
            amount: 25,
            currency: 'CHF',
            amount_display: 25,
            amount_alt: 28,
          },
        ],
      },
    });

    const text = document.body.textContent;
    expect(text).toMatch(/500\.00\s*USD/);
    expect(text).toMatch(/25\.00\s*CHF/);
    expect(text).not.toMatch(/500\.00\s*CHF/);
    expect(text).not.toMatch(/525\.00\s*CHF/);
    expect(screen.getByText(/rate unavailable/i)).toBeInTheDocument();
  });
});
