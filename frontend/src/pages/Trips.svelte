<script>
  import { api } from '../lib/api.js';
  import { app, changed, loadMeta, toast } from '../lib/state.svelte.js';
  import { fmt, rangeLabel } from '../lib/format.js';
  import Modal from '../components/Modal.svelte';
  import Kpi from '../components/Kpi.svelte';
  import SummaryTable from '../components/SummaryTable.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';
  import { fieldUnavailable } from '../lib/fx.js';

  let data = $state.raw({ trips: [], untagged_hometown: [], overview: {} });
  let fxInfo = $state(null);
  let error = $state('');
  let edit = $state(null);
  // Which trips: holidays, hometown visits or all (summary and cards). Remembered on this device.
  const SCOPES = [
    ['holidays', 'Holidays'],
    ['hometown', 'Hometown visits'],
    ['all', 'All trips'],
  ];
  let scope = $state(
    (() => {
      try {
        return localStorage.getItem('trips.scope') || 'holidays';
      } catch {
        return 'holidays';
      }
    })(),
  );
  $effect(() => {
    const v = scope;
    try {
      localStorage.setItem('trips.scope', v);
    } catch {
      /* private mode */
    }
  });
  let onlyHome = $derived(scope === 'hometown');
  let o = $derived(data.overview?.[scope] ?? null);
  let catRows = $derived(
    o
      ? [
          { label: 'All spending', main: true, values: [o.detailed_per_trip, o.detailed_per_day] },
          ...o.by_category.map((c) => ({
            label: c.name,
            color: c.color,
            values: [c.per_trip, c.per_day],
            share: c.share,
          })),
        ]
      : [],
  );

  $effect(() => {
    app.version;
    api('/stats/trips', { params: { ccy: app.ccy } })
      .then((r) => {
        data = r;
        fxInfo = r?.fx_unavailable ?? null;
      })
      .catch((e) => (error = e.message));
  });
  let trips = $derived(scope === 'all' ? data.trips : data.trips.filter((t) => !!t.hometown === onlyHome));
  let homeTotal = $derived(
    data.trips.filter((t) => t.hometown).reduce((a, t) => a + (t.value ?? 0), 0) +
      data.untagged_hometown.reduce((a, u) => a + (u.value ?? 0), 0),
  );
  let homeUnavailable = $derived(
    data.trips.filter((t) => t.hometown && fieldUnavailable(t, 'value')).length +
      data.untagged_hometown.filter((u) => fieldUnavailable(u, 'value')).length,
  );

  function startEdit(t) {
    edit = t
      ? {
          id: t.id,
          name: t.name,
          country: t.country ?? '',
          start_date: t.start_date ?? '',
          end_date: t.end_date ?? '',
          notes: t.notes ?? '',
          hometown: !!t.hometown,
        }
      : { id: null, name: '', country: '', start_date: '', end_date: '', notes: '', hometown: false };
  }
  async function save(e) {
    e.preventDefault();
    const body = { ...edit, start_date: edit.start_date || null, end_date: edit.end_date || null };
    delete body.id;
    try {
      if (edit.id) await api(`/trips/${edit.id}`, { method: 'PUT', body });
      else await api('/trips', { method: 'POST', body });
      edit = null;
      await loadMeta();
      changed();
    } catch (err) {
      toast(err.message, 'err');
    }
  }
  async function remove() {
    if (!confirm(`Delete trip "${edit.name}"? Its expenses stay, without a trip.`)) return;
    try {
      await api(`/trips/${edit.id}`, { method: 'DELETE' });
      edit = null;
      await loadMeta();
      changed();
    } catch (err) {
      toast(err.message, 'err');
    }
  }
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Trips</h1>{/if}
  <div class="seg">
    {#each SCOPES as [v, l]}<button class:on={scope === v} onclick={() => (scope = v)}>{l}</button>{/each}
  </div>
  <span class="spacer"></span>
  <button class="btn" onclick={() => startEdit(null)}>+ New trip</button>
</div>

<FxUnavailable info={fxInfo} onretry={() => changed()} />

{#if o}
  <div class="card" style="margin-bottom:14px">
    <h2>
      {scope === 'holidays' ? 'Your holidays' : scope === 'hometown' ? 'Your hometown visits' : 'All your trips'} on average
    </h2>
    <div class="grid kpis" style="margin:10px 0 14px">
      <Kpi label="Trips" value={o.trips} sub={`${fmt(o.total, 0)} ${app.ccy} in total`} />
      <Kpi label="Average per trip" value={fmt(o.per_trip, 0)} unit={app.ccy} />
      <Kpi
        label="Average per day"
        value={o.per_day ? fmt(o.per_day, 0) : '–'}
        unit={app.ccy}
        sub={o.avg_days ? `a trip lasts ${o.avg_days} days on average` : ''}
      />
    </div>
    <h3 style="margin-bottom:8px">Where the money goes on a trip</h3>
    {#if o.detailed}
      <SummaryTable columns={[{ label: 'Per trip' }, { label: 'Per day' }]} rows={catRows}>
        {#snippet foot()}
          <div>
            From the {o.detailed} trip{o.detailed === 1 ? '' : 's'} entered expense by expense ({o.detailed_names.join(
              ', ',
            )}).
            {#if o.simple_names.length}{` Trips saved as one Travel amount (${o.simple_names.join(', ')}) count in the totals above, not here.`}{/if}
          </div>
        {/snippet}
      </SummaryTable>
    {:else}
      <div class="small muted">
        No trip entered expense by expense yet. From your next one (hotel, food, transport… each with the trip ticked)
        you'll see here what a trip costs per category, per trip and per day.
      </div>
    {/if}
  </div>
{/if}

{#if onlyHome}
  <div class="card" style="margin-bottom:14px">
    <div class="row">
      <h2>Hometown trips</h2>
      <span class="spacer"></span>
      <span class="num">
        <b>{fmt(homeTotal, 0)}</b> {app.ccy} in total
        {#if homeUnavailable}<FxUnavailable variant="badge" label="incomplete" />{/if}
      </span>
    </div>
    <div class="small muted" style="margin:4px 0 8px">
      Visits back home (family, holidays, teleworking from there): trips with at least one expense marked "Hometown
      trip". Hometown expenses without a trip are grouped by month below.
    </div>
    {#if data.untagged_hometown.length}
      <table class="t">
        <tbody>
          {#each data.untagged_hometown as u}
            <tr>
              <td>Hometown trip {u.month.replace('-', '/')} <span class="badge warn">no trip tag</span></td><td
                class="muted small"
              >
                {u.count} expenses
              </td>
              <td class="num right">
                {fmt(u.value)}
                {#if fieldUnavailable(u, 'value')}<FxUnavailable variant="badge" />{/if}
              </td>
              <td class="right">
                <a class="small" href={`#/expenses?home_trip=true&start=${u.month}-01&end=${u.month}-31`}>Show</a>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    {/if}
  </div>
{/if}
{#if error}<div class="banner">{error}</div>{/if}

<div class="grid cols-3">
  {#each trips as t (t.id)}
    <div class="card trip">
      <div class="row">
        <h2>{t.name}</h2>
        {#if t.hometown}<span class="badge accent">hometown</span>{/if}
        <span class="spacer"></span>
        <button class="btn ghost small" onclick={() => startEdit(t)}>Edit</button>
      </div>
      <div class="small muted">
        {[rangeLabel(t.from, t.to), t.days ? `${t.days} day${t.days > 1 ? 's' : ''}` : '', t.country]
          .filter(Boolean)
          .join(' · ')}
      </div>
      <div class="row" style="margin:10px 0 8px;align-items:baseline">
        <span class="big num">{fmt(t.value, 0)}</span><span class="muted">{app.ccy}</span>
        {#if fieldUnavailable(t, 'value')}<FxUnavailable variant="badge" />{/if}
        <span class="spacer"></span>
        {#if t.per_day}<span class="small muted num">{fmt(t.per_day, 0)} / day</span>{/if}
      </div>
      {#if t.value > 0}
        <div class="stackbar">
          {#each t.by_category as c}<span
              style="width:{c.value === null ? 0 : (100 * c.value) / t.value}%;background:{c.color}"
              title={`${c.name}: ${fmt(c.value)}`}
            ></span>{/each}
        </div>
        <div class="small muted" style="margin-top:6px">
          {#each t.by_category as c, i}{i ? ' · ' : ''}{c.name} {fmt(c.value, 0)}{/each}
        </div>
      {/if}
      <a class="small" href={`#/expenses?trip_id=${t.id}`} style="display:inline-block;margin-top:8px">
        {t.count} expense{t.count === 1 ? '' : 's'} →
      </a>
    </div>
  {:else}
    <div class="card empty">No trips yet. Tag expenses with a trip in the expense form.</div>
  {/each}
</div>

{#if edit}
  <Modal title={edit.id ? 'Edit trip' : 'New trip'} onclose={() => (edit = null)}>
    <form class="stack" onsubmit={save}>
      <label class="field">
        <span>Name</span><input type="text" bind:value={edit.name} required placeholder="e.g. Trip West 09/2026" />
      </label>
      <label class="field">
        <span>Country</span><input type="text" bind:value={edit.country} placeholder="e.g. IT or Italy" />
      </label>
      <div class="small muted">
        New expenses on this trip get this country, and so do its existing expenses that have none.
      </div>
      <label class="check">
        <input type="checkbox" bind:checked={edit.hometown} /> Hometown visit (back home with family): applies to all its
        expenses
      </label>
      <div class="grid cols-2">
        <label class="field"><span>From (optional)</span><input type="date" bind:value={edit.start_date} /></label>
        <label class="field"><span>To (optional)</span><input type="date" bind:value={edit.end_date} /></label>
      </div>
      <div class="small muted">Leave the dates empty to use the days covered by the trip's expenses.</div>
      <label class="field"><span>Notes</span><textarea bind:value={edit.notes}></textarea></label>
      <div class="row">
        {#if edit.id}<button type="button" class="btn danger" onclick={remove}>Delete</button>{/if}
        <span class="spacer"></span>
        <button type="button" class="btn" onclick={() => (edit = null)}>Cancel</button>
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
  .stackbar {
    display: flex;
    height: 8px;
    border-radius: 99px;
    overflow: hidden;
    background: var(--surface-2);
  }
  .stackbar span {
    display: block;
    height: 100%;
  }
</style>
