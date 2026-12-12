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
  import { fmt, money, monthLabel, dateLabel, todayIso } from '../lib/format.js';
  import { forecastChart } from '../lib/charts.js';
  import Chart from '../components/Chart.svelte';
  import Modal from '../components/Modal.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';
  import { fieldUnavailable } from '../lib/fx.js';

  let fc = $state.raw(null);
  let goals = $state.raw([]);
  let forecastFx = $state(null);
  let goalsFx = $state(null);
  let editGoal = $state(null);
  let contrib = $state({}); // goal id -> { amount, date }
  let open = $state(null); // goal id with history shown

  const single = isSingle();
  const enabled = enabledCurrencies();
  const primary = primaryCurrency();
  const optionsFor = (current) =>
    current && !enabled.includes(current) ? [...enabled, current] : enabled;

  $effect(() => {
    const ccy = app.ccy;
    app.version;
    api('/stats/forecast', { params: { ccy } })
      .then((r) => {
        fc = r;
        forecastFx = r?.fx_unavailable ?? null;
      })
      .catch((e) => toast(e.message, 'err'));
    api('/goals', { params: { ccy } })
      .then((r) => {
        goals = Array.isArray(r) ? r : (r?.items ?? []);
        goalsFx = Array.isArray(r) ? null : (r?.fx_unavailable ?? null);
      })
      .catch((e) => toast(e.message, 'err'));
  });

  const goalUnavailable = (g) =>
    g?.fx_unavailable === true ||
    fieldUnavailable(g, 'target_display') ||
    fieldUnavailable(g, 'saved_display');
  let planFx = $derived.by(() => {
    if (forecastFx?.count > 0) return forecastFx;
    if (goalsFx?.count > 0) return goalsFx;
    const affected = goals.filter(goalUnavailable);
    return affected.length ? { count: affected.length, rows: [] } : null;
  });

  const num = (v) =>
    parseFloat(
      String(v ?? '')
        .replace(/['\s]/g, '')
        .replace(',', '.'),
    );
  function newGoal() {
    editGoal = { id: null, name: '', target: '', currency: primary, target_date: '', notes: '', archived: false };
  }
  async function saveGoal(e) {
    e.preventDefault();
    const body = {
      name: editGoal.name,
      target: num(editGoal.target),
      currency: editGoal.currency,
      target_date: editGoal.target_date || null,
      notes: editGoal.notes || null,
      archived: !!editGoal.archived,
    };
    if (!body.name || !(body.target > 0)) return toast('Give the goal a name and an amount', 'err');
    try {
      if (editGoal.id) await api(`/goals/${editGoal.id}`, { method: 'PUT', body });
      else await api('/goals', { method: 'POST', body });
      editGoal = null;
      changed();
    } catch (err) {
      toast(err.message, 'err');
    }
  }
  async function deleteGoal() {
    if (!confirm(`Delete goal "${editGoal.name}" and its history?`)) return;
    await api(`/goals/${editGoal.id}`, { method: 'DELETE' });
    editGoal = null;
    changed();
  }
  async function addContribution(g, sign = 1) {
    const c = contrib[g.id] || {};
    const amount = num(c.amount);
    if (!amount) return toast('Enter an amount', 'err');
    try {
      await api(`/goals/${g.id}/contributions`, {
        method: 'POST',
        body: { date: c.date || todayIso(), amount: sign * amount },
      });
      contrib[g.id] = { amount: '', date: '' };
      toast(sign > 0 ? `Added ${fmt(amount)} to ${g.name}` : `Took ${fmt(amount)} out of ${g.name}`);
      changed();
    } catch (err) {
      toast(err.message, 'err');
    }
  }
  async function removeContribution(g, c) {
    if (!confirm(`Remove ${fmt(c.amount)} on ${dateLabel(c.date)}?`)) return;
    await api(`/goals/${g.id}/contributions/${c.id}`, { method: 'DELETE' });
    changed();
  }
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Plan</h1>{/if}<span class="small muted">forecast and savings goals · {app.ccy}</span>
</div>

<FxUnavailable info={planFx} onretry={() => changed()} />

{#if fc}
  <div class="card">
    <div class="card-head">
      <h2>Next 3 months</h2>
      <span class="spacer"></span>
      <span class="small muted">
        fixed costs on their dates + your usual everyday spending ({money(fc.variable_avg, 0)}/month) + trips already
        paid
      </span>
    </div>
    <Chart option={forecastChart(fc.months)} height={app.isMobile ? 240 : 300} />
    <div class="table-wrap" style="border:0;margin-top:8px">
      <table class="t">
        <thead>
          <tr>
            <th>Month</th><th class="right">Fixed</th><th class="right">Everyday</th><th class="right">Booked</th><th
              class="right"
            >
              Expected
            </th>
            {#if fc.income_avg}<th class="right">Income</th><th class="right">Saving</th>{/if}
          </tr>
        </thead>
        <tbody>
          {#each fc.months as m (m.month)}
            <tr>
              <td>
                <b>{monthLabel(m.month)}</b>{#if m.is_current}&nbsp;<span class="small muted">
                    ({fmt(m.spent_so_far, 0)} spent so far)
                  </span>{/if}
              </td>
              <td
                class="num right"
                title={m.fixed_items.map((i) => `${i.name} ${fmt(i.amount)}${i.date ? ' · ' + i.date : ''}`).join('\n')}
              >
                {fmt(m.fixed, 0)}
              </td>
              <td class="num right">{fmt(m.variable, 0)}</td>
              <td class="num right" title={m.booked_items.map((b) => `${b.name} ${fmt(b.amount)}`).join('\n')}>
                {m.booked ? fmt(m.booked, 0) : '·'}
              </td>
              <td class="num right"><b>{fmt(m.total, 0)}</b></td>
              {#if fc.income_avg}<td class="num right muted">{fmt(m.income, 0)}</td>
                <td class="num right" class:pos={m.savings < 0} class:neg={m.savings >= 0}>{fmt(m.savings, 0)}</td>{/if}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <details class="small" style="margin-top:8px">
      <summary class="muted">Fixed costs expected</summary>
      {#each fc.months as m}
        {#if m.fixed_items.length}
          <div style="margin-top:6px">
            <b>{monthLabel(m.month)}</b>: {#each m.fixed_items as i, k}{k ? ' · ' : ''}{i.name}
              {fmt(i.amount, 0)}{i.date ? ` (${dateLabel(i.date)})` : ''}{/each}
          </div>
        {/if}
      {/each}
    </details>
    {#if !fc.income_avg}<div class="small muted" style="margin-top:6px">
        Add your income to see what you'll save each month.
      </div>{/if}
  </div>
{/if}

<div class="row" style="margin:22px 0 10px">
  <h2>Savings goals</h2>
  <span class="spacer"></span><button class="btn" onclick={newGoal}>+ New goal</button>
</div>
<div class="grid cols-2">
  {#each goals as g (g.id)}
    <div class="card goal" class:archived={g.archived}>
      <div class="row">
        <h2>{g.name}</h2>
        {#if g.pct >= 100}<span class="badge accent">reached</span>{:else if g.on_track === false}<span
            class="badge warn"
          >
            behind
          </span>{:else if g.on_track}<span class="badge accent">on track</span>{/if}
        <span class="spacer"></span>
        <button
          class="btn ghost small"
          onclick={() =>
            (editGoal = { ...g, target: String(g.target), target_date: g.target_date ?? '', notes: g.notes ?? '' })}
        >
          Edit
        </button>
      </div>
      <div class="row" style="align-items:baseline;margin:8px 0 6px">
        <span class="big num">{fmt(goalUnavailable(g) ? g.saved_display : g.saved, 0)}</span>
        <span class="muted">
          {#if goalUnavailable(g)}
            of {fmt(g.target_display, 0)} {app.ccy}
          {:else}
            of {fmt(g.target, 0)} {g.currency}
          {/if}
        </span>
        <span class="spacer"></span><span class="num">
          <b>{g.pct === null || g.pct === undefined ? '–' : `${Math.round(g.pct)}%`}</b>
        </span>
      </div>
      <div class="track"><div class="fill" style="width:{g.pct ?? 0}%"></div></div>
      {#if goalUnavailable(g)}
        <div class="small" style="margin-top:6px">
          <FxUnavailable variant="badge" />
          <span class="muted">recorded {fmt(g.saved, 0)} / {fmt(g.target, 0)} {g.currency}</span>
        </div>
      {/if}
      <div class="small muted" style="margin-top:6px">
        {#if goalUnavailable(g)}
          Conversion is pending; the original goal amounts are kept.
        {:else if g.left > 0}
          {fmt(g.left, 0)} to go{#if g.target_date}{' by '}{dateLabel(g.target_date)}: {fmt(g.need_per_month, 0)}/month
            needed{/if}.
          {#if g.pace > 0}{' Your pace: '}{fmt(g.pace, 0)}/month{#if g.eta && g.eta !== 'done'}, reached around {dateLabel(
                g.eta,
              )}{/if}.{/if}
        {:else}Goal reached.{/if}
      </div>
      <div class="row wrap" style="margin-top:10px;gap:6px">
        <input
          type="text"
          inputmode="decimal"
          placeholder="Amount"
          style="max-width:120px;min-height:34px"
          value={contrib[g.id]?.amount ?? ''}
          oninput={(e) => (contrib[g.id] = { ...(contrib[g.id] || {}), amount: e.currentTarget.value })}
        />
        <input
          type="date"
          style="max-width:150px;min-height:34px"
          value={contrib[g.id]?.date ?? ''}
          oninput={(e) => (contrib[g.id] = { ...(contrib[g.id] || {}), date: e.currentTarget.value })}
        />
        <button class="btn small primary" onclick={() => addContribution(g, 1)}>Add</button>
        <button class="btn small" onclick={() => addContribution(g, -1)} title="Money taken out">Take out</button>
        <span class="spacer"></span>
        {#if g.contributions.length}<button
            class="btn small ghost"
            onclick={() => (open = open === g.id ? null : g.id)}
          >
            {open === g.id ? 'Hide' : 'History'}
          </button>{/if}
      </div>
      {#if open === g.id}
        <table class="t small" style="margin-top:8px">
          <tbody>
            {#each g.contributions as c (c.id)}
              <tr>
                <td>{dateLabel(c.date)}</td><td class="num right" class:pos={c.amount < 0}>{fmt(c.amount)}</td>
                <td class="right">
                  <button class="icon-btn" onclick={() => removeContribution(g, c)} aria-label="Remove">×</button>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}
    </div>
  {:else}
    <div class="card empty">
      No goals yet. Create one (e.g. "New Kitchen 2027: 4,000 {primary}") and add what you put aside.
    </div>
  {/each}
</div>

{#if editGoal}
  <Modal title={editGoal.id ? 'Edit goal' : 'New goal'} onclose={() => (editGoal = null)}>
    <form class="stack" onsubmit={saveGoal}>
      <label class="field">
        <span>Name</span><input type="text" bind:value={editGoal.name} placeholder="e.g. New Kitchen 2027" />
      </label>
      <div class="grid cols-2">
        <label class="field">
          <span>Target amount</span><input type="text" inputmode="decimal" bind:value={editGoal.target} />
        </label>
        <label class="field">
          <span>Currency</span>
          {#if single}
            <span class="badge">{editGoal.currency}</span>
          {:else}
            <select bind:value={editGoal.currency}>
              {#each optionsFor(editGoal.currency) as code (code)}<option value={code}>{code}</option>{/each}
            </select>
          {/if}
        </label>
      </div>
      <label class="field"><span>By (optional)</span><input type="date" bind:value={editGoal.target_date} /></label>
      <label class="field"><span>Notes</span><input type="text" bind:value={editGoal.notes} /></label>
      {#if editGoal.id}<label class="check">
          <input type="checkbox" bind:checked={editGoal.archived} /> Archived
        </label>{/if}
      <div class="row">
        {#if editGoal.id}<button type="button" class="btn danger" onclick={deleteGoal}>Delete</button>{/if}
        <span class="spacer"></span>
        <button type="button" class="btn" onclick={() => (editGoal = null)}>Cancel</button>
        <button class="btn primary">Save</button>
      </div>
    </form>
  </Modal>
{/if}

<style>
  .big {
    font-size: 26px;
    font-weight: 700;
  }
  .track {
    height: 10px;
    background: var(--surface-2);
    border-radius: 99px;
    overflow: hidden;
  }
  .fill {
    height: 100%;
    background: var(--ok);
    border-radius: 99px;
  }
  .goal.archived {
    opacity: 0.6;
  }
</style>
