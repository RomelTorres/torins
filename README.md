# Torins

A desktop home studio. Drop in your floor plans and photos, and an agent you choose (Claude
Code, OpenCode, Codex, or the built-in one) builds a 3D model of your house with you. Walk
through it and change it by chat: "paint this wall sage green", "add an oak desk here".

Torins doesn't build its own agent. It hosts the agents you already use and gives them good
tools (an MCP server plus a live link to the app). Everything stays on your machine. The full
plan is in [docs/plan.md](docs/plan.md).

## Layout

| Path | What |
|---|---|
| `packages/core` | Python core (`torins-core`): house model schema v2, geometry (manifold3d, no Blender) and GLB export, `.house` projects with git history, edit tools, and the JSON-RPC sidecar the app talks to. |
| `packages/schema` | `@torins/schema`: TypeScript types generated from the core's JSON Schema, plus a validator that gives exactly the same answers. |
| `spec/fixtures` | Shared valid and invalid models; each invalid one names the error codes both validators must report. |
| `apps/desktop` | The Electron app: React UI, three.js viewer (orbit, walk, level cut, selection), inspector, history. |
| `examples` | Sample houses. |

## Develop

Requires Node ≥ 22 and [uv](https://docs.astral.sh/uv/). Works on Linux, macOS and Windows.

```bash
npm install
(cd packages/core && uv sync)

# after changing packages/core/src/torins_core/schema.py:
(cd packages/core && uv run torins-core dump-schema ../schema/generated)
npm run gen                      # regenerate packages/schema/src/house.ts
python3 spec/make_fixtures.py    # after changing spec/make_fixtures.py

# run the desktop app (optionally straight into a project)
npm run build -w @torins/schema
npm run dev -w @torins/desktop -- -- --project path/to/My.house
(cd packages/core && uv run torins-core new-project ../../private/Mine.house --from some/house.json)

# test everything
(cd packages/core && uv run pytest -q && uv run ruff check .)
npm run typecheck && npm test
(cd apps/desktop && npm run build && node test/e2e.mjs)   # real window, UI-driven, screenshots in test-results/
```

**Ubuntu 24.04+:** Electron's sandbox helper must be owned by root, or Electron aborts with
"The SUID sandbox helper binary was found, but is not configured correctly". Fix it once per
install:

```bash
sudo chown root:root node_modules/electron/dist/chrome-sandbox
sudo chmod 4755 node_modules/electron/dist/chrome-sandbox
```

Or, for local testing only, run with `ELECTRON_DISABLE_SANDBOX=1`.

## Status

- [x] M0: monorepo, schema v2 (provenance, migration from v1, stable error codes), shared
      fixtures, generated TS types, CI on Linux/macOS/Windows
- [x] M1: `.house` projects with forward-only git history (undo/redo as commits), Blender-free
      geometry (a real 3-level house rebuilds in ~120 ms), sidecar, Electron app with viewer,
      inspector sliders (live preview, one commit per adjustment), history; e2e on 3 OSes
- [ ] M2: MCP server and terminal agents (Claude Code, OpenCode)
- [ ] M3: chat for ACP agents (then Codex)

## License

MIT
