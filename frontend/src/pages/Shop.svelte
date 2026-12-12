<script>
  import { untrack } from 'svelte';
  import { api } from '../lib/api.js';
  import { app, changed } from '../lib/state.svelte.js';
  import { route, go } from '../lib/router.svelte.js';
  import { fmt, money, dateLabel, monthLabel } from '../lib/format.js';
  import { barsWithLine, simpleBars, donut, PALETTE } from '../lib/charts.js';
  import Chart from '../components/Chart.svelte';
  import Kpi from '../components/Kpi.svelte';
  import ExpenseList from '../components/ExpenseList.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  let name = $state(route.query.name || '');
  let input = $state(route.query.name || '');
  let s = $state.raw(null);
  let fxInfo = $state(null);
  let error = $state('');

  $effect(() => {
    const q = route.query.name || '';
    if (route.path !== '/shop') return;
    untrack(() => {
      if (q !== name) {
        name = q;
        input = q;
      }
    });
  });
  $effect(() => {
    const n = name,
      ccy = app.ccy;
    app.version;
    if (!n) return (s = null);
    error = '';
    api('/stats/shop', { params: { name: n, ccy } })
      .then((r) => {
        s = r;
        fxInfo = r?.fx_unavailable ?? null;
      })
      .catch((e) => (error = e.message));
  });

  function open(e) {
    e.preventDefault();
    if (input.trim()) go('/shop', { name: input.trim() });
  }
  let pmItems = $derived(
    s?.found ? s.by_payment_method.map((p, i) => ({ ...p, color: PALETTE[i % PALETTE.length] })) : [],
  );
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Shop</h1>{/if}
  <form class="row" onsubmit={open} style="flex:1;max-width:460px">
    <input type="search" list="shop-page-names" bind:value={input} placeholder="Shop name, e.g. Alpine Market" />
    <datalist id="shop-page-names">
      {#each app.meta?.names ?? [] as n}<option value={n}></option>{/each}
    </datalist>
    <button class="btn">Open</button>
  </form>
</div>

{#if error}<div class="banner">{error}</div>{/if}

<FxUnavailable info={fxInfo} onretry={() => changed()} />

{#if !name}
  <div class="card empty">
    Pick a shop to see how much you spend there, how often you go and how the average basket changes.
  </div>
{:else if s && !s.found}
  <div class="card empty">No expenses at "{name}".</div>
{:else if s}
  <div class="row" style="margin-bottom:12px;gap:10px">
    <span class="dot" style="--c:{s.color};width:14px;height:14px"></span>
    <h2 style="font-size:20px">{s.name}</h2>
    <span class="badge">{s.category}</span>
    <span class="small muted">{dateLabel(s.first)} → {dateLabel(s.last)}</span>
    <span class="spacer"></span>
    <a class="small" href={`#/expenses?q=${encodeURIComponent(s.name)}`}>All {s.count} expenses →</a>
  </div>
  <div class="grid kpis">
    <Kpi big label="Spent in total" value={fmt(s.total, 0)} sub={`${app.ccy} · #${s.rank} of all shops`} />
    <Kpi
      label="Visits"
      value={s.count}
      sub={s.per_active_month ? `${money(s.per_active_month, 0)} per month when you go` : ''}
    />
    <Kpi label="Average basket" value={fmt(s.avg)} sub={`median ${fmt(s.median)} · max ${fmt(s.max, 0)}`} />
    {#if s.share_of_category}<Kpi
        label={`Share of ${s.category}`}
        value={`${Math.round(s.share_of_category)}%`}
        sub="same period"
      />{/if}
  </div>
  <div class="grid cols-2" style="margin-top:14px">
    <div class="card span-2">
      <h2>Per month <span class="small muted">bars = spent, line = average basket</span></h2>
      <Chart
        option={barsWithLine(
          s.months,
          { name: `Spent (${app.ccy})`, data: s.spend },
          { name: 'Average basket', data: s.avg_ticket },
        )}
        height={app.isMobile ? 240 : 300}
        onclick={(p) => {
          const m = s.months[p.dataIndex];
          if (m) go('/expenses', { q: s.name, start: `${m}-01`, end: `${m}-31` });
        }}
      />
    </div>
    <div class="card span-2">
      <h2>Visits per month</h2>
      <Chart
        option={simpleBars(
          s.months.map((m) => monthLabel(m, true)),
          s.visits,
          { money: false, color: PALETTE[2] },
        )}
        height={220}
      />
    </div>
    <div class="card">
      <h2>Which day you go</h2>
      <Chart
        option={simpleBars(s.weekdays.labels, s.weekdays.visits, { money: false, color: PALETTE[4] })}
        height={220}
      />
    </div>
    <div class="card">
      <h2>Paid with</h2>
      <Chart option={donut(pmItems)} height={220} />
      <div class="small muted">
        {#each pmItems as p, i}{i ? ' · ' : ''}<span class="dot" style="--c:{p.color}"></span>
          {p.name}
          {fmt(p.value, 0)}{/each}
      </div>
      {#if s.by_country.length}
        <div class="small muted" style="margin-top:8px">
          Countries: {s.by_country.map((c) => `${c.name} ${fmt(c.value, 0)}`).join(' · ')}
        </div>
      {/if}
    </div>
    <div class="card span-2">
      <h2>Latest visits</h2>
      <ExpenseList
        items={s.recent.map((e) => ({
          ...e,
          amount_display: e.v,
          amount_alt: e.v,
          category_color: s.color,
          payment_method: e.pm,
        }))}
        onpick={(e) => go(`/expense/${e.id}`)}
        grouped={false}
      />
    </div>
  </div>
{:else if !error}
  <div class="loading">Loading…</div>
{/if}
