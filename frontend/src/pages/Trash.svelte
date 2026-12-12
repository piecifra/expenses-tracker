<script>
  import { api } from '../lib/api.js';
  import { changed, loadMeta, toast } from '../lib/state.svelte.js';
  import { dateLabel, fmt } from '../lib/format.js';
  import ExpenseHistory from '../components/ExpenseHistory.svelte';

  let items = $state.raw([]);
  let loading = $state(true);
  let busy = $state(null);
  let historyFor = $state(null);

  async function load() {
    loading = true;
    try {
      const r = await api('/expenses/trash');
      items = r.items;
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    load();
  });

  function when(iso) {
    if (!iso) return '';
    const d = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
  }

  function toggleHistory(id) {
    historyFor = historyFor === id ? null : id;
  }

  async function restore(expense) {
    busy = expense.id;
    try {
      await api(`/expenses/${expense.id}/restore`, { method: 'POST' });
      toast(`Restored “${expense.name}”`);
      if (historyFor === expense.id) historyFor = null;
      changed();
      await loadMeta().catch(() => {});
      await load();
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      busy = null;
    }
  }

  async function removeForever(expense) {
    const ok = confirm(`Permanently delete “${expense.name}”? This cannot be undone. The audit history is kept.`);
    if (!ok) return;
    busy = expense.id;
    try {
      await api(`/expenses/${expense.id}/permanent`, { method: 'DELETE' });
      toast(`Permanently deleted “${expense.name}”`);
      if (historyFor === expense.id) historyFor = null;
      changed();
      await loadMeta().catch(() => {});
      await load();
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      busy = null;
    }
  }

  async function emptyTrash() {
    const ok = confirm(
      `Permanently delete all ${items.length} expense${items.length === 1 ? '' : 's'} in Recently deleted? ` +
        'This cannot be undone. Audit history is kept.',
    );
    if (!ok) return;
    busy = 'all';
    try {
      const r = await api('/expenses/trash/empty', { method: 'POST' });
      toast(`Permanently deleted ${r.deleted} expense${r.deleted === 1 ? '' : 's'}`);
      historyFor = null;
      changed();
      await loadMeta().catch(() => {});
      await load();
    } catch (e) {
      toast(e.message, 'err');
    } finally {
      busy = null;
    }
  }
</script>

<div class="page-head">
  <h1>Recently deleted</h1>
  <span class="spacer"></span>
  <a class="btn" href="#/expenses">Back to expenses</a>
  {#if items.length}
    <button class="btn danger" onclick={emptyTrash} disabled={busy !== null}>Empty trash</button>
  {/if}
</div>

<p class="muted intro">
  Deleted expenses stay here until you remove them forever. They are excluded from totals, reports, search and exports.
</p>

{#if loading}
  <div class="empty">Loading…</div>
{:else if !items.length}
  <div class="empty">No recently deleted expenses.</div>
{:else}
  <div class="table-wrap">
    <table class="t">
      <thead>
        <tr>
          <th>Expense</th>
          <th>Date</th>
          <th>Deleted</th>
          <th class="right">Amount</th>
          <th>Actions</th>
        </tr>
      </thead>
      <tbody>
        {#each items as e (e.id)}
          <tr>
            <td class="clip">
              <b>{e.name}</b>
              {#if e.category}<span class="badge">{e.category}</span>{/if}
              {#if e.client_id}<span class="badge" title="Offline client ID preserved">offline</span>{/if}
            </td>
            <td class="num">{dateLabel(e.date)}</td>
            <td class="num">{when(e.deleted_at)}</td>
            <td class="num right">{fmt(e.amount)} <span class="muted small">{e.currency}</span></td>
            <td>
              <div class="actions">
                <button
                  class="btn small"
                  onclick={() => restore(e)}
                  disabled={busy !== null}
                  aria-label={`Restore ${e.name}`}
                >
                  Restore
                </button>
                <button class="btn ghost small" onclick={() => toggleHistory(e.id)} aria-expanded={historyFor === e.id}>
                  History
                </button>
                <button
                  class="btn danger small"
                  onclick={() => removeForever(e)}
                  disabled={busy !== null}
                  aria-label={`Delete forever: ${e.name}`}
                >
                  Delete forever
                </button>
              </div>
            </td>
          </tr>
          {#if historyFor === e.id}
            <tr class="history-row">
              <td colspan="5" id={`history-${e.id}`}>
                <ExpenseHistory id={e.id} />
              </td>
            </tr>
          {/if}
        {/each}
      </tbody>
    </table>
  </div>
{/if}

<style>
  .intro {
    margin: -6px 0 16px;
    max-width: 720px;
  }
  .actions {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    min-width: 265px;
  }
  .history-row td {
    background: var(--surface-2);
    padding: 14px 18px;
  }
  :global(.mobile) .actions {
    min-width: 210px;
  }
</style>
