# Torins: desktop app plan

**Torins** is a SOMA-style home studio. It is a new project under the MIT license that reuses
the housegen core.

## 1. What it is

The user drops in floor plans (PDF or scans) and photos. An agent of their choice (Claude
Code, Codex, OpenCode, Gemini CLI, or the built-in one) builds a 3D model of the house with
them. The user walks through it and changes it by chat or voice: "paint this wall green",
"add an oak desk here".

Same principle as SOMA: **we don't build an agent harness.** We host the agents people
already have, on their own subscription, and give them good tools: an MCP server and a live
link to the app.

## 2. Lessons from the housegen prototype

| What happened | What it means for the app |
|---|---|
| One `house.json` with a strict schema kept the agent, undo, viewer and rebuilds consistent. | Keep a single validated model. Every change is a validated edit; nothing writes geometry directly. |
| Claude reading the plan while OpenCV measured worked, but only with a check loop: model drawn over the scan, render next to the photo. | Make the overlay a first-class view in the UI, not just a tool output. The user must be able to see and fix what the agent did. |
| Scans are skewed, stretched 1–2% per axis, and cut off. Dimension chains and printed room areas are the truth. | Keep per-axis calibration, deskew, the dimension-chain reading and the area cross-check from the extraction tools. |
| The roof from photos was the weakest part (±0.4 m). Pixel-to-plan mapping by hand was slow. | Add **photo camera calibration**: OpenCV `solvePnP` from points we know (corners, window edges). Then project the model onto the photo and fit the parameters. |
| Raw roof planes and hand-made dormers were tedious. Stairs from a path were "not okay". | **Parametric elements**: roof types (gable, hip, M-roof, dormer), stair types (straight, L, U, winders) with real walking-line and headroom rules. The agent sets parameters; it doesn't draw polygons. |
| One wall side can carry only one finish, so painting a room meant splitting walls. | Model **surfaces**: the face of a wall towards a room. Finishes go on surfaces, so splitting is never needed. |
| Blender procedural materials don't survive glTF export; the viewer had to rebuild them. | A **shared PBR material library** (image textures, e.g. Poly Haven), used by both the viewer and the renderer. |
| A Blender rebuild took ~2 s, fine for chat but not for dragging a wall. | Build live geometry in the core with fast booleans (`manifold3d`). Keep Blender for photoreal renders only. |
| The same tools served both the API agent and Claude Code over MCP with no changes. | Standardise: **MCP for tools, ACP for talking to agents.** |
| "This wall" only works because the viewer sends the selection along. | Give every agent the app state through tools (`get_selection`, `show`) that work in any agent, including one running in a terminal. |
| Headless Chrome screenshots and Blender renders caught real bugs. | Visual regression tests from day one. |

## 3. Architecture

```
┌──────────────────────── Electron app ────────────────────────┐
│ renderer (React + three.js)                                   │
│   viewer · plan/photo overlay · chat · terminal · inspector  │
│        ▲ IPC (typed contract)                                 │
│ main (TypeScript)                                             │
│   project manager · agent host (ACP + pty) · app bridge ·    │
│   file watcher · build queue                                  │
└────────┬──────────────────────────┬───────────────────────────┘
         │ JSON-RPC                  │ spawns
┌────────▼─────────┐   ┌─────────────▼────────────────────────────┐
│ core (Python)    │   │ agents: claude-code-acp · codex-acp ·    │
│ schema · edits · │◄──┤ opencode acp · gemini --acp · built-in   │
│ extraction (CV) ·│MCP│ (each gets the housegen MCP server)      │
│ geometry → GLB   │   └──────────────────────────────────────────┘
└────────┬─────────┘
         │ jobs
┌────────▼─────────┐
│ Blender worker   │  photoreal renders, optional
└──────────────────┘
```

### 3.1 Processes

- **Electron main:** projects, starting agents, file watching, build queue, and the *app bridge*.
  The bridge is a local socket plus `bridge/<pid>.json`, so the MCP server can find the running
  window, as SOMA does.
- **Renderer:** React UI. No Node access; everything goes through the preload IPC contract.
  TypeScript types are generated from the JSON Schema.
- **Core (Python, from housegen):** schema, validated edit tools, extraction tools (OpenCV,
  pypdfium2), geometry generation, MCP server. It runs as a long-lived sidecar, warm on startup.
  Python is bundled with `uv`.
- **Blender worker (optional):** a warm headless Blender that takes render jobs over a socket.
  Without Blender installed, everything except photoreal renders still works.

### 3.2 Project format

A `.house` folder (zip on export) that holds:

- `house.json`
- `sources/plans/` and `sources/photos/`
- `extraction/` (calibrations, overlays, agent notes)
- `assets/` and `renders/`
- `.git`

History works like SOMA's: forward-only commits (one per agent edit, with a message), undo as
a new commit, never overwriting silently. Plans and photos never leave the machine. Agents
only see what the tools return.

### 3.3 Model v2 (from housegen schema v1)

- Levels, walls and openings stay as they are.
- `surfaces`: derived wall faces per room, plus floor and ceiling, each with a finish.
- Parametric `roof` (type, pitches, eaves, overhangs, dormers[]) that is compiled to faces.
- Parametric `stair` (type, walking line, rise/run checks) plus automatic stair wells.
- `fixtures`: kitchens, sanitary, radiators.
- `furniture` with an `asset` reference (library id) and a parametric fallback.
- `materials` from the PBR library.
- `sources`: provenance per element (plan page + pixel box, photo + point, or "assumed"), so
  the UI can show where a wall came from and how sure the agent was.

### 3.4 Agents

Decision (M3): **the terminal is the main path, not ACP.** In a terminal the user gets the whole
agent (slash commands, modes, plan mode, resume, its own permission prompts, every new feature
on release day), and a new agent costs a launch command plus an MCP config. ACP would show only
what the protocol carries, and Claude Code needs a separate adapter for it.

1. **Agent terminals (main path, as in SOMA).** xterm.js + node-pty run the user's own CLI agent
   in the house folder, with the `torins` MCP server registered and the shared instructions.
   - Verified: Claude Code, OpenCode. Configured but untested: Codex, Gemini CLI.
   - **Send to agent** (as in SOMA): puts `[Selected: wall w3, face in Living room]` into the
     active agent's input (no Enter); the user finishes the request in the terminal. Starts the
     default agent if none is open. (An extra Ask box was tried and dropped: two inputs confused.)
   - **Mark-up** (as in SOMA): draw on the frozen view; the snapshot and the elements under the
     marks go to `.torins/markups/N`, `[Markup N: …]` into the input, and `get_markup(N)` returns
     image + element list (the list also serves models without vision).
   - Voice (M7) will type into the same terminal input.
   - **`say` tool**: the agent's one-sentence summary, shown in the window (read aloud in M7).
     This replaces scraping replies out of a terminal UI.
   - **Resume**: "↻ Agent" continues the last conversation in this house.
   - Changed elements are outlined briefly; `show` glides the camera to an element.
   - Per-house settings: default agent, pre-approve the torins tools (on by default).
2. **Built-in agent (later).** The Claude API with our tool loop, for users without a CLI agent,
   with a simple chat panel.
3. **ACP (only if needed).** Can be added on top later; the MCP server and the bridge don't change.

Permissions:
- torins tools are validated and undoable, so they are pre-approved (setting per house).
- Everything else follows the agent's own permission rules, answered in its terminal.

### 3.5 MCP server (`housegen`)

Tool groups (the prototype's tools, improved):

- **context**: `get_selection`, `get_view`, `show(element)`, `set_camera`, `screenshot`
  (returns an image, so the agent can look at what the user sees)
- **read**: `summary`, `describe`, `query` (e.g. "walls of room X")
- **edit**:
  - surfaces: paint, materials
  - furniture: add, move, remove (with collision and clearance checks)
  - openings and walls
  - roof and stair parameters
  - `undo`
- **extract**: add_documents, view_page, normalize, calibrate, profile, detect_walls,
  overlay, calibrate_photo (solvePnP), project_on_photo
- **assets**: search the library / Poly Haven, import, place
- **render**: `render(view, quality)`, `compare_to_photo(photo)`

Resources: `house://model`, `house://schema`, plan pages, photos.

Prompts and skills:
- `extract-floorplans`, `match-photos`, `interior-design` as MCP prompts.
- Skill files the user can switch on per project, as SOMA does.

### 3.6 Viewer

- three.js.
- Orbit or dollhouse view, level cut-away, first-person walk with collision and stairs (from
  the prototype).
- Selection highlights with an outline pass. A hover tooltip shows the element and its source.
- Quality:
  - image-based lighting with an HDRI
  - SSAO
  - per-room light probes
  - optionally lightmaps baked by Blender (Cycles) and loaded as glTF lightmaps
- Plan overlay: the plan scan under a level, with wall handles to drag. Manual fixes go through
  the same edit tools.
- Photo view: the photo with the calibrated model projected on top, to check and fit.
- Later: WebXR (VR headset walk-through).

### 3.7 Voice (later)

Push-to-talk with local speech-to-text (whisper.cpp) sends text into the same chat. Text-to-
speech reads the replies. Spoken words like "this" use the selection or the crosshair target.

### 3.8 Realism (owner requirement)

Live geometry leaves Blender, but realism is a goal in its own right. Decided 2026-11-30: real
scanned materials, a built-in starter set plus downloads, and Blender optional (detected, never
required).

**Where it stands (S4).** Materials are a colour and a roughness, plus brick / tile / planks
patterns drawn in code (`viewer/materials.ts`). The geometry already carries UVs in world metres
(`glb._world_uvs`), so any texture lies at true size on any wall without per-wall work, and the
schema has `Material.texture` and `texture_scale_m`, unused so far.

**Three quality tiers over the same model and materials:**

1. **Live (walking, editing, 60 fps).** PBR textures from the library (colour, normal and
   roughness maps at real-world scale); image-based lighting from an HDRI sky; soft sun shadows;
   SSAO; tone mapping that matches Blender's (AgX). Per-room light probes later. This tier is the
   biggest step and needs no Blender.
2. **Photo mode (seconds, in the viewer).** Progressive path tracing (three-gpu-pathtracer) from
   the current camera: stop walking and the view refines into a near-render. Same materials, no
   Blender.
3. **Blender extras (only when Blender is installed).** Torins finds an installed Blender the way
   it finds agents (`blender` on PATH or the usual install folders, version checked) and only
   then offers: lightmaps baked by Cycles in the background after a change settles (real bounce
   light indoors, swapped into the live view), and final stills (denoised, high samples, also
   from the photo-matched cameras, to compare with the real photos). Blender is not bundled:
   hundreds of MB for what most people use rarely. It runs as a separate process (GPL).

**Material library.**

- **Sources:** Poly Haven and ambientCG, both CC0 (scanned brick, plaster, wood, stone, tiles,
  roof tiles, fabrics, metals; HDRI skies). Free to bundle and redistribute. Other sources only
  if their licence allows the same.
- **Ids:** `polyhaven:<id>` / `ambientcg:<id>`. A house's `Material` keeps the id, a tint, the
  scale and roughness / normal strength, never the image files.
- **Built-in starter set:** about 25 materials that cover a typical house (white / grey plaster,
  three bricks, render, concrete, two roof tiles, slate, oak / walnut / pine boards, parquet,
  two floor tiles, two wall tiles, carpet, linen, leather, brushed steel, glass) and two or three
  HDRIs (overcast, sunny, evening). 1K JPGs, about 50 MB in the app. Offline works for a
  normal house.
- **On demand:** anything else is downloaded at 1K (2K for photo mode and stills when asked)
  into one cache for all houses (`userData/assets`), with the licence and source URL next to it.
  The viewer uses GPU-compressed copies (KTX2: UASTC colour and normal maps, ETC1S roughness;
  4x less video memory, no decoding), made in a utility process after a material's first use,
  into the cache (`gpu/` for the built-in set). Not shipped: UASTC is a little bigger than the
  JPGs, and ETC1S loses the tile joints in the small mip levels. Blender reads the originals.
- **Paint is not a texture:** a paint is a colour over one shared subtle plaster texture, so the
  existing paints keep working and cost nothing.
- **Sharing:** Share copies the textures a house uses into the zip (`assets/`), so it opens on a
  computer without the cache or the internet. Opening such a zip fills the cache.
- **Agents:** MCP tools `search_materials(query, kind)` (starter set first, then the online
  catalogues, with thumbnails as images) and `use_material(id, …)` that adds it to the house;
  `paint_room` / `set_wall_finish` take its id. "Make the floor oak" picks a real oak.
  `match_material(photo, crop, query)` ranks up to 36 candidates (built in, Poly Haven, ambientCG)
  by how a photo patch looks: CIELAB colour and pattern (gradient directions, local binary
  patterns, edge density at three scales, compared across neighbouring scales and turned to the
  strongest direction). Pattern leads, colour decides between near-equal patterns, and the
  patch's average colour comes back for `match_color`. No learned model; an image-embedding
  matcher could come later if this one is not good enough.
- **The real house:** `rectify_facade` already straightens a wall out of a calibrated photo. A
  clean, evenly lit crop of it becomes a house-specific texture (`house:<name>`, stored in the
  house, colour-balanced against the photo): the actual brick. Light and shadow in the photo come
  with it, so it is offered next to the closest library brick, not instead of it.

**Furniture and assets:** a real model (Poly Haven models, CC0, glTF) whenever one matches,
scaled to the requested size; the parametric boxes otherwise. Same cache and sharing rules.
Sketchfab and generated models later, licence shown per asset.

## 4. Milestones

Each milestone ends with something usable and a test that proves it.

| # | Milestone | Done when |
|---|---|---|
| M0 | Repo bootstrap: monorepo (`apps/desktop`, `packages/core`), schema v2 ported, JSON Schema to TS types, CI (lint, tests). | Example and the reference house (private, real) validate in both Python and TS. |
| M1 | Project and viewer: open or create `.house`, core builds GLB (manifold3d), viewer with orbit/walk/select, git history, undo. | The reference house opens; dragging a wall height slider rebuilds in < 300 ms. |
| M2 | MCP server + app bridge + terminal agents: `get_selection`/`show`/edit tools; xterm + pty panel running Claude Code or OpenCode in the project. | In the terminal, "paint this wall green" with a wall selected works in Claude Code *and* OpenCode. |
| M3 | Terminal workflow: Send to agent (selection), mark-up + `get_markup`, `say` tool, resume, change highlights and camera glide, Codex/Gemini configs (untested), per-house agent settings. | "paint what I marked terracotta" with a selection and a mark-up works in Claude Code (OpenCode verified with the selection), with the `say` summary shown (e2e with `TORINS_E2E_AGENT`). |
| M4 | Parametric roofs and stairs; migrate the reference house. (Surfaces model moved later.) | Its roof and stairs defined by parameters; stairs pass rise/run/headroom checks; walking upstairs feels right. **Done:** stairs measured from the plan (U with winders), checks pass except the winders' narrow end (4 cm, as built); test/walk-stair.mjs arrives upstairs without drops. |
| M5 | Extraction studio: import plans/photos, agent-driven extraction with live overlays, manual correction on the overlay, photo calibration (solvePnP) and projection. | The reference house re-extracted from scratch in the app, roof heights within ±0.15 m of the photo fit; a second, different house extracted. **Status:** tools, Sources view and photo calibration done. On the reference house the photo fit depends on assumed opening heights (no section drawing): with heads at 2.10 m the north ridge matches the model within 0.2 m, the ridges sit ~0.5 m further north than modelled; a couple of tape measurements would settle it. Re-extraction by an agent and a second house still to do. |
| S0 | New look (section 8.2): design tokens and a small component set, the house window laid out again, plain-language texts, e2e on stable test ids. | Every existing e2e step passes on the new UI at 1280×800 and at the 900×600 minimum, in light and dark. No element id, tool name or build time is visible unless "Details" is on. |
| S1 | Library (8.3): a home screen with all houses (thumbnails, new by name, rename, duplicate, remove), and switching houses without a restart. | On a fresh profile: create two houses by name, switch between them from Home, restart, and the last house reopens. A broken house folder shows as a card with its problem. |
| S2 | Drop-in resources (8.4): drag plans, photos, folders, a `.house`, a `house.json` or a zip onto the window; duplicates, HEIC, a wrong kind and removal are handled. | Dropping the reference PDF and three photos on Home gives a new house with 12 pages and 3 photos in Sources. Dropping them again adds nothing. A JPEG scan can be switched to "plan". |
| S3 | Drawings (8.5): every source page as a standard sheet (upright, 1 px = 1 cm, one shared frame), and floor plans, sections and elevations generated from the model in one style; saved in the house, exported as SVG and PDF. | A synthetic plan with known skew and stretch comes out with its known points within 1 px. Reference house: the KG/EG/DG sheets stack on each other and the generated EG plan lies on the scan in the compare view. Close and reopen shows the same sheets; a kept copy still opens after the model changed. |
| S4 | Guided (8.6): first-run steps, a "what's next" list per house, suggestion chips that write the request for the agent, a fuller inspector, a room list. | Someone who has never seen the app gets from a PDF on the desktop to walking through a first model without typing a tool name or an id (tried with one outsider; scripted in e2e with OpenCode). |
| M6 | Realism (a core goal; see 3.8), in this order: (a) material library (starter set, cache, KTX2, Share copies textures) and the live tier (HDRI sky, sun shadows, SSAO, AgX tone mapping); (b) `search_materials` / `use_material` for agents and swatches of real materials in the inspector; (c) photo mode (path tracing in the viewer); (d) real furniture models; (e) Blender extras when Blender is installed (baked lightmaps, Cycles stills). | A typical house looks right offline with the starter set; "make the floor oak" puts a real oak texture at true size; walking views look close to photo mode; "add a beautiful oak desk" places a real model; with Blender installed, a still next to a real photo is convincing. Without Blender everything but (e) works. |
| M7 | Voice: push-to-talk STT, TTS replies. | Hands-free edit while walking. |
| M8 | Packaging: Linux AppImage first, then macOS/Windows; bundled Python; detect Blender; auto-update. | Fresh machine: install → open sample house → chat edit, no terminal needed. |

Suggested order of value: M0–M2 already give a SOMA-like app on top of what works today. M4
and M5 fix the two weakest parts found on the real house (roof, stairs). M6 is where it starts
to look real.

**Status 2026-11-30:** S0 and S1 done; S2 done (drop router for the window, Home and a house; progress
toasts; duplicates skipped; kind switch and removal in Sources; Share as a zip and zip import; paper
flatness added to the plan / photo guess after a white-tiled bathroom photo was taken for a plan).
S3a core tools (`classify_source`, `standardize_page`, `rectify_page`) exist. S3b done: `drawings.py`
makes a floor plan per level (walls sliced from the 3D solids at +1.0 m, doors with swings, windows,
stairs with walking line and cut line, rooms with areas, roof outline, dimension chains, north arrow,
scale bar, title block; style inlined so MuPDF renders it), the Drawings view (layers, click selects,
compare with the scan, keep a copy, export PDF / SVG), agent tools `list_drawings`, `view_drawing`,
`add_drawing`, `keep_drawing`. On the reference house the generated EG plan lies on the scan. Found
with it: room polygons run to wall centres, so model areas are 10–50 % above the printed net areas.
S3c in progress: elevations done (each side seen from outside: the model's faces that look at the
viewer, merged per plane and painted far to near, clipped at the ground; level marks; a default
for N/E/S/W), "how sure" done (assumed or low-confidence elements dashed orange, with a legend),
net room areas (polygon less walls; on the reference EG they match the printed areas within
0.1 m²). Sections done: a vertical cut (look N/E/S/W, at a position), cut faces from the solids
`geometry.build` now keeps on each part (walls trimmed by the roof, slabs, roof slabs), what lies
beyond clipped at the plane and painted like an elevation; section A across the main roof through
the stair by default, its cut line on the plans (a click opens it). Floors are thin in sections:
the model has no slab thickness. Facades done: `rectify_facade` warps a calibrated photo onto a
wall's outer face (orthographic, px per metre, a grid in metres along the wall and in height), so an
agent reads sills, heads, eaves and gable tops in metres; on the reference west gable the brick
courses come out level. S3c is complete.

S4a done: `house.next` (core `guide.py`) works out seven steps from the house's state (plans,
sort, scale, walls, roof and stairs, photos, furnish) as facts; the side panel's Next tab words
them, marks the current one and offers "Add plans… / Add photos…" or "Ask the assistant" with a
complete request. Suggestion chips above the terminal (shown when an agent is installed) depend
on the selection, the open page, photo or drawing, and the current step. Rooms tab: levels and
rooms, a click selects and shows. S4b done: the inspector has number fields beside the sliders,
paint swatches (the clicked face, both sides, or a room's walls; the house's own materials in a
second row), a room name field, hinge side / opening direction for doors, Delete with a confirm;
every change made in the app is announced in a toast with Undo. S4c done: while the library is
empty, Home shows three steps (plans and photos, by drop or dialog; the assistant: the detected
ones, links for the missing; "Build my house" with a name from the first file). It creates the
house, adds the files and puts the build request into the chosen agent's input; the user presses
Enter. Scripted acceptance run (`test/first-run-agent.mjs`, 2026-11-30, OpenCode + local
Qwen 3.8 27B): a PDF of the sample house's plan dropped on the first-run steps, OpenCode picked,
Build my house; the request was in OpenCode's input 4 s after the house opened, one Enter, and
23 min later a model to walk through: 3 of 3 rooms (areas within 4%), 8 of 9 openings, 6 of 9
walls, a roof. The scale came out 3% large along x and 17% along y (Qwen read the y dimensions
wrongly and said so: "wall thickness differs per axis ... the scan stretch may be the cause").
Still open for S4: one outsider trying it. Found for later: a per-axis scale that differs by
more than a few percent should be flagged by the scale tool itself, not left to the agent.

M6 status (2026-12-01): (a)–(f) done. Built in: 27 scanned materials and 3 skies
(51 MB, fetched by `scripts/fetch_starter.py`, not in git). The live view uses real maps at true
size, an HDRI sky, AgX and GTAO. Agents get `search_materials` / `use_material` /
`search_furniture` / `use_model`, and the inspector gets real wall and floor finishes. Photo mode
path-traces in the viewer (about 5 passes/s on an integrated Intel GPU, clean around 200). Furniture
uses Poly Haven glTF models (real size measured from the geometry). Share carries the downloaded
materials and models. Blender (found like the agents, 4.x or newer): "Final render" in photo mode
makes a Cycles still of the same view (1920 px, 128 samples, about 12 s outside and 27 s inside on the laptop GPU); indoor views get +2.5 EV, as
a photographer would. "Bake light" (M6f) bakes the sky light and the sun's bounce into one 2048
lightmap in Cycles (about 35 s for the reference house: one joined object, vertices welded so
surfaces unwrap as whole islands, denoised per island in the core); the live view then draws the
house from the bake with the sun direct and live, no sky diffuse or headlamp on top, and +1 EV while
walking. A bake belongs to one exact house file and goes stale with any edit (slider previews stay
unbaked). Still open in M6: packaging `resources/assets` into the installers, and the in-depth
test on the reference house. Known e2e flake: once in about four runs the selection jumped from the
west wall to the roof after the slider undo; not explained yet.

Earlier (decided 2026-11-30): the studio track S0–S4 (section 8), before M6. M5's two open items
(a full re-extraction by an agent in the app, a second house) run alongside it, since S2 and S3
make exactly that work easier.

## 5. Testing

- **Schema and edit tools:** unit tests (moved over from the prototype, 22 tests).
- **Agent contract tests:** a scripted session per ACP agent against a sample house, checking
  that the resulting `house.json` matches what the script expects.
- **Extraction eval set:** plans with known models, scored on wall position error (m), room
  area error (%) and opening count. The reference house stays private and local; collect 3–5 public plans.
- **Visual regression:** headless screenshots of fixed deep-link views (`?at=…&look=…`) and
  Blender renders, compared with a tolerance.
- **Performance budgets:** rebuild < 300 ms (core), viewer ≥ 60 fps on integrated GPU for a
  3-level house.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Agent and ACP-adapter maturity varies (Claude Code goes through an adapter; ACP v2 is in draft). | Terminal mode works with any CLI; the built-in API agent works without a CLI; contract tests per agent. |
| Moving geometry from Blender to manifold3d means rewriting the builder. | Port the builder piece by piece and compare it with Blender output in tests; Blender stays as the reference. |
| Scan quality and plan variety. | Human-in-the-loop overlay correction as the safety net; eval set to measure progress. |
| Licensing: SOMA and Blender are GPL. | Take only ideas from SOMA, no code; call Blender only as a separate process. Choose our own license early. |
| Cost and latency of agents. | Compact tool outputs, cropped images, warm sidecar; an effort setting per task (extraction high, edits low). |
| Texture downloads fail or the catalogues change their APIs. | The starter set covers a typical house offline; cached textures carry their licence and URL; a house names the material, so a missing texture falls back to its colour. |
| Textures make the app and shared houses heavy. | 1K KTX2 in the viewer; only used textures go into a shared zip; 2K only on request. |
| Privacy of documents. | Local-first; the agent sees only tool results; no telemetry by default. |

## 7. Decisions (made 2026-11-30)

1. **Name:** Torins. **License:** MIT.
2. **Shell:** Electron.
3. **Core:** Python (housegen schema, extraction, edit tools, MCP server), bundled with `uv`.
4. **Geometry:** live geometry in the core (manifold3d), with **realism kept as a goal**:
   PBR + IBL live, path-traced photo mode in the viewer, baked lightmaps and Cycles stills
   (section 3.8).
   **Realism (2026-11-30):** CC0 scanned materials (Poly Haven, ambientCG); a built-in starter
   set (~25 materials, 2-3 HDRIs, ~30-60 MB) plus downloads into a shared cache; Share copies the
   textures a house uses. Blender is optional: detected like the agents, it adds baked lightmaps
   and final stills, and is never bundled or required.
5. **Platforms:** Linux first. Windows and macOS must work easily, so CI builds and tests on all
   three from M0: no Linux-only paths or shell scripts, and Python and Blender are found per OS.
   iPhone/iPad isn't possible with Electron. If wanted, a later read-only or walk-through
   viewer could be a web app (the viewer is three.js already) or a small native app.
6. **Agents:** Claude Code and OpenCode first (M2, M3), then Codex and Gemini CLI (configured,
   untested). Terminal first; ACP only if a need appears.
7. **Workspace:** a library of houses (home screen, many `.house` folders), not task layouts or
   design variants. One window shows one house.
8. **Drawings:** both kinds: the loaded scans and photos cleaned into standard sheets, and
   drawings generated from the model, in one frame so they can be compared 1:1.

## 8. Studio track S0–S4 (planned 2026-11-30)

Four things the owner asked for: workspaces, drag and drop of resources into a project,
standard technical drawings that can be viewed, saved and reloaded, and an app that is much
nicer to look at and easy for anyone.

### 8.1 Where the app stands

Checked on 2026-11-30 at `c0a5bbb`: 69 core tests, ruff, typecheck and the vitest tests pass.

| Asked for | Today | Gap |
|---|---|---|
| Workspaces | The start card has three buttons that open OS dialogs (`App.tsx`). One house per window. The sidecar has `project.close`, but the UI never calls it. The only settings are per house (`.torins/settings.json`). | No list of houses, no way back to the start without a restart, nothing remembered between runs, no app-level settings. |
| Drag and drop | Sources come in through "+ Add plans / photos…" only (dialog → `sources.add`). `main/index.ts` has no drop handling and no `will-navigate` guard. | `add_sources` picks the kind by extension, so a JPEG scan of a plan becomes a photo and the app can't say otherwise. The same file twice gives duplicate pages; the same name overwrites. `.heic` is listed but this OpenCV build can't read it. Nothing can be removed. |
| Drawings | Per page: rotate, deskew, a scale per axis, an origin, a level (`extraction/sources.json`). The model-on-plan overlay exists twice: a cv2 PNG for agents (`overlay_plan`) and SVG lines in `Sources.tsx`. | Every page keeps its own scale and origin, and its type is a free-text note. Neither overlay has joined wall corners, dimensions or areas. Agent images are numbered PNGs in `.torins/views`, a cache that only grows. Nothing can be exported. History holds `house.json` only: `sources/` and `extraction/` are untracked. |
| Beautiful and easy | 122 lines of CSS. Eleven text buttons in the top bar. Sliders for a few numbers in the inspector. | The bar wraps in a narrow window. One accent colour means both "active" and "primary". Ids and tool names are shown to the user (`w4`, `d0p1`, `extraction_guide`), the history shows raw messages (`update w4: {'height': 6.0} -> …`), the status shows build milliseconds. Panels have fixed sizes. No app icon, menu, onboarding, progress or toasts. |

### 8.2 S0: new look

Done first, so that the new screens (Home, Drawings) are built with it rather than restyled later.

- **Tests before paint.** `test/e2e.mjs` finds things by class and text (`.chip.ok`, `.bar .title`,
  `.history li`, `.inspector b`, `.gear`, button labels). Give those elements `data-testid` and
  move the test over, then restyle.
- **Tokens and components.** `styles/tokens.css`: neutral scale, the terracotta accent, ok / warn /
  error, a 4 px spacing scale, radii, shadows, a type scale; light and dark (follows the OS, can be
  set). A small set in `renderer/src/ui/`: Button, IconButton, Segmented, Tabs, Panel (resizable,
  collapsible), Dialog, Menu, Tooltip, Toast, EmptyState, Field, Slider, Progress. Radix
  primitives for dialog, menu and tooltip (focus and keyboard handling), `lucide-react` icons,
  Inter bundled with the app. Plain CSS per component, no CSS framework.
- **Layout of the house window.**

  ```
  ┌ ⌂ Home │ House name │ [ 3D | Drawings | Sources ]      Undo Redo │ Share │ ⚙ ┐
  ├──────────────────────────────────────────────┬─────────────────────────────┤
  │ view                                         │ panel (resizable, can hide)  │
  │                                              │  Selection · Rooms · History │
  │   [ Overview · Walk · Levels · Roof · ✎ ]    │                              │
  ├──────────────────────────────────────────────┴─────────────────────────────┤
  │ Assistant (resizable): tabs · suggestions · terminal                         │
  └────────────────────────────────────────────────────────────────────────────┘
  ```

  View tools float over the view; the title bar keeps only what applies to the whole house.
  Toggles get a tinted "selected" state; the filled accent is for the one primary action on a
  screen. Panel sizes and the window position are remembered.
- **Words.** Elements are named from the model: "North wall of Living room", "Window in
  Kitchen". The label comes from the core (`select.enrich` already finds the room), so the app
  and the agents use the same words. Ids stay in tooltips and under "Details". Edit tools write a
  sentence as the commit subject ("Living room wall: height 2.50 → 2.70 m") and keep the machine
  form in a trailer; old commits are shown as they are.
- **Status.** "Saved" / "Working…" instead of build times; errors as toasts with an action.
- **Structure.** `App.tsx` (403 lines, one component) becomes a shell plus one file per view,
  with the shared state in a small store.
- **Shell.** App icon (`apps/desktop/resources` is empty), a native menu (File, Edit, View, Help).
- **3D, first impression only** (realism stays in M6): a sky gradient with a horizon instead of
  one flat colour, a softer ground, an outline for the selection.

### 8.3 S1: library of houses

- **Library folder:** `Documents/Torins` by default (can be changed), holding `*.house` folders.
  Houses elsewhere can be added and are remembered by path.
- **App state:** `app.json` in Electron's `userData`, owned by the main process: library folder,
  known houses with last-opened time, last house, default agent, theme, panel sizes.
  `TORINS_USER_DATA` points it elsewhere, so tests never touch the real one.
- **Core:** `library.list(dir, paths)` returns one card per house: name, last change (last commit),
  levels, rooms, floor area, counts of pages and photos, a thumbnail as a data URL, or `problem`
  for a folder that doesn't open. Also `project.rename` and `project.duplicate`. Moving to the bin
  is `shell.trashItem` in the main process. Thumbnails arrive as data, so `readFile` stays limited
  to the open house.
- **Thumbnail:** the 3D view is captured about a second after a build settles in Overview (the
  viewer already keeps its drawing buffer) and stored as `.torins/thumb.jpg` (a cache).
- **Home screen:** a grid of cards ("3 levels · 142 m² · changed 2 h ago"), a search field,
  **New house** (a name is enough; it becomes `<library>/<Name>.house`, with a suffix if taken),
  **Try the sample house** (from `examples/simple_house.json`), **Add an existing house…**. Card
  menu: Rename, Duplicate, Show in folder, Remove from list, Move to bin.
- **Switching:** ⌂ Home closes the house (`project.close`), ends its agent terminals (asks first
  if one is running) and shows the grid. On start the last house reopens, else Home. `--project`
  keeps working.
- **Default agent** moves to the app level, asked once. Today it is hard-wired to `claude` per
  house (`default_settings()`), which is wrong on a machine without Claude Code or on a day its
  limit is used up. The per-house override stays.
- **Not in scope:** several houses open at once (the sidecar holds one project). Duplicate covers
  "try an idea on a copy".

### 8.4 S2: drop-in resources

- **Plumbing:** the preload script exposes `pathsOf(files)` through `webUtils.getPathForFile`
  (`File.path` no longer exists in current Electron; the sandbox stays on). The main process
  blocks `will-navigate`, so a dropped file can never replace the app.
- **One router** for drops and for the dialogs: the core's `import.plan(paths)` says per path what
  it is (house folder, `house.json`, zip, plan, photo, folder, unsupported, and why). The app
  shows that in a whole-window overlay and then does it.

  | Dropped on | What | Result |
  |---|---|---|
  | Home | a `.house` folder | added to the library and opened |
  | Home | `house.json` or a house zip | a new house from it |
  | Home | plans, photos, a folder of them | a new house named after the folder or first file, opened in Sources |
  | a house | plans, photos, folders | added; Sources opens on the first new item |
  | a house | a `.house`, `house.json` or zip | asks whether to open that house instead |

  3D assets and textures (`.glb`, images for materials) go through the same router into
  `assets/` when M6 needs them.
- **`add_sources` made safe to repeat:**
  - a hash per original: the same file again is skipped and reported; the same name with other
    content is kept as `name (2).pdf`
  - ids from a counter in the state, not from `len()`, so removing never reuses an id
  - kind: `auto` looks at the image (PDF, or mostly paper-white and ink → plan; else photo), the
    app can pass the kind, and `sources.set_kind` changes it afterwards
  - HEIC through `pillow-heif` (a new dependency); EXIF orientation applied; the 35 mm focal
    length kept for `calibrate_photo`
  - `sources.remove(id)`; the original file stays unless asked
  - progress per file and per PDF page (`sources.progress` note)
- **Share:** "Share…" writes `<Name>.house.zip` without `.torins/` (the zip promised in 3.2); it
  comes back in through the same drop.
- **Tests:** pytest for duplicates, renames, kind detection on a synthetic line drawing and a
  photo-like image, `set_kind`, removal, and a zip round trip. In e2e a synthetic `dragenter`
  shows the overlay; the import itself runs through a test hook with real paths, because
  synthetic `File` objects have no path.

### 8.5 S3: drawings

One idea carries both kinds: a **sheet** is a drawing at a known scale in the house's own frame.
A cleaned scan and a generated drawing of the same level are then the same rectangle of the
world and can be laid over each other.

**a) Standard sheets from what was loaded**

- **Facts instead of notes:** each page gets `type` (floor plan, section, elevation, site plan,
  detail, text, other), `level`, `facing` for elevations, `title` and the printed `scale`; each
  photo a `subject` (facade and its facing, aerial, interior and its room). Tool
  `classify_source`; the agent fills it in from the contact sheets and the user can correct it
  in a small form. The free-text note stays.
- **`standardize_page`** runs by itself once a page has a scale and an origin. It resamples the
  normalised page into the house frame: plan north up, 100 px per metre in both axes (the 1–2 %
  stretch per axis is corrected here), the origin at a stored pixel, cropped to the ink plus a
  margin, paper flattened to white. Output: `extraction/std/<page>.png` and the transform. It is
  made again when the calibration changes. Sections and elevations work the same way with z up
  and the ±0.00 line as datum.
- **What that buys:** all levels share one pixel grid, so KG, EG and DG stack; overlays need no
  per-page transform; grids for the agent can be labelled in metres.
- **`rectify_page(page, corners)`** removes perspective from a phone photo of a paper plan.
- **`rectify_facade(photo, plane)`** (last step of S3): with a calibrated camera and a wall plane
  (the plane logic of `locate_on_photo`), warp the photo into an orthographic elevation at the
  same 100 px per metre. That is a technical drawing from a picture, and it gives opening
  heights without a section drawing, the open point in M5's status.

**b) Drawings generated from the model**

- **`torins_core/drawings.py`:** model + definition → SVG. Types: `plan` (a level, cut 1.0 m
  above its floor), `section` (a line and a viewing direction), `elevation` (a facing),
  `roof_plan`.
- **Geometry from the solids the GLB builder already makes:** `manifold3d` has `slice`,
  `project` and `trim_by_plane` (checked in the installed version). A slice gives the cut
  polygons, with wall corners and openings exactly as in 3D; trim and project give what lies
  beyond the cut; an elevation is the part outlines painted far to near, which removes hidden
  lines and stays vector. `Part` keeps only triangles per material today and must keep its solid
  too.
- **Symbols from the model, not from the mesh:** door leaf and swing arc, window panes in the
  wall, stair treads with walking line, arrow and cut line (from `stairs.py`), room name and
  area, furniture outlines, the roof outline dashed over a plan, level marks on sections and
  elevations, dimension chains outside (overall, wall segments, openings), north arrow, scale bar.
- **One style** (after ISO 128 / DIN 1356): cut 0.5 mm with filled walls, visible 0.25 mm, beyond
  the cut 0.13 mm dashed, dimensions 0.18 mm; one type family; A4 or A3 at 1:50, 1:100 or 1:200;
  a title block with house, sheet title, scale, date and history version. On screen it follows
  the app theme; print is black on white.
- **How sure:** elements whose `source` is `assumed`, or with low `confidence`, are dashed in a
  second colour, with a legend. The schema field exists already.
- **Linked:** every shape carries its element id, so a click in a drawing selects the same thing
  as in 3D (inspector, Send to agent) and `show` can point into a drawing.

**c) Saved and reloaded**

- **Definitions** in `drawings/drawings.json`: id, type, level or line or facing, scale, paper,
  layers, title. Defaults appear once levels exist: a plan per level, four elevations, one
  section through the stair or the ridge.
- **Output is derived:** rendered again on `model.changed`, cached in `.torins/drawings/`. A
  drawing is therefore never out of date.
- **Keep a copy** freezes the rendered SVG in `drawings/saved/`. It opens unchanged after the
  model has moved on (before and after a renovation).
- **Export:** SVG as it is; PDF through Electron's `printToPDF` at paper size (vector, real
  fonts); all sheets as one set. DXF later through `ezdxf` if someone needs CAD.
- **History:** commit `extraction/sources.json`, `drawings/` and the originals in `sources/`,
  each with a message ("Add 3 photos", "Scale of the EG plan"). Derived images
  (`extraction/pages`, `norm`, `std`) are ignored and rebuilt on open when missing, so a shared
  zip reloads completely. `Project.stacks()` counts only commits that change `house.json`, so
  undo and redo of the model are unaffected.
- **Cache:** `.torins/views` keeps the last 50 images.

**d) Where the user sees it**

- A **Drawings** view next to 3D and Sources. List: floor plans, sections, elevations, kept
  copies. Canvas with the existing zoom and pan. Layers: dimensions, labels, furniture, roof,
  "how sure", and the scan underneath with an opacity slider. A swipe handle compares scan and
  drawing. The level below can be shown as a ghost. A measure tool. Click selects. Corner
  dragging moves here from the Sources overlay (still `move_wall_point`).
- **Sources** keeps the originals and photo calibration. Its plan overlay becomes the same SVG
  from the core, which replaces the line drawing in `Sources.tsx` and the cv2 drawing in
  `overlay_plan`: one renderer for the app, the agents and the exports.
- **Agent tools:** `classify_source`, `standardize_page`, `rectify_page`, `list_drawings`,
  `view_drawing` (the SVG as a PDF with fpdf2, rasterised with pypdfium2), `add_drawing`.

**Steps:** S3a standard sheets, classification and history of sources · S3b plans, the Drawings
view, keep / reload / export · S3c sections, elevations, dimension chains, "how sure", facades
from photos.

**Tests:** a synthetic plan with known skew and stretch (points within 1 px after
`standardize_page`); golden SVGs for `examples/simple_house.json` (plan, section, elevation);
room labels equal polygon areas; every opening id is in the plan; write, reopen, compare bytes;
plan render time inside the 300 ms rebuild budget on the reference house.

### 8.6 S4: guided

- **First run:** three steps on Home: drop your plans and photos, choose your assistant (the
  detected agents, what is missing, where to get it), "Build my house".
- **What's next:** a short list per house, worked out from its state, one button per line: add
  plans → sort the pages → set the scale (2 of 3 plans) → draw the walls → roof and stairs →
  check against photos → furnish.
- **Suggestion chips** above the terminal write a complete request into the agent's input
  through the existing Send to agent path: "Build my house from these plans", "Check the roof
  against this photo", "Paint this room …", "What are you unsure about?". They depend on the
  selection and the open sheet. No second input box (the Ask box lesson in 3.4) and no agent of
  our own.
- **Inspector:** colour and material swatches (`paint_room`, `set_wall_finish`,
  `upsert_material`), number fields with units beside the sliders, rename a room, flip a door,
  delete. A list of levels and rooms that selects and shows on click.
- **Help:** a shortcut sheet, hover hints, and an Undo toast after every change.
- **Still needed for people without a CLI agent:** the built-in agent (3.4, item 2). Not in this
  track.

### 8.7 Agents for this track

Claude Code's usage limit was reached on 2026-11-30, so agent checks in this track use OpenCode
with the owner's local Qwen model. Tried that day with OpenCode 2.1.3 and
`corp-vllm/Qwen3.8-27B-FP8`:

- It read a number, a word and a shape from an image returned by the Torins tool `view_page`
  (content it had never seen as text). Vision through the MCP tools works.
- `TORINS_E2E_AGENT=opencode node test/e2e.mjs` passed: from a mark-up and "paint what I marked
  terracotta" it created the material, painted the wall and sent the `say` summary (about three
  minutes).
- OpenCode calls MCP tools through its own `execute` tool (`tools.torins.view_page(…)`), after
  one or two search calls.
- **Found:** OpenCode's background service keeps the `torins_core.mcp_server` process running
  after the app's terminal closes (one per run). To fix in S0: start OpenCode so that its MCP
  servers end with the terminal, or end them on `project.close`.
- **Not tried yet:** a whole extraction from real scans with this model. That is M5's open item
  and the real test of S3a.

### 8.8 Risks and open questions

| Risk | Mitigation |
|---|---|
| The redesign breaks working flows. | Test ids first; restyle one view at a time with e2e green; screenshots of Home and Drawings (no 3D, so stable across GPUs) compared against stored ones. |
| Hidden-line elevations from solids are slow or have artefacts. | Plans first (a slice is exact and fast). Elevations in S3c with the painted-outline method; the raster method of `project_model` is the fallback. |
| A 27B local model reads scans less well than Claude. | Classification and scale can be set by hand in the UI; standard sheets and metre grids make the reading easier; keep the tools model-independent. |
| Committing originals makes house folders heavier. | Originals are added once and never change; derived images stay out of history. |
| New dependencies (Radix, lucide, Inter, pillow-heif). | Radix, lucide and Inter are MIT / ISC / OFL and small; nothing is fetched at run time, so the CSP stays as it is. pillow-heif ships codec libraries under LGPL/GPL terms: check them before packaging (M8), or read HEIC another way. |

Decided on 2026-11-30: the UI gets English, German and Spanish, after this track (texts go
through one string table from S0 on, so adding the languages is a translation job). Sources get
their own undo in S3a. Licences of the new dependencies are checked before packaging (M8).
