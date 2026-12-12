<script>
  import { untrack } from 'svelte';
  import { api } from '../lib/api.js';
  import { app, changed, otherCcy } from '../lib/state.svelte.js';
  import { route, go } from '../lib/router.svelte.js';
  import { fmt, money, pct, monthLabel, monthName, monthEnd, todayIso, dayLabel, addMonths } from '../lib/format.js';
  import { lines, hbar } from '../lib/charts.js';
  import MonthPicker from '../components/MonthPicker.svelte';
  import BasisToggle from '../components/BasisToggle.svelte';
  import Kpi from '../components/Kpi.svelte';
  import SummaryTable from '../components/SummaryTable.svelte';
  import CategoryBars from '../components/CategoryBars.svelte';
  import BudgetBars from '../components/BudgetBars.svelte';
  import Chart from '../components/Chart.svelte';
  import ExpenseList from '../components/ExpenseList.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  const current = todayIso().slice(0, 7);
  let month = $state(route.query.month || current);
  let s = $state.raw(null);
  let fxInfo = $state(null);
  let alerts = $state.raw([]);
  let recent = $state.raw([]);
  let error = $state('');

  // Follow links like #/?month=2026-09 while the page is open.
  $effect(() => {
    const q = route.query.month;
    if (route.path !== '/') return;
    untrack(() => {
      const want = q || current;
      if (want !== month) month = want;
    });
  });

  // Remember the month in the URL (so back/refresh keeps it).
  $effect(() => {
    const m = month;
    untrack(() => {
      if (route.path === '/' && m !== (route.query.month || current))
        go('/', m === current ? null : { month: m }, { replace: true });
    });
  });

  $effect(() => {
    const m = month,
      basis = app.basis,
      ccy = app.ccy;
    app.version; // reload after edits
    error = '';
    api('/stats/month', { params: { month: m, basis, ccy } })
      .then((r) => {
        s = r;
        fxInfo = r?.fx_unavailable ?? null;
      })
      .catch((e) => (error = e.message));
    if (m === current)
      api('/alerts', { params: { ccy } })
        .then((r) => (alerts = r))
        .catch(() => {});
    else alerts = [];
    api('/expenses', {
      params: { start: `${m}-01`, end: monthEnd(m), limit: app.isMobile ? 15 : 8, group_trips: true },
    })
      .then((r) => (recent = r.items))
      .catch(() => {});
  });

  let cumOption = $derived.by(() => {
    if (!s) return null;
    const n = Math.max(s.cumulative.length, s.cumulative_prev.length);
    return lines(
      Array.from({ length: n }, (_, i) => String(i + 1)),
      {
        [monthLabel(s.month, true)]: s.cumulative,
        [monthLabel(s.prev_month, true)]: s.cumulative_prev,
      },
      { colors: ['#4f6ef7', '#b2bec3'], area: true, cumulative: true },
    );
  });

  let pace = $derived.by(() => {
    if (!s?.is_current) return null;
    const d = new Date();
    return d.getDate() / new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
  });
  const MONTHS_LONG = [
    'January',
    'February',
    'March',
    'April',
    'May',
    'June',
    'July',
    'August',
    'September',
    'October',
    'November',
    'December',
  ];
  const monthIdx = (m) => Number(m.slice(5, 7)) - 1;
  const todayDay = Number(todayIso().slice(8, 10));
  const signed = (v) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${fmt(Math.abs(v), 0)}`;
  let essentialNames = $derived(
    (app.meta?.categories ?? [])
      .filter((c) => c.essential && !c.archived)
      .map((c) => c.name)
      .join(', '),
  );
  // Summary table: this month vs last month (same days while the month is running).
  let monthColumns = $derived(
    s
      ? s.is_current
        ? [
            { label: `${MONTHS_LONG[monthIdx(s.month)]} so far` },
            { label: `${MONTHS_LONG[monthIdx(s.prev_month)]}, same days` },
            { label: 'Change' },
          ]
        : [{ label: monthLabel(s.month) }, { label: monthLabel(s.prev_month) }, { label: 'Change' }]
      : [],
  );
  let monthRows = $derived.by(() => {
    if (!s?.summary) return [];
    const a = s.summary.this,
      b = s.summary.prev;
    const ch = (x, y) => ({ diff: x - y, pct: y ? (100 * (x - y)) / y : null });
    const sh = (v) => (a.total ? (100 * v) / a.total : null);
    const cats = (keep) =>
      (app.meta?.categories ?? [])
        .filter((c) => !c.archived && keep(c))
        .map((c) => c.name)
        .join(', ');
    return [
      { label: 'All expenses', main: true, values: [a.total, b.total, ch(a.total, b.total)] },
      {
        label: 'Essential',
        color: '#00b894',
        what: cats((c) => c.essential),
        values: [a.essential, b.essential, ch(a.essential, b.essential)],
        share: sh(a.essential),
      },
      {
        label: 'Non-essential',
        color: '#e17055',
        what: cats((c) => !c.essential),
        values: [a.non_essential, b.non_essential, ch(a.non_essential, b.non_essential)],
        share: sh(a.non_essential),
      },
      {
        label: 'Without travel',
        color: '#a29bfe',
        what: `everything except ${cats((c) => c.is_travel) || 'travel'} and anything spent on trips (hometown visits still count)`,
        values: [a.without_travel, b.without_travel, ch(a.without_travel, b.without_travel)],
        share: sh(a.without_travel),
        noBar: true,
      },
    ];
  });
  let hasBudgets = $derived(!!(s && (s.budget_total || s.budgets.length)));
  // Biggest moves first (the sheet's "What changed vs last month").
  let changes = $derived(
    s
      ? s.by_category
          // A missing conversion is unknown, not a zero to compare against.
          .filter(
            (c) =>
              c.value !== null && c.value !== undefined && c.prev !== null && c.prev !== undefined,
          )
          .map((c) => ({ ...c, diff: c.value - c.prev }))
          .filter((c) => Math.abs(c.diff) >= 1)
          .sort((a, b) => Math.abs(b.diff) - Math.abs(a.diff))
      : [],
  );

  async function dismissAlert(a) {
    alerts = alerts.filter((x) => x.key !== a.key);
    await api('/alerts/dismiss', { method: 'POST', body: { key: a.key } }).catch(() => {});
  }

  // A trip line opens its expenses; any other line the expense itself.
  function openItem(e) {
    if (e.kind === 'trip') go('/expenses', { trip_id: e.trip_id, start: `${month}-01`, end: monthEnd(month) });
    else go(`/expense/${e.id}`);
  }

  function openCategory(c) {
    const id = app.meta?.categories.find((x) => x.name === c.name)?.id;
    go('/expenses', { start: `${month}-01`, end: monthEnd(month), category_id: id });
  }
</script>

<div class="page-head">
  <MonthPicker bind:month max={current} />
  <BasisToggle />
  <span class="spacer"></span>
  <a class="btn small" href={`#/report?month=${month}`} title="One-page summary, printable as PDF">Report</a>
  {#if !app.isMobile}<a class="btn primary" href="#/add">+ Add expense</a>{/if}
</div>

{#if alerts.length}
  <div class="card alerts" style="margin-bottom:14px">
    <div class="card-head">
      <h2>Heads-up</h2>
      <span class="badge warn">{alerts.length}</span>
    </div>
    {#each alerts.slice(0, 6) as a (a.key)}
      <div class="alert {a.level}">
        <a href={'#' + a.link} class="a-main"><b>{a.title}</b><span class="small muted">{a.detail}</span></a>
        <button class="icon-btn" onclick={() => dismissAlert(a)} aria-label="Dismiss" title="Dismiss">×</button>
      </div>
    {/each}
  </div>
{/if}

{#if error}<div class="banner">{error}</div>{/if}

<FxUnavailable info={fxInfo} onretry={() => changed()} />

{#if s}
  <div class="grid kpis">
    <Kpi
      big
      wide
      label={s.is_current ? 'Spent this month' : `Spent in ${monthLabel(s.month)}`}
      value={fmt(s.total)}
      unit={app.ccy}
      sub={`${otherCcy() ? `≈ ${fmt(s.total_alt)} ${otherCcy()}${s.is_current ? ' · ' : ''}` : ''}${s.is_current ? `1–${todayDay} ${monthName(monthIdx(s.month))}` : ''}`}
      hint={app.basis === 'spread'
        ? 'Spread view: costs covering several days (trips, bookings) are split over those days.'
        : 'Paid view: every expense on its payment date.'}
    />
    {#if s.is_current && s.prev_to_date != null}
      <Kpi
        label={`Change vs ${monthName(monthIdx(s.prev_month))}, same days`}
        value={s.delta_pct === null ? '–' : pct(s.delta_pct)}
        tone={s.delta_pct > 0 ? 'pos' : 'neg'}
        sub={`${signed(s.total - s.prev_to_date)} ${app.ccy} · 1–${s.compare_day} ${monthName(monthIdx(s.prev_month))}: ${fmt(s.prev_to_date, 0)} ${app.ccy}`}
        hint={`This month so far compared with the same days of last month. All of ${monthLabel(s.prev_month)}: ${money(s.prev_total, 0)}.`}
      />
    {:else}
      <Kpi
        label={`Change vs ${monthLabel(s.prev_month)}`}
        value={s.delta_pct === null ? '–' : pct(s.delta_pct)}
        tone={s.delta_pct > 0 ? 'pos' : 'neg'}
        sub={`${signed(s.total - s.prev_total)} ${app.ccy} · ${monthName(monthIdx(s.prev_month))}: ${fmt(s.prev_total, 0)} ${app.ccy}`}
      />
    {/if}
    {#if s.projection !== null}
      <Kpi
        label={`Projected spend for ${MONTHS_LONG[monthIdx(s.month)]}`}
        value={fmt(s.projection, 0)}
        unit={app.ccy}
        sub={s.fixed_still_due
          ? `incl. ${fmt(s.fixed_still_due, 0)} ${app.ccy} still due (${s.fixed_still_due_names.slice(0, 2).join(', ')}${s.fixed_still_due_names.length > 2 ? '…' : ''})`
          : s.six_month_avg
            ? `usual month: ${fmt(s.six_month_avg, 0)} ${app.ccy}`
            : 'rent and trips counted once'}
        hint={`Everyday spending so far, extrapolated to the end of the month, plus rent, trips and fixed costs still due.${s.six_month_avg ? ` Average of the last 6 months: ${money(s.six_month_avg, 0)}.` : ''}`}
      />
    {:else}
      <Kpi
        label="Average month (last 6 months)"
        value={fmt(s.six_month_avg, 0)}
        unit={app.ccy}
        sub={s.last_year_total
          ? `${MONTHS_LONG[monthIdx(s.month)]} last year: ${fmt(s.last_year_total, 0)} ${app.ccy}`
          : `the 6 months before ${MONTHS_LONG[monthIdx(s.month)]}`}
      />
    {/if}
    <Kpi
      label="Spent on essentials"
      value={fmt(s.essential, 0)}
      unit={app.ccy}
      sub={`${s.total ? Math.round((100 * s.essential) / s.total) : 0}% of the month · non-essential ${fmt(s.non_essential, 0)} ${app.ccy}`}
      hint={`Essential categories: ${essentialNames}`}
    />
    {#if s.income}
      <Kpi
        label={s.is_current ? 'Saved this month' : `Saved in ${monthLabel(s.month)}`}
        value={fmt(s.savings, 0)}
        unit={app.ccy}
        tone={s.savings < 0 ? 'pos' : 'neg'}
        sub={`${s.savings_rate}% of your income (${fmt(s.income, 0)} ${app.ccy})`}
      />
    {/if}
    {#if !app.isMobile || !s.income}
      <Kpi
        label="Number of payments"
        value={s.tx_count}
        sub={`average ${money(s.avg_ticket)} each${s.cashback ? ` · cashback ${money(s.cashback)}` : ''}`}
      />
    {/if}
  </div>

  {#if s.summary}
    <div class="card" style="margin-top:14px">
      <div class="card-head">
        <h2>Summary</h2>
        <span class="small muted">
          {s.is_current
            ? `1–${todayDay} ${MONTHS_LONG[monthIdx(s.month)]} compared with the same days of ${MONTHS_LONG[monthIdx(s.prev_month)]}`
            : `${monthLabel(s.month)} compared with ${monthLabel(s.prev_month)}`}
        </span>
      </div>
      <SummaryTable columns={monthColumns} rows={monthRows}>
        {#snippet foot()}
          {#if s.is_current && s.projection !== null}
            <div>
              Projected for {MONTHS_LONG[monthIdx(s.month)]}:
              <b>
                {money(s.projection, 0)}
              </b>{#if s.fixed_still_due}{` (incl. ${money(s.fixed_still_due, 0)} still due: ${s.fixed_still_due_names.join(', ')})`}{/if}
              · all of {MONTHS_LONG[monthIdx(s.prev_month)]}: {money(
                s.prev_total,
                0,
              )}{#if s.six_month_avg}{` · usual month: ${money(s.six_month_avg, 0)}`}{/if}
            </div>
          {:else if s.six_month_avg}
            <div>
              Usual month (6 months before): {money(
                s.six_month_avg,
                0,
              )}{#if s.last_year_total}{` · ${MONTHS_LONG[monthIdx(s.month)]} last year: ${money(s.last_year_total, 0)}`}{/if}
            </div>
          {/if}
          {#if s.cashback}<div class="cbline">
              Cashback earned: <b>{money(s.cashback)}</b> · after cashback: {money(s.total - s.cashback)}
            </div>{/if}
        {/snippet}
      </SummaryTable>
    </div>
  {/if}

  <div class="grid cols-2" style="margin-top:14px">
    {#if hasBudgets}
      <div class="card">
        <div class="card-head">
          <h2>Budget</h2>
          <span class="spacer"></span><a class="small" href="#/budgets">Edit</a>
        </div>
        <BudgetBars total={s.budget_total} items={s.budgets} {pace} />
      </div>
    {/if}
    <div class="card">
      <div class="card-head">
        <h2>By category</h2>
        <span class="spacer"></span><span
          class="small muted"
          title="Spending on trips counts as Travel (hometown visits keep their categories)"
        >
          this month · last month
        </span>
      </div>
      <CategoryBars items={s.by_category} onpick={openCategory} showPrev />
    </div>
    <div class="card">
      <div class="card-head">
        <h2>Day by day</h2>
        <span class="spacer"></span><span class="small muted">cumulative {app.ccy}</span>
      </div>
      <Chart option={cumOption} height={app.isMobile ? 220 : 280} />
    </div>
    {#if changes.length}
      <div class="card">
        <div class="card-head">
          <h2>What changed vs {monthLabel(s.prev_month, true)}</h2>
          <span class="spacer"></span>
          <a
            class="small"
            href={`#/dashboard?tab=compare&mode=month&a=${month}&b=${addMonths(month, -1)}`}
            title="Open this comparison in Dashboard Compare"
          >
            Compare
          </a>
        </div>
        <table class="t">
          <thead>
            <tr>
              <th>Category</th><th class="right">{monthLabel(s.month, true)}</th><th class="right">
                {monthLabel(s.prev_month, true)}
              </th><th class="right">Change</th>
            </tr>
          </thead>
          <tbody>
            {#each changes as c (c.name)}
              <tr>
                <td><span class="dot" style="--c:{c.color}"></span> {c.name}</td>
                <td class="num right">{fmt(c.value, 0)}</td>
                <td class="num right muted">{fmt(c.prev, 0)}</td>
                <td class="num right" class:pos={c.diff > 0} class:neg={c.diff < 0}>
                  {c.diff > 0 ? '+' : ''}{fmt(c.diff, 0)}{#if c.prev}<span class="small muted">
                      {` (${c.diff > 0 ? '+' : ''}${Math.round((100 * c.diff) / c.prev)}%)`}
                    </span>{/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}
    {#if s.upcoming.length}
      <div class="card">
        <div class="card-head">
          <h2>Coming up</h2>
          <span class="small muted">fixed costs due in the next month</span><span class="spacer"></span><a
            class="small"
            href="#/fixed"
          >
            All
          </a>
        </div>
        <table class="t">
          <tbody>
            {#each s.upcoming as u}
              <tr>
                <td><span class="dot" style="--c:{u.color}"></span> {u.name}</td><td class="muted small">
                  {dayLabel(u.next_due, app.meta?.today)}
                </td><td class="num right">~{fmt(u.typical)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}

    {#if app.isMobile}
      <div>
        <div class="row" style="margin:6px 4px 10px">
          <h2>Latest</h2>
          <span class="spacer"></span><a href={`#/expenses?start=${month}-01&end=${monthEnd(month)}`}>See all</a>
        </div>
        <ExpenseList items={recent} onpick={openItem} />
      </div>
    {:else}
      <div class="card">
        <div class="card-head">
          <h2>Top shops</h2>
          <span class="small muted">(rent excluded)</span>
        </div>
        {#if s.top_shops.length}
          <Chart
            option={hbar(s.top_shops.map((x) => (x.trip_id ? { ...x, name: `✈ ${x.name}` } : x)))}
            height={Math.max(160, s.top_shops.length * 30)}
          />
        {:else}<div class="empty small">Nothing yet</div>{/if}
      </div>
      <div class="stack">
        <div class="card">
          <h2>Paid with</h2>
          <table class="t">
            <tbody>
              {#each s.by_card as c}<tr>
                  <td>{c.name}</td><td class="num right">{fmt(c.value)}</td>
                  {#if s.cashback}<td class="num right small cb">
                      {c.cashback ? `+${fmt(c.cashback)} back` : ''}
                    </td>{/if}
                </tr>{/each}
            </tbody>
          </table>
        </div>
        {#if s.trips.length}
          <div class="card">
            <h2>Trips this month</h2>
            <table class="t">
              <tbody>
                {#each s.trips as t}<tr><td>{t.name}</td><td class="num right">{fmt(t.value)}</td></tr>{/each}
              </tbody>
            </table>
          </div>
        {/if}
      </div>
      <div class="card span-2">
        <div class="card-head">
          <h2>Latest</h2>
          <span class="spacer"></span><a href={`#/expenses?start=${month}-01&end=${monthEnd(month)}`}>
            All {monthLabel(month)}
          </a>
        </div>
        <ExpenseList items={recent} grouped={false} onpick={openItem} />
      </div>
    {/if}
  </div>
  <p class="small muted" style="margin-top:14px">
    {app.basis === 'spread'
      ? 'Spread: costs with "days" are split over the days they cover (cost of living).'
      : 'Paid: every expense counts on its payment date (matches your statements).'}
    Amounts in {app.ccy}{s.tx_count ? ` · ${s.tx_count} payments, average ${money(s.avg_ticket)}` : ''}.
    {#if !hasBudgets && !app.isMobile}<a href="#/budgets">Set monthly budgets</a>{/if}
  </p>
{:else if !error}
  <div class="loading">Loading…</div>
{/if}

<style>
  .cb {
    color: var(--ok);
  }
  .cbline b {
    color: var(--ok);
  }
  .alert {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px;
    border-radius: 10px;
    border-left: 4px solid var(--accent);
    background: var(--surface-2);
    margin-top: 6px;
  }
  .alert.warn {
    border-color: var(--warn);
  }
  .alert.danger {
    border-color: var(--danger);
  }
  .alert .a-main {
    flex: 1;
    display: flex;
    flex-direction: column;
    color: var(--text);
  }
</style>
