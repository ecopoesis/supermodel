async function call(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch {}
  if (!res.ok) throw new Error(data?.detail || `${res.status} ${res.statusText}`);
  return data;
}

export const api = {
  state: () => call('GET', '/api/state'),
  add: (repo) => call('POST', '/api/models/add', { repo }),
  update: (body) => call('POST', '/api/models/update', body),
  retry: (repo) => call('POST', '/api/models/retry', { repo }),
  move: (repo, to) => call('POST', `/api/models/move?to=${to}`, { repo }),
  remove: (repo) => call('POST', '/api/models/delete', { repo }),
  removeArtifact: (repo, artifact) => call('POST', '/api/models/delete-artifact', { repo, artifact }),
  settings: (body) => call('POST', '/api/settings', body),
  checkToken: () => call('POST', '/api/token/check'),
  pause: (paused) => call('POST', '/api/pause', { paused }),
  size: (repo) => call('GET', `/api/models/size?repo=${encodeURIComponent(repo)}`),
};

export function bytes(n) {
  if (n == null) return '–';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}`;
}

export function duration(s) {
  if (!isFinite(s) || s <= 0) return '–';
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${m}m` : m ? `${m}m` : `${Math.ceil(s)}s`;
}

export const splitList = (s) => s.split(/[,\s]+/).map((x) => x.trim()).filter(Boolean);
