<script>
  // Shared unavailable-rate UI: a per-row badge or a response-level banner
  // with the Retry path.  Converted values themselves are rendered as `–` by
  // fmt()/money(); this component only explains the missing conversion.
  import { fxCount, fxMessage, fxRetryFeedback, retryFx } from '../lib/fx.js';
  import { toast } from '../lib/state.svelte.js';

  let {
    info = null,
    count = undefined,
    variant = 'banner',
    label = 'Rate unavailable',
    message = '',
    title = 'Exchange rate unavailable — the original amount is kept and conversion is pending',
    showRetry = true,
    onretry = null,
  } = $props();

  let busy = $state(false);
  let feedback = $state('');
  let n = $derived(count !== undefined ? Number(count) || 0 : fxCount(info));
  let text = $derived(message || fxMessage(n));

  async function retry() {
    if (busy) return;
    busy = true;
    feedback = '';
    try {
      const result = await retryFx();
      feedback = fxRetryFeedback(result);
      const still = result?.still_unavailable?.length ?? 0;
      toast(feedback, still ? 'warn' : 'ok');
      await onretry?.(result);
    } catch (e) {
      feedback = e?.message || 'Retry failed';
      toast(feedback, 'err');
    } finally {
      busy = false;
    }
  }
</script>

{#if variant === 'badge'}
  <span class="badge warn fx-badge" {title}>{label}</span>
{:else if n > 0}
  <div class="banner fx-banner" role="status" aria-live="polite">
    <span class="fx-text">{text}. Totals and charts are incomplete.</span>
    {#if feedback}<span class="small fx-feedback">{feedback}</span>{/if}
    <span class="spacer"></span>
    {#if showRetry}
      <button type="button" class="btn small fx-retry" onclick={retry} disabled={busy}>
        {busy ? 'Retrying…' : 'Retry'}
      </button>
    {/if}
  </div>
{/if}

<style>
  .fx-badge {
    white-space: nowrap;
  }
  .fx-banner {
    flex-wrap: wrap;
  }
  .fx-text {
    min-width: 0;
  }
  .fx-feedback {
    color: var(--muted);
  }
  .fx-retry {
    flex: none;
  }
</style>