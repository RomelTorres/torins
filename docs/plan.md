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
  PyMuPDF), geometry generation, MCP server. It runs as a long-lived sidecar, warm on startup.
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

Live geometry leaves Blender, but realism is a goal in its own right. There are three quality
tiers over the same model and materials:

1. **Live (walking, editing, 60 fps).**
   - PBR materials from the library: albedo, normal and roughness maps at real-world scale.
   - Image-based lighting with an HDRI, SSAO, soft sun shadows, and tone mapping that matches
     Blender's.
   - Per-room light probes.
   - Lightmaps baked by Blender Cycles in the background after each change settles, then
     swapped in, so interiors get real bounce light.
2. **Photo mode (seconds, in the viewer).** Progressive path tracing in the browser
   (three-gpu-pathtracer) from the current camera. Stop walking and the view sharpens into a
   near-render.
3. **Final stills (Blender Cycles).** Denoised, high samples, with the photo-matched cameras.
   They're used to compare against the real photos and for sharing.

Materials and assets come from one library that both the viewer and Blender read: Poly Haven
(CC0) textures, HDRIs and models; Sketchfab and generated models later. Furniture placed by the
agent is a real asset whenever one matches, and parametric otherwise.

Realism in M1–M5: they already use the PBR pipeline and IBL. M6 adds baking, photo mode and
assets.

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
| M6 | Realism (a core goal; see 3.8): PBR library, real assets, viewer IBL + SSAO + baked lightmaps, path-traced "photo mode" in the viewer, Blender Cycles stills. | "Add a beautiful oak desk" places a real model; walking views look close to the Cycles renders; photo mode next to a real photo is convincing. |
| M7 | Voice: push-to-talk STT, TTS replies. | Hands-free edit while walking. |
| M8 | Packaging: Linux AppImage first, then macOS/Windows; bundled Python; detect Blender; auto-update. | Fresh machine: install → open sample house → chat edit, no terminal needed. |

Suggested order of value: M0–M2 already give a SOMA-like app on top of what works today. M4
and M5 fix the two weakest parts found on the real house (roof, stairs). M6 is where it starts
to look real.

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
| Privacy of documents. | Local-first; the agent sees only tool results; no telemetry by default. |

## 7. Decisions (made 2026-11-30)

1. **Name:** Torins. **License:** MIT.
2. **Shell:** Electron.
3. **Core:** Python (housegen schema, extraction, edit tools, MCP server), bundled with `uv`.
4. **Geometry:** live geometry in the core (manifold3d), with **realism kept as a goal**:
   PBR + IBL live, baked lightmaps, path-traced photo mode and Cycles stills (section 3.8).
5. **Platforms:** Linux first. Windows and macOS must work easily, so CI builds and tests on all
   three from M0: no Linux-only paths or shell scripts, and Python and Blender are found per OS.
   iPhone/iPad isn't possible with Electron. If wanted, a later read-only or walk-through
   viewer could be a web app (the viewer is three.js already) or a small native app.
6. **Agents:** Claude Code and OpenCode first (M2, M3), then Codex and Gemini CLI (configured,
   untested). Terminal first; ACP only if a need appears.
