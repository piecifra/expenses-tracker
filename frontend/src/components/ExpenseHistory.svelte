<script>
  import { api } from '../lib/api.js';

  let { id } = $props();
  let items = $state.raw([]);
  let loaded = $state(false);
  let error = $state('');

  const LABELS = {
    id: 'ID',
    name: 'Shop / description',
    amount: 'Amount',
    currency: 'Currency',
    date: 'Date',
    fx_chf_eur: 'CHF → EUR rate',
    amount_chf: 'Amount (CHF)',
    amount_eur: 'Amount (EUR)',
    category_id: 'Category ID',
    notes: 'Notes',
    days: 'Spread days',
    covers_from: 'Covers from',
    trip_id: 'Trip ID',
    payment_method_id: 'Payment method ID',
    home_trip: 'Hometown visit',
    country: 'Country',
    client_id: 'Offline client ID',
    created_at: 'Created at',
    updated_at: 'Updated at',
    deleted_at: 'Deleted at',
  };
  const ORDER = Object.keys(LABELS);

  $effect(() => {
    const expenseId = id;
    let live = true;
    loaded = false;
    error = '';
    api(`/expenses/${expenseId}/history`)
      .then((r) => {
        if (!live) return;
        items = r.items;
        loaded = true;
      })
      .catch((e) => {
        if (!live) return;
        error = e.message;
        loaded = true;
      });
    return () => (live = false);
  });

  function title(entry) {
    if (entry.action === 'create') return 'Created';
    if (entry.action === 'update') return 'Updated';
    if (entry.action === 'restore') return 'Restored from Recently deleted';
    if (entry.action === 'delete') {
      return entry.new === null ? 'Permanently deleted' : 'Moved to Recently deleted';
    }
    return entry.action;
  }

  function same(a, b) {
    return JSON.stringify(a) === JSON.stringify(b);
  }

  function changes(entry) {
    const old = entry.old || {};
    const cur = entry.new || {};
    let keys = [...new Set([...Object.keys(old), ...Object.keys(cur)])];
    if (entry.action === 'create') keys = keys.filter((k) => cur[k] !== null && cur[k] !== '');
    else if (entry.action === 'delete' && entry.new === null) {
      keys = keys.filter((k) => old[k] !== null && old[k] !== '');
    } else keys = keys.filter((k) => !same(old[k], cur[k]));
    keys.sort((a, b) => {
      const ai = ORDER.indexOf(a);
      const bi = ORDER.indexOf(b);
      return (ai < 0 ? 999 : ai) - (bi < 0 ? 999 : bi) || a.localeCompare(b);
    });
    return keys.map((key) => ({ key, old: old[key], new: cur[key] }));
  }

  function value(v) {
    if (v === null || v === undefined || v === '') return '—';
    if (v === true) return 'Yes';
    if (v === false) return 'No';
    if (typeof v === 'object') return JSON.stringify(v);
    return String(v);
  }

  function when(iso) {
    if (!iso) return '';
    const d = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
  }
</script>

<section class="history" aria-label="Expense history">
  {#if !loaded}
    <div class="muted small">Loading history…</div>
  {:else if error}
    <div class="banner">{error}</div>
  {:else if !items.length}
    <div class="muted small">No history recorded for this expense yet.</div>
  {:else}
    <ol class="timeline">
      {#each items as entry (entry.id)}
        <li>
          <div class="entry-head">
            <b>{title(entry)}</b>
            <time class="muted small" datetime={entry.created_at}>{when(entry.created_at)}</time>
          </div>
          {#if changes(entry).length}
            <dl class="changes">
              {#each changes(entry) as change (change.key)}
                <div class="change">
                  <dt>{LABELS[change.key] ?? change.key}</dt>
                  <dd>
                    {#if entry.action === 'create'}
                      <span>{value(change.new)}</span>
                    {:else}
                      <span class="old">{value(change.old)}</span>
                      <span aria-hidden="true"> → </span>
                      <span class="new">{value(change.new)}</span>
                    {/if}
                  </dd>
                </div>
              {/each}
            </dl>
          {/if}
        </li>
      {/each}
    </ol>
  {/if}
</section>

<style>
  .history {
    margin-top: 10px;
  }
  .timeline {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .timeline > li {
    border-left: 2px solid var(--border);
    padding-left: 12px;
  }
  .entry-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .changes {
    margin: 7px 0 0;
    display: grid;
    grid-template-columns: minmax(130px, auto) 1fr;
    gap: 3px 14px;
    font-size: 13px;
  }
  .change {
    display: contents;
  }
  dt {
    color: var(--muted);
  }
  dd {
    margin: 0;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .old {
    color: var(--muted);
    text-decoration: line-through;
    text-decoration-thickness: 1px;
  }
  .new {
    font-weight: 600;
  }
  @media (max-width: 560px) {
    .changes {
      grid-template-columns: 1fr;
      gap: 0;
    }
    .change {
      display: block;
      margin-bottom: 5px;
    }
  }
</style>
