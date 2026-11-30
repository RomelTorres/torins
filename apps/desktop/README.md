# Torins desktop

Electron app: `src/main` (window, core sidecar, dialogs), `src/preload` (the only bridge; the
renderer is sandboxed with no Node), `src/shared/ipc.ts` (the typed contract), and
`src/renderer` (React UI and the three.js viewer).

The main process starts the Python core (`python -m torins_core.sidecar`) and talks JSON-RPC
over stdio. It uses `TORINS_PYTHON` if set, otherwise `uv run` in a checkout. The core watches
`house.json`, so changes from any source (the app, an agent, a text editor) are committed,
rebuilt and pushed to the window.

```bash
npm run dev -- -- --project ../../private/Mine.house
npm run build && node test/e2e.mjs [project] [out-dir]
```
