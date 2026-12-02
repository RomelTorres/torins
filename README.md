<p align="center"><img src="logo/torins-lockup.png" alt="Torins" width="420"></p>

<h3 align="center">Your house in 3D, built from its floor plans and photos<br>by the AI agent you already use.</h3>

<p align="center">Walk through it, light it like a photo, and change it by asking.</p>

<p align="center">
  <a href="https://github.com/RomelTorres/torins/releases/latest"><img alt="Download" src="https://img.shields.io/github/v/release/RomelTorres/torins?include_prereleases&label=download&color=b5523b"></a>
  <a href="https://github.com/RomelTorres/torins/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/RomelTorres/torins/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Linux, macOS, Windows" src="https://img.shields.io/badge/Linux%20%C2%B7%20macOS%20%C2%B7%20Windows-555">
  <img alt="English, Deutsch, Español" src="https://img.shields.io/badge/English%20%C2%B7%20Deutsch%20%C2%B7%20Espa%C3%B1ol-555">
  <a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-555"></a>
</p>

<p align="center">
  <a href="https://romeltorres.github.io/torins/"><b>Website</b></a> &nbsp;·&nbsp;
  <a href="#download"><b>Download</b></a> &nbsp;·&nbsp;
  <a href="#what-it-does">What it does</a> &nbsp;·&nbsp;
  <a href="#getting-started">Getting started</a> &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;·&nbsp;
  <a href="docs/plan.md">Roadmap</a>
</p>

<p align="center"><img src="docs/media/orbit.webp" alt="The sample house in Torins, seen from all sides" width="820"></p>

Torins is a desktop app for the house you live in, or the one you are about to buy. Drop in the
floor plans (a PDF from the architect, an estate agent's coloured plan, a phone photo of a paper
one) and a few photos of the outside. Then your agent builds the model: **Claude Code**,
**OpenCode** (with any model, local ones too), Codex or Gemini CLI. Torins runs it in a terminal
beside the 3D view and gives it about 70 tools, from reading a plan's scale to fitting a camera
to your photo.

<table>
<tr>
<td width="33%" align="center"><b>1 · Drop in the plans</b><br><sub>PDFs, scans, phone photos and pictures of the house. Any format, AVIF and HEIC too.</sub></td>
<td width="33%" align="center"><b>2 · Your agent builds it</b><br><sub>It measures the plans: scale, walls, doors and windows, rooms, then the roof and stairs.</sub></td>
<td width="33%" align="center"><b>3 · Walk, light, change</b><br><sub>Click anything and say what you want. Every change is in the history and can be undone.</sub></td>
</tr>
</table>

Everything stays on your computer. A house is a folder with a JSON model and its own history.

## What it does

<table>
<tr>
<td width="50%"><img src="docs/media/agent.webp" alt="Asking Claude Code to paint a wall"></td>
<td width="50%"><img src="docs/media/walk.webp" alt="Walking through the house"></td>
</tr>
<tr>
<td valign="top"><b>Change it by asking.</b> Click a wall and say "paint this sage green", or draw on the view and say "a desk here". The agent edits the model and the view rebuilds as it goes.</td>
<td valign="top"><b>Walk through it.</b> Rooms at eye height, real floor and wall materials (photo-scanned, at their true size), doors and windows where the plan has them.</td>
</tr>
<tr>
<td><img src="docs/media/ask.jpg" alt="The assistant's questions with answers to click"></td>
<td><img src="docs/media/adjust.webp" alt="A slider makes the dining table longer and the chairs move along"></td>
</tr>
<tr>
<td valign="top"><b>It asks before it guesses.</b> When the plans leave something open that matters (a storey, the roof, two sizes that disagree), the agent asks once, with answers to click and its suggestion chosen already.</td>
<td valign="top"><b>Try sizes with a slider.</b> Say "make the table adjustable" and drag. One slider can move several things: the table grows, its chairs follow. Each try is one step in the history.</td>
</tr>
<tr>
<td><img src="docs/media/plans.webp" alt="A PDF floor plan, the model Claude Code built laid over it, then the house in 3D"></td>
<td><img src="docs/media/photo.webp" alt="Photo mode: path-traced light settling"></td>
</tr>
<tr>
<td valign="top"><b>From plans to a model.</b> The plan above is <a href="examples/sunny-bungalow-plans.pdf">a PDF</a>; Claude Code built this house from it in under six minutes. Each page's scale, walls, doors, windows and rooms are measured from the drawing, then laid over it to check.</td>
<td valign="top"><b>Light like a photo.</b> Photo mode path-traces the view inside the app. With <a href="https://www.blender.org">Blender</a> installed (optional), Torins also bakes daylight into the rooms and renders stills.</td>
</tr>
</table>

**Roofs and stairs** too: hip, gable, shed and flat roofs over any right-angled outline, valleys
and garages included; stairs with landings or winders, checked against the usual building rules.

## Download

| System | Installer |
|---|---|
| **Windows** 10 / 11 | [`Torins-…-win-x64.exe`](https://github.com/RomelTorres/torins/releases/latest) |
| **macOS** (Apple silicon) | [`Torins-…-mac-arm64.dmg`](https://github.com/RomelTorres/torins/releases/latest) |
| **Linux** (x64) | [`.AppImage`](https://github.com/RomelTorres/torins/releases/latest) for any distribution, or [`.deb`](https://github.com/RomelTorres/torins/releases/latest) for Debian / Ubuntu |

The installers carry everything Torins needs, its own Python included. They are not signed yet,
so the first start takes one extra step:

<details>
<summary><b>Windows</b>: SmartScreen warns once</summary>

SmartScreen says "Windows protected your PC". Click *More info*, then *Run anyway*.
</details>

<details>
<summary><b>macOS</b>: one command after installing</summary>

Open the dmg and drag Torins to Applications, then run once in Terminal:

```sh
xattr -dr com.apple.quarantine /Applications/Torins.app
```

Otherwise macOS refuses an unsigned app downloaded from the internet.
</details>

<details>
<summary><b>Linux</b>: make the AppImage executable, or install the deb</summary>

```sh
chmod +x Torins-*.AppImage && ./Torins-*.AppImage   # Ubuntu 22.04 and later: sudo apt install libfuse2
sudo apt install ./Torins-*.deb                      # or the deb
```
</details>

### You also need an agent

Torins starts the agent you have installed, with your own login and settings. Install at least
one; Torins finds it by itself.

| Agent | Install | Notes |
|---|---|---|
| [Claude Code](https://docs.claude.com/en/docs/claude-code) | `npm install -g @anthropic-ai/claude-code` | The best results so far. |
| [OpenCode](https://opencode.ai) | `npm install -g opencode-ai` | Any provider, local models too (tested with Qwen 3.8 27B). |
| Codex, Gemini CLI | their usual install | Set up, not tested much yet. |

Without an agent you can still open houses, walk through them, edit by hand in the inspector, and
use photo mode. Already use **Claude Desktop, Cursor or VS Code**? The dock's settings have
*Use Torins from another app*: the MCP entry to paste there. Keep Torins open and it shows the
other app's changes as they happen.

## Getting started

1. Start Torins and press **Try the sample house**. Drag to orbit, double-click a floor to walk
   there, press **Photo** for a path-traced picture.
2. Make your own: **New house**, then drop the floor plans and photos onto the window.
3. Pick your agent in the dock at the bottom and say *"Build the house from the plans."* It
   follows the guide Torins gives it: sort the pages, set the scale, walls, rooms, roof, then a
   check against the photos. A house takes about 15 minutes with Claude Code.
4. Look at the result in **Sources**, where the model is laid over each plan and photo. Click
   anything wrong and tell the agent, or drag wall corners yourself.

<details open>
<summary><b>Tips</b></summary>

| | How |
|---|---|
| **Point instead of describing** | Select something and press **Send to assistant** (<kbd>Ctrl</kbd>/<kbd>⌘</kbd> <kbd>Enter</kbd>), or press **Mark up**, draw on the view, and send the drawing. |
| **History** | Every change in plain words. Undo and redo work for the agent's edits too; click an entry to see the house as it was then, and **Restore** it if you like. Nothing is lost. |
| **Adjust** | The sliders the agent made for you. Ask for more: "make the window heights in the living room adjustable". |
| **Look around** | **Measure** (<kbd>M</kbd>) gives the distance between two points; **Views** looks from above or straight from a side; **Roof** and **Furniture** hide what is in the way. |
| **Export** | The 3D model as GLB for Blender, a picture, the drawings as PDF, or the whole house as one zip to share. |
| **Language** | English, Deutsch, Español. Torins follows your system; change it under Settings › Language. The requests it suggests to the agent are in that language too. |
| **Your files** | A house is an ordinary folder (`My house.house/`): `house.json`, your plans and photos, and a git history. Copy it, back it up, open it in another Torins. |

</details>

## How it works

```
 ┌──────────── Torins (Electron) ─────────────┐
 │ 3D view (three.js) · inspector · history   │        your agent in a terminal
 │ sources · photo mode · agent terminals ────┼──────▶ (Claude Code, OpenCode, …)
 └───────────────┬────────────────────────────┘              │
                 │ JSON-RPC                                  │ MCP: the torins tools
         ┌───────▼───────────────────────────────────────────▼───┐
         │ torins-core (Python): the house model and its checks,  │
         │ plan and photo tools, geometry and glTF, roofs,        │
         │ stairs, materials, history (git)                       │
         └────────────────────────────────────────────────────────┘
```

- **Torins has no AI of its own.** It runs the agent you choose and gives it an MCP server with
  tools for every step: reading pages, calibrating, building walls straight from plan pixels,
  fitting rooms, roofs, stairs, materials and furniture, and checks against the plan and photos.
  Each change is validated, committed to the house's history and shown live.
- **It measures; the agent decides.** Plans are mostly lines, and judging lines by eye gets
  lengths wrong. The tools measure the drawing (scale, wall lines, the gaps that are doors and
  windows), so even a small local model can build a house.
- **Nothing leaves your machine** except what your agent sends to its own model provider, and
  materials downloaded from [Poly Haven](https://polyhaven.com) or [ambientCG](https://ambientcg.com)
  (CC0) when you pick one that is not built in.
- Any MCP-capable agent can use the tools: `python -m torins_core.mcp_server path/to/My.house`.

## Status

Torins is young. Everything above works and is tested on Linux, macOS and Windows. Extraction is
best on clean architect plans and still improving on hand-drawn and estate-agent plans. What is
done and what comes next is in [docs/plan.md](docs/plan.md).

Bug reports and ideas are welcome in the [issues](https://github.com/RomelTorres/torins/issues).
To build from source or contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits

Materials and skies: [Poly Haven](https://polyhaven.com) and [ambientCG](https://ambientcg.com)
(CC0). Geometry: [manifold](https://github.com/elalish/manifold). Path tracing:
[three-gpu-pathtracer](https://github.com/gkjohnson/three-gpu-pathtracer). PDF pages:
[pypdfium2](https://github.com/pypdfium2-team/pypdfium2) (PDFium). Drawings as PDF:
[fpdf2](https://github.com/py-pdf/fpdf2).

Inspired by [SOMA](https://github.com/Kai-Jungsthoefel/SOMA) by Kai Jungsthöfel, a desktop app
for designing parts in CadQuery together with a coding agent. Its way of putting the agent next
to the model, questions with answers to click, parameter sliders, the history you can look back
through and restore, measuring, views, one Export menu, "use it from another app" and the How it
works help shaped the same features in Torins (the design only: no SOMA code is used). SOMA
builds any part from your words, sketches and photos, and even
[a furnished flat from a floor plan sketch](https://somacad.app/guides/3d-floor-plan-from-sketch/);
Torins does one thing, houses from their plans and photos, with tools that measure the plans.

## License

[MIT](LICENSE)
