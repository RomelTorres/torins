"""Parameters: sizes the user changes with a slider, without asking the agent again.

A parameter sets each of its targets to ``offset + scale * value``: one slider can make a table
wider and deeper and move its chairs along, or raise a wall and the window in it. The agent makes
one when the user asks for something adjustable ("make the table size adjustable"); the user then
drags it in the Adjust tab. Each drag is one validated change in the history, like any other.
"""

from __future__ import annotations

import re

from torins_core.edit import _find, _free_id, _save, label
from torins_core.project import Project
from torins_core.tools import ToolError, ToolResult

_STEP = {"m": 0.01, "deg": 1.0, "": 1.0}


def _path(field: str) -> list[str | int]:
    if not re.fullmatch(r"[a-z_][a-z0-9_]*(\.\d+)*", field):
        raise ToolError(f"field {field!r}: a name, then optional .N indices (e.g. 'width', 'size.0', 'polygon.2.1')")
    return [int(p) if p.isdigit() else p for p in field.split(".")]


def _get(e: dict, field: str) -> float:
    cur = e
    try:
        for k in _path(field):
            cur = cur[k]
    except (KeyError, IndexError, TypeError):
        raise ToolError(f"no field {field!r} on {e.get('id', 'this element')}") from None
    if isinstance(cur, bool) or not isinstance(cur, (int, float)):
        raise ToolError(f"{field!r} of {e.get('id')} is not a number (it is {cur!r})")
    return float(cur)


def _set(e: dict, field: str, v: float) -> None:
    *head, last = _path(field)
    cur = e
    for k in head:
        cur = cur[k]
    if isinstance(cur, tuple):  # never from JSON, but be safe
        raise ToolError(f"cannot set {field!r}")
    cur[last] = int(round(v)) if isinstance(cur[last], int) and not isinstance(cur[last], bool) and float(v).is_integer() else round(v, 6)


def _param(m: dict, param_id: str) -> dict:
    for p in m.get("parameters", []):
        if p["id"] == param_id:
            return p
    names = ", ".join(f"{p['id']} ({p['name']})" for p in m.get("parameters", [])) or "none yet"
    raise ToolError(f"no parameter {param_id!r}; parameters: {names}")


def apply(m: dict, param_id: str, value: float) -> tuple[dict, list[str]]:
    """Set a parameter in the model dict (in place). Returns (parameter, targets that are gone)."""
    p = _param(m, param_id)
    value = min(max(float(value), p["min"]), p["max"])
    gone = []
    for t in p["targets"]:
        try:
            e = _find(m, t["element"])[1]
        except ToolError:
            gone.append(t["element"])
            continue
        _set(e, t["field"], t.get("offset", 0.0) + t.get("scale", 1.0) * value)
    p["value"] = round(value, 6)
    return p, gone


def _fmt(v: float, unit: str) -> str:
    return f"{v:.2f} m" if unit == "m" else f"{v:g}°" if unit == "deg" else f"{v:g}"


def add_parameter(
    pj: Project,
    name: str,
    targets: list[dict],
    min: float,
    max: float,
    unit: str = "m",
    step: float | None = None,
    value: float | None = None,
) -> ToolResult:
    """Make a size adjustable with a slider in the Torins window, so the user can try values without
    asking you again. Do it when they ask for something adjustable ("make the table size adjustable",
    "I want to try different window heights"), and offer it after a change they may want to fine-tune.

    name: what the user sees, e.g. "Dining table width". unit: "m", "deg" or "" (a count).
    targets: the fields the slider moves, each {"element": id, "field": path, "scale": 1}. The path is
    a field name with optional indices: "width", "height", "sill_height", "size.0" (furniture width),
    "size.1" (depth), "position.0" (x), "position.1" (y), "start.0", "polygon.2.1", "pitch_deg",
    "wall_height" (a level). Each field becomes offset + scale * value; the offset is worked out from
    the current model, so nothing moves when the parameter is made. Use scale 0.5 for something
    that should move half as far (a chair on one side of a table that grows on both sides), -0.5 for
    the other side, and 0 never.
    value: the parameter's current value; by default the first target's current field value (that
    target then needs scale 1). min, max: the slider's range, around sensible real sizes.
    """
    m = pj.load()
    if not targets:
        raise ToolError("targets is empty: name at least one {'element': id, 'field': path}")
    if unit not in _STEP:
        raise ToolError("unit is 'm', 'deg' or ''")
    if not min < max:
        raise ToolError("min must be below max")
    norm = []
    for t in targets:
        if not isinstance(t, dict) or "element" not in t or "field" not in t:
            raise ToolError(f"each target is {{'element': id, 'field': path, 'scale': number}}, got {t!r}")
        scale = float(t.get("scale", 1.0))
        if scale == 0:
            raise ToolError(f"target {t['element']}.{t['field']}: scale 0 never moves it; leave it out")
        e = _find(m, t["element"])[1]
        norm.append({"element": t["element"], "field": t["field"], "scale": scale, "cur": _get(e, t["field"])})
    if value is None:
        if norm[0]["scale"] != 1:
            raise ToolError("give value (the current size) when the first target's scale is not 1")
        value = norm[0]["cur"]
    value = float(value)
    if not min <= value <= max:
        raise ToolError(f"value {value:g} is outside {min:g}..{max:g}: widen the range")
    pid = _free_id(m, "param_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30])
    p = {
        "id": pid,
        "name": " ".join(name.split())[:60],
        "value": value,
        "min": float(min),
        "max": float(max),
        "step": float(step) if step else _STEP[unit],
        "unit": unit,
        "targets": [
            {"element": t["element"], "field": t["field"], "scale": t["scale"], "offset": round(t["cur"] - t["scale"] * value, 6)}
            for t in norm
        ],
    }
    m.setdefault("parameters", []).append(p)
    _save(pj, m, f"Made “{p['name']}” adjustable", f"add parameter {pid}: {p}")
    moved = ", ".join(f"{t['element']}.{t['field']}" for t in p["targets"])
    return ToolResult(
        f"parameter {pid} “{p['name']}” = {_fmt(value, unit)} ({_fmt(min, unit)}..{_fmt(max, unit)}), moves {moved}. "
        "The user finds the slider under Adjust in the side panel."
    )


def set_parameter(pj: Project, parameter_id: str, value: float) -> ToolResult:
    """Set a parameter (a slider in the Adjust tab) to a value: all its targets move along."""
    m = pj.load()
    before = _param(m, parameter_id)["value"]
    p, gone = apply(m, parameter_id, value)
    if p["value"] == before:
        raise ToolError(f"nothing changed: {p['name']} is already {_fmt(before, p['unit'])}")
    _save(pj, m, f"{p['name']} {_fmt(before, p['unit'])} → {_fmt(p['value'], p['unit'])}", f"set parameter {parameter_id} = {p['value']}")
    note = f" (gone from the model, skipped: {', '.join(gone)})" if gone else ""
    return ToolResult(f"{p['name']} = {_fmt(p['value'], p['unit'])}{note}")


def remove_parameter(pj: Project, parameter_id: str) -> ToolResult:
    """Remove a slider from the Adjust tab. The model stays as it is."""
    m = pj.load()
    p = _param(m, parameter_id)
    m["parameters"] = [x for x in m["parameters"] if x["id"] != parameter_id]
    _save(pj, m, f"“{p['name']}” no longer adjustable", f"remove parameter {parameter_id}")
    return ToolResult(f"removed parameter {parameter_id}")


def describe_parameters(m: dict) -> list[str]:
    """Lines for summary: each parameter with what it moves."""
    out = []
    for p in m.get("parameters", []):
        moved = ", ".join(
            f"{label(m, t['element']) if _exists(m, t['element']) else t['element'] + ' (gone)'} {t['field']}" for t in p["targets"]
        )
        out.append(
            f"- {p['id']} “{p['name']}” = {_fmt(p['value'], p['unit'])} ({_fmt(p['min'], p['unit'])}..{_fmt(p['max'], p['unit'])}): {moved}"
        )
    return out


def _exists(m: dict, i: str) -> bool:
    try:
        _find(m, i)
        return True
    except ToolError:
        return False


PARAM_TOOLS = {f.__name__: f for f in (add_parameter, set_parameter, remove_parameter)}
