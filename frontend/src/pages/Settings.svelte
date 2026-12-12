<script>
  import { api } from '../lib/api.js';
  import {
    app,
    loadMeta,
    changed,
    toast,
    flushQueue,
    setCcy,
    enabledCurrencies,
    supportedCurrencies,
  } from '../lib/state.svelte.js';
  import { route, go } from '../lib/router.svelte.js';
  import { countryCatalog } from '../lib/countries.js';
  import { fmt, dateLabel } from '../lib/format.js';

  let { onlogout } = $props();
  const TABS = [
    ['categories', 'Categories'],
    ['countries', 'Countries'],
    ['currencies', 'Currencies'],
    ['methods', 'Payment methods'],
    ['data', 'Import & backup'],
    ['checks', 'Checks'],
    ['app', 'App'],
  ];
  let tab = $derived(route.query.tab || 'categories');
  const setTab = (t) => go('/settings', { tab: t }, { replace: true });

  // ------------------------------------------------ categories
  let cats = $state([]);
  let methods = $state([]);
  // ------------------------------------------------ default payment method
  let defaultSetting = $state({ payment_method_id: null });
  let defaultLoaded = $state(false);
  async function loadDefaultSetting() {
    try {
      defaultSetting = await api('/settings/default-payment-method');
    } catch {
      /* offline: keep the last known value */
    } finally {
      defaultLoaded = true;
    }
  }
  $effect(() => {
    if (tab === 'methods') loadDefaultSetting();
  });
  let explicitDefaultId = $derived(
    app.meta?.defaults?.payment_method_is_explicit ? app.meta.defaults.payment_method_id : null,
  );
  let defaultProblem = $derived.by(() => {
    if (!defaultLoaded) return '';
    const id = defaultSetting?.payment_method_id;
    if (id == null) return '';
    const p = methods.find((x) => x.id === id);
    if (p && !p.archived) return '';
    return p
      ? `“${p.name}” is archived, so the Add form uses the last used payment method.`
      : 'The configured default payment method no longer exists, so the Add form uses the last used payment method.';
  });
  async function setDefaultMethod(id) {
    try {
      defaultSetting = await api('/settings/default-payment-method', {
        method: 'PUT',
        body: { payment_method_id: id },
      });
      await loadMeta();
      toast(id == null ? 'Default cleared: using last used' : 'Default payment method saved');
    } catch (e) {
      toast(e.message, 'err');
      await loadDefaultSetting();
    }
  }
  function useLastUsed() {
    // A click on an already-selected radio fires no change event, so handle click.
    // Skip only when there is nothing to clear: no stored setting and already last-used.
    if (defaultSetting.payment_method_id == null && !app.meta?.defaults?.payment_method_is_explicit) return;
    setDefaultMethod(null);
  }
  $effect(() => {
    const m = app.meta;
    if (!m) return;
    cats = m.categories.map((c) => ({
      ...c,
      essential: !!c.essential,
      is_travel: !!c.is_travel,
      is_rent: !!c.is_rent,
      archived: !!c.archived,
    }));
    methods = m.payment_methods.map((p) => ({
      ...p,
      archived: !!p.archived,
      is_card: !!p.is_card,
      cashback_pct: p.cashback_pct || null,
    }));
  });

  async function refresh(msg = 'Saved') {
    await loadMeta();
    changed();
    if (msg) toast(msg);
  }
  async function saveCat(c) {
    const body = {
      name: c.name,
      color: c.color,
      essential: c.essential,
      is_travel: c.is_travel,
      is_rent: c.is_rent,
      sort: c.sort,
      archived: c.archived,
    };
    try {
      if (c.id) await api(`/categories/${c.id}`, { method: 'PUT', body });
      else await api('/categories', { method: 'POST', body });
      await refresh();
    } catch (e) {
      toast(e.message, 'err');
    }
  }
  async function deleteCat(c) {
    let moveTo = null;
    if (c.count) {
      const names = cats.filter((x) => x.id !== c.id && x.id).map((x) => x.name);
      const target = prompt(`${c.count} expenses use "${c.name}". Move them to which category?\n${names.join(', ')}`);
      if (!target) return;
      moveTo = cats.find((x) => x.name.toLowerCase() === target.trim().toLowerCase())?.id;
      if (!moveTo) return toast('No category with that name', 'err');
    } else if (!confirm(`Delete category "${c.name}"?`)) return;
    try {
      await api(`/categories/${c.id}`, { method: 'DELETE', params: { move_to: moveTo } });
      await refresh('Deleted');
    } catch (e) {
      toast(e.message, 'err');
    }
  }

  // ------------------------------------------------ countries (buttons in the expense form)
  let countries = $state([]);
  $effect(() => {
    if (!app.meta) return;
    countries = countryCatalog(app.meta).map((c) => ({ code: c.code, name: c.name, quick: c.quick }));
  });
  const isCode = (s) => /^[A-Z0-9 .'_-]{2,12}$/.test(s.trim().toUpperCase());
  const isName = (s) => {
    const n = s.trim();
    return n.length >= 1 && n.length <= 60;
  };
  let countriesInvalid = $derived(
    !countries.length || countries.some((c) => !isCode(c.code) || !isName(c.name)) || !countries.some((c) => c.quick),
  );
  function addCountry() {
    // Adding used to mean adding a quick button; keep that as the default.
    countries = [...countries, { code: '', name: '', quick: true }];
  }
  function removeCountry(i) {
    countries = countries.filter((_, j) => j !== i);
  }
  function moveCountry(i, delta) {
    const j = i + delta;
    if (j < 0 || j >= countries.length) return;
    const next = [...countries];
    [next[i], next[j]] = [next[j], next[i]];
    countries = next;
  }
  async function saveCountries() {
    if (countriesInvalid) return toast('Fix the highlighted countries first', 'err');
    const list = [];
    const seen = new Set();
    for (const c of countries) {
      const code = c.code.trim().toUpperCase();
      const name = c.name.trim();
      if (!code || seen.has(code)) continue;
      seen.add(code);
      list.push({ code, name, quick: !!c.quick });
    }
    if (!list.length) return toast('Keep at least one country', 'err');
    if (!list.some((c) => c.quick)) return toast('Keep at least one quick country', 'err');
    try {
      const r = await api('/settings/countries', { method: 'PUT', body: { countries: list } });
      countries = r.countries.map((c) => ({ code: c.code, name: c.name, quick: c.quick }));
      await refresh();
    } catch (e) {
      toast(e.message, 'err');
    }
  }

  // ------------------------------------------------ currencies
  let currencyForm = $state({ primary: '', secondary: '' });
  let currencySaving = $state(false);
  let currencyOptions = $derived.by(() => {
    const supported = supportedCurrencies();
    if (supported.length) return supported;
    return enabledCurrencies().map((code) => ({ code, name: code }));
  });
  let savedCurrencies = $derived(app.meta?.currencies ?? null);
  let currencyError = $derived.by(() => {
    if (!currencyOptions.length) return 'No supported currencies available.';
    if (!currencyOptions.some((c) => c.code === currencyForm.primary)) return 'Choose a supported primary currency.';
    if (currencyForm.secondary && !currencyOptions.some((c) => c.code === currencyForm.secondary))
      return 'Choose a supported secondary currency.';
    if (currencyForm.secondary && currencyForm.secondary === currencyForm.primary)
      return 'Primary and secondary currencies must be different.';
    return '';
  });
  $effect(() => {
    const c = app.meta?.currencies;
    if (!c) return;
    currencyForm.primary = c.primary;
    currencyForm.secondary = c.secondary ?? '';
  });
  async function saveCurrencies() {
    if (currencyError) return toast(currencyError, 'err');
    currencySaving = true;
    try {
      await api('/settings/currencies', {
        method: 'PUT',
        body: { primary: currencyForm.primary, secondary: currencyForm.secondary || null },
      });
      const meta = await loadMeta();
      const config = meta?.currencies;
      if (config && (config.mode === 'single' || !config.enabled.includes(app.ccy))) {
        setCcy(config.primary);
      }
      toast('Currencies saved');
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      currencySaving = false;
    }
  }

  // ------------------------------------------------ payment methods (each one is its own card, 1 to 1)
  function primaryCurrency() {
    return app.meta?.currencies?.primary ?? enabledCurrencies()[0];
  }
  async function saveMethod(p) {
    const body = {
      name: p.name,
      is_card: !!p.is_card,
      currency: p.currency || primaryCurrency(),
      cycle_day: Math.min(28, Math.max(1, Number(p.cycle_day) || 1)),
      sort: Number(p.sort) || 0,
      archived: !!p.archived,
      cashback_pct: Math.min(20, Math.max(0, Number(String(p.cashback_pct ?? '').replace(',', '.')) || 0)),
    };
    try {
      if (p.id) await api(`/payment_methods/${p.id}`, { method: 'PUT', body });
      else await api('/payment_methods', { method: 'POST', body });
      await refresh();
    } catch (e) {
      toast(e.message, 'err');
    }
  }
  async function deleteMethod(p) {
    if (!confirm(`Delete "${p.name}"? ${p.count ? `${p.count} expenses will have no payment method.` : ''}`)) return;
    try {
      await api(`/payment_methods/${p.id}`, { method: 'DELETE' });
      await refresh('Deleted');
    } catch (e) {
      toast(e.message, 'err');
    }
  }
  async function mergeMethod(p, targetId) {
    const target = methods.find((x) => x.id === Number(targetId));
    if (!target) return;
    if (!confirm(`Move all ${p.count} expenses of "${p.name}" to "${target.name}" and remove "${p.name}"?`)) return;
    try {
      await api(`/payment_methods/${p.id}`, { method: 'DELETE', params: { move_to: target.id } });
      await refresh(`Merged into ${target.name}`);
    } catch (e) {
      toast(e.message, 'err');
    }
  }

  // ------------------------------------------------ import / export
  let file = $state(null);
  let mode = $state('append');
  let report = $state.raw(null);
  let importing = $state(false);
  let backups = $state.raw([]);
  let exportsInfo = $state.raw(null);
  let reportStatus = $state.raw(null);
  async function runExports() {
    try {
      const r = await api('/exports/run', { method: 'POST' });
      toast(`Exported ${r.written.length} files`);
      exportsInfo = await api('/exports');
    } catch (e) {
      toast(e.message, 'err');
    }
  }
  let failed = $state(JSON.parse(localStorage.getItem('failed') || '[]'));

  async function runImport(dry) {
    if (!file) return;
    importing = true;
    const form = new FormData();
    form.append('file', file);
    form.append('mode', mode);
    form.append('dry_run', dry ? 'true' : 'false');
    try {
      report = await api('/import', { method: 'POST', form });
      if (!dry) {
        await refresh(`Imported ${report.imported} expenses`);
        file = null;
      }
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      importing = false;
    }
  }
  $effect(() => {
    if (tab === 'data') {
      api('/backups')
        .then((r) => (backups = r))
        .catch(() => {});
      api('/exports')
        .then((r) => (exportsInfo = r))
        .catch(() => {});
    }
    if (tab === 'app')
      api('/report/status')
        .then((r) => (reportStatus = r))
        .catch(() => {});
  });
  function discardFailed() {
    localStorage.removeItem('failed');
    failed = [];
  }

  // ------------------------------------------------ checks
  let checks = $state.raw(null);
  $effect(() => {
    app.version;
    if (tab === 'checks')
      api('/checks')
        .then((r) => (checks = r))
        .catch((e) => toast(e.message, 'err'));
  });

  async function logout() {
    await api('/auth/logout', { method: 'POST' }).catch(() => {});
    onlogout?.();
  }
</script>

<div class="page-head">
  {#if !app.isMobile}<h1>Settings</h1>{/if}
</div>
<div class="tabs">
  {#each TABS as [k, l]}<button class:on={tab === k} onclick={() => setTab(k)}>{l}</button>{/each}
</div>

{#if tab === 'categories'}
  <p class="small muted">
    Essential = needed spending (rent, bills, groceries…). Travel = what a trip costs to get there and stay (flights,
    hotels…): with anything tagged with a trip (except hometown visits) it makes up "travel" in "Without travel" and the
    "Travel &amp; trips" switch. Rent flag: the "Rent" switch; Rent-type categories are left out of Top shops and
    counted once in the month projection.
  </p>
  <div class="table-wrap">
    <table class="t">
      <thead>
        <tr>
          <th></th><th>Name</th><th>Essential</th><th>Travel</th><th>Rent</th><th>Hidden</th><th class="right">
            Used
          </th><th></th>
        </tr>
      </thead>
      <tbody>
        {#each cats as c, i (c.id ?? 'new' + i)}
          <tr>
            <td style="width:44px"><input type="color" bind:value={c.color} class="color" aria-label="Colour" /></td>
            <td><input type="text" bind:value={c.name} /></td>
            <td><input type="checkbox" bind:checked={c.essential} /></td>
            <td><input type="checkbox" bind:checked={c.is_travel} /></td>
            <td><input type="checkbox" bind:checked={c.is_rent} /></td>
            <td><input type="checkbox" bind:checked={c.archived} title="Hide from the expense form" /></td>
            <td class="num right muted">{c.count ?? 0}</td>
            <td class="right" style="white-space:nowrap">
              <button class="btn small" onclick={() => saveCat(c)}>Save</button>
              {#if c.id}<button class="btn small ghost danger" onclick={() => deleteCat(c)}>Delete</button>{/if}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
  <button
    class="btn"
    style="margin-top:10px"
    onclick={() =>
      (cats = [
        ...cats,
        {
          id: null,
          name: '',
          color: '#888888',
          essential: false,
          is_travel: false,
          is_rent: false,
          archived: false,
          sort: cats.length,
          count: 0,
        },
      ])}
  >
    + Add category
  </button>
{:else if tab === 'countries'}
  <div class="card stack" style="max-width:760px">
    <h2>Countries in the expense form</h2>
    <p class="small muted">
      <b>Quick</b> countries are the buttons for "where the expense was made". The others are available behind
      <b>Other</b>, which is always there and also accepts free text. Renaming or removing an entry never changes
      existing expenses.
    </p>
    <div class="table-wrap">
      <table class="t">
        <thead>
          <tr><th>Order</th><th>Code</th><th>Name</th><th>Quick</th><th></th></tr>
        </thead>
        <tbody>
          {#each countries as c, i (i)}
            <tr>
              <td class="order-cell">
                <button
                  class="btn small ghost"
                  onclick={() => moveCountry(i, -1)}
                  disabled={i === 0}
                  aria-label={`Move ${c.code || `country ${i + 1}`} up`}
                >
                  ↑
                </button>
                <button
                  class="btn small ghost"
                  onclick={() => moveCountry(i, 1)}
                  disabled={i === countries.length - 1}
                  aria-label={`Move ${c.code || `country ${i + 1}`} down`}
                >
                  ↓
                </button>
              </td>
              <td>
                <input
                  type="text"
                  bind:value={countries[i].code}
                  placeholder="e.g. DE"
                  style="max-width:130px"
                  class:invalid={c.code.trim() !== '' && !isCode(c.code)}
                  aria-label={`Country ${i + 1}`}
                />
              </td>
              <td>
                <input
                  type="text"
                  bind:value={countries[i].name}
                  placeholder="e.g. Germany"
                  class:invalid={c.name.trim() !== '' && !isName(c.name)}
                  aria-label={`Country name ${i + 1}`}
                />
              </td>
              <td>
                <input
                  type="checkbox"
                  bind:checked={countries[i].quick}
                  aria-label={`Quick ${c.code || i + 1}`}
                  title="Show as a quick button in the expense form"
                />
              </td>
              <td class="right">
                <button
                  class="btn small ghost danger"
                  onclick={() => removeCountry(i)}
                  aria-label="Remove"
                  title={`Remove ${c.code || `country ${i + 1}`}`}
                >
                  ×
                </button>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <div class="row other-row">
      <span class="badge">Other</span>
      <span class="small muted">Always available: non-quick countries and free text.</span>
    </div>
    <div class="row">
      <button class="btn" onclick={addCountry}>+ Add country</button>
      <span class="spacer"></span>
      <button class="btn primary" onclick={saveCountries} disabled={countriesInvalid}>Save list</button>
    </div>
  </div>
{:else if tab === 'currencies'}
  <form
    class="card stack"
    style="max-width:760px"
    onsubmit={(e) => {
      e.preventDefault();
      saveCurrencies();
    }}
  >
    <h2>Currencies</h2>
    <p class="small muted">
      Choose the currency you use every day and, optionally, a second one. One currency gives a clean
      single-currency app; two keep the currency toggle and dual-currency amounts.
    </p>
    <div class="grid cols-2">
      <label class="field">
        <span>Primary currency</span>
        <select bind:value={currencyForm.primary} aria-label="Primary currency">
          {#each currencyOptions as c (c.code)}
            <option value={c.code}>{c.code} — {c.name}</option>
          {/each}
        </select>
      </label>
      <label class="field">
        <span>Secondary currency (optional)</span>
        <select bind:value={currencyForm.secondary} aria-label="Secondary currency">
          <option value="">None (single currency)</option>
          {#each currencyOptions as c (c.code)}
            <option value={c.code}>{c.code} — {c.name}</option>
          {/each}
        </select>
      </label>
    </div>
    {#if currencyError}<div class="banner">{currencyError}</div>{/if}
    <p class="small">
      Current mode:
      <strong>{savedCurrencies?.mode === 'single' ? 'Single currency' : 'Two currencies'}</strong>
      {#if savedCurrencies}
        ({savedCurrencies.enabled.join(' / ')})
      {/if}
    </p>
    <p class="small muted">
      Changing currencies never rewrites recorded amounts or historical rates. Existing expenses keep the currency
      and rate they were recorded with; only the currencies offered for new entries and the display change.
    </p>
    <div class="row">
      <span class="spacer"></span>
      <button class="btn primary" type="submit" disabled={currencySaving || !!currencyError}>
        Save currencies
      </button>
    </div>
  </form>
{:else if tab === 'methods'}
  <p class="small muted">
    What you pick in the expense form: cards, bank accounts, cash… Each one has its own column on the Payment methods
    page.
    <b>Statement check</b>: tick the ones you want to compare with their monthly statement (usually cards); their
    statement currency and billing day are used there (billing day 20 = each statement covers the 20th to the 19th; 1 =
    calendar month).
    <b>Cashback</b>: the percentage given back on what you pay with it (e.g. 1 for 1%), leave empty for none. To combine
    two methods (e.g. Card D into Card C), use "Merge into".
    <b>Default</b>: the method pre-selected in the Add form. "Use last used" keeps today's behaviour.
  </p>
  <div class="row wrap" style="gap:10px;align-items:center;margin-bottom:10px">
    <label class="check">
      <input
        type="radio"
        name="default-payment-method"
        checked={!app.meta?.defaults?.payment_method_is_explicit}
        onclick={useLastUsed}
      />
      Use last used
    </label>
    <span class="small muted">No explicit default: the Add form picks the method of your latest expense.</span>
  </div>
  {#if defaultProblem}<div class="banner">{defaultProblem}</div>{/if}
  <div class="table-wrap">
    <table class="t">
      <thead>
        <tr>
          <th>Name</th><th>Default</th><th title="Compare with your monthly statements">Statement check</th><th>
            Statement currency
          </th><th>Billing day</th><th>Cashback %</th><th>Order</th><th>Hidden</th><th class="right">Used</th><th></th>
        </tr>
      </thead>
      <tbody>
        {#each methods as p, i (p.id ?? 'new' + i)}
          <tr>
            <td><input type="text" bind:value={p.name} /></td>
            <td>
              <input
                type="radio"
                name="default-payment-method"
                aria-label={`Default ${p.name}`}
                checked={explicitDefaultId === p.id}
                disabled={!p.id || p.archived}
                onchange={() => setDefaultMethod(p.id)}
              />
            </td>
            <td>
              <input
                type="checkbox"
                bind:checked={p.is_card}
                title="Compare with your monthly statements (Payment methods › Statement check)"
              />
            </td>
            <td style="width:150px">
              <select bind:value={p.currency} disabled={!p.is_card} aria-label="Statement currency">
                {#each currencyOptions as c (c.code)}
                  <option value={c.code}>{c.code} — {c.name}</option>
                {/each}
                {#if p.currency && !currencyOptions.some((c) => c.code === p.currency)}
                  <option value={p.currency}>{p.currency}</option>
                {/if}
              </select>
            </td>
            <td style="width:80px">
              <input type="number" min="1" max="28" bind:value={p.cycle_day} disabled={!p.is_card} />
            </td>
            <td style="width:90px">
              <input
                type="number"
                min="0"
                max="20"
                step="0.01"
                inputmode="decimal"
                placeholder="0"
                bind:value={p.cashback_pct}
                aria-label="Cashback %"
              />
            </td>
            <td style="width:70px"><input type="number" bind:value={p.sort} /></td>
            <td><input type="checkbox" bind:checked={p.archived} title="Hide from the expense form" /></td>
            <td class="num right muted">{p.count ?? 0}</td>
            <td class="right" style="white-space:nowrap">
              <button class="btn small" onclick={() => saveMethod(p)}>Save</button>
              {#if p.id && p.count}
                <select
                  class="merge"
                  onchange={(e) => {
                    mergeMethod(p, e.currentTarget.value);
                    e.currentTarget.value = '';
                  }}
                  aria-label="Merge into"
                >
                  <option value="">Merge into…</option>
                  {#each methods.filter((x) => x.id && x.id !== p.id) as x (x.id)}<option value={x.id}>
                      {x.name}
                    </option>{/each}
                </select>
              {/if}
              {#if p.id}<button class="btn small ghost danger" onclick={() => deleteMethod(p)} title="Delete">
                  ×
                </button>{/if}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
  <button
    class="btn"
    style="margin-top:10px"
    onclick={() =>
      (methods = [
        ...methods,
        {
          id: null,
          name: '',
          is_card: true,
          currency: primaryCurrency(),
          cycle_day: 1,
          cashback_pct: null,
          archived: false,
          sort: methods.length,
          count: 0,
        },
      ])}
  >
    + Add payment method
  </button>
{:else if tab === 'data'}
  <div class="grid cols-2">
    <div class="card stack">
      <h2>Import from the Google Sheet</h2>
      <ol class="small muted steps">
        <li>In Google Sheets open the <b>Expenses</b> tab.</li>
        <li>File › Download › Comma-separated values (.csv).</li>
        <li>Choose the file below, press <b>Check file</b>, then <b>Import</b>.</li>
      </ol>
      <input
        type="file"
        accept=".csv,text/csv"
        onchange={(e) => ((file = e.currentTarget.files[0] || null), (report = null))}
      />
      <label class="field">
        <span>Mode</span>
        <select bind:value={mode}>
          <option value="append">Add new rows (skip rows already here: same day, shop, amount)</option>
          <option value="replace">Replace all expenses with the file</option>
        </select>
      </label>
      <div class="row">
        <button class="btn" disabled={!file || importing} onclick={() => runImport(true)}>Check file</button>
        <button
          class="btn primary"
          disabled={!file || importing || !report || !report.dry_run || report.errors.length > 0}
          onclick={() => runImport(false)}
        >
          Import {report?.imported ?? ''} rows
        </button>
      </div>
      {#if report}
        <div class="report small">
          <div>
            <b>{report.dry_run ? 'Check' : 'Imported'}:</b>
            {report.rows_read} rows read, {report.imported}
            {report.dry_run ? 'to import' : 'imported'}, {report.skipped_duplicates} already present.
          </div>
          {#if report.first_date}<div>
              From {dateLabel(report.first_date)} to {dateLabel(report.last_date)} ·
              {fmt(report.total_chf)} <span class="badge" title="Canonical CHF total stored by the importer">CHF</span>
            </div>{/if}
          {#if report.new_categories.length}<div>New categories: {report.new_categories.join(', ')}</div>{/if}
          {#if report.new_payment_methods.length}<div>
              New payment methods: {report.new_payment_methods.join(', ')}
              <span class="muted">(check them in Settings › Payment methods)</span>
            </div>{/if}
          {#if report.new_trips.length}<div>New trips: {report.new_trips.join(', ')}</div>{/if}
          {#each report.warnings as w}<div class="badge warn" style="display:block;margin-top:4px;white-space:normal">
              {w}
            </div>{/each}
          {#each report.errors.slice(0, 20) as e}<div style="color:var(--danger)">{e}</div>{/each}
        </div>
      {/if}
    </div>
    <div class="stack">
      <div class="card stack">
        <h2>Export & backup</h2>
        <div class="row wrap">
          <a class="btn" href="/api/export.csv" download>Download CSV</a>
          <a class="btn" href="/api/backup.db" download>Download database backup</a>
        </div>
        <div class="small muted">
          A backup is also written every night to the <code>backups</code> folder next to the database on the NAS.
        </div>
        {#if backups.length}
          <table class="t small">
            <tbody>
              {#each backups.slice(0, 7) as b}<tr>
                  <td>{b.name}</td><td class="num right muted">{(b.size / 1024).toFixed(0)} KB</td>
                </tr>{/each}
            </tbody>
          </table>
        {/if}
      </div>
      <div class="card stack">
        <h2>Nightly CSV export</h2>
        <div class="small muted">
          Every night <code>expenses.csv</code>, <code>income.csv</code> and <code>fuel.csv</code> are written to
          <code>data/exports/latest</code> and to a dated folder (last {exportsInfo?.keep ?? 14} days kept). To keep a copy
          off the NAS, point Synology <b>Cloud Sync</b> or <b>Hyper Backup</b> at the <code>data</code> folder (README › Off-site
          backup).
        </div>
        {#if exportsInfo?.latest?.length}
          <table class="t small">
            <tbody>
              {#each exportsInfo.latest as f}<tr>
                  <td>latest/{f.name}</td><td class="num right muted">{(f.size / 1024).toFixed(0)} KB</td>
                </tr>{/each}
            </tbody>
          </table>
          <div class="small muted">
            Dated folders: {exportsInfo.dated.slice(0, 5).join(', ')}{exportsInfo.dated.length > 5 ? '…' : ''}
          </div>
        {/if}
        <div><button class="btn small" onclick={runExports}>Export now</button></div>
      </div>
      <div class="card stack">
        <h2>Offline entries</h2>
        <div class="small">
          {app.pending} waiting to sync. {#if app.pending}<button class="btn small" onclick={flushQueue}>
              Sync now
            </button>{/if}
        </div>
        {#if failed.length}
          <div class="small">These were rejected by the server and kept here so nothing is lost:</div>
          <table class="t small">
            <tbody>
              {#each failed as f}<tr>
                  <td>{f.date}</td><td>{f.name}</td><td class="num right">{fmt(f.amount)} {f.currency}</td><td
                    class="muted"
                  >
                    {f.error}
                  </td>
                </tr>{/each}
            </tbody>
          </table>
          <button class="btn small danger" onclick={discardFailed}>Discard these</button>
        {/if}
      </div>
    </div>
  </div>
{:else if tab === 'checks'}
  {#if checks === null}
    <div class="loading">Checking…</div>
  {:else if checks.length === 0}
    <div class="card empty">Everything looks good.</div>
  {:else}
    <div class="stack">
      {#each checks as c}
        <div class="card">
          <div class="row"><h2>{c.title}</h2></div>
          <div class="small muted" style="margin:4px 0 8px">{c.hint}</div>
          {#if c.items.length}
            <div class="row wrap">
              {#each c.items as it}<span class="badge warn">{it.name} · {it.count} uses</span>{/each}
              <button class="btn small" onclick={() => setTab('methods')}>Payment methods</button>
            </div>
          {/if}
          {#if c.expense_ids.length}
            <a class="btn small" href={`#/expenses?ids=${c.expense_ids.slice(0, 500).join(',')}`}>
              Show {c.expense_ids.length} expense{c.expense_ids.length > 1 ? 's' : ''}
            </a>
          {/if}
        </div>
      {/each}
    </div>
  {/if}
{:else if tab === 'app'}
  <div class="card stack" style="max-width:520px">
    <h2>App</h2>
    <div class="small muted">
      {app.meta?.count ?? 0} expenses stored. Default view for totals is chosen with the Spread / Paid switch on each page.
    </div>
    <div class="small">
      <b>Install on your phone:</b> open this site in Safari (iPhone) or Chrome (Android) and choose
      <i>Add to Home Screen</i>. Needs HTTPS (DSM reverse proxy with a certificate, or Tailscale).
    </div>
    <div class="small">
      <b>Monthly report:</b> saved on the NAS on the 1st of each month (<code>data/reports</code>); open any month from
      This month › Report.
      {#if reportStatus?.email_configured}E-mailed to {reportStatus.to}.{:else}Not e-mailed: add SMTP_HOST, SMTP_USER,
        SMTP_PASSWORD and REPORT_EMAIL to <code>.env</code> to receive it.{/if}
    </div>
    <div class="small">
      <b>Alerts:</b>
      <button
        class="btn small"
        onclick={() => api('/alerts/reset', { method: 'POST' }).then(() => toast('Dismissed alerts will show again'))}
      >
        Show dismissed alerts again
      </button>
    </div>
    <button class="btn danger" onclick={logout}>Log out</button>
  </div>
{/if}

<style>
  .invalid {
    border-color: var(--danger) !important;
  }
  .merge {
    width: 140px;
    min-height: 30px !important;
    padding: 3px 6px !important;
    font-size: 13px;
  }
  .order-cell {
    white-space: nowrap;
    width: 92px;
  }
  .other-row {
    align-items: center;
    gap: 8px;
  }
  .color {
    width: 34px;
    height: 30px;
    padding: 0;
    border: 0;
    background: none;
    cursor: pointer;
  }
  .steps {
    margin: 0;
    padding-left: 18px;
  }
  .report {
    background: var(--surface-2);
    border-radius: 10px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  td :global(input[type='text']),
  td :global(select),
  td :global(input[type='number']) {
    min-height: 34px;
    padding: 5px 8px;
  }
</style>
