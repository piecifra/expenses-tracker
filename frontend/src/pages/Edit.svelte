<script>
  import { api } from '../lib/api.js';
  import { toast } from '../lib/state.svelte.js';
  import { back } from '../lib/router.svelte.js';
  import ExpenseForm from '../components/ExpenseForm.svelte';

  let { id } = $props();
  let expense = $state.raw(null);
  let error = $state('');

  $effect(() => {
    api(`/expenses/${id}`)
      .then((e) => (expense = e))
      .catch((e) => (error = e.message));
  });
</script>

<div class="wrap">
  <div class="page-head"><h1>Edit expense</h1></div>
  {#if error}<div class="banner">{error}</div>{/if}
  {#if expense}
    <div class="card">
      {#key expense.id}
        <ExpenseForm
          {expense}
          onsaved={() => {
            toast('Saved');
            back();
          }}
          ondeleted={() => back()}
          oncancel={() => back()}
        />
      {/key}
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
