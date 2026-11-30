"""The app bridge: how agents (in their own processes) see and steer the open Torins window.

Plain files in the project's ``.torins/`` folder, so it works the same on every OS and for every
agent, including one running in a terminal:

* ``app.json``      written by the app (sidecar): the current selection, enriched with its room
* ``requests/*.json`` written by tools (``show``): picked up by the sidecar, sent to the window
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

APP = "app.json"
REQUESTS = "requests"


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


def request(root: Path, kind: str, **params) -> None:
    d = _dir(root) / REQUESTS
    d.mkdir(exist_ok=True)
    p = d / f"{time.time_ns()}-{uuid.uuid4().hex[:6]}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"kind": kind, **params}), encoding="utf-8")
    tmp.replace(p)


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
