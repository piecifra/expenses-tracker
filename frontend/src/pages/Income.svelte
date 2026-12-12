<script>
  import { api } from '../lib/api.js';
  import {
    app,
    changed,
    toast,
    inCcy,
    inCcyUnavailable,
    isSingle,
    enabledCurrencies,
    primaryCurrency,
  } from '../lib/state.svelte.js';
  import { fmt, money, monthLabel, dateLabel, addMonths, todayIso } from '../lib/format.js';
  import { incomeVsSpending } from '../lib/charts.js';
  import Chart from '../components/Chart.svelte';
  import Kpi from '../components/Kpi.svelte';
  import Modal from '../components/Modal.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';

  const cur = todayIso().slice(0, 7);
  let list = $state.raw({ items: [], names: [] });
  let ov = $state.raw(null);
  let listFx = $state(null);
  let overviewFx = $state(null);
  let editing = $state(null);

  const single = isSingle();
  const enabled = enabledCurrencies();
  const primary = primaryCurrency();
  const optionsFor = (current) =>
    current && !enabled.includes(current) ? [...enabled, current] : enabled;

  function blank(from = null) {
    const fromCurrency = from?.currency;
    return {
      name: from?.name ?? '',
      amount: from ? String(from.amount) : '',
      currency: single ? primary : fromCurrency && enabled.includes(fromCurrency) ? fromCurrency : primary,
      date: todayIso(),
      notes: '',
    };
  }
  let form = $state(blank());

  $effect(() => {
    const ccy = app.ccy,
      basis = app.basis;
    app.version;
    api('/income')
      .then((r) => {
        list = r;
        listFx = r?.fx_unavailable ?? null;
      })
      .catch((e) => toast(e.message, 'err'));
    api('/stats/overview', { params: { basis, start: addMonths(cur, -11), end: cur, ccy } })
      .then((r) => {
        ov = r;
        overviewFx = r?.fx_unavailable ?? null;
      })
      .catch(() => {});
  });
  let pageFx = $derived(listFx?.count > 0 ? listFx : overviewFx);

  const num = (v) => parseFloat(String(v).replace(/['\s]/g, '').replace(',', '.'));
  function body(f) {
    return {
      name: f.name.trim(),
      amount: num(f.amount),
      currency: f.currency,
      date: f.date,
      notes: f.notes?.trim() || null,
    };
  }
  async function add(e) {
    e.preventDefault();
    if (!form.name.trim() || !(num(form.amount) > 0)) return toast('Add a name and an amount', 'err');
    try {
      const saved = await api('/income', { method: 'POST', body: body(form) });
      toast(
        saved?.fx_unavailable
          ? `Added ${form.name}: exchange rate unavailable, conversion pending`
          : `Added ${form.name}`,
        saved?.fx_unavailable ? 'warn' : 'ok',
      );
      form = blank();
      changed();
    } catch (err) {
      toast(err.message, 'err');
    }
  }
  async function saveEdit(e) {
    e.preventDefault();
    try {
      const saved = await api(`/income/${editing.id}`, { method: 'PUT', body: body(editing) });
      if (saved?.fx_unavailable) {
        toast('Saved: exchange rate unavailable, conversion pending', 'warn');
      }
      editing = null;
      changed();
    } catch (err) {
      toast(err.message, 'err');
    }
  }
  async function remove() {
    if (!confirm(`Delete "${editing.name}"?`)) return;
    await api(`/income/${editing.id}`, { method: 'DELETE' });
    editing = null;
    changed();
  }

  let groups = $derived.by(() => {
    const out = [];
    for (const i of list.items) {
      const m = i.date.slice(0, 7);
      let g = out[out.length - 1];
      if (!g || g.month !== m) out.push((g = { month: m, items: [], total: null, unavailable: 0 }));
      g.items.push(i);
      const value = inCcy(i);
      if (inCcyUnavailable(i) || value === null || value === undefined) g.unavailable++;
      else g.total = (g.total ?? 0) + value;
    }
    return out;
  });
  let stats = $derived.by(() => {
    if (!ov || ov.empty) return null;
    const idx = ov.complete_months.map((m) => ov.months.indexOf(m)).filter((i) => ov.income[i] > 0);
    if (!idx.length) return null;
    const inc = idx.reduce((a, i) => a + ov.income[i], 0) / idx.length;
    const spent = idx.reduce((a, i) => a + ov.total[i], 0) / idx.length;
    return { inc, spent, rate: (100 * (inc - spent)) / inc, n: idx.length };
  });
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Income</h1>{/if}
</div>

<FxUnavailable info={pageFx} onretry={() => changed()} />

{#if stats}
  <div class="grid kpis" style="margin-bottom:14px">
    <Kpi label="Average income" value={fmt(stats.inc, 0)} sub={`${app.ccy} per month · ${stats.n} months`} />
    <Kpi label="Average spending" value={fmt(stats.spent, 0)} sub="same months" />
    <Kpi
      label="Savings rate"
      value={`${Math.round(stats.rate)}%`}
      tone={stats.rate < 0 ? 'pos' : 'neg'}
      sub={`${money(stats.inc - stats.spent, 0)} saved per month`}
    />
  </div>
{/if}

<div class="grid cols-2">
  <form class="card stack" onsubmit={add}>
    <h2>Add income</h2>
    <div class="grid cols-2">
      <label class="field">
        <span>What</span>
        <input type="text" bind:value={form.name} list="income-names" placeholder="e.g. Salary" />
        <datalist id="income-names">
          {#each list.names as n}<option value={n}></option>{/each}
        </datalist>
      </label>
      <label class="field"><span>Date</span><input type="date" bind:value={form.date} /></label>
    </div>
    <div class="row">
      <input
        type="text"
        inputmode="decimal"
        bind:value={form.amount}
        placeholder="Amount"
        style="font-size:18px;font-weight:600"
      />
      {#if !single}
        <div class="seg" role="group" aria-label="Currency">
          {#each enabled as code (code)}
            <button type="button" class:on={form.currency === code} onclick={() => (form.currency = code)}>
              {code}
            </button>
          {/each}
        </div>
      {/if}
    </div>
    <label class="field"><span>Notes</span><input type="text" bind:value={form.notes} /></label>
    <div class="row">
      {#if list.items.length}
        <button type="button" class="btn ghost small" onclick={() => (form = blank(list.items[0]))}>
          Same as last ({list.items[0].name})
        </button>
      {/if}
      <span class="spacer"></span>
      <button class="btn primary">Add</button>
    </div>
  </form>

  <div class="card">
    <h2>
      Income vs spending <span class="small muted">({app.basis === 'spread' ? 'spread' : 'by payment date'})</span>
    </h2>
    {#if ov && !ov.empty}
      <Chart
        option={incomeVsSpending(ov.months, ov.income, ov.total, ov.savings_rate)}
        height={app.isMobile ? 240 : 280}
      />
    {/if}
  </div>

  <div class="card span-2">
    <h2>History</h2>
    {#each groups as g (g.month)}
      <div class="day-head" style="margin-top:10px">
        <span>{monthLabel(g.month)}</span>
        <span class="num">
          {money(g.total)}
          {#if g.unavailable}
            <FxUnavailable
              variant="badge"
              label="incomplete"
              title={`${g.unavailable} amount${g.unavailable === 1 ? '' : 's'} not converted — exchange rate unavailable`}
            />
          {/if}
        </span>
      </div>
      <table class="t">
        <tbody>
          {#each g.items as i (i.id)}
            <tr
              style="cursor:pointer"
              onclick={() => (editing = { ...i, amount: String(i.amount), notes: i.notes ?? '' })}
            >
              <td>{dateLabel(i.date)}</td><td>
                <b>{i.name}</b>
                {#if i.notes}<span class="muted small">{i.notes}</span>{/if}
              </td>
              <td class="num right">{fmt(i.amount)} {i.currency}</td>
              <td class="num right muted">
                {#if inCcyUnavailable(i)}
                  {money(inCcy(i))}
                  <FxUnavailable variant="badge" />
                {:else if i.currency !== app.ccy}
                  {money(inCcy(i))}
                {/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    {:else}
      <div class="empty small">No income recorded yet. Add your salary to see how much you save each month.</div>
    {/each}
  </div>
</div>

{#if editing}
  <Modal title="Edit income" onclose={() => (editing = null)}>
    <form class="stack" onsubmit={saveEdit}>
      <label class="field"><span>What</span><input type="text" bind:value={editing.name} /></label>
      <div class="grid cols-2">
        <label class="field">
          <span>Amount</span><input type="text" inputmode="decimal" bind:value={editing.amount} />
        </label>
        <label class="field">
          <span>Currency</span>
          {#if single}
            <span class="badge">{editing.currency}</span>
          {:else}
            <select bind:value={editing.currency}>
              {#each optionsFor(editing.currency) as code (code)}<option value={code}>{code}</option>{/each}
            </select>
          {/if}
        </label>
      </div>
      <label class="field"><span>Date</span><input type="date" bind:value={editing.date} /></label>
      <label class="field"><span>Notes</span><input type="text" bind:value={editing.notes} /></label>
      {#if editing.fx_unavailable || inCcyUnavailable(editing)}
        <div class="small">
          <FxUnavailable variant="badge" label="Exchange rate unavailable" />
          <span class="muted">The original amount is kept; conversion is pending.</span>
        </div>
      {/if}
      <div class="row">
        <button type="button" class="btn danger" onclick={remove}>Delete</button>
        <span class="spacer"></span>
        <button type="button" class="btn" onclick={() => (editing = null)}>Cancel</button>
        <button class="btn primary">Save</button>
      </div>
    </form>
  </Modal>
{/if}
