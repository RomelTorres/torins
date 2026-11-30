<p align="center"><img src="logo/torins-lockup.png" alt="Torins" width="420"></p>

# Torins

A desktop home studio. Drop in your floor plans and photos, and an agent you choose (Claude
Code, OpenCode, Codex, or the built-in one) builds a 3D model of your house with you. Walk
through it and change it by chat: "paint this wall sage green", "add an oak desk here".

Torins doesn't build its own agent. It hosts the agents you already use and gives them good
tools (an MCP server plus a live link to the app). Everything stays on your machine. The full
plan is in [docs/plan.md](docs/plan.md).

## Agents

Talk to your agent in its terminal under the 3D view. To point at things:

- **Send to agent** (Selection panel, Ctrl/Cmd+Enter) puts `[Selected: wall w4, face in Living]`
  into the agent's input; you finish the request there ("… paint this terracotta").
- **✎ Mark up** freezes the view so you can draw on it (pen, box, arrow). **Send to agent** stores
  the picture and the elements under your marks, and puts `[Markup 1: marks on wall w4, …]` into
  the input; the agent opens it with `get_markup`.

If no agent is open, Send to agent starts your default one. Or press **+ Claude Code** / **+ OpenCode** (**↻** continues the last
conversation in this house); ⚙ holds the per-house settings. Torins starts *your* installed agent
(your login, model and settings) in a terminal in the house's folder, connected to the
`torins` MCP server:

- edit tools: paint a room or one wall face, materials, furniture, update/remove any element,
  undo/redo. Every change is validated and committed, and the window rebuilds by itself.
- context tools: `get_selection` (what you clicked, incl. which room a wall face looks into),
  so "paint **this** wall" works, `get_markup` (your drawing plus the marked elements), `show` (the agent points at something in the window) and `say`
  (a one-line summary shown in the window). What changed is outlined for a moment.

Only the torins tools are pre-approved (switch off in ⚙); everything else follows the agent's own permissions.
Claude Code gets `--mcp-config` + instructions on its command line; OpenCode gets an
`opencode.json` and `AGENTS.md` in the house folder (git-ignored there). Any other MCP-capable
agent can use the server too (Codex and Gemini CLI are configured but untested): `python -m torins_core.mcp_server path/to/My.house`.

## Layout

| Path | What |
|---|---|
| `packages/core` | Python core (`torins-core`): house model schema v2, geometry (manifold3d, no Blender) and GLB export, `.house` projects with git history, edit tools, the `torins` MCP server for agents, and the JSON-RPC sidecar the app talks to. |
| `packages/schema` | `@torins/schema`: TypeScript types generated from the core's JSON Schema, plus a validator that gives exactly the same answers. |
| `spec/fixtures` | Shared valid and invalid models; each invalid one names the error codes both validators must report. |
| `apps/desktop` | The Electron app: React UI, three.js viewer (orbit, walk, level cut, selection), inspector, history, and agent terminals (Claude Code, OpenCode). |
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
TORINS_E2E_AGENT=claude node test/e2e.mjs                  # ... plus a real agent in the terminal (or =opencode)
```

**Ubuntu 24.04+:** Electron's sandbox helper must be owned by root, or Electron aborts with
"The SUID sandbox helper binary was found, but is not configured correctly". Fix it once per
install:

```bash
sudo chown root:root node_modules/electron/dist/chrome-sandbox
sudo chmod 4755 node_modules/electron/dist/chrome-sandbox
```

Or, for local testing only, run with `ELECTRON_DISABLE_SANDBOX=1`.

**Linux:** the terminal module (node-pty) is compiled on install, so `npm install` needs
`python3`, `make` and a C++ compiler (`sudo apt install build-essential`). macOS and Windows use
prebuilt binaries.

## Status

- [x] M0: monorepo, schema v2 (provenance, migration from v1, stable error codes), shared
      fixtures, generated TS types, CI on Linux/macOS/Windows
- [x] M1: `.house` projects with forward-only git history (undo/redo as commits), Blender-free
      geometry (a real 3-level house rebuilds in ~120 ms), sidecar, Electron app with viewer,
      inspector sliders (live preview, one commit per adjustment), history; e2e on 3 OSes
- [x] M2: `torins` MCP server (edit + context tools), file-based app bridge, agent terminals
      (xterm.js + node-pty); "paint this wall sage green" verified in Claude Code and OpenCode
- [x] M3: Send to agent (selection), mark-up, `say` summaries, resume, change highlights, agent
      settings; Codex and Gemini CLI configured (untested). Terminal stays the main path (no ACP).
- [x] M4: parametric stairs (winders or landings, stringers, rounded handrail; riser / going /
      2R+G / winder / headroom checks; stair wells fitted from the treads) and parametric roofs
      (gable incl. asymmetric, hip, shed, flat; ridge tiles). Reference house migrated.
      Later: a "surfaces" model (separate wall/floor finishes per area).
- [~] M5: extraction studio. Plan tools (normalise, scale, origin, detect walls, profile,
      overlay), `write_model`, `move_wall_point`; photo calibration (solvePnP, focal search or
      `focal_35mm`, unknown heights solved as `free_z`), the model drawn on a photo with hidden
      lines removed, `locate_on_photo`, `triangulate`; the Sources view (plan overlay with
      draggable corners, photo overlay, "view from here in 3D"). Open: a full re-extraction by an
      agent in the app, and a second house.

## License

MIT
