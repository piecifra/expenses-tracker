<script>
  import { api } from '../lib/api.js';
  import { app, changed, toast } from '../lib/state.svelte.js';
  import { go } from '../lib/router.svelte.js';
  import { fmt, money, dateLabel, dayLabel, addMonths, todayIso } from '../lib/format.js';
  import { stackedMonthly } from '../lib/charts.js';
  import Chart from '../components/Chart.svelte';
  import Kpi from '../components/Kpi.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  let f = $state.raw(null);
  let ov = $state.raw(null);
  let fixedFx = $state(null);
  let overviewFx = $state(null);
  let newName = $state('');
  const cur = todayIso().slice(0, 7);

  $effect(() => {
    const ccy = app.ccy;
    app.version;
    api('/fixed', { params: { ccy } })
      .then((r) => {
        f = r;
        fixedFx = r?.fx_unavailable ?? null;
      })
      .catch((e) => toast(e.message, 'err'));
    api('/stats/overview', { params: { basis: 'paid', start: addMonths(cur, -12), end: cur, ccy } })
      .then((r) => {
        ov = r;
        overviewFx = r?.fx_unavailable ?? null;
      })
      .catch(() => {});
  });
  let pageFx = $derived(fixedFx?.count > 0 ? fixedFx : overviewFx);

  let variableAvg = $derived.by(() => {
    if (!ov || ov.empty) return null;
    // Missing conversions are gaps, not zeroes: average what is available.
    const values = ov.complete_months
      .map((m) => ov.variable[ov.months.indexOf(m)])
      .filter((v) => v !== null && v !== undefined);
    return values.length ? values.reduce((a, v) => a + v, 0) / values.length : null;
  });

  async function rule(name, fixed) {
    try {
      await api('/shop_rules', { method: 'PUT', body: { name, fixed } });
      changed();
      if (fixed === true) newName = '';
    } catch (e) {
      toast(e.message, 'err');
    }
  }
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Fixed costs</h1>{/if}
</div>

<p class="small muted" style="margin:-6px 0 14px">
  Payments that come back regularly with a similar amount (rent, bills, subscriptions) are found automatically from the
  last two years. Correct the list with the buttons; your choices always win.
</p>

<FxUnavailable info={pageFx} onretry={() => changed()} />

{#if f}
  <div class="grid kpis">
    <Kpi big label="Fixed base" value={fmt(f.monthly_total, 0)} sub={`${app.ccy} per month`} />
    {#if variableAvg !== null}
      <Kpi label="Variable spending" value={fmt(variableAvg, 0)} sub="average of the last complete months" />
      <Kpi
        label="Fixed share"
        value={f.monthly_total === null || f.monthly_total_unavailable
          ? '–'
          : `${Math.round((100 * f.monthly_total) / (f.monthly_total + variableAvg))}%`}
        sub="of a typical month"
      />
    {/if}
    <Kpi label="Fixed costs" value={f.items.length} sub="detected or added" />
  </div>

  <div class="grid cols-2" style="margin-top:14px">
    <div class="card span-2">
      <h2>Fixed costs</h2>
      <div class="table-wrap" style="border:0">
        <table class="t">
          <thead>
            <tr>
              <th>Shop</th><th>How often</th><th class="right">Usual amount</th><th class="right">Per month</th><th>
                Last paid
              </th><th>Next</th><th></th>
            </tr>
          </thead>
          <tbody>
            {#each f.items as x (x.name)}
              <tr>
                <td>
                  <span class="dot" style="--c:{x.color}"></span>
                  <a href={`#/shop?name=${encodeURIComponent(x.name)}`}><b>{x.name}</b></a>
                  <div class="small muted">{x.category}{x.source === 'manual' ? ' · added by you' : ''}</div>
                </td>
                <td>{x.frequency}</td>
                <td class="num right">
                  {fmt(x.typical)}
                  {#if x.typical_unavailable}<FxUnavailable variant="badge" />{/if}
                </td>
                <td class="num right">
                  <b>{fmt(x.monthly)}</b>
                  {#if x.monthly_unavailable}<FxUnavailable variant="badge" />{/if}
                </td>
                <td class="small">{dateLabel(x.last_paid)}</td>
                <td class="small">{x.next_due ? dayLabel(x.next_due, app.meta?.today) : '–'}</td>
                <td class="right" style="white-space:nowrap">
                  {#if x.source === 'manual'}
                    <button class="btn small ghost" onclick={() => rule(x.name, null)}>Remove</button>
                  {:else}
                    <button class="btn small ghost" onclick={() => rule(x.name, false)} title="This isn't a fixed cost">
                      Not fixed
                    </button>
                  {/if}
                </td>
              </tr>
            {:else}
              <tr><td colspan="7" class="empty">Nothing found yet: needs a few months of data.</td></tr>
            {/each}
          </tbody>
          {#if f.items.length}
            <tfoot>
              <tr>
                <td colspan="3">Total</td>
                <td class="num right">
                  {money(f.monthly_total)}
                  {#if f.monthly_total_unavailable}<FxUnavailable variant="badge" />{/if}
                </td>
                <td colspan="3"></td>
              </tr>
            </tfoot>
          {/if}
        </table>
      </div>
      <div class="row wrap" style="margin-top:12px">
        <input
          type="text"
          list="fixed-names"
          bind:value={newName}
          placeholder="Shop name, e.g. Netflix"
          style="max-width:280px"
        />
        <datalist id="fixed-names">
          {#each app.meta?.names ?? [] as n}<option value={n}></option>{/each}
        </datalist>
        <button class="btn" disabled={!newName.trim()} onclick={() => rule(newName.trim(), true)}>Mark as fixed</button>
      </div>
    </div>

    {#if ov && !ov.empty}
      <div class="card span-2">
        <h2>Fixed vs variable, last 12 months <span class="small muted">(by payment date)</span></h2>
        <Chart
          option={stackedMonthly(
            ov.months,
            { Fixed: ov.fixed, Variable: ov.variable },
            { Fixed: '#6c5ce7', Variable: '#fdcb6e' },
          )}
          height={app.isMobile ? 240 : 300}
          onclick={(p) => {
            const m = ov.months[p.dataIndex];
            if (m) go('/', { month: m });
          }}
        />
      </div>
    {/if}

    {#if f.excluded.length}
      <div class="card span-2">
        <h2>Marked as not fixed</h2>
        <table class="t">
          <tbody>
            {#each f.excluded as x (x.name)}
              <tr>
                <td>{x.name}</td>
                <td class="muted">
                  {x.frequency} · ~{fmt(x.typical)}
                  {#if x.typical_unavailable}<FxUnavailable variant="badge" />{/if}
                </td>
                <td class="right">
                  <button class="btn small ghost" onclick={() => rule(x.name, null)}>Count as fixed again</button>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}
  </div>
{:else}
  <div class="loading">Loading…</div>
{/if}
