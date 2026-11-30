"""External agents: which are installed, and how to start each one on a project.

Torins doesn't run its own agent loop for these; it starts the user's agent (their install,
login, model and settings) in a terminal in the project folder, connected to the ``torins`` MCP
server and given the same instructions. Only the torins tools are auto-approved; everything else
follows the agent's own permission rules.
"""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from torins_core.mcp_server import SERVER_NAME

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
- Furniture: pick the kind, a realistic size and a material. Put it at the clicked point when there
  is one; otherwise leave position out so it goes against the nearest wall.
- Coordinates are metres: x east, y north, z up. rotation_deg 0 = the front faces south.
- Use show to point the user at an element. Undo reverts the last change.
- Simple edits need no confirmation. Ask one short question only if a request is ambiguous in a
  way that matters. Reply in one or two short sentences, in the user's language.
"""

PROJECT_IGNORES = ["AGENTS.md", "opencode.json"]


@dataclass
class AgentInfo:
    id: str
    name: str
    command: str | None  # resolved executable, None if not installed
    ready: bool  # Torins can start it (installed and supported)
    note: str = ""


@dataclass
class Launch:
    command: str
    args: list[str]
    cwd: str
    env: dict[str, str] = field(default_factory=dict)


KNOWN = [("claude", "Claude Code", "claude"), ("opencode", "OpenCode", "opencode"), ("codex", "Codex", "codex")]
SUPPORTED = {"claude", "opencode"}


def detect() -> list[AgentInfo]:
    out = []
    for aid, name, exe in KNOWN:
        path = shutil.which(exe)
        note = "" if aid in SUPPORTED else "coming next"
        out.append(AgentInfo(aid, name, path, bool(path) and aid in SUPPORTED, note if path else "not installed"))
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


def prepare(agent: str, root: str | Path) -> Launch:
    """Write the agent's config for this project and return how to start it (in a terminal)."""
    root = Path(root).resolve()
    cmd = mcp_command(root)
    if agent == "claude":
        d = root / ".torins" / "agents"
        d.mkdir(parents=True, exist_ok=True)
        cfg = d / "claude-mcp.json"
        cfg.write_text(json.dumps({"mcpServers": {SERVER_NAME: {"command": cmd[0], "args": cmd[1:]}}}, indent=1), encoding="utf-8")
        exe = shutil.which("claude") or "claude"
        return Launch(
            exe, ["--mcp-config", str(cfg), "--append-system-prompt", AGENT_PROMPT, "--allowedTools", f"mcp__{SERVER_NAME}"], str(root)
        )
    if agent == "opencode":
        _ignore(root)
        cfg = {
            "$schema": "https://opencode.ai/config.json",
            "mcp": {"servers": {SERVER_NAME: {"type": "local", "command": cmd}}},
            "permissions": [{"action": f"{SERVER_NAME}_*", "resource": "*", "effect": "allow"}],
        }
        (root / "opencode.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        (root / "AGENTS.md").write_text("# Torins house project\n\n" + AGENT_PROMPT, encoding="utf-8")
        exe = shutil.which("opencode") or "opencode"
        return Launch(exe, [str(root)], str(root))
    raise ValueError(f"Torins can't start {agent!r} yet (supported: {', '.join(sorted(SUPPORTED))})")


def launch_dict(launch: Launch) -> dict:
    return asdict(launch)
