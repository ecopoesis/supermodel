<script>
  import { api, bytes, splitList } from './api.js';

  let { model, settings, first, active, act } = $props();

  let editing = $state(false);
  let includeFull = $state(true);
  let useDefault = $state(true);
  let quantsText = $state('');
  let quantRepo = $state('');
  let diskBytes = $state(null);

  function startEdit() {
    includeFull = model.include_full;
    useDefault = model.quants === null;
    quantsText = (model.quants ?? settings.default_quants).join(', ');
    quantRepo = model.quant_repo ?? '';
    editing = true;
  }

  async function save() {
    await act(() => api.update({
      repo: model.repo,
      include_full: includeFull,
      ...(useDefault ? { use_default_quants: true } : { quants: splitList(quantsText) }),
      ...(quantRepo.trim() ? { quant_repo: quantRepo.trim() } : { clear_quant_repo: true }),
    }));
    editing = false;
  }

  async function remove() {
    if (!confirm(`Delete ${model.repo}?\n\nThis removes it from the list and deletes all of its files from disk.`)) return;
    await act(() => api.remove(model.repo));
  }

  async function removeArtifact(a) {
    if (!confirm(`Delete the ${a.name} files of ${model.repo} from disk?`)) return;
    await act(() => api.removeArtifact(model.repo, a.name));
  }

  async function measure() {
    diskBytes = 'measuring';
    try { diskBytes = (await api.size(model.repo)).bytes; } catch { diskBytes = null; }
  }

  const pct = (a) => (a.bytes ? Math.min(100, (100 * a.done_bytes) / a.bytes) : a.status === 'done' ? 100 : 0);
  let planned = $derived(model.artifacts.filter((a) => a.planned));
  let unplanned = $derived(model.artifacts.filter((a) => !a.planned && (a.on_disk || a.status !== 'pending')));
  let total = $derived(planned.reduce((t, a) => t + (a.bytes || 0), 0));
  let done = $derived(planned.reduce((t, a) => t + (a.done_bytes || 0), 0));
  let retryable = $derived(model.artifacts.some((a) => a.status === 'failed' || a.status === 'unavailable'));
  let planText = $derived([model.include_full ? 'full' : null, ...(model.quants ?? settings.default_quants)].filter(Boolean).join(' + '));
</script>

<article class="card">
  <div class="head">
    <div class="title">
      <a href={`https://huggingface.co/${model.repo}`} target="_blank" rel="noreferrer"><strong>{model.repo}</strong></a>
      <div class="muted small">
        {planText || 'nothing planned'}{model.quants === null ? ' (default quants)' : ''}
        {#if model.quant_repo}· quants from <span class="mono">{model.quant_repo}</span>{/if}
        {#if total}· {bytes(done)} of {bytes(total)}{/if}
        · <button class="link" onclick={measure}>{diskBytes === 'measuring' ? 'measuring…' : diskBytes != null ? `${bytes(diskBytes)} on disk` : 'size on disk'}</button>
      </div>
    </div>
    <div class="row actions">
      {#if retryable}<button class="small" onclick={() => act(() => api.retry(model.repo))}>Retry</button>{/if}
      {#if !first}<button class="small" title="Download this next" onclick={() => act(() => api.move(model.repo, 'top'))}>Move to top</button>{/if}
      <button class="small" onclick={() => (editing ? (editing = false) : startEdit())}>{editing ? 'Cancel' : 'Edit'}</button>
      <button class="small danger" onclick={remove}>Delete</button>
    </div>
  </div>

  {#if editing}
    <div class="edit">
      <label class="row"><input type="checkbox" bind:checked={includeFull} /> Full (original) weights</label>
      <label class="row"><input type="checkbox" bind:checked={useDefault} /> Use default quants ({settings.default_quants.join(', ') || 'none'})</label>
      {#if !useDefault}
        <label class="field">Quants for this model
          <input type="text" bind:value={quantsText} placeholder="e.g. Q8_0, Q4_K_M, FP8 (empty = none)" />
        </label>
      {/if}
      <label class="field">Quant source repo <span class="muted">(optional; otherwise picked from trusted publishers)</span>
        <input type="text" bind:value={quantRepo} placeholder="e.g. unsloth/Qwen4-35B-A3B-GGUF" />
      </label>
      <div class="row"><button class="primary small" onclick={save}>Save</button></div>
    </div>
  {/if}

  <div class="artifacts">
    {#each [...planned, ...unplanned] as a (a.name)}
      {@const isActive = active && active.repo === model.repo && active.artifact === a.name}
      <div class="artifact" class:unplanned={!a.planned}>
        <div class="name mono">{a.name}</div>
        <div class="detail">
          <div class="row">
            <span class="pill {a.status}">{a.planned ? a.status : 'not in plan'}</span>
            {#if a.source}<a class="small mono" href={`https://huggingface.co/${a.source}/tree/${a.commit}`} target="_blank" rel="noreferrer">{a.source}@{a.commit?.slice(0, 8)}</a>{/if}
            {#if a.bytes}<span class="muted small">{a.files_done}/{a.file_count} files · {bytes(a.done_bytes)} / {bytes(a.bytes)}</span>{/if}
          </div>
          {#if a.planned && a.bytes && a.status !== 'unavailable'}
            <div class="bar" class:done={a.status === 'done'}><div style:width={`${pct(a)}%`}></div></div>
          {/if}
          {#if isActive && active.file}<div class="muted small mono ellipsis">{active.file}</div>{/if}
          {#if a.error}<div class="err small">{a.error}</div>{/if}
        </div>
        {#if !a.planned && a.on_disk}
          <button class="small danger" onclick={() => removeArtifact(a)} title="Delete these files from disk">Delete files</button>
        {/if}
      </div>
    {/each}
  </div>
</article>

<style>
  article { padding: 12px 14px; display: grid; gap: 10px; }
  .head { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; flex-wrap: wrap; }
  .title { min-width: 0; }
  .small { font-size: 12.5px; }
  .actions { gap: 6px; }
  button.link { background: none; border: 0; padding: 0; color: var(--accent); font-size: inherit; }
  .edit { display: grid; gap: 8px; padding: 10px; background: var(--surface-2); border-radius: 9px; }
  .field { display: grid; gap: 4px; font-size: 12.5px; }
  .artifacts { display: grid; gap: 8px; }
  .artifact { display: grid; grid-template-columns: 90px 1fr auto; gap: 10px; align-items: start; }
  .artifact.unplanned { opacity: 0.7; }
  .name { padding-top: 2px; font-weight: 600; }
  .detail { display: grid; gap: 4px; min-width: 0; }
  .ellipsis { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .err { color: var(--bad); overflow-wrap: anywhere; }
  @media (max-width: 600px) {
    .artifact { grid-template-columns: 1fr; }
  }
</style>
