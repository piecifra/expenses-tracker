<script>
  import { api } from '../lib/api.js';
  import { app, changed } from '../lib/state.svelte.js';
  import { go, route } from '../lib/router.svelte.js';
  import { fmt, monthEnd, monthLabel, rangeLabel, todayIso } from '../lib/format.js';
  import {
    buildDumbbell,
    buildWaterfall,
    changeParts,
    daysInclusive,
    isMonth,
    matchLength,
    normalizeCompareQuery,
    presetRange,
  } from '../lib/compare.js';
  import { dumbbell, waterfall } from '../lib/charts.js';
  import BasisToggle from '../components/BasisToggle.svelte';
  import Chart from '../components/Chart.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  const current = todayIso().slice(0, 7);
  const modes = [
    ['month', 'Two months'],
    ['custom', 'Custom ranges'],
    ['yoy', 'Same dates last year'],
  ];
  const presets = [
    ['month', 'This month vs last month'],
    ['30d', 'Last 30 days vs previous 30'],
    ['90d', 'Last 90 days vs previous 90'],
  ];

  let sel = $derived(normalizeCompareQuery(route.query));
  let data = $state.raw(null);
  let error = $state('');
  let loading = $state(false);
  let fxInfo = $derived(data?.fx_unavailable ?? data?.kpis?.fx_unavailable ?? null);

  $effect(() => {
    const s = sel;
    const basis = app.basis;
    const ccy = app.ccy;
    app.version;
    if (!s.valid) {
      data = null;
      error = '';
      loading = false;
      return;
    }
    let live = true;
    loading = true;
    error = '';
    api('/stats/compare', {
      params: {
        basis,
        ccy,
        excl_travel: s.exclTravel,
        excl_rent: s.exclRent,
        a_start: s.aStart,
        a_end: s.aEnd,
        b_start: s.bStart,
        b_end: s.bEnd,
      },
    })
      .then((r) => {
        if (live) data = r;
      })
      .catch((e) => {
        if (live) error = e.message;
      })
      .finally(() => {
        if (live) loading = false;
      });
    return () => {
      live = false;
    };
  });

  function update(patch, { replace = true } = {}) {
    const q = { ...route.query, tab: 'compare', ...patch };
    for (const [k, v] of Object.entries(q)) {
      if (v === undefined || v === null || v === '') delete q[k];
    }
    go('/dashboard', q, { replace });
  }

  function setMode(next) {
    if (next === sel.mode) return;
    const fallback = {
      aStart: `${current}-01`,
      aEnd: monthEnd(current),
      bStart: `${addMonth(current, -1)}-01`,
      bEnd: monthEnd(addMonth(current, -1)),
    };
    const aStart = sel.aStart || fallback.aStart;
    const aEnd = sel.aEnd || fallback.aEnd;
    const bStart = sel.bStart || fallback.bStart;
    const bEnd = sel.bEnd || fallback.bEnd;
    if (next === 'month') {
      const a = isMonth(aStart.slice(0, 7)) ? aStart.slice(0, 7) : current;
      const b = isMonth(bStart.slice(0, 7)) ? bStart.slice(0, 7) : addMonth(a, -1);
      update({ mode: 'month', a, b, a_start: null, a_end: null, b_start: null, b_end: null });
    } else if (next === 'yoy') {
      update({ mode: 'yoy', a: null, b: null, a_start: aStart, a_end: aEnd, b_start: null, b_end: null });
    } else {
      update({ mode: 'custom', a: null, b: null, a_start: aStart, a_end: aEnd, b_start: bStart, b_end: bEnd });
    }
  }
  const addMonth = (m, n) => {
    const [y, mo] = m.split('-').map(Number);
    const i = y * 12 + mo - 1 + n;
    return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, '0')}`;
  };

  function applyPreset(preset) {
    const p = presetRange(preset);
    if (p.mode === 'month') {
      update({ mode: 'month', a: p.a, b: p.b, a_start: null, a_end: null, b_start: null, b_end: null });
    } else {
      update({ mode: 'custom', a: null, b: null, ...p });
    }
  }

  function matchBToA() {
    const end = matchLength(sel.aStart, sel.aEnd, sel.bStart);
    if (end) update({ b_end: end });
  }

  const labelA = $derived(
    sel.valid ? (sel.mode === 'month' ? monthLabel(sel.aMonth) : rangeLabel(sel.aStart, sel.aEnd)) : 'Period A',
  );
  const labelB = $derived(
    sel.valid ? (sel.mode === 'month' ? monthLabel(sel.bMonth) : rangeLabel(sel.bStart, sel.bEnd)) : 'Period B',
  );
  let wf = $derived(data ? buildWaterfall(data) : null);
  let db = $derived(data ? buildDumbbell(data.categories, { limit: app.isMobile ? 12 : null }) : null);
  let wfOption = $derived(wf ? waterfall(wf, { mobile: app.isMobile }) : null);
  let dbOption = $derived(db ? dumbbell(db, { mobile: app.isMobile, aLabel: 'A', bLabel: 'B' }) : null);
  let bothEmpty = $derived(
    !!data &&
      data.kpis.a.total === 0 &&
      data.kpis.b.total === 0 &&
      data.kpis.a.payments === 0 &&
      data.kpis.b.payments === 0,
  );
  let oneEmpty = $derived(!!data && !bothEmpty && (data.kpis.a.payments === 0 || data.kpis.b.payments === 0));
  let kpiRows = $derived.by(() => {
    if (!data) return [];
    const a = data.kpis.a;
    const b = data.kpis.b;
    const moneyRow = (label, key) => ({
      label,
      a: a[key],
      b: b[key],
      ...changeParts(a[key], b[key]),
      money: true,
    });
    return [
      moneyRow('Total', 'total'),
      moneyRow('Per day', 'per_day'),
      { label: 'Payments', a: a.payments, b: b.payments, ...changeParts(a.payments, b.payments), money: false },
      moneyRow('Average ticket', 'avg_ticket'),
    ];
  });

  function drill(row, period) {
    if (!row || row.category_id === null || row.category_id === undefined) return;
    const side = period || (row.b ? 'b' : 'a');
    go('/expenses', {
      start: side === 'a' ? sel.aStart : sel.bStart,
      end: side === 'a' ? sel.aEnd : sel.bEnd,
      category_id: row.category_id,
      basis: app.basis,
      excl_travel: sel.exclTravel ? '1' : null,
      excl_rent: sel.exclRent ? '1' : null,
    });
  }
  function wfClick(p) {
    const bar = wf?.bars?.[p.dataIndex];
    if (bar?.categoryId !== null && bar?.categoryId !== undefined) drill(bar);
  }
  function dbClick(p) {
    const row = db?.chartRows?.[p.dataIndex];
    if (row?.category_id !== null && row?.category_id !== undefined) drill(row);
  }

  const signed = (v, digits = 2) =>
    v === null || v === undefined ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${fmt(Math.abs(v), digits)}`;
  const pctText = (p) =>
    p === null || p === undefined ? '–' : `${p > 0 ? '+' : p < 0 ? '−' : ''}${Math.abs(p)}%`;
  const periodDays = (days) => `${days} day${days === 1 ? '' : 's'}`;
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Compare</h1>{/if}
  <div class="filters">
    <BasisToggle />
    <div
      class="excl"
      title="Leave these categories out of both periods (the canonical stats layer applies the same exclusions)"
    >
      <span class="muted">Charts without</span>
      <label title="The Travel category and anything spent on trips (not hometown visits)">
        <input
          type="checkbox"
          checked={sel.exclTravel}
          onchange={(e) => update({ excl_travel: e.currentTarget.checked ? '1' : null })}
        />
        Travel &amp; trips
      </label>
      <label>
        <input
          type="checkbox"
          checked={sel.exclRent}
          onchange={(e) => update({ excl_rent: e.currentTarget.checked ? '1' : null })}
        />
        Rent
      </label>
    </div>
    {#if loading}<span class="small muted" role="status">Updating…</span>{/if}
  </div>
</div>

<div class="card controls">
  <div class="seg" role="group" aria-label="Comparison type">
    {#each modes as [id, label]}
      <button class:on={sel.mode === id} onclick={() => setMode(id)}>{label}</button>
    {/each}
  </div>
  <div class="presets" aria-label="Period presets">
    {#each presets as [id, label]}
      <button class="chip" onclick={() => applyPreset(id)}>{label}</button>
    {/each}
  </div>

  {#if sel.mode === 'month'}
    <div class="period-grid">
      <label class="field">
        <span>Period A</span>
        <input type="month" value={sel.aMonth} onchange={(e) => update({ a: e.currentTarget.value })} />
      </label>
      <label class="field">
        <span>Period B</span>
        <input type="month" value={sel.bMonth} onchange={(e) => update({ b: e.currentTarget.value })} />
      </label>
    </div>
  {:else if sel.mode === 'custom'}
    <div class="period-grid custom">
      <fieldset>
        <legend>Period A</legend>
        <div class="range-inputs">
          <input
            type="date"
            aria-label="Period A start"
            value={sel.aStart}
            onchange={(e) => update({ a_start: e.currentTarget.value })}
          />
          <span class="muted">→</span>
          <input
            type="date"
            aria-label="Period A end"
            value={sel.aEnd}
            onchange={(e) => update({ a_end: e.currentTarget.value })}
          />
        </div>
        <div class="small muted">{sel.daysA ? periodDays(sel.daysA) : 'Start and end required'}</div>
      </fieldset>
      <fieldset>
        <legend>Period B</legend>
        <div class="range-inputs">
          <input
            type="date"
            aria-label="Period B start"
            value={sel.bStart}
            onchange={(e) => update({ b_start: e.currentTarget.value })}
          />
          <span class="muted">→</span>
          <input
            type="date"
            aria-label="Period B end"
            value={sel.bEnd}
            onchange={(e) => update({ b_end: e.currentTarget.value })}
          />
        </div>
        <div class="small muted">{sel.daysB ? periodDays(sel.daysB) : 'Start and end required'}</div>
      </fieldset>
      <button
        class="btn small match"
        onclick={matchBToA}
        disabled={!daysInclusive(sel.aStart, sel.aEnd) || !sel.bStart}
        title="Keep B's start and give it the same number of days as A"
      >
        Match B to A's length
      </button>
    </div>
  {:else}
    <div class="period-grid custom">
      <fieldset>
        <legend>Period A</legend>
        <div class="range-inputs">
          <input
            type="date"
            aria-label="Period A start"
            value={sel.aStart}
            onchange={(e) => update({ a_start: e.currentTarget.value })}
          />
          <span class="muted">→</span>
          <input
            type="date"
            aria-label="Period A end"
            value={sel.aEnd}
            onchange={(e) => update({ a_end: e.currentTarget.value })}
          />
        </div>
        <div class="small muted">{sel.daysA ? periodDays(sel.daysA) : 'Start and end required'}</div>
      </fieldset>
      <div class="yoy-b">
        <span class="small muted">Period B · same dates last year</span>
        <strong>{sel.valid ? rangeLabel(sel.bStart, sel.bEnd) : 'Fix period A to see last year'}</strong>
        {#if sel.valid}<span class="small muted">{periodDays(sel.daysB)}</span>{/if}
      </div>
    </div>
  {/if}

  {#if sel.errors.length}
    <div class="banner" role="alert">
      <b>Check the period selection:</b>
      <ul>
        {#each sel.errors as e}<li>{e}</li>{/each}
      </ul>
    </div>
  {/if}
</div>

{#if error}<div class="banner" role="alert">{error}</div>{/if}

<FxUnavailable info={fxInfo} onretry={() => changed()} />

{#if !sel.valid}
  <div class="card empty">Choose a valid period for both A and B to see the comparison.</div>
{:else if data}
  <div class="card">
    <div class="card-head">
      <h2>Key figures</h2>
      <span class="spacer"></span>
      <span class="small muted">Change = B − A</span>
    </div>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="table-wrap" role="region" aria-label="Key figures table" tabindex="0">
      <table class="t kpis">
        <thead>
          <tr>
            <th scope="col">Metric</th>
            <th scope="col" class="right">
              A · {labelA}<br /><span class="small muted">{periodDays(sel.daysA)}</span>
            </th>
            <th scope="col" class="right">
              B · {labelB}<br /><span class="small muted">{periodDays(sel.daysB)}</span>
            </th>
            <th scope="col" class="right">Change</th>
          </tr>
        </thead>
        <tbody>
          {#each kpiRows as r (r.label)}
            <tr>
              <th scope="row">{r.label}</th>
              <td class="num right">
                {r.money ? fmt(r.a) : r.a}{#if r.money}<span class="u"> {app.ccy}</span>{/if}
              </td>
              <td class="num right">
                {r.money ? fmt(r.b) : r.b}{#if r.money}<span class="u"> {app.ccy}</span>{/if}
              </td>
              <td class="num right" class:pos={r.diff > 0} class:neg={r.diff < 0}>
                {r.money ? signed(r.diff) : signed(r.diff, 0)}{#if r.money}<span class="u"> {app.ccy}</span>{/if}
                <span class="pct">{pctText(r.pct)}</span>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <p class="small muted foot-note">
      Per day = period total ÷ inclusive calendar days ({periodDays(sel.daysA)} vs {periodDays(sel.daysB)}), so
      different-length periods stay comparable. Payments = distinct expenses contributing to the period. Average ticket
      = period total ÷ payments{#if app.basis === 'spread'}
        (on Spread this is an allocated amount, not the original payment){/if}. Empty periods and zero payment counts
      show 0, never a division by zero.
    </p>
  </div>

  {#if bothEmpty}
    <div class="card empty">
      <h2>No spending in either period</h2>
      <p>There are no expenses in {labelA} or {labelB} with the current basis and exclusions.</p>
      <p class="small muted">Pick another period, change the Paid/Spread basis, or add expenses.</p>
    </div>
  {:else}
    {#if oneEmpty}
      <div class="banner">
        {data.kpis.a.payments === 0 ? `Period A (${labelA}) has no spending` : `Period B (${labelB}) has no spending`}.
        The bridge and category chart still show the one-sided change.
      </div>
    {/if}

    <div class="card">
      <div class="card-head">
        <h2>What changed</h2>
        <span class="spacer"></span>
        <span class="small muted">A total → category changes → B total · click a category to open its expenses</span>
      </div>
      <Chart
        option={wfOption}
        height={Math.max(280, Math.min(520, (wf?.bars.length ?? 0) * 26 + 110))}
        onclick={wfClick}
        label={`Waterfall from ${labelA} to ${labelB}. ${wf?.bars.length ?? 0} bars; the data table follows.`}
      />
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <div class="table-wrap" role="region" aria-label="Waterfall data table" tabindex="0">
        <table class="t">
          <caption class="small muted">Waterfall data · amounts in {app.ccy}</caption>
          <thead>
            <tr>
              <th scope="col">Step</th>
              <th scope="col" class="right">A</th>
              <th scope="col" class="right">B</th>
              <th scope="col" class="right">Change</th>
              <th scope="col">Open expenses</th>
            </tr>
          </thead>
          <tbody>
            {#each wf?.bars ?? [] as b (b.key)}
              <tr>
                <td>
                  {#if b.color}<span class="dot" style="--c:{b.color}"></span>{/if}
                  {b.name}
                  {#if b.kind === 'residual'}<span class="small muted">(rounding)</span>{/if}
                </td>
                <td class="num right">{b.kind === 'total' || b.kind === 'residual' ? '' : fmt(b.a)}</td>
                <td class="num right">{b.kind === 'total' || b.kind === 'residual' ? '' : fmt(b.b)}</td>
                <td class="num right" class:pos={b.delta > 0} class:neg={b.delta < 0}>
                  {b.kind === 'total'
                    ? fmt(b.value)
                    : `${b.delta > 0 ? '+' : b.delta < 0 ? '−' : ''}${fmt(Math.abs(b.delta))}`}
                </td>
                <td>
                  {#if b.categoryId !== null && b.categoryId !== undefined}
                    <span class="drill-actions">
                      <button
                        class="btn ghost small"
                        onclick={() => drill(b, 'a')}
                        aria-label={`Period A expenses: ${b.name}`}
                      >
                        A
                      </button>
                      <button
                        class="btn ghost small"
                        onclick={() => drill(b, 'b')}
                        aria-label={`Period B expenses: ${b.name}`}
                      >
                        B
                      </button>
                    </span>
                  {/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      <p class="small muted foot-note">
        {fmt(wf.aTotal)}
        {app.ccy} (A) + category changes{#if wf.rounding}
          + rounding {fmt(wf.rounding)} {app.ccy}{/if}
        = {fmt(wf.bTotal)}
        {app.ccy} (B). The bridge reconciles exactly in cents{#if wf.flat}; {wf.flat} unchanged categor{wf.flat === 1
            ? 'y is'
            : 'ies are'} omitted from the chart{/if}.
      </p>
    </div>

    <div class="card">
      <div class="card-head">
        <h2>Category comparison</h2>
        <span class="spacer"></span>
        <span class="small muted">Sorted by absolute change · click a point to open its expenses</span>
      </div>
      <Chart
        option={dbOption}
        height={Math.max(260, (db?.chartRows.length ?? 0) * (app.isMobile ? 30 : 34) + 80)}
        onclick={dbClick}
        label={`Dumbbell chart of ${db?.chartRows.length ?? 0} category rows, period A versus period B. The full table follows.`}
      />
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <div class="table-wrap" role="region" aria-label="Category comparison table" tabindex="0">
        <table class="t">
          <caption class="small muted">
            All categories, sorted by absolute change · amounts in {app.ccy}
            {#if db?.other}(the chart groups the remaining {db.other.count} into “Other”){/if}
          </caption>
          <thead>
            <tr>
              <th scope="col">Category</th>
              <th scope="col" class="right">A</th>
              <th scope="col" class="right">B</th>
              <th scope="col" class="right">Change</th>
              <th scope="col">Open expenses</th>
            </tr>
          </thead>
          <tbody>
            {#each db?.rows ?? [] as r (r.category_id)}
              <tr>
                <td><span class="dot" style="--c:{r.color}"></span> {r.name}</td>
                <td class="num right">{fmt(r.a)}</td>
                <td class="num right">{fmt(r.b)}</td>
                <td class="num right" class:pos={r.delta > 0} class:neg={r.delta < 0}>
                  {signed(r.delta)}
                </td>
                <td>
                  <span class="drill-actions">
                    <button
                      class="btn ghost small"
                      onclick={() => drill(r, 'a')}
                      aria-label={`Period A expenses: ${r.name}`}
                    >
                      A
                    </button>
                    <button
                      class="btn ghost small"
                      onclick={() => drill(r, 'b')}
                      aria-label={`Period B expenses: ${r.name}`}
                    >
                      B
                    </button>
                  </span>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>
  {/if}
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
  .controls {
    display: flex;
    flex-direction: column;
    gap: 12px;
    margin-bottom: 14px;
  }
  .presets {
    display: flex;
    flex-wrap: wrap;
    gap: 7px;
  }
  .period-grid {
    display: flex;
    flex-wrap: wrap;
    align-items: end;
    gap: 12px;
  }
  .period-grid .field {
    min-width: 180px;
  }
  .period-grid fieldset {
    border: 1px solid var(--border);
    border-radius: var(--radius-sm);
    padding: 8px 12px 10px;
    margin: 0;
    min-width: 0;
  }
  .period-grid legend {
    font-size: 12.5px;
    font-weight: 600;
    color: var(--muted);
    padding: 0 4px;
  }
  .range-inputs {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .range-inputs input[type='date'] {
    width: auto;
    min-width: 148px;
  }
  .match {
    align-self: center;
  }
  .yoy-b {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 8px 12px;
    border: 1px dashed var(--border);
    border-radius: var(--radius-sm);
    min-width: 220px;
  }
  .kpis th[scope='row'] {
    text-align: left;
    font-weight: 550;
  }
  .kpis .pct {
    display: inline-block;
    min-width: 52px;
    margin-left: 8px;
    font-size: 12px;
    color: var(--muted);
  }
  .u {
    font-size: 0.78em;
    color: var(--muted);
  }
  .foot-note {
    margin: 10px 0 0;
    line-height: 1.45;
  }
  .drill-actions {
    display: inline-flex;
    gap: 4px;
  }
  .drill-actions .btn {
    min-width: 32px;
    padding: 4px 8px;
  }
  .drill-actions .btn:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  caption {
    text-align: left;
    padding-bottom: 6px;
  }
  :global(.mobile) .range-inputs {
    flex-wrap: wrap;
  }
  :global(.mobile) .period-grid {
    align-items: stretch;
  }
  :global(.mobile) .period-grid .field,
  :global(.mobile) .period-grid fieldset,
  :global(.mobile) .yoy-b {
    width: 100%;
  }
  :global(.mobile) .kpis {
    font-size: 13px;
  }
  :global(.mobile) .kpis .pct {
    display: block;
    margin-left: 0;
  }
</style>
