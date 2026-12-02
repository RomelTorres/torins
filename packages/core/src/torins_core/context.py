"""Context tools: what the user is looking at in the Torins window. They work for every agent."""

from __future__ import annotations

import json
import re
import time
import uuid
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


_RECOMMENDED = re.compile(r"\s*[(\[]?\b(recommended|suggested|empfohlen|recomendad[oa])\b[)\]]?", re.I)
ASK_WAIT = 600.0  # seconds the card stays up; then the agent goes on with its recommendations
ASK_PICKUP = 3.0  # an open window takes a request within a poll (0.3 s)


def ask_user(pj: Project, questions: list[dict]) -> ToolResult:
    """Ask the user up to four questions in the Torins window, each with two to four answers they
    click (they can also type their own), and wait for the answers. Use it before you build, once,
    for what the plans and photos leave open AND what changes the result a lot: which page is which
    level, how many storeys, the roof shape when no elevation or photo shows it, the overall size
    when the drawn and the written sizes disagree. Not for things you can measure or check yourself,
    and never a second round before the user has seen a model: choose sensible defaults for the
    rest and name them in one sentence when you are done.

    questions: [{"question": "...", "options": ["...", "..."], "recommended": 0}], each option a
    few words (or {"label": "...", "description": "..."}); "recommended" is the index of the
    answer you would pick.
    """
    if not isinstance(questions, list) or not 1 <= len(questions) <= 4:
        raise ToolError("questions: a list of 1 to 4 {'question', 'options', 'recommended'}")
    qs = []
    for q in questions:
        if not isinstance(q, dict) or not str(q.get("question", "")).strip():
            raise ToolError(f"each question is {{'question': text, 'options': [2-4 texts], 'recommended': index}}, got {q!r}")
        opts, notes, rec = [], [], q.get("recommended")
        for o in q.get("options") or []:
            # models also send {"label", "description"} and mark their pick in the label
            label, note = (o.get("label") or o.get("text") or "", o.get("description") or "") if isinstance(o, dict) else (o, "")
            label = " ".join(str(label).split())
            if not label:
                continue
            m = _RECOMMENDED.search(label)
            if m:
                label = (label[: m.start()] + label[m.end() :]).strip(" -–:")
                if not isinstance(rec, int):
                    rec = len(opts)
            opts.append(label[:120])
            notes.append(" ".join(str(note).split())[:160])
        if not 2 <= len(opts) <= 4:
            raise ToolError(f"question {q['question']!r}: give 2 to 4 options")
        if isinstance(rec, str):
            rec = next((i for i, o in enumerate(opts) if o.lower() == rec.strip().lower()), None)
        rec = rec if isinstance(rec, int) and not isinstance(rec, bool) and 0 <= rec < len(opts) else None
        qs.append({"question": " ".join(str(q["question"]).split())[:300], "options": opts, "notes": notes, "recommended": rec})
    ask_id = uuid.uuid4().hex[:12]
    req = bridge.request(pj.root, "ask", id=ask_id, questions=qs)
    t0 = time.monotonic()
    while req.exists() and time.monotonic() - t0 < ASK_PICKUP:
        time.sleep(0.1)
    if req.exists():
        req.unlink(missing_ok=True)
        return ToolResult(
            "The Torins window is not open, so nobody saw the questions. Ask them in your chat instead, or go on with your recommendations and name them."
        )
    while time.monotonic() - t0 < ASK_WAIT:
        a = bridge.take_answer(pj.root, ask_id)
        if a is not None:
            break
        time.sleep(0.25)
    else:
        bridge.request(pj.root, "ask_done", id=ask_id)
        return ToolResult(
            "No answer after 10 minutes (the user may be away). Go on with your recommended answers and name them when you are done, so the user can change them."
        )
    if a.get("dismissed"):
        return ToolResult(
            "The user closed the questions without answering: go on with your recommended answers, and name them when you are done."
        )
    lines = ["The user answered:"]
    for q, ans in zip(qs, a.get("answers") or [], strict=False):
        if ans is None or not str(ans).strip():
            pick = "(no answer: use your recommendation)"
        elif ans in q["options"]:
            pick = ans
        else:
            pick = f"in their own words: {str(ans)[:500]}"
        lines.append(f"- {q['question']} → {pick}")
    return ToolResult("\n".join(lines))


CONTEXT_TOOLS = {f.__name__: f for f in (get_selection, get_markup, show, say, ask_user)}
