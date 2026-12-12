<script>
  import { api } from '../lib/api.js';
  import {
    app,
    toast,
    isSingle,
    enabledCurrencies,
    primaryCurrency,
  } from '../lib/state.svelte.js';
  import { fmt, money, dateLabel, rangeLabel, monthLabel, todayIso } from '../lib/format.js';
  import { metricLine, groupedMonthly, simpleBars, PALETTE } from '../lib/charts.js';
  import Chart from '../components/Chart.svelte';
  import Kpi from '../components/Kpi.svelte';
  import Modal from '../components/Modal.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';
  import { fieldUnavailable } from '../lib/fx.js';

  let d = $state.raw(null);
  let fxInfo = $state(null);
  let version = $state(0);
  let editing = $state(null);
  let busy = $state(false);
  let showImport = $state(false);

  // How full the tank is after filling: full, an estimate (3/4, 1/2, 1/4) or not known.
  const LEVELS = [
    ['full', 'Full'],
    ['0.75', '¾'],
    ['0.5', '½'],
    ['0.25', '¼'],
    ['unknown', 'Not sure'],
  ];
  const levelOf = (r) => (r.full_tank ? 'full' : r.level_after ? String(r.level_after) : 'unknown');
  const levelText = (r) =>
    r.full_tank
      ? 'Full'
      : r.level_after
        ? `${LEVELS.find(([v]) => v === String(r.level_after))?.[1] ?? Math.round(r.level_after * 100) + '%'} full`
        : 'Partial';
  const single = isSingle();
  const enabled = enabledCurrencies();
  const primary = primaryCurrency();
  const optionsFor = (current) =>
    current && !enabled.includes(current) ? [...enabled, current] : enabled;

  function blank() {
    return {
      id: null,
      date: todayIso(),
      odometer: '',
      liters: '',
      price_per_liter: '',
      total_price: '',
      currency: primary,
      level: 'full',
      notes: '',
    };
  }
  let form = $state(blank());

  $effect(() => {
    const ccy = app.ccy;
    version;
    api('/gas', { params: { ccy } })
      .then((r) => {
        d = r;
        fxInfo = r?.fx_unavailable ?? r?.summary?.fx_unavailable ?? null;
      })
      .catch((e) => toast(e.message, 'err'));
  });

  let last = $derived(d?.fillups?.[0] ?? null);
  let s = $derived(d?.summary ?? {});
  const num = (v) => {
    const n = parseFloat(
      String(v ?? '')
        .replace(/['\s]/g, '')
        .replace(',', '.'),
    );
    return Number.isFinite(n) && n > 0 ? n : null;
  };

  // Live preview of the missing amount and of the distance.
  function preview(f) {
    const l = num(f.liters),
      p = num(f.price_per_liter),
      t = num(f.total_price);
    let out = '';
    if (l && p && !t) out = `Total ${fmt(l * p)} ${f.currency}`;
    else if (l && t && !p) out = `${(t / l).toFixed(3)} ${f.currency}/l`;
    else if (p && t && !l) out = `${(t / p).toFixed(2)} l`;
    else if (l && p && t && Math.abs(l * p - t) > Math.max(0.1, 0.01 * t))
      out = `Check: ${l} l × ${p} = ${fmt(l * p)}, not ${fmt(t)}`;
    const km = num(f.odometer);
    if (km && last && !f.id) out += `${out ? ' · ' : ''}${fmt(km - last.odometer, 0)} km since the last fill-up`;
    return out;
  }

  function body(f) {
    return {
      date: f.date,
      odometer: num(f.odometer),
      liters: num(f.liters),
      price_per_liter: num(f.price_per_liter),
      total_price: num(f.total_price),
      currency: f.currency,
      full_tank: f.level === 'full',
      level_after: f.level === 'full' || f.level === 'unknown' ? null : Number(f.level),
      notes: f.notes?.trim() || null,
    };
  }

  // Tank size (used for partial fills and the range).
  let tankText = $state('');
  $effect(() => {
    if (d && tankText === '') tankText = String(d.tank_liters);
  });
  async function saveTank() {
    const v = num(tankText);
    if (!v || v === d?.tank_liters) return (tankText = String(d?.tank_liters ?? ''));
    try {
      await api('/gas/settings', { method: 'PUT', body: { tank_liters: v } });
      toast(`Tank size: ${v} l`);
      version++;
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function add(e) {
    e.preventDefault();
    if (!num(form.odometer)) return toast('Enter the km shown on the car', 'err');
    busy = true;
    try {
      const saved = await api('/gas', { method: 'POST', body: body(form) });
      toast(
        saved?.fx_unavailable
          ? 'Fill-up added: exchange rate unavailable, conversion pending'
          : 'Fill-up added',
        saved?.fx_unavailable ? 'warn' : 'ok',
      );
      form = blank(form);
      version++;
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      busy = false;
    }
  }
  function startEdit(r) {
    editing = {
      ...r,
      odometer: String(r.odometer),
      liters: String(r.liters),
      price_per_liter: String(r.price_per_liter),
      total_price: String(r.total_price),
      level: levelOf(r),
      notes: r.notes ?? '',
    };
  }
  async function saveEdit(e) {
    e.preventDefault();
    try {
      // Send litres and total; the price per litre follows.
      const saved = await api(`/gas/${editing.id}`, { method: 'PUT', body: { ...body(editing), price_per_liter: null } });
      if (saved?.fx_unavailable) {
        toast('Saved: exchange rate unavailable, conversion pending', 'warn');
      }
      editing = null;
      version++;
    } catch (err) {
      toast(err.message, 'err');
    }
  }
  async function remove() {
    if (!confirm('Delete this fill-up?')) return;
    await api(`/gas/${editing.id}`, { method: 'DELETE' });
    editing = null;
    version++;
  }

  // ---- import
  let file = $state(null);
  let mode = $state('replace');
  let report = $state.raw(null);
  async function runImport(dry) {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('mode', mode);
    fd.append('dry_run', dry ? 'true' : 'false');
    try {
      report = await api('/gas/import', { method: 'POST', form: fd });
      if (!dry) {
        toast(`Imported ${report.imported} fill-ups`);
        version++;
      }
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  // ---- charts (oldest first). A stretch is shown at the fill-up that ends it (that's when it's measured).
  let chrono = $derived(d ? [...d.fillups].reverse() : []);
  let legs = $derived(d ? [...d.legs].reverse() : []);
  let consumption = $derived(
    metricLine(
      legs.map((r) => dateLabel(r.to_date)),
      { 'l/100 km': legs.map((r) => r.l_per_100km) },
      { unit: 'l/100 km', avg: s.l_per_100km ?? null },
    ),
  );
  let pricePerL = $derived(
    metricLine(
      chrono.map((r) => dateLabel(r.date)),
      { [`${app.ccy} per litre`]: chrono.map((r) => r.ppl_display ?? null) },
      { unit: `${app.ccy}/l`, digits: 3, colors: [PALETTE[1]] },
    ),
  );
  let costPerKm = $derived(
    metricLine(
      legs.map((r) => dateLabel(r.to_date)),
      { [`${app.ccy} per km`]: legs.map((r) => r.cost_per_km ?? null) },
      { unit: `${app.ccy}/km`, digits: 3, avg: s.cost_per_km ?? null, colors: [PALETTE[2]] },
    ),
  );
  let monthly = $derived(
    d
      ? groupedMonthly(
          d.monthly.map((m) => m.month),
          { [`Spent (${app.ccy})`]: d.monthly.map((m) => m.spent ?? null) },
          [PALETTE[3]],
        )
      : null,
  );
  let kmMonthly = $derived(
    d
      ? simpleBars(
          d.monthly.map((m) => monthLabel(m.month, true)),
          d.monthly.map((m) => m.km),
          { money: false, color: PALETTE[4], name: 'km' },
        )
      : null,
  );
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Fuel</h1>{/if}
  <span class="small muted">Separate log (own database). Costs in {app.ccy}.</span>
  <span class="spacer"></span>
  <button class="btn small" onclick={() => (showImport = !showImport)}>Import / export</button>
</div>

<FxUnavailable info={fxInfo} onretry={() => version++} />

{#if showImport}
  <div class="card stack" style="margin-bottom:14px">
    <h2>Import the sheet's Gas tab</h2>
    <div class="small muted">
      In Google Sheets open the <b>Gas</b> tab, File › Download › CSV, then choose the file here. Columns used: Date, Fuel
      amount, Total price, Price per liter, Km (Type = the currency code if you fill it in; otherwise the primary currency).
    </div>
    <div class="row wrap">
      <input
        type="file"
        accept=".csv,text/csv"
        onchange={(e) => ((file = e.currentTarget.files[0] || null), (report = null))}
        style="max-width:320px"
      />
      <select bind:value={mode} style="width:auto">
        <option value="replace">Replace all fill-ups</option><option value="append">Add new ones only</option>
      </select>
      <button class="btn" disabled={!file} onclick={() => runImport(true)}>Check file</button>
      <button
        class="btn primary"
        disabled={!file || !report?.dry_run || report.errors.length > 0}
        onclick={() => runImport(false)}
      >
        Import {report?.imported ?? ''}
      </button>
    </div>
    {#if report}
      <div class="small report">
        <div>
          <b>{report.dry_run ? 'Check' : 'Imported'}:</b>
          {report.rows_read} rows read, {report.imported}
          {report.dry_run ? 'to import' : 'imported'}, {report.skipped_duplicates} already present.
        </div>
        {#each report.warnings as w}<div class="badge warn" style="display:block;margin-top:4px;white-space:normal">
            {w}
          </div>{/each}
        {#each report.errors as e}<div style="color:var(--danger)">{e}</div>{/each}
      </div>
    {/if}
    <div class="row wrap">
      <a class="btn small" href="/api/gas/export.csv" download>Download CSV</a>
      <a class="btn small" href="/api/gas/backup.db" download>Download fuel database</a>
    </div>
  </div>
{/if}

<div class="grid kpis">
  <Kpi
    big
    label="Consumption"
    value={s.l_per_100km ? `${s.l_per_100km.toFixed(2)}` : '–'}
    sub={s.km_per_l ? `l/100 km · ${s.km_per_l.toFixed(1)} km/l` : 'l/100 km'}
  />
  <Kpi
    label="Cost per km"
    value={s.cost_per_km ? s.cost_per_km.toFixed(3) : '–'}
    sub={`${app.ccy}/km${s.cost_per_km ? ` · ${fmt(s.cost_per_km * 100)} per 100 km` : ''}`}
  />
  <Kpi
    label="Last 12 months"
    value={s.last12_l_per_100km ? s.last12_l_per_100km.toFixed(2) : '–'}
    sub={s.last12_km ? `l/100 km over ${fmt(s.last12_km, 0)} km` : 'l/100 km'}
  />
  <Kpi
    label="Average price"
    value={s.avg_price_per_liter ? s.avg_price_per_liter.toFixed(3) : '–'}
    sub={`${app.ccy} per litre`}
  />
  <Kpi
    label="Range on a full tank"
    value={s.full_tank_range_km ? fmt(s.full_tank_range_km, 0) : '–'}
    unit="km"
    sub={`${d?.tank_liters ?? '–'} l tank at your recent consumption`}
  />
  <Kpi
    label="Tracked"
    value={s.km ? fmt(s.km, 0) : '–'}
    unit="km"
    sub={s.fillups ? `${s.fillups} fill-ups · ${money(s.total_spent, 0)}` : ''}
  />
</div>

<div class="grid cols-2" style="margin-top:14px">
  <form class="card stack" onsubmit={add}>
    <h2>Add a fill-up</h2>
    <div class="grid cols-2 two">
      <label class="field"><span>Date</span><input type="date" bind:value={form.date} /></label>
      <label class="field">
        <span>Km on the car</span><input
          type="text"
          inputmode="numeric"
          bind:value={form.odometer}
          placeholder={last ? `last ${fmt(last.odometer, 0)}` : 'e.g. 65137'}
        />
      </label>
      <label class="field">
        <span>Litres</span><input type="text" inputmode="decimal" bind:value={form.liters} placeholder="e.g. 32.93" />
      </label>
      <label class="field">
        <span>Price per litre</span><input
          type="text"
          inputmode="decimal"
          bind:value={form.price_per_liter}
          placeholder="e.g. 2.265"
        />
      </label>
      <label class="field">
        <span>Total price</span><input
          type="text"
          inputmode="decimal"
          bind:value={form.total_price}
          placeholder="e.g. 74.59"
        />
      </label>
      {#if !single}
        <div class="field">
          <span class="small muted" style="font-weight:500">Currency</span>
          <div class="seg" role="group" aria-label="Currency">
            {#each enabled as code (code)}
              <button type="button" class:on={form.currency === code} onclick={() => (form.currency = code)}>
                {code}
              </button>
            {/each}
          </div>
        </div>
      {/if}
    </div>
    <div class="field">
      <span class="small muted" style="font-weight:500">Tank after filling</span>
      <div class="seg">
        {#each LEVELS as [v, l]}<button type="button" class:on={form.level === v} onclick={() => (form.level = v)}>
            {l}
          </button>{/each}
      </div>
    </div>
    <div class="small muted">
      Any two of litres / price per litre / total are enough. {preview(form)}
      {#if form.level !== 'full'}<br />Not filled to the top: {form.level === 'unknown'
          ? 'these litres are added to your next fill-up.'
          : `the app estimates the fuel used with your ${d?.tank_liters ?? 40} l tank.`}{/if}
    </div>
    <div class="row">
      <label class="tank small muted">
        Tank size <input
          type="text"
          inputmode="decimal"
          bind:value={tankText}
          onchange={saveTank}
          aria-label="Tank size in litres"
        /> l
      </label>
      <span class="spacer"></span><button class="btn primary" disabled={busy}>Add fill-up</button>
    </div>
  </form>

  <div class="card">
    <h2>Consumption between fill-ups <span class="small muted">(l/100 km)</span></h2>
    {#if legs.length}<Chart option={consumption} height={app.isMobile ? 220 : 270} />{:else}<div class="empty small">
        Needs at least two fill-ups
      </div>{/if}
  </div>

  {#if chrono.length}
    <div class="card">
      <h2>Price per litre <span class="small muted">({app.ccy})</span></h2>
      <Chart option={pricePerL} height={app.isMobile ? 220 : 260} />
    </div>
    <div class="card">
      <h2>Cost per km <span class="small muted">({app.ccy})</span></h2>
      {#if legs.length}<Chart option={costPerKm} height={app.isMobile ? 220 : 260} />{/if}
    </div>
    <div class="card">
      <h2>Fuel spending per month</h2>
      <Chart option={monthly} height={app.isMobile ? 220 : 260} />
    </div>
    <div class="card">
      <h2>Km driven per month</h2>
      <Chart option={kmMonthly} height={app.isMobile ? 220 : 260} />
    </div>
  {/if}

  <div class="card span-2">
    <h2>Between fill-ups</h2>
    <div class="table-wrap" style="border:0">
      <table class="t">
        <thead>
          <tr>
            <th>From → to</th><th class="right">Km driven</th><th class="right">Fuel used</th><th class="right">
              l/100 km
            </th>
            <th class="right">km/l</th><th class="right">{app.ccy}/km</th><th class="right">Cost</th>
          </tr>
        </thead>
        <tbody>
          {#if d?.current}
            <tr class="current">
              <td>{dateLabel(d.current.from_date)} → <i>next fill-up</i></td>
              <td colspan="6" class="muted small">
                In progress: measured when you fill up again.
                {#if d.current.range_km}{` About ${fmt(d.current.range_km, 0)} km of range from ${d.current.liters_in_tank} l in the tank.`}{/if}
              </td>
            </tr>
          {/if}
          {#each d?.legs ?? [] as x (x.to_km)}
            <tr>
              <td class="num">
                {rangeLabel(x.from_date, x.to_date)}{#if x.estimated}
                  <span class="badge" title="Tank not full at one end: estimated with the tank size">≈</span>{/if}
                {#if x.fills > 1}<span class="badge" title="Includes partial fills in between">
                    {x.fills} fills
                  </span>{/if}
              </td>
              <td class="num right">{fmt(x.km, 0)}</td>
              <td class="num right">{x.liters.toFixed(2)} l</td>
              <td class="num right"><b>{x.l_per_100km.toFixed(2)}</b></td>
              <td class="num right">{x.km_per_l.toFixed(1)}</td>
              <td class="num right">
                {x.cost_per_km === null ? '–' : x.cost_per_km.toFixed(3)}
                {#if x.cost_per_km_unavailable}<FxUnavailable variant="badge" />{/if}
              </td>
              <td class="num right muted">
                {fmt(x.cost)}
                {#if x.cost_unavailable}<FxUnavailable variant="badge" />{/if}
              </td>
            </tr>
          {:else}
            <tr><td colspan="7" class="empty">Needs at least two fill-ups</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
    <div class="small muted" style="margin-top:8px">
      Each line is the driving between two fill-ups. Its fuel is what you put in at the end of it (filling up again
      replaces what you burned), so a stretch is measured at the next fill-up, never on the day you fill up. If you fill
      to the top, how full the tank was before doesn't matter. If you don't, choose ¾ / ½ / ¼: with the tank size ({d?.tank_liters ??
        40} l) the stretch is estimated (≈).
    </div>
  </div>

  <div class="card span-2">
    <h2>Fill-ups</h2>
    <div class="table-wrap" style="border:0">
      <table class="t">
        <thead>
          <tr>
            <th>Date</th><th class="right">Km on the car</th><th class="right">Litres</th><th class="right">Price/l</th>
            <th class="right">Total</th><th>Tank after</th><th>Notes</th>
          </tr>
        </thead>
        <tbody>
          {#each d?.fillups ?? [] as r (r.id)}
            <tr onclick={() => startEdit(r)} style="cursor:pointer">
              <td class="num">
                {dateLabel(r.date)}{#if r.warning}
                  <span class="badge warn" title={r.warning}>!</span>{/if}
              </td>
              <td class="num right">{fmt(r.odometer, 0)}</td>
              <td class="num right">{r.liters.toFixed(2)}</td>
              <td class="num right">
                {r.price_per_liter.toFixed(3)} <span class="small muted">{r.currency}</span>
                {#if fieldUnavailable(r, 'ppl_display')}<br /><span class="small muted">{fmt(r.ppl_display)} {app.ccy}</span>{/if}
              </td>
              <td class="num right">
                {fmt(r.total_price)} <span class="small muted">{r.currency}</span>
                {#if fieldUnavailable(r, 'value')}
                  <br /><span class="small muted">{fmt(r.value)} {app.ccy}</span>
                  <FxUnavailable variant="badge" />
                {/if}
              </td>
              <td>
                {#if r.full_tank}<span class="muted">Full</span>{:else}<span class="badge">{levelText(r)}</span>{/if}
              </td>
              <td class="clip muted">{r.warning ?? r.notes ?? ''}</td>
            </tr>
          {:else}
            <tr><td colspan="7" class="empty">No fill-ups yet. Add one above or import the sheet's Gas tab.</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  </div>
</div>

{#if editing}
  <Modal title="Edit fill-up" onclose={() => (editing = null)}>
    <form class="stack" onsubmit={saveEdit}>
      <div class="grid cols-2">
        <label class="field"><span>Date</span><input type="date" bind:value={editing.date} /></label>
        <label class="field">
          <span>Km on the car</span><input type="text" inputmode="numeric" bind:value={editing.odometer} />
        </label>
        <label class="field">
          <span>Litres</span><input type="text" inputmode="decimal" bind:value={editing.liters} />
        </label>
        <label class="field">
          <span>Total price</span><input type="text" inputmode="decimal" bind:value={editing.total_price} />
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
        <label class="field"><span>Notes</span><input type="text" bind:value={editing.notes} /></label>
      </div>
      <div class="field">
        <span class="small muted" style="font-weight:500">Tank after filling</span>
        <div class="seg">
          {#each LEVELS as [v, l]}<button
              type="button"
              class:on={editing.level === v}
              onclick={() => (editing.level = v)}
            >
              {l}
            </button>{/each}
        </div>
      </div>
      {#if editing.fx_unavailable || fieldUnavailable(editing, 'value')}
        <div class="small">
          <FxUnavailable variant="badge" label="Exchange rate unavailable" />
          <span class="muted">The original fill-up amount is kept; conversion is pending.</span>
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

<style>
  .two {
    gap: 12px;
  }
  :global(.mobile) .two {
    grid-template-columns: 1fr 1fr !important;
  }
  .report {
    background: var(--surface-2);
    border-radius: 10px;
    padding: 10px 12px;
  }
  .tank {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .tank input {
    width: 64px;
    min-height: 32px;
    padding: 4px 8px;
    text-align: right;
  }
  tr.current td {
    background: color-mix(in srgb, var(--accent) 6%, transparent);
  }
</style>
