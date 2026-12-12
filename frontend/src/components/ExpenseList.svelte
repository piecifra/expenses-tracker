<script>
  import { fmt, dayLabel, initials } from '../lib/format.js';
  import { app, inCcy, inCcyUnavailable, isSingle } from '../lib/state.svelte.js';
  import Icon from './Icon.svelte';
  import FxUnavailable from './FxUnavailable.svelte';

  let { items = [], onpick, grouped = true } = $props();
  let today = $derived(app.meta?.today);
  // Grouped trip rows can have a partial converted value and still be
  // incomplete because some children had no rate.
  const rowIncomplete = (e) => inCcyUnavailable(e) || e?.incomplete === true;

  let groups = $derived.by(() => {
    if (!grouped) return [{ day: null, items, total: null, unavailable: 0, incomplete: false }];
    const out = [];
    for (const e of items) {
      let g = out[out.length - 1];
      if (!g || g.day !== e.date)
        out.push((g = { day: e.date, items: [], total: null, unavailable: 0, incomplete: false }));
      g.items.push(e);
      const value = inCcy(e);
      if (inCcyUnavailable(e) || value === null || value === undefined) g.unavailable++;
      else g.total = (g.total ?? 0) + value;
      if (e?.incomplete) g.incomplete = true;
    }
    return out;
  });
</script>

{#each groups as g (g.day)}
  <div class="day-group">
    {#if g.day}
      <div class="day-head">
        <span>{dayLabel(g.day, today)}</span>
        <span class="num">
          {fmt(g.total)} {app.ccy}
          {#if g.unavailable || g.incomplete}
            {@const missing = g.unavailable + (g.incomplete ? 1 : 0)}
            <FxUnavailable
              variant="badge"
              label="incomplete"
              title={`${missing} amount${missing === 1 ? '' : 's'} not converted — exchange rate unavailable`}
            />
          {/if}
        </span>
      </div>
    {/if}
    <div class="list">
      {#each g.items as e (e.id)}
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
        <div class="item" onclick={() => onpick?.(e)}>
          <div class="ico" style="--c:{e.category_color}">
            {#if e.kind === 'trip'}<Icon name="plane" size={18} />{:else}{initials(e.name)}{/if}
          </div>
          <div class="main-txt">
            <div class="title">{e.name}</div>
            <div class="meta">
              {e.kind === 'trip'
                ? `Trip · ${e.count} expense${e.count === 1 ? '' : 's'}`
                : [e.category, e.payment_method, e.trip].filter(Boolean).join(' · ')}
              {#if e.days}<span class="badge accent" title="Spread over {e.days} days">{e.days}d</span>{/if}
            </div>
          </div>
          <div class="amt">
            {#if e.kind === 'trip'}
              {#if rowIncomplete(e)}
                {fmt(e.amount)} {e.currency}
                <small>{fmt(inCcy(e))} {app.ccy}</small>
                <FxUnavailable variant="badge" />
              {:else}
                {fmt(inCcy(e))} {app.ccy}
              {/if}
            {:else if isSingle()}
              {fmt(inCcy(e))}
              {app.ccy}
              {#if e.currency !== app.ccy || rowIncomplete(e)}
                <small>{fmt(e.amount)} {e.currency}</small>
              {/if}
              {#if rowIncomplete(e)}<FxUnavailable variant="badge" />{/if}
            {:else}
              {fmt(e.amount)}
              {e.currency}
              {#if e.currency !== app.ccy || rowIncomplete(e)}
                <small>{fmt(inCcy(e))} {app.ccy}</small>
              {/if}
              {#if rowIncomplete(e)}<FxUnavailable variant="badge" />{/if}
            {/if}
          </div>
        </div>
      {/each}
    </div>
  </div>
{:else}
  <div class="empty">
    <Icon name="list" size={28} />
    <div>No expenses</div>
  </div>
{/each}
