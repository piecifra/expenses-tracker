<script>
  import { api } from '../lib/api.js';
  import { app, changed, toast } from '../lib/state.svelte.js';
  import { route, go } from '../lib/router.svelte.js';
  import { fmt, monthLabel, monthEnd, addMonths, todayIso, dateLabel } from '../lib/format.js';
  import { stackedMonthly, PALETTE } from '../lib/charts.js';
  import Chart from '../components/Chart.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  const cur = todayIso().slice(0, 7);
  let tab = $derived(route.query.tab === 'check' ? 'check' : 'totals');
  const setTab = (t) => go('/cards', t === 'check' ? { tab: t } : null, { replace: true });

  // ---------------- totals per card and month (display currency)
  let months = $state(12);
  let t = $state.raw(null);
  let fxInfo = $state(null);
  let error = $state('');
  $effect(() => {
    if (tab !== 'totals') return;
    const start = addMonths(cur, -(months - 1)),
      ccy = app.ccy;
    app.version;
    api('/stats/cards', { params: { start, end: cur, ccy } })
      .then((r) => {
        t = r;
        fxInfo = r?.fx_unavailable ?? null;
      })
      .catch((e) => (error = e.message));
  });

  let chart = $derived.by(() => {
    if (!t) return null;
    const rows = [...t.rows].reverse();
    const series = Object.fromEntries(t.methods.map((c) => [c, rows.map((r) => r.methods[c])]));
    const colors = Object.fromEntries(t.methods.map((c, i) => [c, PALETTE[i % PALETTE.length]]));
    return stackedMonthly(
      rows.map((r) => r.month),
      series,
      colors,
    );
  });

  function openCell(month, card) {
    const range = { start: `${month}-01`, end: monthEnd(month) };
    if (card === '__none__') go('/expenses', { ...range, no_payment_method: 'true' });
    else go('/expenses', { ...range, payment_method_id: t.ids[card] });
  }

  // ---------------- statement check (card currency, billing cycle)
  let rec = $state.raw(null);
  let recFx = $state(null);
  let pageFx = $derived(fxInfo?.count > 0 ? fxInfo : recFx);
  $effect(() => {
    if (tab !== 'check') return;
    app.version;
    api('/statements', { params: { periods: 12 } })
      .then((r) => {
        rec = r;
        recFx = r?.fx_unavailable ?? null;
      })
      .catch((e) => (error = e.message));
  });

  async function saveStatement(card, p, text) {
    const v = text.trim() === '' ? null : parseFloat(text.replace(/['\s]/g, '').replace(',', '.'));
    if (v !== null && !Number.isFinite(v)) return toast('Not a number', 'err');
    if (v === p.statement) return;
    try {
      await api('/statements', { method: 'PUT', body: { payment_method_id: card.id, period: p.period, amount: v } });
      changed();
    } catch (e) {
      toast(e.message, 'err');
    }
  }
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Payment methods</h1>{/if}
  <div class="seg">
    <button class:on={tab === 'totals'} onclick={() => setTab('totals')}>Totals</button>
    <button class:on={tab === 'check'} onclick={() => setTab('check')}>Statement check</button>
  </div>
  {#if tab === 'totals'}
    <div class="seg">
      {#each [6, 12, 24] as n}<button class:on={months === n} onclick={() => (months = n)}>{n}m</button>{/each}
    </div>
  {/if}
  <span class="spacer"></span>
  <a class="small" href="#/settings?tab=methods">Edit the list</a>
</div>

{#if error}<div class="banner">{error}</div>{/if}

<FxUnavailable info={pageFx} onretry={() => changed()} />

{#if tab === 'totals' && t}
  {#if t.cashback.length}
    <div class="card" style="margin-bottom:14px">
      <div class="card-head">
        <h2>Cashback</h2>
        <span class="small muted">last {months} months · {app.ccy}</span>
        <span class="spacer"></span><a class="small" href="#/settings?tab=methods">Rates</a>
      </div>
      <table class="t">
        <thead>
          <tr>
            <th>Payment method</th><th class="right">Rate</th><th class="right">Paid with it</th><th class="right">
              Cashback
            </th><th class="right">Per month</th>
          </tr>
        </thead>
        <tbody>
          {#each t.cashback as c (c.id)}
            <tr>
              <td>{c.name}</td><td class="num right">{c.pct}%</td><td class="num right">{fmt(c.spent)}</td>
              <td class="num right cb"><b>{fmt(c.cashback)}</b></td><td class="num right muted">{fmt(c.per_month)}</td>
            </tr>
          {/each}
        </tbody>
        {#if t.cashback.length > 1}
          <tfoot>
            <tr>
              <td>Total</td><td></td><td></td><td class="num right cb"><b>{fmt(t.cashback_total)}</b></td>
              <td class="num right muted">{fmt(t.cashback_total / months)}</td>
            </tr>
          </tfoot>
        {/if}
      </table>
    </div>
  {/if}
  <p class="small muted" style="margin:-6px 0 12px">
    Everything paid with each card, bank account or cash, by payment date, in {app.ccy}. Click a number to see those
    expenses.
    {#if !t.cashback.length}Does a card give cashback? Set its rate in <a href="#/settings?tab=methods">
        Settings › Payment methods
      </a>.{/if}
  </p>
  <div class="table-wrap">
    <table class="t">
      <thead>
        <tr>
          <th>Month</th>
          {#each t.methods as c}<th class="right">{c}</th>{/each}
          <th class="right">No method</th>
          <th class="right">Total</th>
          {#if t.cashback.length}<th class="right">Cashback</th>{/if}
          <th>Trips</th>
        </tr>
      </thead>
      <tbody>
        {#each t.rows as r (r.month)}
          <tr>
            <td style="white-space:nowrap"><b>{monthLabel(r.month, true)}</b></td>
            {#each t.methods as c}
              <td class="num right" style="cursor:pointer" onclick={() => openCell(r.month, c)}>
                {r.methods[c] ? fmt(r.methods[c]) : '·'}
              </td>
            {/each}
            <td class="num right muted" style="cursor:pointer" onclick={() => openCell(r.month, '__none__')}>
              {r.no_method ? fmt(r.no_method) : '·'}
            </td>
            <td class="num right">
              <b>{fmt(r.total)}</b>
              {#if r.total_unavailable}<FxUnavailable variant="badge" />{/if}
            </td>
            {#if t.cashback.length}<td class="num right cb">{r.cashback ? fmt(r.cashback) : '·'}</td>{/if}
            <td class="small trips">
              {#each r.trips as tr}<div>{tr.name}&nbsp;<span class="muted num">{fmt(tr.value, 0)}</span></div>{/each}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
  <div class="card" style="margin-top:14px">
    <h2>Per payment method, per month</h2>
    <Chart option={chart} height={app.isMobile ? 260 : 320} />
  </div>
{:else if tab === 'check' && rec}
  <p class="small muted" style="margin:-6px 0 12px">
    Type the total of each card or account statement. The app compares it with what you recorded for the same period, in
    that statement's currency. A difference usually means a forgotten expense (or the bank's exchange rate on foreign
    payments). Which methods appear here, their billing day and currency: <a href="#/settings?tab=methods">
      Settings › Payment methods
    </a> ("Statement check").
  </p>
  <div class="grid cols-2">
    {#each rec.cards as card (card.id)}
      <div class="card">
        <div class="card-head">
          <h2>{card.name}</h2>
          <span class="badge">{card.currency}</span>
          {#if card.cycle_day > 1}<span class="badge">billing day {card.cycle_day}</span>{/if}
        </div>
        <table class="t">
          <thead>
            <tr>
              <th>Statement</th><th class="right">Recorded</th><th class="right">Statement total</th><th class="right">
                Difference
              </th>
            </tr>
          </thead>
          <tbody>
            {#each card.periods as p (p.period)}
              <tr>
                <td>
                  <b>{monthLabel(p.period, true)}</b>
                  {#if card.cycle_day > 1}<div class="small muted">{dateLabel(p.from)} – {dateLabel(p.to)}</div>{/if}
                </td>
                <td class="num right">
                  <a href={`#/expenses?payment_method_id=${card.id}&start=${p.from}&end=${p.to}`}>{fmt(p.recorded)}</a>
                  {#if p.fx_unavailable}<FxUnavailable variant="badge" />{/if}
                  <div class="small muted">{p.count} payments</div>
                </td>
                <td class="right" style="width:130px">
                  <input
                    type="text"
                    inputmode="decimal"
                    class="stmt"
                    value={p.statement ?? ''}
                    placeholder="—"
                    onchange={(e) => saveStatement(card, p, e.currentTarget.value)}
                    aria-label="Statement total"
                  />
                </td>
                <td class="num right">
                  {#if p.diff === null}<span class="muted">·</span>
                  {:else if p.ok}<span class="badge ok">✓ {p.diff ? fmt(p.diff) : ''}</span>
                  {:else}<span class="badge bad">{p.diff > 0 ? '+' : ''}{fmt(p.diff)}</span>{/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/each}
  </div>
{:else}
  <div class="loading">Loading…</div>
{/if}

<style>
  .cb {
    color: var(--ok);
  }
  .trips {
    min-width: 170px;
    white-space: nowrap;
  }
  .stmt {
    text-align: right;
    min-height: 32px !important;
    padding: 4px 8px !important;
  }
  .badge.ok {
    background: color-mix(in srgb, var(--ok) 16%, transparent);
    color: var(--ok);
  }
  .badge.bad {
    background: color-mix(in srgb, var(--danger) 16%, transparent);
    color: var(--danger);
  }
</style>
