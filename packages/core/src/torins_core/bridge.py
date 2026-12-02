"""The app bridge: how agents (in their own processes) see and steer the open Torins window.

Plain files in the project's ``.torins/`` folder, so it works the same on every OS and for every
agent, including one running in a terminal:

* ``app.json``      written by the app (sidecar): the current selection, enriched with its room
* ``requests/*.json`` written by tools (``show``): picked up by the sidecar, sent to the window
* ``answers/<id>.json`` written by the app: the user's answers to an ``ask_user`` card
* ``markups/N.png`` + ``N.json``  the user's mark-ups (view snapshot with drawings, and the
  elements under the marks), sent to an agent with "Send to agent"
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

APP = "app.json"
REQUESTS = "requests"
MARKUPS = "markups"
ANSWERS = "answers"


def _dir(root: Path) -> Path:
    d = Path(root) / ".torins"
    d.mkdir(exist_ok=True)
    return d


def write_state(root: Path, selection: dict | None) -> None:
    p = _dir(root) / APP
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"selection": selection, "updated": time.time()}), encoding="utf-8")
    tmp.replace(p)


def read_state(root: Path) -> dict:
    try:
        return json.loads((_dir(root) / APP).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"selection": None}


def request(root: Path, kind: str, **params) -> Path:
    """Queue a request for the window; returns its file, which is gone once the app took it."""
    d = _dir(root) / REQUESTS
    d.mkdir(exist_ok=True)
    p = d / f"{time.time_ns()}-{uuid.uuid4().hex[:6]}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"kind": kind, **params}), encoding="utf-8")
    tmp.replace(p)
    return p


def write_answer(root: Path, ask_id: str, answers: list, dismissed: bool = False) -> None:
    """The user's answers to an ask_user card (written by the app)."""
    d = _dir(root) / ANSWERS
    d.mkdir(exist_ok=True)
    p = d / f"{ask_id}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"answers": answers, "dismissed": dismissed}), encoding="utf-8")
    tmp.replace(p)


def take_answer(root: Path, ask_id: str) -> dict | None:
    p = _dir(root) / ANSWERS / f"{ask_id}.json"
    try:
        out = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    p.unlink(missing_ok=True)
    return out


def take_requests(root: Path) -> list[dict]:
    d = _dir(root) / REQUESTS
    out = []
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
        p.unlink(missing_ok=True)
    return out


def selection_text(sel: dict | None) -> str:
    if not sel:
        return "Nothing is selected in the Torins window."
    parts = [f"{sel.get('kind', '?')} {sel.get('id', '?')}"]
    if sel.get("level"):
        parts.append(f"on level {sel['level']}")
    if sel.get("room"):
        parts.append(f"in room {sel['room']}" + (f" ({sel['room_name']})" if sel.get("room_name") else ""))
    if sel.get("face_room"):
        parts.append(f"the clicked face looks into room {sel['face_room']}")
    if sel.get("point"):
        parts.append("clicked at x={:.2f} y={:.2f} z={:.2f}".format(*sel["point"]))
    return "Selected: " + ", ".join(parts)


def save_markup(root: Path, png: bytes, elements: list[dict], note: str = "") -> dict:
    """Store a mark-up; returns {number, image, elements}. Numbers count up per house."""
    d = _dir(root) / MARKUPS
    d.mkdir(exist_ok=True)
    n = 1 + max((int(p.stem) for p in d.glob("*.json") if p.stem.isdigit()), default=0)
    img = d / f"{n}.png"
    img.write_bytes(png)
    info = {"number": n, "image": str(img), "elements": elements, "note": note, "time": time.time()}
    (d / f"{n}.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    return info


def read_markup(root: Path, number: int | None = None) -> dict | None:
    d = _dir(root) / MARKUPS
    nums = sorted(int(p.stem) for p in d.glob("*.json") if p.stem.isdigit()) if d.exists() else []
    if not nums:
        return None
    n = nums[-1] if number is None else number
    try:
        return json.loads((d / f"{n}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def markup_text(m: dict) -> str:
    """One line per marked element: what the user drew on, most-marked first."""
    lines = [f"Mark-up {m['number']}: the user drew on the Torins view (image attached; red marks)."]
    if m.get("note"):
        lines.append(f"Their note: {m['note']}")
    els = m.get("elements") or []
    if els:
        lines.append("Elements under the marks (most marked first):")
        for e in els:
            where = f", face in {e['face_room']}" if e.get("face_room") else (f", in {e['room']}" if e.get("room") else "")
            pt = e.get("point")
            at = f" at ({pt[0]:.2f}, {pt[1]:.2f}, {pt[2]:.2f})" if pt else ""
            lines.append(f"- {e.get('kind')} {e.get('id')}{where}{at}" + (f" [{e['shape']}]" if e.get("shape") else ""))
    else:
        lines.append("The marks are not on any element (e.g. on the sky or ground around the house).")
    return "\n".join(lines)
