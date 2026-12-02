"""External agents: which are installed, and how to start each one on a project.

Torins doesn't run its own agent loop for these; it starts the user's agent (their install,
login, model and settings) in a terminal in the project folder, connected to the ``torins`` MCP
server and given the same instructions. Only the torins tools are auto-approved; everything else
follows the agent's own permission rules.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

SERVER_NAME = "torins"

AGENT_PROMPT = """\
You are working on a 3D model of a real house in Torins. The owner sees the house in the Torins
window next to you, walks through it, and clicks things. Change the house only with the torins
tools: they validate every change, the window rebuilds by itself, and each change can be undone.
Never edit house.json directly.

How to work:
- When the user says "this", "here", "that wall" and similar, call get_selection first. For a
  wall it tells you which room the clicked face looks into.
- Don't guess ids: use summary (once per conversation) and describe.
- Paint or finish a whole room with paint_room. For one wall face use set_wall_finish with
  side = the room id that face looks into.
- For a new colour or finish, call upsert_material first, with a descriptive id (paint_sage_green,
  oak_parquet, terrazzo_grey) and realistic values: hex colour, roughness, and a pattern with real
  sizes for wood, tiles or bricks.
- Real (scanned) materials: search_materials by words, then use_material. When a photo shows the
  surface (facade brick, render, roof tiles), use match_material with a crop of just that surface:
  it ranks materials by how alike they look and gives the photo's colour for match_color.
- Furniture: pick the kind, a realistic size and a material. Put it at the clicked point when there
  is one; otherwise leave position out so it goes against the nearest wall.
- Coordinates are metres: x east, y north, z up. rotation_deg 0 = the front faces south.
- Roofs: add_house_roof puts one hip, gable, shed or flat roof over the whole house (any
  right-angled outline, from the walls; a garage can be left out and get its own); add_roof
  covers one rectangle. Change them with update_element (pitch_deg, ridge_z, eave_z ...).
  add_skylight for roof windows, add_pillar, add_wall, set_ground + add_entrance_steps when the
  floor is above the garden, set_notes for the house's notes.
- Many changes at once: add_furniture_list, update_elements (ids, or a kind such as "windows"),
  add_openings (doors/windows at plan points; the wall and offset are found). model_schema lists
  the model's fields: never look for source code.
- Stairs: add_stair from a walking line; then fit_stair_well and check_stair. Report failed
  checks to the user rather than hiding them.
- Plans and photos ("[Plan page d0p10 ...]", "[Photo ph0 ...]"): the extraction tools read them
  (list_sources, view_page, overlay_plan, calibrate_photo, project_model, locate_on_photo ...).
  Call extraction_guide first when asked to extract a house or check it against photos. The
  user sees the same overlays in the Sources view and may drag wall corners there. Look at
  pages and photos only through view_page / view_photo (any image format), build first and
  refine after, and never install packages or write your own image analysis: stay in the
  house folder and these tools.
- Use show to point the user at an element. Undo reverts the last change.
- A message may contain "[Selected: wall w3, face in Living room]": that is what the user has
  selected in the window, i.e. what "this" and "here" mean (get_selection has the details).
- "[Markup 2: ...]" means the user drew on the view: call get_markup(2) to see the image and the
  elements under their marks, and treat those as what they mean.
- After you change the house, call say once with a one-sentence summary for the user (it is shown
  in the window and, with voice on, read aloud), e.g. "The north wall of the living room is now
  sage green."
- Simple edits need no confirmation. When something open changes the result a lot (before a
  build from plans: storeys, roof shape, which size is right), ask once with ask_user: up to four
  questions with answers the user clicks, your recommendation marked. Never ask a second round
  before the user has seen a result; choose sensible defaults for the rest and name them.
- When the user wants to try sizes ("make the table adjustable", "different window heights"), or
  after a change they may want to fine-tune, add_parameter gives them a slider (Adjust tab) that
  can move several fields at once: a table's width and the chairs beside it.
- Reply in one or two short sentences, in the user's language.
"""

PROJECT_IGNORES = ["AGENTS.md", "opencode.json", "GEMINI.md", ".gemini/"]
SETTINGS = "settings.json"  # in .torins/: per house, per machine


@dataclass
class AgentInfo:
    id: str
    name: str
    command: str | None  # resolved executable, None if not installed
    ready: bool  # installed and Torins knows how to start it
    note: str = ""  # "not installed", "untested" ...
    can_resume: bool = False  # a previous session in this house can be continued


@dataclass
class Launch:
    command: str
    args: list[str]
    cwd: str
    env: dict[str, str] = field(default_factory=dict)


# id, name, executable, verified with Torins
KNOWN = [
    ("claude", "Claude Code", "claude", True),
    ("opencode", "OpenCode", "opencode", True),
    ("codex", "Codex", "codex", False),
    ("gemini", "Gemini CLI", "gemini", False),
]
RESUMABLE = {"claude", "opencode", "codex"}


# ------------------------------------------------------------------ per-house settings


def default_settings() -> dict:
    """default_agent "" = follow the app-wide choice (the app keeps that; a house may override it)."""
    return {"default_agent": "", "preapprove_tools": True}


def load_settings(root: str | Path) -> dict:
    p = Path(root) / ".torins" / SETTINGS
    try:
        return {**default_settings(), **json.loads(p.read_text(encoding="utf-8"))}
    except (OSError, json.JSONDecodeError):
        return default_settings()


def save_settings(root: str | Path, changes: dict) -> dict:
    unknown = set(changes) - set(default_settings())
    if unknown:
        raise ValueError(f"unknown settings: {sorted(unknown)}")
    s = {**load_settings(root), **changes}
    if s["default_agent"] and s["default_agent"] not in {k[0] for k in KNOWN}:
        raise ValueError(f"unknown agent {s['default_agent']!r}")
    d = Path(root) / ".torins"
    d.mkdir(exist_ok=True)
    (d / SETTINGS).write_text(json.dumps(s, indent=1), encoding="utf-8")
    return s


def _state_path(root: Path) -> Path:
    return root / ".torins" / "agents" / "state.json"


def _started(root: Path) -> set[str]:
    try:
        return set(json.loads(_state_path(root).read_text(encoding="utf-8")).get("started", []))
    except (OSError, json.JSONDecodeError):
        return set()


def _mark_started(root: Path, agent: str) -> None:
    p = _state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"started": sorted(_started(root) | {agent})}), encoding="utf-8")


# ------------------------------------------------------------------ detection and launch


def detect(root: str | Path | None = None) -> list[AgentInfo]:
    """Installed agents. TORINS_AGENTS=claude,opencode limits the offer ("none": no agents)."""
    started = _started(Path(root).resolve()) if root else set()
    only = os.environ.get("TORINS_AGENTS")
    allowed = None if only is None else {a.strip() for a in only.split(",")}
    out = []
    for aid, name, exe, verified in KNOWN:
        path = shutil.which(exe) if allowed is None or aid in allowed else None
        note = "not installed" if not path else ("" if verified else "untested")
        out.append(AgentInfo(aid, name, path, bool(path), note, aid in started and aid in RESUMABLE))
    return out


def mcp_command(root: Path) -> list[str]:
    """How an agent starts the torins MCP server: this Python, which has torins_core."""
    return [sys.executable, "-m", "torins_core.mcp_server", str(root)]


def _ignore(root: Path) -> None:
    gi = root / ".gitignore"
    have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    missing = [p for p in PROJECT_IGNORES if p not in have]
    if missing:
        gi.write_text("\n".join(have + missing) + "\n", encoding="utf-8")


def _instructions(root: Path, name: str) -> None:
    (root / name).write_text("# Torins house project\n\n" + AGENT_PROMPT, encoding="utf-8")


def prepare(agent: str, root: str | Path, resume: bool = False) -> Launch:
    """Write the agent's config for this house and return how to start it (in a terminal).

    ``resume`` continues the agent's last conversation in this house."""
    root = Path(root).resolve()
    cmd = mcp_command(root)
    settings = load_settings(root)
    pre = bool(settings["preapprove_tools"])
    exe = shutil.which(dict((k[0], k[2]) for k in KNOWN).get(agent, agent)) or agent
    resume = resume and agent in RESUMABLE and agent in _started(root)
    _ignore(root)
    if agent == "claude":
        d = root / ".torins" / "agents"
        d.mkdir(parents=True, exist_ok=True)
        cfg = d / "claude-mcp.json"
        cfg.write_text(json.dumps({"mcpServers": {SERVER_NAME: {"command": cmd[0], "args": cmd[1:]}}}, indent=1), encoding="utf-8")
        args = ["--mcp-config", str(cfg), "--append-system-prompt", AGENT_PROMPT]
        args += ["--allowedTools", f"mcp__{SERVER_NAME}"] if pre else []
        args += ["--continue"] if resume else []
        launch = Launch(exe, args, str(root))
    elif agent == "opencode":
        cfg: dict = {"$schema": "https://opencode.ai/config.json", "mcp": {"servers": {SERVER_NAME: {"type": "local", "command": cmd}}}}
        if pre:
            cfg["permissions"] = [{"action": f"{SERVER_NAME}_*", "resource": "*", "effect": "allow"}]
        (root / "opencode.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        _instructions(root, "AGENTS.md")
        # --standalone: a private server that ends with the terminal. With OpenCode's shared background
        # service the torins MCP server would outlive the app (one stray process per session).
        launch = Launch(exe, ["--standalone"] + (["--continue"] if resume else []) + [str(root)], str(root))
    elif agent == "codex":  # untested: config overrides on the command line (TOML values), AGENTS.md
        _instructions(root, "AGENTS.md")
        args = ["resume", "--last"] if resume else []
        args += [
            "-c",
            f"mcp_servers.{SERVER_NAME}.command={json.dumps(cmd[0])}",
            "-c",
            f"mcp_servers.{SERVER_NAME}.args={json.dumps(cmd[1:])}",
        ]
        launch = Launch(exe, args, str(root))
    elif agent == "gemini":  # untested: project .gemini/settings.json, GEMINI.md
        d = root / ".gemini"
        d.mkdir(exist_ok=True)
        (d / "settings.json").write_text(
            json.dumps({"mcpServers": {SERVER_NAME: {"command": cmd[0], "args": cmd[1:], "trust": pre}}}, indent=1), encoding="utf-8"
        )
        _instructions(root, "GEMINI.md")
        launch = Launch(exe, [], str(root))
    else:
        raise ValueError(f"Torins doesn't know how to start {agent!r} (known: {', '.join(k[0] for k in KNOWN)})")
    _mark_started(root, agent)
    return launch


def launch_dict(launch: Launch) -> dict:
    return asdict(launch)
