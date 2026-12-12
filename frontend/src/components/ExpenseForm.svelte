<script>
  import { untrack } from 'svelte';
  import { api } from '../lib/api.js';
  import {
    app,
    createExpense,
    changed,
    notifyDeleted,
    toast,
    currencyConfig,
    enabledCurrencies,
    isSingle,
    primaryCurrency,
  } from '../lib/state.svelte.js';
  import { OTHER, countryCatalog, countryCode } from '../lib/countries.js';
  import { fmt, todayIso } from '../lib/format.js';
  import ExpenseHistory from './ExpenseHistory.svelte';
  import FxUnavailable from './FxUnavailable.svelte';

  // preset: values carried over from the previous entry on the Add page (e.g. the trip you're on).
  let { expense: expenseProp = null, preset = null, onsaved, ondeleted, oncancel } = $props();
  // The form edits a copy: the parent re-creates the form ({#key}) to load another expense.
  const expense = untrack(() => expenseProp);
  const editing = !!expense;
  const meta = app.meta;
  const currencyCfg = currencyConfig();
  const single = isSingle();
  const enabled = enabledCurrencies();
  const primary = currencyCfg?.primary ?? primaryCurrency();
  const secondary = currencyCfg?.mode === 'dual' ? currencyCfg.secondary : null;
  const showDual = !single && !!secondary;
  const defaultCurrency = enabled.includes(meta?.defaults?.currency) ? meta.defaults.currency : primary;
  // New entries may only use an enabled currency; editing keeps the recorded one.
  const initialCurrency = expense?.currency ?? (single ? primary : defaultCurrency);
  const currencyOptions =
    expense?.currency && !enabled.includes(expense.currency) ? [...enabled, expense.currency] : enabled;

  // ---- form state
  // A configured default that was archived/deleted must never leave the select invalid.
  const pms = (meta?.payment_methods ?? []).filter((p) => !p.archived || p.id === expense?.payment_method_id);
  const defaultPm = meta?.defaults?.payment_method_id ?? null;
  const initialPm = pms.some((p) => p.id === defaultPm) ? defaultPm : null;
  let amount = $state(expense ? String(expense.amount) : '');
  let currency = $state(initialCurrency);
  let name = $state(expense?.name ?? '');
  let categoryId = $state(expense?.category_id ?? null);
  let date = $state(expense?.date ?? todayIso());
  let pmId = $state(expense ? expense.payment_method_id : initialPm);
  let notes = $state(expense?.notes ?? '');
  let tripId = $state(expense?.trip_id ?? untrack(() => preset?.trip_id) ?? null);
  let newTrip = $state('');
  let homeTrip = $state(!!expense?.home_trip);
  // Country: quick buttons come from the backend catalog; every other value lives under "Other".
  const catalog = countryCatalog(meta);
  const quickCountries = catalog.filter((c) => c.quick);
  const otherCountries = catalog.filter((c) => !c.quick);
  const quickCodes = quickCountries.map((c) => c.code);
  const guessCountry = () => {
    const guessed = homeTrip ? 'IT' : currency === 'EUR' ? 'FR' : 'CH';
    return quickCodes.includes(guessed) ? guessed : (quickCodes[0] ?? OTHER);
  };
  let country = $state(
    expense
      ? expense.country
        ? quickCodes.includes(expense.country)
          ? expense.country
          : OTHER
        : ''
      : guessCountry(),
  );
  let otherCountry = $state(expense?.country && !quickCodes.includes(expense.country) ? expense.country : '');
  let spread = $state(!!expense?.days);
  let days = $state(expense?.days ?? 2);
  let coversFrom = $state(expense?.covers_from ?? '');
  let fxOverride = $state('');
  let more = $state(!!(expense && (expense.notes || expense.days)));
  // Trip: tick it, pick or name the trip, and tick "hometown visit" if you're back home with family.
  let isTrip = $state(!!untrack(() => tripId));
  let busy = $state(false);
  let error = $state('');
  let historyOpen = $state(false);

  let touched = {
    category: editing,
    pm: editing,
    currency: editing,
    country: editing,
    countryFromShop: false,
    countryFromTrip: false,
  };
  let fx = $state(
    expense && primary === 'CHF' && secondary === 'EUR'
      ? { chf_eur: expense.fx_chf_eur, source: 'saved' }
      : null,
  );
  let suggestion = $state(null);

  // The rate is quoted as secondary per primary (the configured pair).
  function configuredRate(r) {
    const direct = Number(r?.rate);
    if (Number.isFinite(direct) && direct > 0) return direct;
    const legacy = Number(r?.chf_eur);
    if (!Number.isFinite(legacy) || legacy <= 0) return null;
    if (primary === 'CHF' && secondary === 'EUR') return legacy;
    if (primary === 'EUR' && secondary === 'CHF') return 1 / legacy;
    return null;
  }
  let fxRate = $derived(configuredRate(fx));
  const categories = (meta?.categories ?? []).filter((c) => !c.archived || c.id === expense?.category_id);
  const trips = meta?.trips ?? [];
  const names = meta?.names ?? [];

  let value = $derived(parseFloat(String(amount).replace(/['\s]/g, '').replace(',', '.')));
  let converted = $derived.by(() => {
    if (!showDual) return null;
    const rate = parseFloat(fxOverride) || fxRate;
    if (!rate || !Number.isFinite(value)) return null;
    if (currency === primary) return { other: value * rate, code: secondary, rate };
    if (currency === secondary) return { other: value / rate, code: primary, rate };
    return null;
  });

  // True when the row being edited already has a conversion pending.  In
  // single-currency mode only a foreign historical row needs a conversion;
  // in dual mode either side of the configured pair does.
  let storedUnavailable = $derived.by(() => {
    if (!editing || !expense) return false;
    const displayMissing = !!(
      expense.fx_missing ||
      expense.amount_display_unavailable ||
      expense.amount_alt_unavailable ||
      expense.amount_display === null ||
      (showDual && expense.amount_alt === null) ||
      expense.fx_unavailable === true ||
      expense.fx_unavailable?.count > 0
    );
    const canonicalMissing = expense.amount_chf === null || expense.amount_eur === null;
    if (showDual) {
      const pairRow = currency === primary || currency === secondary;
      return displayMissing || (pairRow && canonicalMissing);
    }
    return currency !== primary && (displayMissing || canonicalMissing);
  });

  // True when the configured pair genuinely cannot be priced.  A manual
  // override (or a row that is not part of the configured pair) is not an
  // unavailable state.
  let conversionUnavailable = $derived.by(() => {
    if (converted || !Number.isFinite(value)) return false;
    if (showDual) {
      if (currency !== primary && currency !== secondary) return false;
      // Keep the stored-row warning until it is saved again, even if a rate
      // has become available in the meantime.
      if (storedUnavailable && editing && currency === expense.currency && date === expense.date) return true;
      if (fx) return fx.available === false || (fx.rate === null && fx.source === 'unavailable');
      return storedUnavailable;
    }
    return storedUnavailable;
  });

  // Exchange rate preview for the chosen date, in the configured pair.
  $effect(() => {
    const d = date;
    if (!showDual || !d || !app.online) return;
    if (editing && d === expense.date && primary === 'CHF' && secondary === 'EUR') return;
    const t = setTimeout(
      () =>
        api('/fx', { params: { date: d, base: primary, quote: secondary } })
          .then((r) => (fx = r))
          .catch(() => {}),
      250,
    );
    return () => clearTimeout(t);
  });

  // Until you pick a country (or the shop gives one), it follows the currency / hometown trip.
  $effect(() => {
    const g = guessCountry();
    if (!touched.country && !touched.countryFromShop && !touched.countryFromTrip) country = g;
  });

  // "What do I usually do at this shop?"
  $effect(() => {
    const n = name.trim();
    if (!n || !app.online) return;
    const known = names.some((x) => x.toLowerCase() === n.toLowerCase());
    if (!known) return;
    const t = setTimeout(async () => {
      try {
        const s = await api('/suggest', { params: { name: n } });
        if (!s.found) return;
        suggestion = s;
        if (!touched.category && s.category_id) categoryId = s.category_id;
        if (!touched.pm && s.payment_method_id) pmId = s.payment_method_id;
        if (!single && !touched.currency && s.currency && enabled.includes(s.currency)) currency = s.currency;
        if (!touched.country && !touched.countryFromTrip && s.country) {
          touched.countryFromShop = true;
          setCountry(s.country);
        }
      } catch {
        /* offline */
      }
    }, 200);
    return () => clearTimeout(t);
  });

  // On a trip (e.g. a holiday in Italy that isn't a hometown visit) the trip's country wins over the shop's.
  // The backend normalises trip countries to codes; countryCode also handles legacy names via meta aliases.
  function setCountry(code) {
    if (!code) {
      country = '';
      otherCountry = '';
    } else if (quickCodes.includes(code)) {
      country = code;
    } else {
      country = OTHER;
      otherCountry = code;
    }
  }
  $effect(() => {
    const id = tripId;
    if (editing || touched.country) return;
    const t = id && id !== 'new' ? trips.find((x) => x.id === Number(id)) : null;
    const code = t ? countryCode(meta, t.country) || t.last_country : null;
    if (code) {
      touched.countryFromTrip = true;
      setCountry(code);
    } else if (touched.countryFromTrip) {
      touched.countryFromTrip = false;
      country = guessCountry();
    }
  });

  // Picking an existing trip takes its hometown flag; unticking "Trip" clears both.
  $effect(() => {
    const id = tripId;
    untrack(() => {
      const t = id && id !== 'new' ? trips.find((x) => x.id === Number(id)) : null;
      if (t && !(editing && Number(id) === expense?.trip_id)) homeTrip = !!t.hometown;
    });
  });
  function toggleTrip() {
    if (isTrip) {
      if (!tripId) tripId = 'new';
    } else {
      tripId = null;
      homeTrip = false;
    }
  }

  function pickCategory(id) {
    categoryId = id;
    touched.category = true;
  }

  async function submit(e) {
    e.preventDefault();
    error = '';
    if (!name.trim()) return (error = 'Add a name (shop or description).');
    if (!Number.isFinite(value) || value === 0) return (error = 'Enter an amount.');
    if (!categoryId) return (error = 'Pick a category.');
    if (isTrip && tripId === 'new' && !newTrip.trim()) return (error = 'Give the trip a name (e.g. Capital 05/2027).');
    const body = {
      name: name.trim(),
      amount: value,
      currency,
      date,
      category_id: categoryId,
      payment_method_id: pmId || null,
      notes: notes.trim() || null,
      trip_id: isTrip && tripId && tripId !== 'new' ? Number(tripId) : null,
      new_trip: isTrip && tripId === 'new' && newTrip.trim() ? newTrip.trim() : null,
      home_trip: isTrip ? homeTrip : false,
      country: country === OTHER ? otherCountry.trim() || null : country || null,
      days: spread ? Math.max(1, Number(days) || 1) : null,
      covers_from: spread && coversFrom ? coversFrom : null,
      fx_chf_eur: parseFloat(fxOverride) || null,
    };
    busy = true;
    try {
      if (editing) {
        const saved = await api(`/expenses/${expense.id}`, { method: 'PUT', body });
        changed();
        onsaved?.(saved, { queued: false });
        warnIfFxUnavailable(saved);
      } else {
        const { saved, queued } = await createExpense(body);
        onsaved?.(saved ?? body, { queued });
        warnIfFxUnavailable(saved);
      }
    } catch (err) {
      error = err.message;
    } finally {
      busy = false;
    }
  }

  function warnIfFxUnavailable(saved) {
    if (!saved?.fx_unavailable) return;
    toast(
      `Saved ${saved.name || 'expense'}: exchange rate unavailable, conversion pending`,
      'warn',
    );
  }

  async function remove() {
    if (!confirm(`Delete "${expense.name}" (${fmt(expense.amount)} ${expense.currency})?`)) return;
    busy = true;
    try {
      await api(`/expenses/${expense.id}`, { method: 'DELETE' });
      notifyDeleted(`Deleted “${expense.name}”`, [expense.id]);
      ondeleted?.();
    } catch (err) {
      error = err.message;
    } finally {
      busy = false;
    }
  }
</script>

<form class="stack" onsubmit={submit} autocomplete="off">
  <div class="amount-row">
    <input class="amount" type="text" inputmode="decimal" placeholder="0.00" bind:value={amount} aria-label="Amount" />
    {#if single}
      <span class="badge" aria-label={`Currency: ${currency}`}>{currency}</span>
    {:else}
      <div class="seg" role="group" aria-label="Currency">
        {#each currencyOptions as code (code)}
          <button
            type="button"
            class:on={currency === code}
            aria-pressed={currency === code}
            title={`Amount in ${code}`}
            onclick={() => ((currency = code), (touched.currency = true))}
          >
            {code}
          </button>
        {/each}
      </div>
    {/if}
  </div>
  {#if converted}
    <div class="small muted conv">
      ≈ {fmt(converted.other)}
      {converted.code} · rate {converted.rate.toFixed(4)}{fx?.source === 'nearest' || fx?.source === 'default'
        ? ' (estimated)'
        : ''}
    </div>
  {:else if conversionUnavailable}
    <div class="small conv">
      <FxUnavailable variant="badge" label="Exchange rate unavailable" />
      <span class="muted">Conversion is pending; you can still save the original amount.</span>
    </div>
  {/if}

  <label class="field">
    <span>Shop / description</span>
    <input type="text" bind:value={name} list="shop-names" placeholder="e.g. Alpine Market" autocapitalize="words" />
    <datalist id="shop-names">
      {#each names as n}<option value={n}></option>{/each}
    </datalist>
    {#if suggestion && suggestion.count > 1}
      <span class="small muted">
        Used {suggestion.count}× · last time {fmt(suggestion.last_amount)} ·
        <a href={`#/shop?name=${encodeURIComponent(name.trim())}`}>shop history</a>
      </span>
    {/if}
  </label>

  <div class="field">
    <span class="small muted" style="font-weight:500">Category</span>
    <div class="chips">
      {#each categories as c (c.id)}
        <button
          type="button"
          class="chip"
          class:on={categoryId === c.id}
          style="--c:{c.color}"
          onclick={() => pickCategory(c.id)}
        >
          <span class="dot"></span>{c.name}
        </button>
      {/each}
    </div>
  </div>

  <div class="field">
    <span class="small muted" style="font-weight:500">Country</span>
    <div class="row wrap" style="gap:8px">
      <div class="seg">
        {#each quickCountries as c (c.code)}
          <button
            type="button"
            class:on={country === c.code}
            title={c.name}
            onclick={() => ((country = c.code), (touched.country = true))}
          >
            {c.code}
          </button>
        {/each}
        <button
          type="button"
          class:on={country === OTHER}
          onclick={() => ((country = OTHER), (touched.country = true))}
        >
          Other
        </button>
      </div>
    </div>
    {#if country === OTHER}
      <div class="other-panel">
        {#if otherCountries.length}
          <div class="chips">
            {#each otherCountries as c (c.code)}
              <button
                type="button"
                class="chip"
                class:on={otherCountry.trim().toUpperCase() === c.code}
                onclick={() => ((otherCountry = c.code), (touched.country = true))}
              >
                <span>{c.code}</span>
                <span>{c.name}</span>
              </button>
            {/each}
          </div>
        {/if}
        <input
          type="text"
          bind:value={otherCountry}
          placeholder="e.g. DK, GR, online"
          style="max-width:220px;min-height:34px"
          maxlength="40"
          aria-label="Other country"
        />
      </div>
    {/if}
  </div>

  <div class="trip-box">
    <label class="check"><input type="checkbox" bind:checked={isTrip} onchange={toggleTrip} /> Trip</label>
    {#if isTrip}
      <div class="grid cols-2 two" style="margin-top:8px">
        <label class="field">
          <span>Which trip</span>
          <select bind:value={tripId}>
            <option value="new">New trip…</option>
            {#each trips as t (t.id)}<option value={t.id}>{t.name}{t.hometown ? ' · hometown' : ''}</option>{/each}
          </select>
        </label>
        {#if tripId === 'new'}
          <label class="field">
            <span>Trip name</span><input type="text" bind:value={newTrip} placeholder="e.g. Capital 05/2027" />
          </label>
        {/if}
      </div>
      <label class="check" style="margin-top:8px" title="Back home with family: holiday or teleworking from there">
        <input type="checkbox" bind:checked={homeTrip} /> Hometown visit
        <span class="small muted">(back home with family)</span>
      </label>
      <div class="small muted" style="margin-top:6px">
        {homeTrip
          ? 'Hometown visit: the category you pick is used everywhere, like at home.'
          : 'Pick what it is (Hotel, Transportation, Food…): the trip keeps that detail, and in the charts it counts as Travel.'}
      </div>
    {/if}
  </div>

  <div class="grid cols-2 two">
    <label class="field"><span>Date</span><input type="date" bind:value={date} required /></label>
    <label class="field">
      <span>Paid with</span>
      <select bind:value={pmId} onchange={() => (touched.pm = true)}>
        <option value={null}>—</option>
        {#each pms as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
      </select>
    </label>
  </div>

  {#if !more}
    <button type="button" class="btn ghost small more" onclick={() => (more = true)}>
      + Notes, spread over days{showDual ? ', exchange rate' : ''}…
    </button>
  {:else}
    <label class="field"><span>Notes</span><textarea bind:value={notes} rows="2"></textarea></label>
    <label class="check"><input type="checkbox" bind:checked={spread} /> Spread the cost over several days</label>
    {#if spread}
      <div class="grid cols-2 two">
        <label class="field">
          <span>Number of days</span><input type="number" min="1" max="3660" bind:value={days} />
        </label>
        <label class="field">
          <span>First day covered</span><input type="date" bind:value={coversFrom} placeholder={date} />
        </label>
      </div>
      <div class="small muted">
        E.g. a flight paid in March for a trip on 11–13 September: 3 days from 11 Sep. Empty first day = payment date.
      </div>
    {/if}
    {#if showDual}
      <label class="field">
        <span>Exchange rate override ({secondary} per {primary}, optional)</span>
        <input
          type="text"
          inputmode="decimal"
          bind:value={fxOverride}
          placeholder={fxRate ? fxRate.toFixed(4) : ''}
        />
      </label>
    {/if}
  {/if}

  {#if error}<div class="banner">{error}</div>{/if}

  {#if editing}
    <details class="history-box" bind:open={historyOpen}>
      <summary>History <span class="muted small">(old → new)</span></summary>
      {#if historyOpen}<ExpenseHistory id={expense.id} />{/if}
    </details>
  {/if}

  <div class="row actions">
    {#if editing}
      <button type="button" class="btn danger" onclick={remove} disabled={busy}>Delete</button>
    {/if}
    <span class="spacer"></span>
    {#if oncancel}<button type="button" class="btn" onclick={() => oncancel()}>Cancel</button>{/if}
    <button class="btn primary" type="submit" disabled={busy}>{editing ? 'Save changes' : 'Add expense'}</button>
  </div>
</form>

<style>
  .amount-row {
    display: flex;
    gap: 10px;
    align-items: center;
  }
  .amount {
    font-size: 30px;
    font-weight: 700;
    padding: 10px 12px;
    min-height: 58px;
    font-variant-numeric: tabular-nums;
  }
  .conv {
    margin-top: -6px;
    padding-left: 4px;
  }
  .more {
    align-self: flex-start;
    padding-left: 0;
    color: var(--accent);
  }
  .two {
    gap: 12px;
  }
  .other-panel {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 8px;
  }
  .trip-box {
    padding: 10px 12px;
    border: 1px dashed var(--border);
    border-radius: var(--radius-sm);
  }
  .history-box {
    border-top: 1px solid var(--border);
    padding-top: 12px;
  }
  .history-box summary {
    cursor: pointer;
    font-weight: 600;
    min-height: 32px;
  }
  .actions {
    margin-top: 4px;
  }
  :global(.mobile) .actions .btn.primary {
    flex: 1;
    padding: 13px;
    font-size: 16px;
  }
  :global(.mobile) .two {
    grid-template-columns: 1fr 1fr !important;
  }
</style>
