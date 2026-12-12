import { render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it } from 'vitest';
import CurrencyToggle from './CurrencyToggle.svelte';
import { app } from '../lib/state.svelte.js';
import { makeMeta } from '../test-fixtures.js';

beforeEach(() => {
  app.meta = makeMeta();
  app.ccy = 'CHF';
  app.isMobile = false;
});

describe('CurrencyToggle', () => {
  it('shows the configured primary and secondary currencies', () => {
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: 'GBP',
      mode: 'dual',
      enabled: ['USD', 'GBP'],
    };
    app.ccy = 'USD';
    render(CurrencyToggle);

    expect(screen.getByRole('button', { name: 'USD', exact: true })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'GBP', exact: true })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'CHF', exact: true })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'USD', exact: true })).toHaveAttribute(
      'title',
      'Show amounts in USD',
    );
  });

  it('renders nothing in single-currency mode', () => {
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: null,
      mode: 'single',
      enabled: ['USD'],
    };
    app.ccy = 'USD';
    render(CurrencyToggle);

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('uses the configured pair in the compact switch label', () => {
    app.meta.currencies = {
      ...app.meta.currencies,
      primary: 'USD',
      secondary: 'GBP',
      mode: 'dual',
      enabled: ['USD', 'GBP'],
    };
    app.ccy = 'USD';
    render(CurrencyToggle, { props: { compact: true } });

    expect(
      screen.getByRole('button', { name: 'Switch currency: USD GBP (showing USD)' }),
    ).toHaveAttribute('title', 'Show amounts in GBP');
  });
});