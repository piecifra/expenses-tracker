import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FxUnavailable from './FxUnavailable.svelte';
import { app } from '../lib/state.svelte.js';
import { jsonResponse } from '../test-fixtures.js';

beforeEach(() => {
  app.toast = null;
});

describe('FxUnavailable', () => {
  it('shows the contract banner and posts to the retry endpoint', async () => {
    const onretry = vi.fn();
    const fetchSpy = vi.fn(async () =>
      jsonResponse({ expenses_resolved: 1, income_resolved: 0, fuel_resolved: 0, still_unavailable: [] }),
    );
    vi.stubGlobal('fetch', fetchSpy);
    render(FxUnavailable, {
      props: { info: { count: 1, rows: [] }, onretry },
    });

    expect(screen.getByText(/1 amount not converted — exchange rate unavailable/i)).toBeInTheDocument();
    await fireEvent.click(screen.getByRole('button', { name: /retry/i }));

    await waitFor(() => expect(fetchSpy).toHaveBeenCalled());
    const [url, opts] = fetchSpy.mock.calls[0];
    expect(String(url)).toBe('/api/fx/retry');
    expect(opts.method).toBe('POST');
    await waitFor(() => expect(onretry).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByText(/Resolved 1 conversion/i)).toBeInTheDocument());
  });

  it('renders a per-row badge', () => {
    render(FxUnavailable, { props: { variant: 'badge' } });
    expect(screen.getByText(/rate unavailable/i)).toBeInTheDocument();
  });
});
