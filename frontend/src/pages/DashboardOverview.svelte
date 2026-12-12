<script>
  import { api } from '../lib/api.js';
  import { app, changed, isSingle, otherCcy, primaryCurrency } from '../lib/state.svelte.js';
  import { go } from '../lib/router.svelte.js';
  import { fmt, monthLabel, monthName, addMonths, monthEnd, dateLabel, rangeLabel, todayIso } from '../lib/format.js';
  import {
    stackedMonthly,
    groupedMonthly,
    lines,
    hbar,
    treemap,
    heatmap,
    pareto,
    simpleBars,
    barsWithLine,
    incomeVsSpending,
    percentStacked,
    trend,
    calendarHeatmap,
    calendarHeight,
    moneyFlow,
    PALETTE,
  } from '../lib/charts.js';
  import BasisToggle from '../components/BasisToggle.svelte';
  import Chart from '../components/Chart.svelte';
  import Kpi from '../components/Kpi.svelte';
  import SummaryTable from '../components/SummaryTable.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  const cur = todayIso().slice(0, 7);
  // Chosen period, remembered on this device. v2 resets the pre-P6 dashboard's
  // remembered window so the default is the last 12 months (one year).
  const PERIODS = [
    [
      'Recent',
      [
        ['month', 'This month'],
        ['last', 'Last month'],
        ['30d', 'Last 30 days'],
        ['90d', 'Last 90 days'],
      ],
    ],
    [
      'Longer',
      [
        ['6', 'Last 6 months'],
        ['12', 'Last 12 months'],
        ['24', 'Last 24 months'],
        ['all', 'All time'],
      ],
    ],
  ];
  const KNOWN = PERIODS.flatMap(([, o]) => o.map(([v]) => v));
  function savedPeriod() {
    try {
      const v = localStorage.getItem('dash.period.v2');
      return v && (KNOWN.includes(v) || /^\d{4}$/.test(v)) ? v : '12';
    } catch {
      return '12';
    }
  }
  let period = $state(savedPeriod());
  $effect(() => {
    const v = period;
    try {
      localStorage.setItem('dash.period.v2', v);
    } catch {
      /* private mode */
    }
  });
  let exclTravel = $state(false);
  let exclRent = $state(false);
  let d = $state.raw(null);
  let fxInfo = $state(null);
  let error = $state('');

  // Periods: this month, the last 30 / 90 days (day by day), the last 6 / 12 / 24 months, everything, a calendar year.
  const daysAgo = (n) => {
    const t = new Date(todayIso() + 'T12:00:00');
    t.setDate(t.getDate() - n);
    return t.toISOString().slice(0, 10);
  };
  let range = $derived.by(() => {
    if (period === 'all') return { start: null, end: cur };
    if (period === 'month') return { start: cur, end: cur };
    if (period === 'last') return { start: addMonths(cur, -1), end: addMonths(cur, -1) };
    if (period.endsWith('d')) return { start: daysAgo(Number(period.slice(0, -1)) - 1), end: todayIso() };
    if (/^\d{4}$/.test(period))
      return { start: `${period}-01`, end: period === cur.slice(0, 4) ? cur : `${period}-12` };
    return { start: addMonths(cur, -(Number(period) - 1)), end: cur };
  });
  let periodLabel = $derived.by(() => {
    if (!d || d.empty) return '';
    if (period.endsWith('d')) return `Last ${period.slice(0, -1)} days · ${rangeLabel(d.start, d.end)}`;
    if (d.months.length === 1) return monthLabel(d.months[0]) + (d.months[0] === cur ? ' so far' : '');
    return `${monthLabel(d.months[0])} – ${monthLabel(d.months[d.months.length - 1])}`;
  });
  let pace = $derived(d?.summary?.avg_basis === 'pace');

  $effect(() => {
    const params = {
      basis: app.basis,
      start: range.start,
      end: range.end,
      excl_travel: exclTravel,
      excl_rent: exclRent,
      ccy: app.ccy,
    };
    app.version;
    error = '';
    api('/stats/overview', { params })
      .then((r) => {
        d = r;
        fxInfo = r?.fx_unavailable ?? null;
      })
      .catch((e) => (error = e.message));
  });

  let years = $derived.by(() => {
    const first = Number((app.meta?.first_date || cur).slice(0, 4));
    const out = [];
    for (let y = first; y <= Number(cur.slice(0, 4)); y++) out.push(String(y));
    return out;
  });

  let calRange = $derived(
    d && !d.empty
      ? { start: d.start ?? `${d.months[0]}-01`, end: d.end ?? monthEnd(d.months[d.months.length - 1]) }
      : {},
  );
  let colors = $derived(Object.fromEntries((d?.categories ?? []).map((c) => [c.name, c.color])));
  let h = $derived(app.isMobile ? 240 : 300);

  function monthClick(p) {
    const m = d.months[p.dataIndex];
    if (!m) return;
    const catId = p.seriesName && app.meta?.categories.find((c) => c.name === p.seriesName)?.id;
    go('/expenses', { start: `${m}-01`, end: monthEnd(m), category_id: catId });
  }
  // Trips count as one entry in the top lists (✈ name); clicking one shows its expenses.
  const tripLabel = (x) => (x.trip_id ? { ...x, name: `✈ ${x.name}` } : x);
  let topShops = $derived((d?.top_shops ?? []).map(tripLabel));
  let paretoItems = $derived((d?.pareto ?? []).map(tripLabel));
  const periodDates = () => ({ start: calRange.start, end: calRange.end });
  function shopClick(p) {
    const x = d.top_shops[d.top_shops.length - 1 - p.dataIndex];
    if (!x) return;
    if (x.trip_id) go('/expenses', { trip_id: x.trip_id, ...periodDates() });
    else go('/shop', { name: x.name });
  }
  function dayClick(p) {
    const day = p.value?.[0];
    if (day) go('/expenses', { start: day, end: day });
  }
  const COUNTRY_COLORS = { CH: '#d63031', FR: '#0984e3', IT: '#00b894', Unknown: '#b2bec3' };
  let countryColors = $derived(
    Object.fromEntries(
      Object.keys(d?.by_country ?? {}).map((k, i) => [k, COUNTRY_COLORS[k] ?? PALETTE[(i + 4) % PALETTE.length]]),
    ),
  );
  function paretoClick(p) {
    const e = d.pareto[p.dataIndex];
    if (!e) return;
    if (e.trip_id) go('/expenses', { trip_id: e.trip_id, ...periodDates() });
    else go(`/expense/${e.id}`);
  }
  const DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

  // The sheet's key figures, at the top of the page.
  const catNames = (keep) =>
    (app.meta?.categories ?? [])
      .filter((c) => !c.archived && keep(c))
      .map((c) => c.name)
      .join(', ');
  let summaryRows = $derived.by(() => {
    const s = d?.summary;
    if (!s) return [];
    const sh = (v) => (s.total ? (100 * v) / s.total : null);
    return [
      { label: 'All expenses', main: true, values: [s.total, s.avg] },
      {
        label: 'Essential',
        color: '#00b894',
        what: catNames((c) => c.essential),
        values: [s.essential, s.avg_essential],
        share: sh(s.essential),
      },
      {
        label: 'Non-essential',
        color: '#e17055',
        what: catNames((c) => !c.essential),
        values: [s.non_essential, s.avg_non_essential],
        share: sh(s.non_essential),
      },
      {
        label: 'Without travel',
        color: '#a29bfe',
        what: `everything except ${catNames((c) => c.is_travel) || 'travel'} and anything spent on trips (hometown visits still count)`,
        values: [s.without_travel, s.avg_without_travel],
        share: sh(s.without_travel),
        noBar: true,
      },
    ];
  });

  // Category trend: pick one category.
  let trendCat = $state('');
  $effect(() => {
    if (d && !d.empty && !d.by_category[trendCat]) {
      const keys = Object.keys(d.by_category);
      trendCat = keys.includes('Groceries') ? 'Groceries' : (keys[0] ?? '');
    }
  });
  let trendName = $derived(trendCat);
  let trendAvg = $derived.by(() => {
    if (!d || !trendName) return null;
    const series = d.by_category[trendName] ?? [];
    // A missing conversion is a gap, not a zero: average only the months that
    // actually have a value.
    const values = d.complete_months
      .map((m) => series[d.months.indexOf(m)])
      .filter((v) => v !== null && v !== undefined);
    return values.length ? values.reduce((a, v) => a + v, 0) / values.length : null;
  });
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Dashboard</h1>{/if}
  <div class="filters">
    <select class="period" bind:value={period} aria-label="Period">
      {#each PERIODS as [group, opts]}
        <optgroup label={group}>
          {#each opts as [v, l]}<option value={v}>{l}</option>{/each}
        </optgroup>
      {/each}
      <optgroup label="Calendar year">
        {#each [...years].reverse() as y}<option value={y}>{y}</option>{/each}
      </optgroup>
    </select>
    <BasisToggle />
    <div class="excl" title="Leave these categories out of the charts (the summary always counts everything)">
      <span class="muted">Charts without</span>
      <label title="The Travel category and anything spent on trips (not hometown visits)">
        <input type="checkbox" bind:checked={exclTravel} /> Travel &amp; trips
      </label>
      <label><input type="checkbox" bind:checked={exclRent} /> Rent</label>
    </div>
  </div>
</div>

{#if error}<div class="banner">{error}</div>{/if}

<FxUnavailable info={fxInfo} onretry={() => changed()} />

{#if d && !d.empty}
  <div class="card summary">
    <div class="card-head">
      <h2>Summary</h2>
      <span class="small muted">{periodLabel}</span>
    </div>
    <SummaryTable
      columns={[
        { label: 'Total spent' },
        pace
          ? {
              label: 'Per month, at this pace',
              hint: `What a month (30.4 days) costs at the pace of these ${d.summary.days} days`,
            }
          : { label: 'Average per month', hint: 'Average of the complete months in the period' },
      ]}
      rows={summaryRows}
    >
      {#snippet foot()}
        {#if d.summary.cashback}
          <div class="cb">
            Cashback earned: <b>
              {fmt(d.summary.cashback)}
              {app.ccy}
            </b>{#if d.summary.avg_cashback !== null}{` (${fmt(d.summary.avg_cashback)} ${app.ccy} per month)`}{/if}
            · after cashback you spent <b>{fmt(d.summary.total - d.summary.cashback)} {app.ccy}</b> ·
            <a href="#/cards">by payment method</a>
          </div>
        {/if}
        <div>
          {pace
            ? `Per month = what a whole month would cost at the pace of these ${d.summary.days} day${d.summary.days === 1 ? '' : 's'}.`
            : `Average per month over the ${d.summary.months} complete month${d.summary.months === 1 ? '' : 's'} of the period.`}
          The "Charts without" switches only change the charts below, not this summary.
        </div>
      {/snippet}
    </SummaryTable>
  </div>

  <div class="grid kpis" style="margin-top:14px">
    {#if d.records.cheapest_month}
      <Kpi
        label="Cheapest month of the period"
        value={fmt(d.records.cheapest_month.value, 0)}
        unit={app.ccy}
        sub={monthLabel(d.records.cheapest_month.month)}
      />
      <Kpi
        label="Most expensive month of the period"
        value={fmt(d.records.priciest_month.value, 0)}
        unit={app.ccy}
        sub={monthLabel(d.records.priciest_month.month)}
      />
    {/if}
    <Kpi
      label="Share of your 20 biggest payments"
      value={`${Math.round(d.pareto_share)}%`}
      sub="of everything you spent, rent excluded"
      hint="A high share means a few big payments (trips, insurance…) drive your spending more than everyday costs."
    />
  </div>

  <div class="grid cols-2" style="margin-top:14px">
    <div class="card span-2">
      <div class="card-head">
        <h2>Monthly spend by category</h2>
        <span class="spacer"></span><span class="small muted">
          spending on trips counts as Travel · dashed = 3-month average · click a bar to see the expenses
        </span>
      </div>
      <Chart
        option={stackedMonthly(
          d.months,
          d.by_category,
          colors,
          { name: '3-month avg', data: d.rolling3 },
          d.budget_total,
        )}
        height={app.isMobile ? 300 : 360}
        onclick={monthClick}
      />
    </div>

    <div class="card span-2">
      <div class="card-head">
        <h2>Every day</h2>
        <span class="spacer"></span><span class="small muted">darker = more spent · click a day to see it</span>
      </div>
      <Chart
        option={calendarHeatmap(d.daily, { mobile: app.isMobile, ...calRange })}
        height={calendarHeight(d.daily, app.isMobile, calRange.start, calRange.end)}
        onclick={dayClick}
      />
    </div>

    <div class="card span-2">
      <div class="card-head">
        <h2>Where the money goes</h2>
        <span class="spacer"></span>
        <span class="small muted">
          {d.flow.income > 0
            ? 'income → fixed costs / everyday / saved → categories'
            : 'spending → fixed costs / everyday → categories (add income to see savings)'}
        </span>
      </div>
      <Chart
        option={moneyFlow(d.flow, colors)}
        height={Math.max(
          300,
          Math.min(560, (Object.keys(d.flow.fixed).length + Object.keys(d.flow.variable).length) * 22 + 40),
        )}
      />
    </div>

    <div class="card span-2">
      <div class="card-head">
        <h2>Category trend</h2>
        <select bind:value={trendCat} style="width:auto;min-height:34px;padding:4px 8px" aria-label="Category">
          {#each Object.keys(d.by_category) as c}<option value={c}>{c}</option>{/each}
        </select>
        <span class="spacer"></span><span class="small muted">dashed = average of complete months</span>
      </div>
      <Chart
        option={trend(d.months, d.by_category[trendName] ?? [], {
          color: colors[trendName],
          name: trendName,
          avg: trendAvg,
        })}
        height={h}
      />
    </div>

    <div class="card">
      <h2>Average per month, by category <span class="small muted">(complete months)</span></h2>
      <Chart
        option={hbar(d.category_stats.map((c) => ({ name: c.name, value: c.avg, color: c.color })))}
        height={Math.max(220, d.category_stats.length * 30)}
      />
    </div>
    <div class="card">
      <h2>Category share per month</h2>
      <Chart
        option={percentStacked(d.months, d.by_category, colors)}
        height={Math.max(220, d.category_stats.length * 30)}
      />
    </div>

    <div class="card">
      <h2>Essential vs non-essential</h2>
      <Chart
        option={stackedMonthly(
          d.months,
          { Essential: d.essential, 'Non-essential': d.non_essential },
          { Essential: '#00b894', 'Non-essential': '#e17055' },
        )}
        height={h}
      />
    </div>
    <div class="card">
      <div class="card-head">
        <h2>Fixed vs variable</h2>
        <span class="spacer"></span><a class="small" href="#/fixed">Fixed costs</a>
      </div>
      <Chart
        option={stackedMonthly(
          d.months,
          { Fixed: d.fixed, Variable: d.variable },
          { Fixed: '#6c5ce7', Variable: '#fdcb6e' },
        )}
        height={h}
      />
    </div>
    <div class="card span-2">
      <h2>All vs without travel &amp; trips vs without rent</h2>
      <Chart
        option={lines(
          d.months.map((m) => monthLabel(m, true)),
          {
            All: d.variants.full,
            'Without travel & trips': d.variants.excl_travel,
            'Without rent': d.variants.excl_rent,
            'Everyday (without both)': d.variants.everyday,
          },
        )}
        height={h}
      />
    </div>

    <div class="card">
      <h2>Where it goes</h2>
      <Chart option={treemap(d.treemap, colors)} height={app.isMobile ? 300 : 340} />
    </div>
    <div class="card">
      <h2>Top 15 shops <span class="small muted">(rent excluded · ✈ = a whole trip)</span></h2>
      <Chart option={hbar(topShops)} height={app.isMobile ? 380 : 340} onclick={shopClick} />
    </div>

    <div class="card span-2">
      <h2>
        Biggest 20 expenses <span class="small muted">
          (rent excluded, ✈ = a whole trip) and their share of all non-rent spend
        </span>
      </h2>
      <Chart option={pareto(paretoItems)} height={h} onclick={paretoClick} />
    </div>

    <div class="card">
      <h2>Spending by country</h2>
      <Chart option={stackedMonthly(d.months, d.by_country, countryColors)} height={h} />
    </div>
    <div class="card">
      <h2>Groceries: Switzerland vs France</h2>
      {#if Object.keys(d.groceries_by_country).length}
        <Chart
          option={groupedMonthly(
            d.months,
            d.groceries_by_country,
            Object.keys(d.groceries_by_country).map((k) => countryColors[k] ?? COUNTRY_COLORS[k] ?? '#888'),
          )}
          height={h - 60}
        />
        <table class="t small">
          <thead>
            <tr>
              <th>Country</th><th class="right">Visits</th><th class="right">Average basket</th><th class="right">
                Total
              </th>
            </tr>
          </thead>
          <tbody>
            {#each d.groceries_baskets as b}<tr>
                <td>{b.country}</td><td class="num right">{b.visits}</td><td class="num right">{fmt(b.avg)}</td><td
                  class="num right"
                >
                  {fmt(b.total, 0)}
                </td>
              </tr>{/each}
          </tbody>
        </table>
      {:else}<div class="empty small">No groceries in this period</div>{/if}
    </div>

    <div class="card">
      <h2>Weekend vs weekday</h2>
      <Chart
        option={groupedMonthly(d.months, { Weekday: d.weekday, Weekend: d.weekend }, [PALETTE[0], PALETTE[1]])}
        height={h}
      />
    </div>
    <div class="card">
      <h2>Average spend per day of the week</h2>
      <Chart option={simpleBars(DOW, d.dow, { color: PALETTE[4] })} height={h} />
    </div>

    <div class="card">
      <h2>First vs second half of the month</h2>
      <Chart
        option={groupedMonthly(d.months, { '1st–15th': d.first_half, '16th–end': d.second_half }, [
          PALETTE[2],
          PALETTE[3],
        ])}
        height={h}
      />
    </div>
    <div class="card">
      <h2>Hometown trips vs everything else</h2>
      <Chart
        option={stackedMonthly(
          d.months,
          { 'Everything else': d.elsewhere, 'Hometown trips': d.hometown },
          { 'Everything else': '#a29bfe', 'Hometown trips': '#00b894' },
        )}
        height={h}
      />
    </div>

    {#if !isSingle() && otherCcy()}
      <div class="card">
        <h2>Paid in {primaryCurrency()} vs {otherCcy()} <span class="small muted">(shown in {app.ccy})</span></h2>
        <Chart
          option={stackedMonthly(
            d.months,
            {
              [primaryCurrency()]: d.paid_in_primary ?? [],
              [otherCcy()]: d.paid_in_secondary ?? [],
            },
            { [primaryCurrency()]: '#d63031', [otherCcy()]: '#0984e3' },
          )}
          height={h}
        />
      </div>
    {/if}
    <div class="card">
      <h2>Payments and average ticket</h2>
      <Chart
        option={barsWithLine(
          d.months,
          { name: 'Payments', data: d.tx_count },
          { name: `Average ${app.ccy}`, data: d.avg_ticket },
        )}
        height={h}
      />
    </div>

    <div class="card">
      <h2>Year over year</h2>
      <Chart
        option={lines(
          Array.from({ length: 12 }, (_, i) => monthName(i)),
          d.yoy,
        )}
        height={h}
      />
    </div>
    <div class="card">
      <h2>Year to date, cumulative</h2>
      <Chart
        option={lines(
          Array.from({ length: 12 }, (_, i) => monthName(i)),
          d.yoy_cumulative,
          { cumulative: true },
        )}
        height={h}
      />
    </div>

    <div class="card span-2">
      <h2>Category × month</h2>
      <Chart
        option={heatmap(d.months, Object.keys(d.by_category), d.by_category)}
        height={Math.max(260, Object.keys(d.by_category).length * 30 + 70)}
      />
    </div>

    <div class="card">
      <h2>Payment sizes <span class="small muted">(number of payments)</span></h2>
      <Chart
        option={simpleBars(d.histogram.labels, d.histogram.counts, { money: false, color: PALETTE[6] })}
        height={h}
      />
    </div>
    <div class="card">
      <h2>Seasonality <span class="small muted">(average per calendar month)</span></h2>
      <Chart
        option={simpleBars(
          Array.from({ length: 12 }, (_, i) => monthName(i)),
          d.seasonality,
          { color: PALETTE[8] },
        )}
        height={h}
      />
    </div>

    <div class="card">
      <h2>Categories <span class="small muted">(per complete month)</span></h2>
      <div class="table-wrap" style="border:0">
        <table class="t">
          <thead>
            <tr>
              <th>Category</th><th class="right">Average</th><th class="right">Min</th><th class="right">Max</th><th
                class="right"
              >
                Swing ±
              </th>
            </tr>
          </thead>
          <tbody>
            {#each d.category_stats as c}
              <tr>
                <td><span class="dot" style="--c:{c.color}"></span> {c.name}</td><td class="num right">
                  {fmt(c.avg, 0)}
                </td>
                <td class="num right muted">{fmt(c.min, 0)}</td><td class="num right muted">{fmt(c.max, 0)}</td><td
                  class="num right muted"
                >
                  {fmt(c.std, 0)}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <h2>
        Regular shops <span class="small muted">
          {d.regular_min_months ? `(paid in ${d.regular_min_months}+ complete months)` : ''}
        </span>
      </h2>
      {#if d.regular_shops.length}
        <table class="t">
          <thead><tr><th>Shop</th><th class="right">Months</th><th class="right">Per month</th></tr></thead>
          <tbody>
            {#each d.regular_shops as r}
              <tr onclick={() => go('/shop', { name: r.name })} style="cursor:pointer">
                <td>{r.name}</td><td class="num right">{r.months}</td><td class="num right">{fmt(r.avg_month)}</td>
              </tr>
            {/each}
          </tbody>
          <tfoot>
            <tr>
              <td>Total</td><td></td><td class="num right">
                {fmt(d.regular_shops.reduce((a, r) => a + r.avg_month, 0))}
              </td>
            </tr>
          </tfoot>
        </table>
      {:else}<div class="empty small">Needs a few complete months of data</div>{/if}
    </div>

    {#if d.has_income}
      <div class="card span-2">
        <div class="card-head">
          <h2>Income vs spending</h2>
          <span class="spacer"></span><a class="small" href="#/income">Income</a>
        </div>
        <Chart option={incomeVsSpending(d.months, d.income, d.total, d.savings_rate)} height={h} />
      </div>
    {/if}

    <div class="card span-2">
      <h2>Records</h2>
      <div class="grid kpis" style="margin-top:8px">
        {#if d.records.most_expensive_day}
          <Kpi
            label="Most expensive day"
            value={fmt(d.records.most_expensive_day.value, 0)}
            unit={app.ccy}
            sub={dateLabel(d.records.most_expensive_day.date)}
          />
          <Kpi
            label="Most expensive week"
            value={fmt(d.records.most_expensive_week.value, 0)}
            unit={app.ccy}
            sub={`week of ${dateLabel(d.records.most_expensive_week.week_of)}`}
          />
        {/if}
        <Kpi
          label="Days without spending"
          value={d.records.no_spend_days}
          unit="days"
          sub="no payment at all on those days"
        />
        {#if d.records.longest_no_spend_streak}
          <Kpi
            label="Longest streak without spending"
            value={d.records.longest_no_spend_streak.days}
            unit="days"
            sub={`${dateLabel(d.records.longest_no_spend_streak.from)} → ${dateLabel(d.records.longest_no_spend_streak.to)}`}
          />
        {/if}
      </div>
    </div>
  </div>
{:else if d?.empty}
  <div class="card empty">No data yet. Import your sheet in Settings › Data.</div>
{:else if !error}
  <div class="loading">Loading…</div>
{/if}

<style>
  .filters {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .period {
    width: auto;
    min-height: 36px;
    padding: 6px 30px 6px 12px;
    font-weight: 600;
    font-size: 14px;
    cursor: pointer;
  }
  .excl {
    display: inline-flex;
    align-items: center;
    gap: 12px;
    padding: 5px 12px;
    min-height: 36px;
    border: 1px solid var(--border);
    border-radius: var(--radius-sm);
    background: var(--surface);
    font-size: 13px;
  }
  .excl label {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    cursor: pointer;
  }
  :global(.mobile) .filters {
    width: 100%;
  }
  :global(.mobile) .period {
    flex: 1;
  }
  .cb b {
    color: var(--ok);
  }
</style>
