<script>
  import { app, setBasis } from '../lib/state.svelte.js';
</script>

<div class="seg" role="group" aria-label="How to count costs">
  <button
    class:on={app.basis === 'spread'}
    onclick={() => setBasis('spread')}
    title="Costs with Days / Covers from are spread over the days they cover (cost of living)"
  >
    Spread
  </button>
  <button
    class:on={app.basis === 'paid'}
    onclick={() => setBasis('paid')}
    title="Every expense counts on the day you paid it (matches your statements)"
  >
    Paid
  </button>
</div>
