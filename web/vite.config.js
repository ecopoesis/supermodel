import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// `npm run dev` proxies the API to a backend on :8000 (uvicorn supermodel.main:app).
export default defineConfig({
  plugins: [svelte()],
  server: { proxy: { '/api': 'http://localhost:8000' } },
});
