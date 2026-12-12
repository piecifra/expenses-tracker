<script>
  import { app, toast, loadMeta } from '../lib/state.svelte.js';
  import { fmt } from '../lib/format.js';
  import { go } from '../lib/router.svelte.js';
  import ExpenseForm from '../components/ExpenseForm.svelte';

  let key = $state(0);
  let preset = $state(null); // the trip of the last entry, kept for the next one (on holiday you add many in a row)
  let added = $state([]);

  async function saved(e, { queued }) {
    toast(
      queued
        ? `Saved offline: ${e.name} will sync when you are back online`
        : `Added ${e.name} · ${fmt(e.amount)} ${e.currency}`,
    );
    added = [{ ...e, queued }, ...added].slice(0, 6);
    // A trip created from the form isn't in the list yet: reload it before the next entry.
    if (e.trip_id && !app.meta?.trips.some((t) => t.id === e.trip_id)) await loadMeta().catch(() => {});
    preset = e.trip_id ? { trip_id: e.trip_id } : null;
    key++; // fresh form for the next one
  }
</script>

<div class="wrap">
  {#if !app.isMobile}<div class="page-head"><h1>Add expense</h1></div>{/if}
  <div class="card">
    {#key key}
      {#if preset?.trip_id}
        <div class="row small" style="margin-bottom:8px">
          <span class="badge accent">
            Still on {app.meta?.trips.find((t) => t.id === preset.trip_id)?.name ?? 'the same trip'}
          </span>
          <button class="btn ghost small" onclick={() => ((preset = null), key++)}>Not any more</button>
        </div>
      {/if}
      <ExpenseForm {preset} onsaved={saved} oncancel={app.isMobile ? null : () => go('/')} />
    {/key}
  </div>
  {#if added.length}
    <div class="card" style="margin-top:14px">
      <h3 style="margin-bottom:8px">Just added</h3>
      <table class="t">
        <tbody>
          {#each added as e}
            <tr>
              <td>
                {e.name}{#if e.queued && app.pending}&nbsp;<span class="badge warn">waiting to sync</span>{/if}
              </td>
              <td class="num right">{fmt(e.amount)} {e.currency}</td>
              <td class="right">
                {#if e.id}<a href={`#/expense/${e.id}`}>Edit</a>{/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</div>

<style>
  .wrap {
    max-width: 640px;
  }
  :global(.mobile) .wrap {
    max-width: none;
  }
</style>
