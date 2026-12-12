import { render } from '@testing-library/svelte';
import { tick } from 'svelte';
import { beforeEach, describe, expect, it } from 'vitest';
import SummaryTable from './SummaryTable.svelte';
import { app } from '../lib/state.svelte.js';
import { makeMeta } from '../test-fixtures.js';

function setDual(primary, secondary) {
  app.meta = makeMeta();
  app.meta.currencies = {
    ...app.meta.currencies,
    primary,
    secondary,
    mode: 'dual',
    enabled: [primary, secondary],
  };
  app.ccy = primary;
}

beforeEach(() => {
  app.isMobile = false;
});

describe('SummaryTable currency units', () => {
  it('labels single-currency values with the configured primary', () => {
    app.meta = makeMeta();
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: null,
      mode: 'single',
      enabled: ['USD'],
    };
    app.ccy = 'USD';

    render(SummaryTable, {
      props: {
        columns: [{ label: 'Total spent' }],
        rows: [{ label: 'All expenses', main: true, values: [1234.5] }],
      },
    });

    expect(document.body.textContent).toMatch(/1[’']234\.50/);
    expect(document.body.textContent).toContain('USD');
    expect(document.body.textContent).not.toContain('CHF');
  });

  it('follows the configured display currency in dual mode', async () => {
    setDual('USD', 'GBP');
    render(SummaryTable, {
      props: {
        columns: [{ label: 'Total spent' }],
        rows: [{ label: 'All expenses', main: true, values: [500] }],
      },
    });
    expect(document.body.textContent).toContain('USD');

    app.ccy = 'GBP';
    await tick();
    expect(document.body.textContent).toContain('GBP');
    expect(document.body.textContent).not.toContain('CHF');
  });
});
