"""Context tools: what the user is looking at in the Torins window. They work for every agent."""

from __future__ import annotations

import json
from pathlib import Path

from torins_core import bridge
from torins_core.edit import _find
from torins_core.project import Project
from torins_core.tools import ToolError, ToolResult


def get_selection(pj: Project) -> ToolResult:
    """What the user has selected in the Torins window: the element (kind and id), its level, the room
    it is in or that the clicked wall face looks into, and the clicked point. Call this whenever the
    user says "this", "here", "that wall" and the like."""
    sel = bridge.read_state(pj.root).get("selection")
    text = bridge.selection_text(sel)
    return ToolResult(text + ("\n" + json.dumps(sel) if sel else ""))


def show(pj: Project, element_id: str) -> ToolResult:
    """Select an element in the Torins window and turn the view towards it, to point the user at
    something ("this one?") or show the result of a change."""
    _find(pj.load(), element_id)  # raises a helpful error for unknown ids
    bridge.request(pj.root, "show", id=element_id)
    return ToolResult(f"showing {element_id} in the window")


def say(pj: Project, message: str) -> ToolResult:
    """Tell the user, in one short sentence, what you just changed. It is shown in the Torins window
    (and read aloud when voice is on). Call it once after a change, not for every step."""
    message = " ".join(message.split())[:300]
    if not message:
        raise ToolError("message is empty")
    bridge.request(pj.root, "say", text=message)
    return ToolResult("shown to the user")


def get_markup(pj: Project, number: int | None = None) -> ToolResult:
    """A mark-up the user drew on the Torins view and sent to you ("[Markup 2]"): the view image with
    their red marks, and the elements under the marks (kind, id, room, point). Without a number: the
    latest one. Use the element list for ids; the image shows what they mean."""
    m = bridge.read_markup(pj.root, number)
    if not m:
        raise ToolError("no mark-up " + (str(number) if number else "yet"))
    img = Path(m["image"])
    return ToolResult(bridge.markup_text(m), images=[img] if img.exists() else [])


CONTEXT_TOOLS = {f.__name__: f for f in (get_selection, get_markup, show, say)}
