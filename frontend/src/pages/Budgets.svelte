<script>
  import { api } from '../lib/api.js';
  import {
    app,
    changed,
    toast,
    isSingle,
    enabledCurrencies,
    primaryCurrency,
  } from '../lib/state.svelte.js';
  import { fmt, todayIso } from '../lib/format.js';
  import BudgetBars from '../components/BudgetBars.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  const single = isSingle();
  const enabled = enabledCurrencies();
  const primary = primaryCurrency();
  const optionsFor = (current) =>
    current && !enabled.includes(current) ? [...enabled, current] : enabled;

  let data = $state(null);
  let total = $state({ amount: '', currency: primary });
  let lines = $state([]);
  let status = $state.raw(null);
  let fxInfo = $state(null);
  let statusFx = $state(null);
  let saving = $state(false);
  const month = todayIso().slice(0, 7);

  function load() {
    api('/budgets', { params: { ccy: app.ccy } }).then((r) => {
      data = r;
      fxInfo = r.fx_unavailable ?? null;
      total = { amount: r.total ? String(r.total.amount) : '', currency: r.total?.currency ?? primary };
      lines = r.categories
        .filter((c) => !c.archived || c.amount !== null)
        .map((c) => ({
          ...c,
          amount: c.amount === null ? '' : String(c.amount),
          currency: c.amount === null ? primary : c.currency,
        }));
    });
  }
  $effect(() => {
    app.ccy;
    app.version;
    load();
  });
  $effect(() => {
    app.version;
    api('/stats/month', { params: { month, basis: app.basis, ccy: app.ccy } }).then((r) => {
      status = r;
      statusFx = r.fx_unavailable ?? null;
    });
  });
  let pageFx = $derived(statusFx?.count > 0 ? statusFx : fxInfo);

  const num = (v) => (String(v).trim() === '' ? null : parseFloat(String(v).replace(/['\s]/g, '').replace(',', '.')));
  let sumLines = $derived(lines.reduce((a, l) => a + (l.currency === app.ccy ? num(l.amount) || 0 : 0), 0));

  function fillAverages() {
    for (const l of lines) {
      if (num(l.amount) === null && l.avg6 > 0) {
        l.amount = String(Math.ceil(l.avg6 / 10) * 10);
        l.currency = primary;
      }
    }
    if (num(total.amount) === null && data?.total_avg6) {
      total.amount = String(Math.ceil(data.total_avg6 / 50) * 50);
      total.currency = primary;
    }
  }

  async function save() {
    for (const l of lines)
      if (num(l.amount) !== null && !(num(l.amount) >= 0)) return toast(`Check the amount for ${l.name}`, 'err');
    saving = true;
    try {
      await api('/budgets', {
        method: 'PUT',
        body: {
          total: num(total.amount) === null ? null : { amount: num(total.amount), currency: total.currency },
          categories: lines.map((l) => ({ category_id: l.category_id, amount: num(l.amount), currency: l.currency })),
        },
      });
      toast('Budgets saved');
      changed();
      load();
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      saving = false;
    }
  }

  let pace = $derived.by(() => {
    const d = new Date();
    return d.getDate() / new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
  });
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Budgets</h1>{/if}
  <span class="spacer"></span>
  <button class="btn" onclick={fillAverages}>Fill empty with 6-month averages</button>
  <button class="btn primary" onclick={save} disabled={saving || !data}>Save</button>
</div>

<FxUnavailable info={pageFx} onretry={() => changed()} />

<div class="grid cols-2">
  <div class="card stack">
    <h2>Monthly budgets</h2>
    <p class="small muted" style="margin:0">
      Leave a category empty for no budget. "6-mo avg" is what you spent on average in the last {data?.months_used ?? 6} months
      (spread view). Budgets set in the other currency are converted at today's rate.
    </p>
    {#if data}
      <div class="row total-row">
        <b style="flex:1">Whole month</b>
        <span class="small muted num">
          avg {fmt(data.total_avg6, 0)}
          {#if data.total_avg6_unavailable}<FxUnavailable variant="badge" />{/if}
        </span>
        <input
          type="text"
          inputmode="decimal"
          bind:value={total.amount}
          placeholder="—"
          class="amt"
          aria-label="Whole month budget"
        />
        {#if single}
          <span class="badge">{total.currency}</span>
        {:else}
          <select bind:value={total.currency} class="ccy" aria-label="Whole month budget currency">
            {#each optionsFor(total.currency) as code (code)}<option value={code}>{code}</option>{/each}
          </select>
        {/if}
      </div>
      <div class="table-wrap" style="border:0">
        <table class="t">
          <thead><tr><th>Category</th><th class="right">6-mo avg</th><th class="right">Budget</th><th></th></tr></thead>
          <tbody>
            {#each lines as l (l.category_id)}
              <tr>
                <td><span class="dot" style="--c:{l.color}"></span> {l.name}</td>
                <td class="num right muted">
                  {fmt(l.avg6, 0)}
                  {#if l.avg6_unavailable}<FxUnavailable variant="badge" />{/if}
                </td>
                <td class="right">
                  <input
                    type="text"
                    inputmode="decimal"
                    bind:value={l.amount}
                    placeholder="—"
                    class="amt"
                    aria-label={`Budget for ${l.name}`}
                  />
                </td>
                <td style="width:90px">
                  {#if single}
                    <span class="badge">{l.currency}</span>
                  {:else}
                    <select bind:value={l.currency} class="ccy" aria-label={`Budget currency for ${l.name}`}>
                      {#each optionsFor(l.currency) as code (code)}<option value={code}>{code}</option>{/each}
                    </select>
                  {/if}
                </td>
              </tr>
            {/each}
          </tbody>
          <tfoot>
            <tr><td>Sum of categories</td><td></td><td class="num right">{fmt(sumLines, 0)} {app.ccy}</td><td></td></tr>
          </tfoot>
        </table>
      </div>
    {:else}
      <div class="loading">Loading…</div>
    {/if}
  </div>
  <div class="card" style="align-self:start">
    <div class="card-head">
      <h2>This month so far</h2>
      <span class="spacer"></span><span class="small muted">
        {app.basis === 'spread' ? 'spread' : 'by payment date'} · {app.ccy}
      </span>
    </div>
    {#if status}
      <BudgetBars total={status.budget_total} items={status.budgets} {pace} />
      <p class="small muted" style="margin-top:12px">
        The thin mark shows where you'd be if you spent evenly through the month. Orange = on track to go over by month
        end.
      </p>
    {/if}
  </div>
</div>

<style>
  .amt {
    text-align: right;
    max-width: 120px;
    min-height: 34px !important;
    padding: 5px 8px !important;
    margin-left: auto;
  }
  .ccy {
    min-height: 34px !important;
    padding: 5px 6px !important;
    width: 76px;
  }
  .total-row {
    padding: 10px 12px;
    background: var(--surface-2);
    border-radius: 10px;
  }
</style>
