<script>
  import { untrack } from 'svelte';
  import { api, splitList } from './api.js';

  let { settings, act } = $props();

  let token = $state('');
  let tokenMsg = $state('');
  // The form starts from the settings at the moment the panel opens (not live-updating).
  const initial = untrack(() => ({ ...settings }));
  let quants = $state(initial.default_quants.join(', '));
  let speed = $state(initial.speed_limit_mbs);
  let publishers = $state(initial.quant_publishers.join(', '));
  let saved = $state(false);

  async function saveToken() {
    await act(() => api.settings({ hf_token: token }));
    token = '';
    tokenMsg = (await api.checkToken()).detail;
  }
  async function clearToken() {
    if (!confirm('Remove the Hugging Face token?')) return;
    await act(() => api.settings({ hf_token: '' }));
    tokenMsg = '';
  }
  async function checkToken() {
    tokenMsg = 'checking…';
    tokenMsg = (await api.checkToken()).detail;
  }
  async function save() {
    await act(() => api.settings({
      default_quants: splitList(quants),
      speed_limit_mbs: Math.max(0, Number(speed) || 0),
      quant_publishers: splitList(publishers),
    }));
    saved = true;
    setTimeout(() => (saved = false), 1500);
  }
</script>

<section class="card settings">
  <h2>Settings</h2>

  <div class="field">
    <div>Hugging Face token <span class="pill {settings.token_set ? 'done' : ''}">{settings.token_set ? 'set' : 'not set'}</span></div>
    <div class="muted small">A read token. Needed for gated models; also raises the Hub's rate limits. Stored on the server and never shown again.</div>
    <div class="row">
      <input class="grow" type="password" autocomplete="off" bind:value={token} placeholder={settings.token_set ? 'Replace token…' : 'hf_…'} />
      <button class="primary small" disabled={!token.trim()} onclick={saveToken}>Save token</button>
      {#if settings.token_set}
        <button class="small" onclick={checkToken}>Check</button>
        <button class="small danger" onclick={clearToken}>Remove</button>
      {/if}
    </div>
    {#if tokenMsg}<div class="small muted">{tokenMsg}</div>{/if}
  </div>

  <label class="field">
    <div>Default quants</div>
    <div class="muted small">Fetched for every model unless overridden. GGUF types (Q8_0, Q4_K_M, UD-Q4_K_XL…) come from a GGUF repo; other names (FP8, AWQ…) mean a whole repo ending in -NAME, e.g. Qwen/Qwen4-35B-A3B-FP8.</div>
    <input type="text" bind:value={quants} placeholder="Q8_0" />
  </label>

  <label class="field">
    <div>Download speed limit (MB/s)</div>
    <div class="muted small">0 = unlimited. Applies immediately, even mid-file. 12.5 MB/s ≈ 100 Mbit/s.</div>
    <input type="number" min="0" step="0.5" bind:value={speed} style="max-width: 140px" />
  </label>

  <label class="field">
    <div>Trusted quant publishers</div>
    <div class="muted small">Hugging Face orgs to take quants from, in order of preference. The model's own org is always tried first.</div>
    <input type="text" bind:value={publishers} />
  </label>

  <div class="row"><button class="primary" onclick={save}>{saved ? 'Saved' : 'Save settings'}</button></div>
</section>

<style>
  .settings { padding: 14px 16px; display: grid; gap: 14px; }
  h2 { font-size: 15px; margin: 0; }
  .field { display: grid; gap: 5px; }
  .small { font-size: 12.5px; }
</style>
