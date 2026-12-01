# Contributing to Torins

Thanks for looking. Issues and pull requests are welcome; for anything big, open an issue first
so we can agree on the direction. The plan and the reasons behind it are in
[docs/plan.md](docs/plan.md).

## Layout

| Path | What |
|---|---|
| `packages/core` | Python core (`torins-core`): the house model schema (v2) and its validation, geometry (manifold3d, no Blender) and GLB export, roofs and stairs, `.house` projects with git history, the plan / photo / edit tools, the `torins` MCP server for agents, and the JSON-RPC sidecar the app talks to. |
| `packages/schema` | `@torins/schema`: TypeScript types generated from the core's JSON Schema, plus a validator that gives exactly the same answers. |
| `apps/desktop` | The Electron app: React UI, three.js viewer (orbit, walk, level cut, selection, photo mode), inspector, history, sources, and agent terminals. |
| `spec` | Shared fixtures (valid and invalid models, with the error codes both validators must report), the roof gallery and the showcase house. |
| `examples` | Sample houses (`showcase.json` is the app's "Try the sample house"). |
| `scripts` | Starter materials, the bundled Python for installers, the README's GIFs. |

## Develop

Requires Node ≥ 22 and [uv](https://docs.astral.sh/uv/). Works on Linux, macOS and Windows.

```bash
npm install
(cd packages/core && uv sync)
uv run --project packages/core python scripts/fetch_starter.py   # real materials (~50 MB, once)

# run the desktop app (optionally straight into a project)
npm run build -w @torins/schema
npm run dev -w @torins/desktop -- -- --project path/to/My.house
(cd packages/core && uv run torins-core new-project ../../private/Mine.house --from ../../examples/showcase.json)

# after changing packages/core/src/torins_core/schema.py:
(cd packages/core && uv run torins-core dump-schema ../schema/generated)
npm run gen                      # regenerate packages/schema/src/house.ts
python3 spec/make_fixtures.py    # after changing spec/make_fixtures.py

# test everything
(cd packages/core && uv run pytest -q && uv run ruff check . && uv run ruff format --check .)
npm run typecheck && npm test
(cd apps/desktop && npm run build && node test/e2e.mjs)   # real window, UI-driven, screenshots in test-results/
TORINS_E2E_AGENT=claude node test/e2e.mjs                  # ... plus a real agent in the terminal (or =opencode)
```

`private/` is git-ignored: keep real plans, photos and houses there.

**Ubuntu 24.04+:** Electron's sandbox helper must be owned by root, or Electron aborts with "The
SUID sandbox helper binary was found, but is not configured correctly". Fix it once per install:

```bash
sudo chown root:root node_modules/electron/dist/chrome-sandbox
sudo chmod 4755 node_modules/electron/dist/chrome-sandbox
```

Or, for local testing only, run with `ELECTRON_DISABLE_SANDBOX=1`.

**Linux:** the terminal module (node-pty) is compiled on install, so `npm install` needs
`python3`, `make` and a C++ compiler (`sudo apt install build-essential`). macOS and Windows use
prebuilt binaries.

## How agents connect

Torins starts *your* installed agent (your login, model and settings) in a terminal in the
house's folder, connected to the `torins` MCP server. Claude Code gets `--mcp-config` and
instructions on its command line; OpenCode gets an `opencode.json` and `AGENTS.md` in the house
folder (git-ignored there). Only the torins tools are pre-approved (switch that off in ⚙);
everything else follows the agent's own permissions.

- Edit tools validate every change, commit it to the house's history, and the window rebuilds.
- Context tools: `get_selection` (what the user clicked, including which room a wall face looks
  into), `get_markup` (their drawing and the marked elements), `show` and `say`.
- Extraction tools: sources, pages, scale and origin, `build_from_plan`, `detect_walls`,
  `profile`, `overlay_plan`, photo calibration (`photo_landmarks`, `calibrate_photo`,
  `refine_photo_camera`), roofs, stairs, and `extraction_guide`, which walks an agent through it.

## Installers and releases

The installers carry a self-contained Python (a python-build-standalone build, the kind uv
installs) with the core installed, the starter materials, and the app:

```bash
uv run --project packages/core python scripts/fetch_starter.py
python3 scripts/bundle_python.py          # -> apps/desktop/build/python (about 560 MB, ~200 MB packed)
cd apps/desktop
npm run dist                              # -> dist/: AppImage + deb, dmg, or the Windows setup, per OS
node test/packaged.mjs dist/linux-unpacked/torins   # smoke test: opens a house on the bundled Python only
```

A release: bump `version` in `apps/desktop/package.json`, tag `vX.Y.Z` and push the tag. The
[Release workflow](.github/workflows/release.yml) builds the installers on Linux, macOS and
Windows, smoke-tests each, and attaches them to a draft GitHub release; check it and publish.

## The README's pictures

```bash
packages/core/.venv/bin/python spec/showcase.py                 # rebuild the showcase house
cd apps/desktop && npm run build
node test/record.mjs ../../examples/showcase.json ../../private/gif-frames orbit walk photo
node test/record.mjs ../../examples/showcase.json ../../private/gif-frames agent   # uses your Claude Code
cd ../.. && packages/core/.venv/bin/python scripts/make_gifs.py private/gif-frames
```

Check the agent frames before committing them: the terminal shows whatever Claude Code prints.

## Milestones

- [x] M0: monorepo, schema v2 (provenance, migration from v1, stable error codes), shared
      fixtures, generated TS types, CI on Linux/macOS/Windows
- [x] M1: `.house` projects with forward-only git history (undo/redo as commits), Blender-free
      geometry, sidecar, Electron app with viewer, inspector, history; e2e on 3 OSes
- [x] M2: `torins` MCP server (edit + context tools), app bridge, agent terminals
- [x] M3: Send to agent, mark-up, `say`, resume, change highlights, agent settings
- [x] M4: parametric stairs and roofs (any right-angled outline)
- [x] M5: extraction studio: plan tools, `build_from_plan`, photo calibration and edge fitting,
      the Sources view; tested end to end with Claude Code and OpenCode + Qwen
- [~] M6: realism: real materials, photo mode, furniture, Blender bakes and stills (open: KTX2
      textures, light in small rooms)
- [~] M8: installers (Linux, macOS, Windows) and releases; open: code signing

## Code style

- Python: ruff (format and lint, line length 140). TypeScript: the repo's tsconfig, strict.
- Tool docstrings are what agents read: say what the tool does, its units, and what to do next.
- Tests next to the change: `packages/core/tests` for the core, `apps/desktop/test` for the app.
