<script>
  import Icon from './Icon.svelte';
  import { monthLabel, addMonths } from '../lib/format.js';
  let { month = $bindable(), max = null } = $props();
</script>

<div class="row picker">
  <button class="icon-btn" onclick={() => (month = addMonths(month, -1))} aria-label="Previous month">
    <Icon name="left" />
  </button>
  <strong class="label">{monthLabel(month)}</strong>
  <button
    class="icon-btn"
    onclick={() => (month = addMonths(month, 1))}
    disabled={max && month >= max}
    aria-label="Next month"
  >
    <Icon name="right" />
  </button>
</div>

<style>
  .picker {
    gap: 2px;
  }
  .label {
    min-width: 132px;
    text-align: center;
    font-size: 16px;
  }
  button:disabled {
    opacity: 0.3;
  }
</style>
