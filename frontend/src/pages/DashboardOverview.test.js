import { render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import DashboardOverview from './DashboardOverview.svelte';
import { app } from '../lib/state.svelte.js';
import { jsonResponse, makeMeta } from '../test-fixtures.js';

const { chartOptions } = vi.hoisted(() => ({ chartOptions: [] }));

vi.mock('../lib/echarts.js', () => ({
  echarts: {
    init: () => ({
      setOption: (option) => chartOptions.push(option),
      on: () => {},
      dispose: () => {},
      resize: () => {},
    }),
  },
}));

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

function overview() {
  return {
    empty: false,
    start: '2026-09-01',
    end: '2026-09-30',
    months: ['2026-09'],
    complete_months: ['2026-09'],
    summary: {
      total: 100,
      avg: 100,
      essential: 40,
      avg_essential: 40,
      non_essential: 60,
      avg_non_essential: 60,
      without_travel: 100,
      avg_without_travel: 100,
      days: 30,
      months: 1,
      avg_basis: 'month',
      cashback: 0,
      avg_cashback: null,
    },
    categories: [{ name: 'Food', color: '#e17055' }],
    by_category: { Food: [100] },
    rolling3: [100],
    budget_total: null,
    daily: [['2026-09-10', 100]],
    flow: { income: 0, fixed: {}, variable: { Food: 100 } },
    category_stats: [{ name: 'Food', color: '#e17055', avg: 100, min: 100, max: 100, std: 0 }],
    essential: [40],
    non_essential: [60],
    fixed: [0],
    variable: [100],
    variants: { full: [100], excl_travel: [100], excl_rent: [100], everyday: [100] },
    treemap: [{ name: 'Food', value: 100, color: '#e17055' }],
    top_shops: [],
    pareto: [],
    pareto_share: 50,
    by_country: { CH: [100] },
    groceries_by_country: {},
    groceries_baskets: [],
    weekday: [100],
    weekend: [0],
    dow: [0, 0, 0, 0, 0, 0, 0],
    first_half: [100],
    second_half: [0],
    elsewhere: [100],
    hometown: [0],
    paid_in_primary: [60],
    paid_in_secondary: [40],
    tx_count: [2],
    avg_ticket: [50],
    yoy: {},
    yoy_cumulative: {},
    histogram: { labels: [], counts: [] },
    seasonality: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    regular_min_months: 3,
    regular_shops: [],
    has_income: false,
    income: [],
    savings_rate: null,
    records: {
      cheapest_month: { month: '2026-09', value: 100 },
      priciest_month: { month: '2026-09', value: 100 },
      most_expensive_day: { date: '2026-09-10', value: 100 },
      most_expensive_week: { week_of: '2026-09-08', value: 100 },
      no_spend_days: 20,
      longest_no_spend_streak: null,
    },
  };
}

beforeEach(() => {
  chartOptions.length = 0;
  localStorage.clear();
  app.isMobile = false;
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url) => {
      if (String(url).startsWith('/api/stats/overview')) return jsonResponse(overview());
      return jsonResponse({});
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('DashboardOverview unavailable FX', () => {
  it('does not average a missing month as zero in the category trend', async () => {
    const data = overview();
    data.months = ['2026-08', '2026-09'];
    data.complete_months = ['2026-08', '2026-09'];
    data.by_category = { Food: [null, 100] };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url) => {
        if (String(url).startsWith('/api/stats/overview')) return jsonResponse(data);
        return jsonResponse({});
      }),
    );
    setCurrencies('USD', 'GBP');
    render(DashboardOverview);

    await waitFor(() => {
      const trend = chartOptions.find((option) => option.series?.[0]?.markLine?.data?.[0]?.yAxis !== undefined);
      expect(trend).toBeTruthy();
      expect(trend.series[0].data).toEqual([null, 100]);
      expect(trend.series[0].markLine.data[0].yAxis).toBe(100);
    });
  });
});

describe('DashboardOverview paid-by-currency chart', () => {
  it('hides the chart in single-currency mode', async () => {
    setCurrencies('USD', null);
    render(DashboardOverview);

    await waitFor(() => expect(screen.getByRole('heading', { name: 'Summary' })).toBeInTheDocument());
    expect(screen.queryByRole('heading', { name: /Paid in/ })).not.toBeInTheDocument();
    expect(document.body.textContent).toContain('USD');
    expect(document.body.textContent).not.toContain('CHF');
    expect(document.body.textContent).not.toContain('EUR');
  });

  it('uses the configured primary/secondary labels and buckets in dual mode', async () => {
    setCurrencies('USD', 'GBP');
    render(DashboardOverview);

    const heading = await screen.findByRole('heading', { name: /Paid in USD vs GBP/ });
    expect(heading).toBeInTheDocument();
    await waitFor(() => {
      const paid = chartOptions.find(
        (option) => Array.isArray(option.series) && option.series.map((s) => s.name).join(',') === 'USD,GBP',
      );
      expect(paid).toBeTruthy();
      expect(paid.series[0].data).toEqual([60]);
      expect(paid.series[1].data).toEqual([40]);
    });
  });
});


describe('DashboardOverview period default', () => {
  it('defaults to the last 12 months', async () => {
    render(DashboardOverview);
    const select = await screen.findByLabelText('Period');
    expect(select.value).toBe('12');
  });
});
