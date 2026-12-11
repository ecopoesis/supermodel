<script>
  import { onMount } from 'svelte';
  import { api, bytes, duration } from './lib/api.js';
  import ModelCard from './lib/ModelCard.svelte';
  import Settings from './lib/Settings.svelte';

  let s = $state(null);
  let error = $state('');
  let adding = $state('');
  let busy = $state(false);
  let showSettings = $state(false);
  let theme = $state(document.documentElement.dataset.theme || 'system');

  async function refresh() {
    try { s = await api.state(); error = ''; }
    catch (e) { error = `Can't reach Supermodel: ${e.message}`; }
  }

  async function act(fn) {
    try { await fn(); error = ''; } catch (e) { error = e.message; }
    await refresh();
  }

  async function add(e) {
    e.preventDefault();
    if (!adding.trim()) return;
    busy = true;
    await act(async () => { await api.add(adding); adding = ''; });
    busy = false;
  }

  function setTheme(t) {
    theme = t;
    try {
      if (t === 'system') { delete document.documentElement.dataset.theme; localStorage.removeItem('supermodel-theme'); }
      else { document.documentElement.dataset.theme = t; localStorage.setItem('supermodel-theme', t); }
    } catch {}
  }

  onMount(() => {
    refresh();
    const id = setInterval(refresh, 2000);
    return () => clearInterval(id);
  });

  let active = $derived(s?.active);
  let activeModel = $derived(active && s?.models.find((m) => m.repo === active.repo));
  let activeArtifact = $derived(activeModel?.artifacts.find((a) => a.name === active.artifact));
  let eta = $derived(activeArtifact && active?.speed > 0 ? (activeArtifact.bytes - activeArtifact.done_bytes) / active.speed : 0);
  let archived = $derived(s ? s.models.flatMap((m) => m.artifacts).filter((a) => a.status === 'done').reduce((t, a) => t + a.bytes, 0) : 0);
</script>

<header>
  <div class="brand">
    <span class="logo">S</span>
    <div>
      <h1>Supermodel</h1>
      <div class="muted small">Hugging Face model archive</div>
    </div>
  </div>
  <div class="row">
    <div class="theme" role="group" aria-label="Theme">
      {#each ['system', 'light', 'dark'] as t}
        <button class:on={theme === t} class="small" onclick={() => setTheme(t)}>{t[0].toUpperCase() + t.slice(1)}</button>
      {/each}
    </div>
    <button onclick={() => (showSettings = !showSettings)} class:primary={showSettings}>Settings</button>
  </div>
</header>

<main>
  {#if error}<div class="error card">{error}</div>{/if}

  {#if s}
    <section class="status card">
      <div class="stat">
        <div class="muted small">Now</div>
        {#if s.settings.paused}
          <div><strong>Paused</strong></div>
        {:else if active}
          <div><strong>{active.repo}</strong> · {active.artifact}</div>
          <div class="muted small mono">{active.file ?? 'finding files…'}</div>
        {:else}
          <div>Idle</div>
        {/if}
      </div>
      <div class="stat">
        <div class="muted small">Speed</div>
        <div>{active && !s.settings.paused ? `${bytes(active.speed)}/s` : '–'}
          <span class="muted small">{s.settings.speed_limit_mbs > 0 ? `limit ${s.settings.speed_limit_mbs} MB/s` : 'no limit'}</span></div>
        <div class="muted small">{active && eta ? `${duration(eta)} left on this item` : ''}</div>
      </div>
      <div class="stat">
        <div class="muted small">Disk</div>
        <div>{bytes(s.disk.free)} free</div>
        <div class="muted small">{bytes(archived)} archived</div>
      </div>
      <button class:primary={s.settings.paused} onclick={() => act(() => api.pause(!s.settings.paused))}>
        {s.settings.paused ? 'Resume downloads' : 'Pause downloads'}
      </button>
    </section>

    {#if showSettings}<Settings settings={s.settings} {act} />{/if}

    <form class="add card" onsubmit={add}>
      <input class="grow" type="text" bind:value={adding} placeholder="Add a model: org/repo or huggingface.co URL" />
      <button class="primary" disabled={busy || !adding.trim()}>{busy ? 'Checking…' : 'Add'}</button>
    </form>

    {#if s.models.length === 0}
      <p class="muted empty">No models yet. Add one above; it downloads the full weights plus the default quants ({s.settings.default_quants.join(', ') || 'none'}).</p>
    {/if}
    {#each s.models as m, i (m.repo)}
      <ModelCard model={m} settings={s.settings} first={i === 0} {active} {act} />
    {/each}
  {/if}
</main>

<style>
  header {
    display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap;
    padding: 14px 20px; border-bottom: 1px solid var(--border); background: var(--surface);
  }
  .brand { display: flex; gap: 10px; align-items: center; }
  .logo {
    width: 34px; height: 34px; border-radius: 9px; display: grid; place-items: center;
    background: var(--accent); color: var(--accent-text); font-weight: 700; font-size: 18px;
  }
  h1 { font-size: 17px; margin: 0; }
  .small { font-size: 12.5px; }
  .theme { display: flex; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
  .theme button { border: 0; border-radius: 0; background: transparent; }
  .theme button.on { background: var(--surface-2); color: var(--accent); }
  main { max-width: 1000px; margin: 0 auto; padding: 18px 16px 60px; display: grid; gap: 14px; }
  .status { display: grid; grid-template-columns: 2fr 1.2fr 1fr auto; gap: 16px; padding: 14px 16px; align-items: center; }
  .stat { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .stat .mono { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .add { display: flex; gap: 8px; padding: 10px; }
  .error { padding: 10px 14px; color: var(--bad); border-color: color-mix(in srgb, var(--bad) 40%, transparent); }
  .empty { text-align: center; padding: 30px 0; }
  @media (max-width: 720px) {
    .status { grid-template-columns: 1fr 1fr; }
  }
</style>
