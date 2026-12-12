<script>
  import { api } from '../lib/api.js';
  let { onlogin } = $props();
  let password = $state('');
  let error = $state('');
  let busy = $state(false);

  async function submit(e) {
    e.preventDefault();
    busy = true;
    error = '';
    try {
      await api('/auth/login', { method: 'POST', body: { password } });
      onlogin?.();
    } catch (err) {
      error = err.message;
    } finally {
      busy = false;
    }
  }
</script>

<div class="wrap">
  <form class="card stack" onsubmit={submit}>
    <div class="row">
      <img src="/icons/icon-192.png" alt="" width="40" height="40" style="border-radius:10px" />
      <h1>Expenses</h1>
    </div>
    <label class="field">
      <span>Password</span>
      <!-- svelte-ignore a11y_autofocus -->
      <input type="password" bind:value={password} autocomplete="current-password" autofocus />
    </label>
    {#if error}<div class="banner">{error}</div>{/if}
    <button class="btn primary block" disabled={busy || !password}>Log in</button>
  </form>
</div>

<style>
  .wrap {
    min-height: 100vh;
    display: grid;
    place-items: center;
    padding: 20px;
  }
  form {
    width: min(360px, 100%);
    padding: 24px;
  }
</style>
