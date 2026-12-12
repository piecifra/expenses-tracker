import { render, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it } from 'vitest';
import Add from './Add.svelte';
import { app } from '../lib/state.svelte.js';
import { makeMeta } from '../test-fixtures.js';

beforeEach(() => {
  app.meta = makeMeta();
  app.online = false;
  app.isMobile = false;
});

describe('Add page', () => {
  it('shows the payment methods from meta in the Paid with select', () => {
    render(Add);

    const select = screen.getByLabelText('Paid with');
    expect(within(select).getByRole('option', { name: 'Cash' })).toBeInTheDocument();
    expect(within(select).getByRole('option', { name: 'Card A' })).toBeInTheDocument();
  });

  it('shows the configured country quick buttons plus Other', () => {
    render(Add);

    for (const label of ['CH', 'FR', 'IT']) {
      expect(screen.getByRole('button', { name: label, exact: true })).toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: 'Other', exact: true })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'CH', exact: true })).toHaveClass('on');
  });

  it('preselects the payment method from meta defaults', () => {
    app.meta.defaults.payment_method_id = 2;
    app.meta.defaults.payment_method_is_explicit = true;
    render(Add);

    expect(screen.getByLabelText('Paid with')).toHaveValue('2');
  });

  it('ignores a stale default that is not an available payment method', () => {
    app.meta.defaults.payment_method_id = 999;
    app.meta.defaults.payment_method_is_explicit = true;
    render(Add);

    const select = screen.getByLabelText('Paid with');
    expect(select.selectedIndex).toBe(0);
    expect(within(select).getByRole('option', { name: '—' }).selected).toBe(true);
  });
});
