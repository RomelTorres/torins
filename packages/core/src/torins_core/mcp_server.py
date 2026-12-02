"""The Torins tools as an MCP server (stdio), for any agent: Claude Code, OpenCode, Codex ...

    python -m torins_core.mcp_server PROJECT.house

Tools: the edit tools (validated; every change is a commit, so undo works) plus the context
tools (get_selection, show) that connect the agent to the open Torins window.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from collections.abc import Callable

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from torins_core import __version__
from torins_core.agents import SERVER_NAME
from torins_core.context import CONTEXT_TOOLS
from torins_core.drawings import DRAWING_TOOLS
from torins_core.edit import EDIT_TOOLS
from torins_core.extract import EXTRACT_TOOLS
from torins_core.material_tools import MATERIAL_TOOLS
from torins_core.project import Project
from torins_core.tools import ToolResult, run_tool, tool_specs


def project_tools() -> dict:
    return {**CONTEXT_TOOLS, **EDIT_TOOLS, **EXTRACT_TOOLS, **DRAWING_TOOLS, **MATERIAL_TOOLS}


def build_server(specs: list[dict], runner: Callable[[str, dict], ToolResult], instructions: str | None = None) -> Server:
    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[types.Tool(name=s["name"], description=s["description"], input_schema=s["input_schema"]) for s in specs]
        )

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        res = await anyio.to_thread.run_sync(runner, params.name, dict(params.arguments or {}))
        content: list = [types.TextContent(type="text", text=res.text or "(no output)")]
        for p in res.images:
            content.append(
                types.ImageContent(
                    type="image",
                    data=base64.standard_b64encode(p.read_bytes()).decode(),
                    mime_type="image/jpeg" if p.suffix == ".jpg" else "image/png",
                )
            )
        return types.CallToolResult(content=content, is_error=res.is_error)

    return Server(SERVER_NAME, version=__version__, instructions=instructions, on_list_tools=list_tools, on_call_tool=call_tool)


TOOL_LOG = ".torins/agent-tools.jsonl"  # one line per tool call, for studying how an agent worked
TOOL_LOG_MAX = 20_000_000  # bytes; then the old file is kept as .1


def _short(v, n: int = 400):
    """Arguments for the log: long strings (pasted text, base64) cut, structure kept."""
    if isinstance(v, str):
        return v if len(v) <= n else f"{v[:n]}… ({len(v)} chars)"
    if isinstance(v, dict):
        return {k: _short(x, n) for k, x in v.items()}
    if isinstance(v, list):
        return [_short(x, n) for x in v[:50]] + ([f"… ({len(v)} items)"] if len(v) > 50 else [])
    return v


def logged(runner: Callable[[str, dict], ToolResult], log_file) -> Callable[[str, dict], ToolResult]:
    """runner, writing each call to log_file: time, tool, arguments, duration, error, the start of
    the answer and how many pictures it had. A failing log never fails the call."""

    def run(name: str, args: dict) -> ToolResult:
        t0 = time.time()
        try:
            res = runner(name, args)
        except Exception as e:
            _write(log_file, {"t": t0, "tool": name, "args": _short(args), "ms": round((time.time() - t0) * 1000), "raised": repr(e)[:400]})
            raise
        _write(
            log_file,
            {
                "t": t0,
                "tool": name,
                "args": _short(args),
                "ms": round((time.time() - t0) * 1000),
                "error": bool(res.is_error),
                "text": (res.text or "")[:600],
                "images": len(res.images),
            },
        )
        return res

    return run


LOOKS_BEFORE_NUDGE = 20  # calls at one stage of a build (no walls, no rooms, no roof) before a note


def _stage(model: dict) -> str:
    """How far a house build has come: walls, then rooms, then a roof."""
    levels = model.get("levels", [])
    if not any(lv.get("walls") for lv in levels):
        return "walls"
    if not any(lv.get("rooms") for lv in levels):
        return "rooms"
    if not model.get("roofs"):
        return "roof"
    return "done"


_NUDGE = {
    "walls": (
        "it still has no walls. Stop measuring and build a first model now, then correct it: calibrate_scale"
        " from one known size (a door is about 0.9 m), set_origin(page, origin_px, level_id), detect_walls(page),"
        " then build_from_plan(page, walls='detected', openings='detected')."
    ),
    "rooms": (
        "the walls stand but there are no rooms. Add them now: add_rooms(page, rooms=[{'name': ..., 'at': [x, y]}]),"
        " a point in each room (its label on the plan). Wall details come after the whole house stands."
    ),
    "roof": (
        "walls and rooms stand but there is no roof. Put it on now with add_house_roof (kind from the photos or"
        " your questions; exclude_rooms for a garage with its own roof), then stairs. Small corrections to walls"
        " and openings come after the whole house stands."
    ),
}


WALL_TOOLS = ("detect_walls", "build_from_plan", "write_model")
ROOF_TOOLS = ("add_house_roof", "add_roof", "add_dormer")


def _survey(pj: Project) -> dict | None:
    from torins_core.extract import Sources, survey_gaps

    ws = Sources(pj)
    return survey_gaps(ws) | {"house": ws.state.get("house", ""), "photos": ws.state.get("photos", {})}


def survey_first(pj: Project, name: str) -> str | None:
    """Why a first wall or the first roof must wait: a house with photos is looked at as a whole
    first (every source sorted, what each outside photo shows, the house described), so the roof
    and the rest are built as they are, not guessed and patched after."""
    if name not in WALL_TOOLS + ROOF_TOOLS:
        return None
    model = pj.load()
    if name in WALL_TOOLS and any(lv.get("walls") for lv in model.get("levels", [])):
        return None
    if name in ROOF_TOOLS and model.get("roofs"):
        return None
    g = _survey(pj)
    if not g["photos"]:
        return None
    todo = []
    if g["unsorted"]:
        todo.append(f"look at and classify_source these sources: {', '.join(g['unsorted'])}")
    if g["unread"]:
        todo.append(f"say what these outside photos show (classify_source shows=): {', '.join(g['unread'])}")
    if not g["described"]:
        todo.append("describe_house: the house as the plans and photos show it (each roof, storeys, garage, materials)")
    if not todo:
        return None
    return (
        "Not yet: the house has photos, and they come first, so it is built as it is and not guessed. "
        + "; then ".join(todo)
        + ". Then build."
    )


def roof_check(pj: Project) -> str:
    """After a roof: what the photos say about it, and the check against them."""
    g = _survey(pj)
    if not g["outside"]:
        return ""
    said = [
        f"- {k} ({g['photos'][k].get('type')}{', ' + g['photos'][k]['facing'] if g['photos'][k].get('facing') else ''}): {g['photos'][k]['shows']}"
        for k in g["outside"]
        if g["photos"][k].get("shows")
    ]
    from torins_core.extract import fit_warnings, wall_tops

    eaves = wall_tops(pj.load())
    cams = [k for k in g["outside"] if g["photos"][k].get("camera")]
    fitted = [k for k in cams if not fit_warnings(g["photos"][k], g["photos"][k]["camera"], eaves)]
    poor = [k for k in cams if k not in fitted]
    out = ["", "", "Hold the roof against the house as described and photographed:"]
    if g["house"]:
        out.append(f"- the house: {g['house']}")
    out += said[:8]
    if poor:
        out.append(
            f"- the cameras of {', '.join(poor)} are not to be trusted (poor fit, or a drone camera not looking down from above the"
            " eaves): calibrate them again (floor corners at both ends of the house, guessed heights in free_z) before placing anything from them"
        )
    if fitted:
        out.append(
            f"NEXT: project_model on {', '.join(fitted[:3])}: does the roof sit on the photo's roof? Fix it now, before anything else."
        )
    else:
        out.append(
            f"NEXT: fit a camera to an outside photo now ({', '.join(g['outside'][:3])}): photo_landmarks, calibrate_photo,"
            " refine_photo_camera, then project_model. Fix the roof until it sits on the photo, before anything else."
        )
    return "\n".join(out)


DORMER_WORDS = ("dormer", "gaube", "buhardilla")


def finish_check(pj: Project) -> str:
    """What a house that stands still lacks before it looks like the house: its facade, the
    dormers the agent described, furniture. Empty when nothing is missing."""
    m = pj.load()
    try:
        house = _survey(pj)["house"]
    except Exception:
        house = ""
    todo = []
    from torins_core.geometry import default_face

    bare = 0  # outside faces that show the default render
    for lv in m.get("levels", []):
        for w in lv.get("walls", []):
            fin = w.get("finish") or {}
            bare += sum(1 for side, k in ((1, "left"), (-1, "right")) if not fin.get(k) and default_face(w, lv, side) == "plaster_exterior")
    if not m.get("facade") and bare >= 4:
        todo.append(
            "the facade: every outside wall is still the default render. set_facade(material) in one step (brick_red, plaster_exterior,"
            " or match_material on a photo), set_wall_finish for walls that differ (wood cladding on a gable)"
        )
    holes = sum(len(rf.get("holes") or []) for rf in m.get("roofs", []))
    if any(wd in house.lower() for wd in DORMER_WORDS) and not holes:
        todo.append("the dormers you described: add_dormer for each (its front, cheeks, roof and windows in one step)")
    rooms = [r for lv in m.get("levels", []) for r in lv.get("rooms", []) if r.get("kind") not in ("outdoor", "terrace")]
    furnished = {f.get("room_id") for lv in m.get("levels", []) for f in lv.get("furniture", []) if f.get("room_id")}
    if rooms and not any(lv.get("furniture") for lv in m.get("levels", [])):
        todo.append(
            f"furniture: none in the {len(rooms)} rooms. It is part of the house, not an extra: add_furniture_list level by level"
            " (beds, wardrobes, sofa, dining table, kitchen run, bath), as the interior photos show, else as the plan draws it"
        )
    elif rooms and furnished and len(furnished) < len(rooms) // 2:
        todo.append(f"furniture: only {len(furnished)} of {len(rooms)} rooms have any. add_furniture_list for the rest")
    if not todo:
        return ""
    lines = [
        '[torins] The house stands but is not finished. Do these now, in this turn; do not end with them as a "not done yet" list:'
    ] + [f"- {t}" for t in todo]
    lines.append("- and whatever your description names that the model still lacks (a canopy, chimney, balcony, cladding)")
    if house:
        lines.append(f"The house as you described it: {house}")
    return "\n".join(lines) + "\n\n"


def _unused_photos(pj: Project) -> int:
    """Photos of the house that were never classified nor fitted with a camera (0 when any was used)."""
    try:
        from torins_core.extract import Sources

        photos = Sources(pj).state.get("photos", {})
    except Exception:
        return 0
    if any(p.get("camera") or p.get("type") or p.get("title") for p in photos.values()):
        return 0
    return len(photos)


def nudged(runner: Callable[[str, dict], ToolResult], pj: Project) -> Callable[[str, dict], ToolResult]:
    """runner, adding a note when an agent keeps working at one stage of a build and does not move on:
    smaller models measure every wall by hand before they commit to anything (39 minutes and 44 calls
    in one run), or polish the walls for an hour and never put the roof on. A whole rough house is
    what the checks need; it is refined from there."""
    state = {"stage": None, "calls": 0, "photos_noted": False, "finish_noted": 0}

    def run(name: str, args: dict) -> ToolResult:
        try:
            stop = survey_first(pj, name)
        except Exception:
            stop = None
        if stop:
            return ToolResult(stop, is_error=True)
        res = runner(name, args)
        try:
            if name in ROOF_TOOLS and not res.is_error:
                res.text = (res.text or "") + roof_check(pj)
            if name == "say" and not state["photos_noted"] and not res.is_error:
                unused = _unused_photos(pj)
                if unused and _stage(pj.load()) == "done":
                    state["photos_noted"] = True
                    res.text = (
                        f"[torins] The house has {unused} photos you have not used. Before you finish, look at them"
                        " (view_photo), classify_source each, and check the model against the outside ones (photo_landmarks,"
                        " calibrate_photo, project_model): roof height and shape, windows and doors as built, the facade.\n\n"
                        + (res.text or "")
                    )
                    return res
            if name in ("say", "set_notes") and state["finish_noted"] < 2 and not res.is_error and _stage(pj.load()) == "done":
                note = finish_check(pj)
                if note:
                    state["finish_noted"] += 1
                    res.text = note + (res.text or "")
                    return res
            stage = _stage(pj.load())
            if stage != state["stage"]:
                state["stage"], state["calls"] = stage, 0
                return res
            state["calls"] += 1
            n = state["calls"]
            if stage == "done" or res.is_error or n < LOOKS_BEFORE_NUDGE or n % 10:
                return res
            if stage == "walls" and survey_first(pj, "build_from_plan"):  # still surveying: that is the step
                return res
        except Exception:  # the note must never break a call
            return res
        res.text = f"[torins] {n} calls at this step of the build, and {_NUDGE[stage]}\n\n" + (res.text or "")
        return res

    return run


def _write(log_file, entry: dict) -> None:
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        if log_file.exists() and log_file.stat().st_size > TOOL_LOG_MAX:
            log_file.replace(log_file.with_name(log_file.name + ".1"))
        with log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


def server_for(root: str) -> Server:
    from torins_core.agents import AGENT_PROMPT

    pj = Project(root)
    tools = project_tools()
    runner = nudged(logged(lambda n, a: run_tool(tools, pj, n, a), pj.root / TOOL_LOG), pj)
    return build_server(tool_specs(tools), runner, AGENT_PROMPT)


async def _main(root: str) -> None:
    server = server_for(root)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python -m torins_core.mcp_server PROJECT.house", file=sys.stderr)
        sys.exit(2)
    anyio.run(_main, sys.argv[1])


if __name__ == "__main__":
    main()
