<script>
  import { onMount, untrack } from 'svelte';
  import { api } from '../lib/api.js';
  import {
    app,
    changed,
    toast,
    notifyDeleted,
    inCcy,
    inCcyUnavailable,
    otherCcy,
    isSingle,
    primaryCurrency,
    loadMeta,
  } from '../lib/state.svelte.js';
  import { countryCatalog } from '../lib/countries.js';
  import { route, go } from '../lib/router.svelte.js';
  import { fmt, dateLabel, rangeLabel, addMonths, monthEnd, todayIso } from '../lib/format.js';
  import {
    MAX_VIEWS,
    applyView,
    buildView,
    captureState,
    formatSkipped,
    normaliseView,
    toSavedViewPayload,
    validateViewName,
    viewCapError,
  } from '../lib/saved-views.js';
  import ExpenseList from '../components/ExpenseList.svelte';
  import ExpenseForm from '../components/ExpenseForm.svelte';
  import FxUnavailable from '../components/FxUnavailable.svelte';
  import { fieldUnavailable } from '../lib/fx.js';
  import Modal from '../components/Modal.svelte';
  import Icon from '../components/Icon.svelte';

  const KEYS = [
    'start',
    'end',
    'q',
    'category_id',
    'payment_method_id',
    'trip_id',
    'no_payment_method',
    'ids',
    'home_trip',
    'country',
    // Q2 comparison drill-down: canonical population, not ordinary filters.
    'basis',
    'excl_travel',
    'excl_rent',
  ];
  let f = $state(Object.fromEntries(KEYS.map((k) => [k, route.query[k] ?? ''])));
  let sort = $state('date');
  let dir = $state('desc');
  let items = $state.raw([]);
  let total = $state(0);
  // The API returns the totals in the configured pair (display = primary,
  // alt = secondary, or the same currency in single-currency mode).
  let sums = $state({ display: null, alt: null });
  let periodSums = $state({ display: null, alt: null });
  let fxInfo = $state(null);
  const single = $derived(isSingle());
  const secondary = $derived(otherCcy());
  const onSecondary = $derived(!!secondary && app.ccy === secondary);
  const totalNow = $derived(onSecondary ? sums.alt : sums.display);
  const totalOther = $derived(onSecondary ? sums.display : sums.alt);
  const otherLabel = $derived(onSecondary ? primaryCurrency() : secondary);
  const periodNow = $derived(onSecondary ? periodSums.alt : periodSums.display);
  let drilldown = $derived(f.basis === 'paid' || f.basis === 'spread');
  let spreadDrill = $derived(f.basis === 'spread');
  // A drill-down must show the same individual expenses as the comparison population.
  $effect(() => {
    if (drilldown) groupTrips = false;
  });
  let limit = $state(200);
  let loading = $state(false);
  let selected = $state(new Set());
  let editing = $state.raw(null);
  let searchText = $state(f.q);
  // One line per trip (its total); click it to see its expenses. Remembered on this device.
  let groupTrips = $state(
    (() => {
      try {
        return localStorage.getItem('exp.groupTrips') !== '0';
      } catch {
        return true;
      }
    })(),
  );
  $effect(() => {
    const v = groupTrips;
    try {
      localStorage.setItem('exp.groupTrips', v ? '1' : '0');
    } catch {
      /* private mode */
    }
  });
  let grouping = $derived(groupTrips && !f.trip_id && !f.ids && !f.q);
  let expenseCount = $state(0);

  // ---- saved views (Q1)
  let views = $state([]);
  let viewsLoaded = $state(false);
  let viewsError = $state('');
  let viewsOpen = $state(false);
  let viewsBusy = $state(false);
  let editor = $state(null); // { mode: 'save' | 'rename', index, name }
  let editorError = $state('');
  let editorBusy = $state(false);
  let deleting = $state(null); // { index, name }
  let deleteError = $state('');
  let deleteBusy = $state(false);
  let applyNotice = $state('');

  async function loadViews() {
    try {
      const r = await api('/settings/saved-expense-views');
      views = (r?.views ?? []).map(normaliseView);
      viewsError = '';
    } catch (e) {
      viewsError = e.message || 'Could not load saved views.';
    } finally {
      viewsLoaded = true;
    }
  }
  onMount(loadViews);

  function toggleViews() {
    viewsOpen = !viewsOpen;
    // Re-read on open so a view saved in another browser/device appears.
    if (viewsOpen) loadViews();
  }

  async function putViews(next) {
    const r = await api('/settings/saved-expense-views', {
      method: 'PUT',
      body: { views: next.map(toSavedViewPayload) },
    });
    return (r?.views ?? []).map(normaliseView);
  }

  function openSave() {
    editor = { mode: 'save', index: -1, name: '' };
    editorError = '';
    viewsOpen = false;
  }
  function openRename(index) {
    editor = { mode: 'rename', index, name: views[index].name };
    editorError = '';
    viewsOpen = false;
  }

  async function submitEditor() {
    if (!editor || editorBusy) return;
    const mode = editor.mode;
    const index = editor.index;
    const cap = mode === 'save' ? viewCapError(views) : '';
    const problem = cap || validateViewName(editor.name, views, mode === 'rename' ? index : -1);
    if (problem) {
      editorError = problem;
      return;
    }
    const saved =
      mode === 'save'
        ? buildView(editor.name, captureState({ filters: f, search: searchText, sort, dir, groupTrips }))
        : { ...toSavedViewPayload(views[index]), name: editor.name.trim() };
    const next = mode === 'save' ? [...views, saved] : views.map((v, i) => (i === index ? saved : v));
    editorBusy = true;
    editorError = '';
    try {
      views = await putViews(next);
      editor = null;
      toast(mode === 'save' ? `Saved “${saved.name}”` : `Renamed to “${saved.name}”`);
    } catch (e) {
      editorError = e.message || 'Could not save the view.';
    } finally {
      editorBusy = false;
    }
  }

  function openDelete(index) {
    deleting = { index, name: views[index].name };
    deleteError = '';
    viewsOpen = false;
  }

  async function confirmDelete() {
    if (!deleting || deleteBusy) return;
    const target = deleting;
    deleteBusy = true;
    deleteError = '';
    try {
      views = await putViews(views.filter((_, i) => i !== target.index));
      deleting = null;
      toast(`Deleted “${target.name}”`);
    } catch (e) {
      deleteError = e.message || 'Could not delete the view.';
    } finally {
      deleteBusy = false;
    }
  }

  async function moveView(index, delta) {
    const to = index + delta;
    if (viewsBusy || to < 0 || to >= views.length) return;
    const next = [...views];
    [next[index], next[to]] = [next[to], next[index]];
    viewsBusy = true;
    viewsError = '';
    try {
      views = await putViews(next);
    } catch (e) {
      viewsError = e.message || 'Could not reorder the views.';
    } finally {
      viewsBusy = false;
    }
  }

  async function applySaved(view) {
    // Refresh reference data first: a category/trip/payment method may have
    // been deleted in another session since this page loaded.
    let meta = app.meta;
    try {
      meta = await loadMeta();
    } catch {
      /* offline: apply against the cached reference data */
    }
    const applied = applyView(view, meta);
    for (const k of KEYS) {
      if (k === 'q') continue;
      const value = applied.filters[k];
      f[k] = Array.isArray(value) ? value.join(',') : typeof value === 'boolean' ? (value ? 'true' : '') : value;
    }
    f.q = applied.search;
    searchText = applied.search;
    sort = applied.sort;
    dir = applied.dir;
    groupTrips = applied.groupTrips;
    applyNotice = formatSkipped(applied.skipped);
    viewsOpen = false;
  }

  const thisMonth = todayIso().slice(0, 7);
  const presets = [
    { label: 'This month', start: `${thisMonth}-01`, end: monthEnd(thisMonth) },
    { label: 'Last month', start: `${addMonths(thisMonth, -1)}-01`, end: monthEnd(addMonths(thisMonth, -1)) },
    { label: 'Last 3 months', start: `${addMonths(thisMonth, -2)}-01`, end: monthEnd(thisMonth) },
    { label: 'This year', start: `${thisMonth.slice(0, 4)}-01-01`, end: `${thisMonth.slice(0, 4)}-12-31` },
    { label: 'All', start: '', end: '' },
  ];

  // Debounced search box.
  $effect(() => {
    const v = searchText;
    const t = setTimeout(() => (f.q = v), 300);
    return () => clearTimeout(t);
  });

  // Links from other pages (charts, checks) change the URL while this page is open.
  $effect(() => {
    const q = route.query;
    if (route.path !== '/expenses') return;
    untrack(() => {
      for (const k of KEYS) if ((q[k] ?? '') !== f[k]) f[k] = q[k] ?? '';
    });
  });

  // Keep the URL in sync so filtered views can be bookmarked / linked from charts.
  $effect(() => {
    const q = Object.fromEntries(Object.entries(f).filter(([, v]) => v !== '' && v !== null));
    if (untrack(() => route.path) === '/expenses') go('/expenses', q, { replace: true });
  });

  $effect(() => {
    const params = { ...f, sort, dir, limit, group_trips: grouping };
    app.version;
    loading = true;
    api('/expenses', { params })
      .then((r) => {
        items = r.items;
        total = r.total;
        expenseCount = r.expenses ?? r.total;
        sums = { display: r.sum_display ?? null, alt: r.sum_alt ?? null };
        periodSums = {
          display: r.period_sum_display ?? null,
          alt: r.period_sum_alt ?? null,
        };
        fxInfo = r.fx_unavailable ?? null;
        selected = new Set([...selected].filter((id) => r.items.some((e) => e.id === id)));
      })
      .catch((e) => toast(e.message, 'err'))
      .finally(() => (loading = false));
  });

  function preset(p) {
    f.start = p.start;
    f.end = p.end;
    limit = 200;
  }
  function sortBy(col) {
    if (sort === col) dir = dir === 'asc' ? 'desc' : 'asc';
    else ((sort = col), (dir = col === 'name' || col === 'category' ? 'asc' : 'desc'));
  }
  function toggle(id) {
    const s = new Set(selected);
    s.has(id) ? s.delete(id) : s.add(id);
    selected = s;
  }
  function toggleAll() {
    const own = items.filter((e) => e.kind !== 'trip');
    selected = selected.size === own.length ? new Set() : new Set(own.map((e) => e.id));
  }
  function clearFilters() {
    for (const k of KEYS) f[k] = '';
    searchText = '';
  }
  let activeFilters = $derived(
    KEYS.filter((k) => !['start', 'end', 'q', 'basis', 'excl_travel', 'excl_rent'].includes(k) && f[k] !== ''),
  );

  // ---- bulk edit
  let bulk = $state({ category_id: '', payment_method_id: '', trip_id: '', home_trip: '', country: '' });
  const bulkCountries = $derived(countryCatalog(app.meta));
  async function applyBulk() {
    const body = { ids: [...selected] };
    if (bulk.category_id) body.category_id = Number(bulk.category_id);
    if (bulk.payment_method_id === 'none') body.clear_payment_method = true;
    else if (bulk.payment_method_id) body.payment_method_id = Number(bulk.payment_method_id);
    if (bulk.trip_id === 'none') body.clear_trip = true;
    else if (bulk.trip_id) body.trip_id = Number(bulk.trip_id);
    if (bulk.home_trip) body.home_trip = bulk.home_trip === 'yes';
    if (bulk.country === 'none') body.clear_country = true;
    else if (bulk.country === 'other') {
      const typed = (prompt('Country code (e.g. DK, GR, online)') || '').trim();
      if (typed) body.country = typed;
    } else if (bulk.country) body.country = bulk.country;
    try {
      const r = await api('/expenses/bulk-update', { method: 'POST', body });
      toast(`Updated ${r.updated} expense(s)`);
      bulk = { category_id: '', payment_method_id: '', trip_id: '', home_trip: '', country: '' };
      changed();
    } catch (e) {
      toast(e.message, 'err');
    }
  }
  async function deleteSelected() {
    const ids = [...selected];
    if (!confirm(`Move ${ids.length} expense(s) to Recently deleted? You can undo this right after.`)) return;
    try {
      const r = await api('/expenses/bulk-delete', { method: 'POST', body: { ids } });
      notifyDeleted(`Deleted ${r.deleted} expense${r.deleted === 1 ? '' : 's'}`, r.ids ?? ids);
      selected = new Set();
    } catch (e) {
      toast(e.message, 'err');
    }
  }

  const label = (list, id) => list?.find((x) => String(x.id) === String(id))?.name;
  function open(e) {
    if (e.kind === 'trip') {
      f.trip_id = String(e.trip_id);
      limit = 200;
      return;
    }
    if (app.isMobile) go(`/expense/${e.id}`);
    else editing = e;
  }
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Expenses</h1>{/if}
  <div class="search">
    <Icon name="search" size={17} />
    <input type="search" placeholder="Search shop or notes" aria-label="Search shop or notes" bind:value={searchText} />
  </div>
  <div class="views-wrap">
    <button class="btn" aria-expanded={viewsOpen} aria-controls="saved-views-panel" onclick={toggleViews}>
      Views{#if viewsLoaded && views.length}{` (${views.length})`}{/if}
    </button>
    {#if viewsOpen}
      <div class="views-panel card" id="saved-views-panel" role="region" aria-label="Saved views">
        <div class="views-head">
          <b>Saved views</b>
          <span class="spacer"></span>
          <span class="muted small">{views.length}/{MAX_VIEWS}</span>
          <button class="icon-btn" aria-label="Close saved views" onclick={() => (viewsOpen = false)}>
            <Icon name="x" />
          </button>
        </div>
        {#if viewsError}<p class="error" role="alert">{viewsError}</p>{/if}
        <button class="btn primary small block" onclick={openSave}>Save current view</button>
        {#if !viewsLoaded}
          <p class="muted small">Loading…</p>
        {:else if !views.length}
          <p class="muted small">No saved views yet. Save the current filters, search, sort and grouping.</p>
        {:else}
          <ul class="views-list">
            {#each views as view, i (i)}
              <li>
                <button class="view-apply" onclick={() => applySaved(view)} title={`Apply “${view.name}”`}>
                  {view.name}
                </button>
                <div class="view-actions">
                  <button
                    class="btn ghost small"
                    aria-label={`Move ${view.name} up`}
                    disabled={i === 0 || viewsBusy}
                    onclick={() => moveView(i, -1)}
                  >
                    ↑
                  </button>
                  <button
                    class="btn ghost small"
                    aria-label={`Move ${view.name} down`}
                    disabled={i === views.length - 1 || viewsBusy}
                    onclick={() => moveView(i, 1)}
                  >
                    ↓
                  </button>
                  <button class="btn ghost small" onclick={() => openRename(i)}>Rename</button>
                  <button class="btn ghost small danger" onclick={() => openDelete(i)}>Delete</button>
                </div>
              </li>
            {/each}
          </ul>
        {/if}
      </div>
    {/if}
  </div>
  {#if !app.isMobile}
    <span class="spacer"></span>
    <a class="btn" href="#/trash"><Icon name="trash" size={17} /> Recently deleted</a>
    <a class="btn primary" href="#/add">+ Add expense</a>
  {/if}
</div>

<div class="row wrap filters">
  {#each presets as p}
    <button class="chip" class:on={f.start === p.start && f.end === p.end} onclick={() => preset(p)}>{p.label}</button>
  {/each}
  {#if !app.isMobile}
    <input type="date" bind:value={f.start} aria-label="From" style="width:auto" />
    <span class="muted">→</span>
    <input type="date" bind:value={f.end} aria-label="To" style="width:auto" />
    <select bind:value={f.category_id} style="width:auto" aria-label="Category">
      <option value="">All categories</option>
      {#each app.meta?.categories ?? [] as c}<option value={String(c.id)}>{c.name}</option>{/each}
    </select>
    <select bind:value={f.payment_method_id} style="width:auto" aria-label="Payment method">
      <option value="">Any payment</option>
      {#each app.meta?.payment_methods ?? [] as p}<option value={String(p.id)}>{p.name}</option>{/each}
    </select>
    <select bind:value={f.trip_id} style="width:auto" aria-label="Trip">
      <option value="">Any trip</option>
      {#each app.meta?.trips ?? [] as t}<option value={String(t.id)}>{t.name}</option>{/each}
    </select>
    <select bind:value={f.country} style="width:auto" aria-label="Country">
      <option value="">Any country</option>
      {#each app.meta?.countries ?? [] as c}<option value={c}>{c}</option>{/each}
      <option value="none">Unknown</option>
    </select>
  {/if}
  <label class="check small group"><input type="checkbox" bind:checked={groupTrips} /> One line per trip</label>
</div>

{#if activeFilters.length}
  <div class="row wrap" style="margin:-4px 0 10px">
    {#each activeFilters as k}
      <span class="badge accent">
        {k === 'category_id'
          ? label(app.meta?.categories, f[k])
          : k === 'payment_method_id'
            ? label(app.meta?.payment_methods, f[k])
            : k === 'trip_id'
              ? label(app.meta?.trips, f[k])
              : k === 'no_payment_method'
                ? 'No payment method'
                : k === 'ids'
                  ? `${f.ids.split(',').length} selected rows`
                  : k === 'home_trip'
                    ? 'Hometown trip'
                    : k === 'country'
                      ? `Country: ${f.country === 'none' ? 'unknown' : f.country}`
                      : k}
      </span>
    {/each}
    <button class="btn ghost small" onclick={clearFilters}>Clear filters</button>
  </div>
{/if}

{#if applyNotice}
  <div class="banner" role="status">
    <span>{applyNotice}</span>
    <span class="spacer"></span>
    <button class="btn ghost small" onclick={() => (applyNotice = '')}>Dismiss</button>
  </div>
{/if}

<FxUnavailable info={fxInfo} onretry={() => changed()} />

{#if drilldown}
  <div class="banner drill-banner">
    <div>
      <b>Comparison drill-down</b>
      {#if spreadDrill}
        · Spread basis: dates are allocation days and the category is the stats layer's attributed category (trip
        spending counts as Travel except hometown trips). Rows show the <b>full payment amount</b>, so the payment total
        can differ from the comparison's allocated total. Allocated in this period:
        <b>{fmt(periodNow)} {app.ccy}</b>.
      {:else}
        · Paid basis: dates are payment dates and the category is the stats layer's attributed category (trip spending
        counts as Travel except hometown trips). The list total matches the comparison apart from cent rounding.
      {/if}
    </div>
    <div class="row wrap">
      {#if f.excl_travel === '1'}<span class="badge accent">Travel &amp; trips excluded</span>{/if}
      {#if f.excl_rent === '1'}<span class="badge accent">Rent excluded</span>{/if}
      <a class="small" href="#/dashboard?tab=compare">Back to Compare</a>
    </div>
  </div>
{/if}

<div class="row wrap summary small">
  <span>
    <b>{expenseCount}</b> expenses{#if grouping && total < expenseCount}{` (${total} lines, trips grouped)`}{/if}
  </span>
  {#if drilldown && spreadDrill}
    <span class="num">
      <b>{fmt(periodNow)}</b>
      {app.ccy} <span class="muted">allocated in period</span>
    </span>
    <span class="num muted">
      {fmt(totalNow)}
      {app.ccy} full payments
    </span>
  {:else}
    <span class="num"><b>{fmt(totalNow)}</b> {app.ccy}</span>
    {#if !single}
      <span class="num muted">{fmt(totalOther)} {otherLabel}</span>
    {/if}
  {/if}
  {#if fxInfo?.count > 0}
    <span class="badge warn" title={`${fxInfo.count} amount(s) not converted — exchange rate unavailable`}>
      incomplete
    </span>
  {/if}
  {#if loading}<span class="muted">Loading…</span>{/if}
  {#if app.isMobile}
    <a class="small" href="#/trash">Recently deleted</a>
  {/if}
</div>

{#if app.isMobile}
  <ExpenseList {items} onpick={open} />
{:else}
  {#if selected.size}
    <div class="card bulk row wrap">
      <b>{selected.size} selected</b>
      <select bind:value={bulk.category_id} style="width:auto">
        <option value="">Category…</option>
        {#each app.meta?.categories ?? [] as c}<option value={String(c.id)}>{c.name}</option>{/each}
      </select>
      <select bind:value={bulk.payment_method_id} style="width:auto">
        <option value="">Paid with…</option>
        <option value="none">— remove —</option>
        {#each app.meta?.payment_methods ?? [] as p}<option value={String(p.id)}>{p.name}</option>{/each}
      </select>
      <select bind:value={bulk.trip_id} style="width:auto">
        <option value="">Trip…</option>
        <option value="none">— remove —</option>
        {#each app.meta?.trips ?? [] as t}<option value={String(t.id)}>{t.name}</option>{/each}
      </select>
      <select bind:value={bulk.home_trip} style="width:auto">
        <option value="">Hometown trip…</option>
        <option value="yes">Yes</option>
        <option value="no">No</option>
      </select>
      <select bind:value={bulk.country} style="width:auto">
        <option value="">Country…</option>
        <option value="none">No country</option>
        {#each bulkCountries as c}
          <option value={c.code}>{c.code} · {c.name}</option>
        {/each}
        <option value="other">Other…</option>
      </select>
      <button
        class="btn primary small"
        onclick={applyBulk}
        disabled={!bulk.category_id && !bulk.payment_method_id && !bulk.trip_id && !bulk.home_trip && !bulk.country}
      >
        Apply
      </button>
      <span class="spacer"></span>
      <button class="btn danger small" onclick={deleteSelected}>Delete</button>
    </div>
  {/if}
  <div class="table-wrap">
    <table class="t">
      <thead>
        <tr>
          <th style="width:32px">
            <input
              type="checkbox"
              checked={items.length > 0 && selected.size === items.length}
              onchange={toggleAll}
              aria-label="Select all"
            />
          </th>
          {#each [['date', 'Date'], ['name', 'Shop'], ['category', 'Category'], ['amount', 'Amount'], ...(single ? [] : [['amount', app.ccy]]), ['payment_method', 'Paid with'], ['trip', 'Trip'], ['', 'Notes']] as [col, title]}
            <th
              class:sortable={col}
              class:right={title === 'Amount' || title === app.ccy}
              onclick={() => col && sortBy(col)}
            >
              {title}{#if sort === col}{dir === 'asc' ? ' ▲' : ' ▼'}{/if}
            </th>
          {/each}
        </tr>
      </thead>
      <tbody>
        {#each items as e (e.id)}
          {#if e.kind === 'trip'}
            <tr class="trip-row" onclick={() => open(e)} style="cursor:pointer" title="Show the expenses of this trip">
              <td></td>
              <td class="num">{rangeLabel(e.first_date, e.date)}</td>
              <td class="clip">
                <b>✈ {e.name}</b> <span class="badge accent">{e.count} expense{e.count === 1 ? '' : 's'}</span>
                {#if e.home_trip}<span class="badge" title="Hometown trip">home</span>{/if}
                {#if e.country}<span class="badge" title="Country">{e.country}</span>{/if}
              </td>
              <td style="white-space:nowrap"><span class="dot" style="--c:{e.category_color}"></span> Trip</td>
              {#if single}
                <td class="num right">
                  {fmt(inCcy(e))} <span class="muted small">{app.ccy}</span>
                  {#if inCcyUnavailable(e)}<FxUnavailable variant="badge" />{/if}
                </td>
              {:else}
                <td class="num right">
                  {#if inCcyUnavailable(e)}{fmt(e.amount)} <span class="muted small">{e.currency}</span>
                  {:else}{fmt(inCcy(e))} <span class="muted small">{app.ccy}</span>{/if}
                </td>
                <td class="num right">
                  {fmt(inCcy(e))}
                  {#if inCcyUnavailable(e)}<FxUnavailable variant="badge" />{/if}
                </td>
              {/if}
              <td class="clip muted">{e.payment_method ?? ''}</td>
              <td class="clip">{e.trip}</td>
              <td class="clip muted">click to see its expenses</td>
            </tr>
          {:else}
            <tr class:sel={selected.has(e.id)} onclick={() => open(e)} style="cursor:pointer">
              <td onclick={(ev) => ev.stopPropagation()}>
                <input type="checkbox" checked={selected.has(e.id)} onchange={() => toggle(e.id)} aria-label="Select" />
              </td>
              <td class="num">{dateLabel(e.date)}</td>
              <td class="clip">
                <b>{e.name}</b>
                {#if e.days}<span
                    class="badge accent"
                    title={`Spread over ${e.days} days from ${e.covers_from || e.date}`}
                  >
                    {e.days}d
                  </span>{/if}
                {#if e.home_trip}<span class="badge" title="Hometown trip">home</span>{/if}
                {#if e.country}<span class="badge" title="Country">{e.country}</span>{/if}
              </td>
              <td style="white-space:nowrap">
                <span
                  class="dot"
                  style="--c:{drilldown ? (e.stats_category_color ?? e.category_color) : e.category_color}"
                ></span>
                {drilldown ? (e.stats_category ?? e.category) : e.category}
              </td>
              <td class="num right">
                {#if single}
                  {fmt(inCcy(e))} <span class="muted small">{app.ccy}</span>
                  {#if e.currency !== app.ccy || inCcyUnavailable(e)}
                    <br /><span class="small muted">recorded {fmt(e.amount)}</span>
                    <span class="badge" title="Recorded currency">{e.currency}</span>
                  {/if}
                  {#if inCcyUnavailable(e)}<br /><FxUnavailable variant="badge" />{/if}
                {:else}
                  {fmt(e.amount)} <span class="badge">{e.currency}</span>
                {/if}
              </td>
              {#if !single}
                <td class="num right">
                  {fmt(inCcy(e))}
                  {#if inCcyUnavailable(e)}<br /><FxUnavailable variant="badge" />{/if}
                  {#if drilldown}
                    {@const periodField = onSecondary ? 'period_amount_alt' : 'period_amount_display'}
                    <br /><span class="small muted" title="Amount contributing to the compared period">
                      {fmt(e[periodField])} in period
                      {#if fieldUnavailable(e, periodField)}<FxUnavailable variant="badge" />{/if}
                    </span>
                  {/if}
                </td>
              {/if}
              <td class="clip">{e.payment_method ?? ''}</td>
              <td class="clip">{e.trip ?? ''}</td>
              <td class="clip muted">{e.notes ?? ''}</td>
            </tr>
          {/if}
        {:else}
          <tr><td colspan={single ? 8 : 9} class="empty">No expenses match these filters</td></tr>
        {/each}
      </tbody>
    </table>
  </div>
{/if}

{#if items.length < total}
  <div class="row" style="justify-content:center;margin-top:14px">
    <button class="btn" onclick={() => (limit += 200)}>Show more ({total - items.length} left)</button>
  </div>
{/if}

{#if editing}
  <Modal title="Edit expense" onclose={() => (editing = null)}>
    {#key editing.id}
      <ExpenseForm
        expense={editing}
        onsaved={() => {
          toast('Saved');
          editing = null;
        }}
        ondeleted={() => (editing = null)}
        oncancel={() => (editing = null)}
      />
    {/key}
  </Modal>
{/if}

{#if editor}
  <Modal title={editor.mode === 'save' ? 'Save view' : 'Rename view'} onclose={() => !editorBusy && (editor = null)}>
    <form novalidate onsubmit={(e) => (e.preventDefault(), submitEditor())}>
      <label class="field" for="saved-view-name">
        <span>Name</span>
        <input
          id="saved-view-name"
          type="text"
          bind:value={editor.name}
          autocomplete="off"
          aria-describedby="saved-view-name-hint"
        />
      </label>
      <p class="muted small" id="saved-view-name-hint">1–40 characters; names must be unique.</p>
      {#if editorError}<p class="error" role="alert">{editorError}</p>{/if}
      <div class="row editor-actions">
        <span class="spacer"></span>
        <button type="button" class="btn" onclick={() => (editor = null)} disabled={editorBusy}>Cancel</button>
        <button type="submit" class="btn primary" disabled={editorBusy}>
          {editorBusy ? 'Saving…' : 'Save'}
        </button>
      </div>
    </form>
  </Modal>
{/if}

{#if deleting}
  <Modal title="Delete saved view" onclose={() => !deleteBusy && (deleting = null)}>
    <p>Delete “{deleting.name}”? This cannot be undone.</p>
    {#if deleteError}<p class="error" role="alert">{deleteError}</p>{/if}
    <div class="row editor-actions">
      <span class="spacer"></span>
      <button class="btn" onclick={() => (deleting = null)} disabled={deleteBusy}>Cancel</button>
      <button class="btn danger" onclick={confirmDelete} disabled={deleteBusy}>
        {deleteBusy ? 'Deleting…' : 'Delete'}
      </button>
    </div>
  </Modal>
{/if}

<style>
  .search {
    position: relative;
    flex: 1;
    max-width: 420px;
    display: flex;
    align-items: center;
  }
  .search :global(svg) {
    position: absolute;
    left: 11px;
    color: var(--muted);
  }
  .search input {
    padding-left: 34px;
  }
  :global(.mobile) .search {
    max-width: none;
  }
  .filters {
    margin-bottom: 12px;
    gap: 7px;
  }
  :global(.mobile) .filters {
    flex-wrap: nowrap;
    overflow-x: auto;
    padding-bottom: 4px;
  }
  :global(.mobile) .filters .chip {
    flex: none;
  }
  .summary {
    gap: 16px;
    margin: 0 2px 10px;
  }
  .drill-banner {
    flex-wrap: wrap;
  }
  :global(.mobile) .drill-banner {
    flex-direction: column;
    align-items: stretch;
  }
  .group {
    margin-left: auto;
    white-space: nowrap;
  }
  :global(.mobile) .group {
    margin-left: 0;
    flex: none;
  }
  .trip-row td {
    background: color-mix(in srgb, var(--accent) 5%, transparent);
  }
  .bulk {
    margin-bottom: 10px;
    padding: 10px 12px;
    gap: 8px;
    position: sticky;
    top: 8px;
    z-index: 5;
  }
  .views-wrap {
    position: relative;
  }
  .views-panel {
    position: absolute;
    z-index: 40;
    top: calc(100% + 6px);
    right: 0;
    width: min(430px, calc(100vw - 24px));
    max-height: min(70vh, 560px);
    overflow-y: auto;
    padding: 12px;
  }
  .views-head {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 10px;
  }
  .views-list {
    list-style: none;
    margin: 10px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .views-list li {
    border-top: 1px solid var(--border);
    padding-top: 8px;
  }
  .view-apply {
    display: block;
    width: 100%;
    border: 0;
    background: transparent;
    color: var(--accent);
    font: inherit;
    font-weight: 650;
    text-align: left;
    padding: 3px 2px;
    cursor: pointer;
    overflow-wrap: anywhere;
  }
  .view-apply:hover {
    text-decoration: underline;
  }
  .view-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 3px;
    margin-top: 3px;
  }
  .editor-actions {
    margin-top: 16px;
  }
  .error {
    color: var(--danger);
    font-size: 13.5px;
    margin: 8px 0 0;
  }
  :global(.mobile) .views-panel {
    position: fixed;
    top: 64px;
    left: 12px;
    right: 12px;
    width: auto;
    max-height: calc(100vh - 160px);
  }
</style>
