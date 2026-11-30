"""Editing tools: small, validated changes to a house model.

Each tool loads the model, changes it, and saves it through the Project, which validates the
whole house and commits the change, so ``undo`` / ``redo`` work. Their signatures and docstrings
become the tool schemas for every agent.
"""

from __future__ import annotations

import json
import math

import numpy as np

from torins_core import roofs, stairs
from torins_core.project import DETAIL, Project, ProjectError
from torins_core.schema import DEFAULT_MATERIALS
from torins_core.tools import ToolError, ToolResult, run_tool


def _save(pj: Project, model: dict, what: str, detail: str | None = None) -> None:
    """``what``: a sentence for the user (the history entry); ``detail``: the exact change."""
    try:
        pj.save(model, f"{what}\n\n{DETAIL}: {detail}" if detail else what)
    except ProjectError as e:
        raise ToolError(str(e)) from e


# --------------------------------------------------------------------------- geometry helpers


def _inside(p, poly) -> bool:
    x, y = p
    c = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[i - 1]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def _area_centroid(poly):
    a = cx = cy = 0.0
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        cr = x1 * y2 - x2 * y1
        a += cr
        cx += (x1 + x2) * cr
        cy += (y1 + y2) * cr
    a /= 2
    return abs(a), (cx / (6 * a), cy / (6 * a)) if a else poly[0]


def wall_side_spans(level: dict, wall: dict, step: float = 0.05) -> dict[str, list[tuple[str | None, float, float]]]:
    """Rooms along each side of a wall: {'left': [(room_id|None, from_m, to_m), ...], 'right': [...]}."""
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    L = math.hypot(x2 - x1, y2 - y1) or 1.0
    nx, ny = -(y2 - y1) / L, (x2 - x1) / L
    n = max(2, int(L / step))
    out = {}
    for side, sgn in (("left", 1), ("right", -1)):
        off = wall["thickness"] / 2 + 0.08
        spans: list[list] = []
        for i in range(n):
            d = (i + 0.5) * L / n
            p = (x1 + (x2 - x1) * d / L + sgn * nx * off, y1 + (y2 - y1) * d / L + sgn * ny * off)
            room = next((r["id"] for r in level.get("rooms", []) if _inside(p, r["polygon"])), None)
            if spans and spans[-1][0] == room:
                spans[-1][2] = (i + 1) * L / n
            else:
                spans.append([room, i * L / n, (i + 1) * L / n])
        out[side] = [tuple(s_) for s_ in spans]
    return out


def wall_sides(level: dict, wall: dict) -> dict[str, str | None]:
    """The main room each side of a wall faces ({'left': room_id|None, 'right': ...})."""
    out = {}
    for side, spans in wall_side_spans(level, wall).items():
        rooms = [s_ for s_ in spans if s_[0]]
        out[side] = max(rooms, key=lambda s_: s_[2] - s_[1])[0] if rooms else None
    return out


def split_wall(level: dict, wall: dict, at: list[float]) -> list[dict]:
    """Split a wall at distances from its start; openings move to the piece they sit on."""
    L = math.hypot(wall["end"][0] - wall["start"][0], wall["end"][1] - wall["start"][1])
    cuts = [0.0] + sorted(c for c in at if 0.05 < c < L - 0.05) + [L]
    if len(cuts) == 2:
        return [wall]
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    P = lambda d: [round(x1 + (x2 - x1) * d / L, 4), round(y1 + (y2 - y1) * d / L, 4)]
    pieces = []
    for i, (a, b) in enumerate(zip(cuts, cuts[1:], strict=False)):
        w = json.loads(json.dumps(wall))
        w.update(id=f"{wall['id']}_{chr(97 + i)}", start=P(a), end=P(b))
        pieces.append((w, a, b))
    for o in level.get("openings", []):
        if o["wall_id"] == wall["id"]:
            for w, a, b in pieces:
                if a - 1e-6 <= o["offset"] <= b + 1e-6:
                    if o["offset"] - o["width"] / 2 < a - 1e-6 or o["offset"] + o["width"] / 2 > b + 1e-6:
                        raise ToolError(f"cannot split {wall['id']} at a room boundary: opening {o['id']} straddles it")
                    o["wall_id"], o["offset"] = w["id"], round(o["offset"] - a, 4)
                    break
    i = level["walls"].index(wall)
    level["walls"][i : i + 1] = [w for w, _, _ in pieces]
    return [w for w, _, _ in pieces]


def _find(model: dict, element_id: str):
    """(collection name, element dict, level dict | None) for any id in the model."""
    for lv in model["levels"]:
        if lv["id"] == element_id:
            return "level", lv, lv
        for coll in ("walls", "openings", "rooms", "furniture", "stairs"):
            for e in lv.get(coll, []):
                if e["id"] == element_id:
                    return coll, e, lv
    for coll in ("roofs", "panels", "cameras"):
        for e in model.get(coll, []):
            if e["id"] == element_id:
                return coll, e, None
    if element_id in model.get("materials", {}):
        return "materials", model["materials"][element_id], None
    raise ToolError(f"no element with id {element_id!r} (use summary to list ids)")


# --------------------------------------------------------------------------- words for people

_KIND = {"walls": "wall", "openings": "opening", "rooms": "room", "furniture": "furniture", "stairs": "stair", "roofs": "roof"}
_FIELD = {"sill_height": "sill", "open_angle_deg": "opening", "rotation_deg": "rotation", "pitch_deg": "pitch", "pitch2_deg": "back pitch",
          "ridge_z": "ridge", "eave_z": "eaves", "eave_z2": "back eaves", "tread_thickness": "tread", "steps": "risers",
          "wall_height": "wall height", "base_color": "colour"}  # fmt: skip


_METRES = {"height", "thickness", "width", "base", "rise", "elevation"}


def pretty(ident: str) -> str:
    """paint_sage_green -> 'sage green paint' is too clever; 'paint sage green' reads fine."""
    return str(ident).replace("_", " ").strip()


def _compass(dx: float, dy: float) -> str:
    if abs(dx) > abs(dy):
        return "East" if dx > 0 else "West"
    return "North" if dy > 0 else "South"


def _room_name(lv: dict | None, room_id: str | None) -> str | None:
    r = next((r for r in (lv or {}).get("rooms", []) if r["id"] == room_id), None)
    return (r.get("name") or pretty(r["id"])) if r else None


def _wall_label(lv: dict, w: dict, face_room: str | None = None) -> str:
    sides = wall_sides(lv, w)
    rooms = [r for r in ([face_room] if face_room else [sides.get("left"), sides.get("right")]) if r]
    mid = ((w["start"][0] + w["end"][0]) / 2, (w["start"][1] + w["end"][1]) / 2)
    if len(rooms) == 2 and rooms[0] != rooms[1]:
        return f"Wall between {_room_name(lv, rooms[0])} and {_room_name(lv, rooms[1])}"
    if rooms:
        r = next(r for r in lv["rooms"] if r["id"] == rooms[0])
        _, c = _area_centroid(r["polygon"])
        return f"{_compass(mid[0] - c[0], mid[1] - c[1])} wall of {_room_name(lv, rooms[0])}"
    return f"Wall on {lv.get('name') or lv['id']}"


def label(model: dict, element_id: str, face_room: str | None = None) -> str:
    """What a person would call an element: "North wall of Living room", "Window in Kitchen"."""
    try:
        coll, e, lv = _find(model, element_id)
    except ToolError:
        return pretty(element_id)
    if coll == "level":
        return e.get("name") or pretty(e["id"])
    if coll == "rooms":
        return e.get("name") or pretty(e["id"])
    if coll == "walls":
        return _wall_label(lv, e, face_room)
    if coll == "openings":
        w = next((w for w in lv.get("walls", []) if w["id"] == e["wall_id"]), None)
        rooms = [r for r in dict.fromkeys(wall_sides(lv, w).values()) if r] if w else []
        what = {"door": "Door", "window": "Window"}.get(e.get("type"), "Opening")
        if len(rooms) == 2:
            return f"{what} between {_room_name(lv, rooms[0])} and {_room_name(lv, rooms[1])}"
        return f"{what} in {_room_name(lv, rooms[0])}" if rooms else f"{what} on {lv.get('name') or lv['id']}"
    if coll == "furniture":
        what = (e.get("description") or e.get("kind") or "furniture").capitalize()
        room = _room_name(lv, e.get("room_id"))
        return f"{what} in {room}" if room else what
    if coll == "stairs":
        return f"Stair on {lv.get('name') or lv['id']}"
    if coll == "roofs":
        return f"{e.get('kind', 'face').capitalize()} roof" if e.get("kind", "face") != "face" else "Roof face"
    if coll == "materials":
        return e.get("name") or pretty(element_id)
    return f"{_KIND.get(coll, coll[:-1]).capitalize()} {pretty(element_id)}"


def _value(v) -> str:
    if isinstance(v, bool) or v is None:
        return {True: "yes", False: "no", None: "default"}[v]
    if isinstance(v, int | float):
        return f"{v:.2f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)
    return pretty(v) if isinstance(v, str) else "…"


def _unit(key: str, v) -> str:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return ""
    if key.endswith("_deg"):
        return "°"
    return " m" if key in _METRES or key.endswith(("_z", "_z2", "_height", "_thickness", "_m")) else ""


def _change_sentence(model: dict, element_id: str, before: dict, fields: dict) -> str:
    who = label(model, element_id)
    simple = [k for k, v in fields.items() if isinstance(v, str | int | float | bool) or v is None]
    if 1 <= len(fields) <= 2 and len(simple) == len(fields):
        bits = (f"{_FIELD.get(k, pretty(k))} {_value(before.get(k))} → {_value(fields[k])}{_unit(k, fields[k])}" for k in fields)
        return f"{who}: " + ", ".join(bits)
    return f"{who}: changed {', '.join(_FIELD.get(k, pretty(k)) for k in fields)}"


def _room(model, room_id):
    coll, r, lv = _find(model, room_id)
    if coll != "rooms":
        raise ToolError(f"{room_id!r} is a {coll[:-1]}, not a room")
    return r, lv


def _materials(model) -> dict:
    return {**{k: v.model_dump() for k, v in DEFAULT_MATERIALS.items()}, **model.get("materials", {})}


def _mat(model, mat_id):
    if mat_id not in _materials(model):
        raise ToolError(f"unknown material {mat_id!r}: create it first with upsert_material (list: summary)")


# --------------------------------------------------------------------------- tools


def summary(pj: Project) -> ToolResult:
    """Overview of the house: levels, rooms (id, name, area, floor/ceiling material, wall colours),
    furniture, and all materials. Call this first."""
    m = pj.load()
    lines = [f"house {m.get('name')!r} (model version {pj.version})"]
    for lv in m["levels"]:
        lines.append(
            f"\nlevel {lv['id']} {lv.get('name', '')!r}: floor at {lv.get('elevation', 0):+.2f} m, walls {lv.get('wall_height')} m"
        )
        faces: dict[str, set] = {}
        for w in lv.get("walls", []):
            for side, room in wall_sides(lv, w).items():
                if room:
                    faces.setdefault(room, set()).add((w.get("finish") or {}).get(side, "paint_white"))
        for r in lv.get("rooms", []):
            area, _ = _area_centroid(r["polygon"])
            lines.append(
                f"  room {r['id']} {r['name']!r}: {area:.1f} m2, floor={r.get('floor_material')}, "
                f"ceiling={r.get('ceiling_material')}, walls={sorted(faces.get(r['id'], []))}" + (" (outdoor)" if r.get("outdoor") else "")
            )
        for f in lv.get("furniture", []):
            lines.append(
                f"  furniture {f['id']} ({f.get('kind', 'box')}) in {f.get('room_id')}: {f['description']!r} "
                f"at {f['position'][:2]} size {f['size']} material={f.get('material')}"
            )
    lines.append(
        "\nmaterials: "
        + ", ".join(
            f"{k} ({v.get('name') or ''} {v.get('base_color')}{' ' + v['pattern'] if v.get('pattern', 'none') != 'none' else ''})"
            for k, v in _materials(m).items()
        )
    )
    return ToolResult("\n".join(lines))


def describe(pj: Project, element_id: str) -> ToolResult:
    """Full JSON of one element (wall, opening, room, furniture, roof, material ...) plus context:
    for a wall, the room on each side; for a room, its walls and which side faces the room."""
    m = pj.load()
    coll, e, lv = _find(m, element_id)
    out = {"kind": coll, "level": lv["id"] if lv else None, "element": e}
    if coll == "walls":
        out["faces"] = wall_sides(lv, e)
    if coll == "rooms":
        out["walls"] = [
            {"wall": w["id"], "side": s, "finish": (w.get("finish") or {}).get(s, "paint_white")}
            for w in lv.get("walls", [])
            for s, r in wall_sides(lv, w).items()
            if r == e["id"]
        ]
        out["area_m2"], out["centroid"] = _area_centroid(e["polygon"])
    if coll == "stairs":
        out["checks"] = stairs.checks(e, lv, m)
    return ToolResult(json.dumps(out, separators=(",", ":")))


def upsert_material(
    pj: Project,
    material_id: str,
    base_color: str,
    name: str = "",
    roughness: float = 0.5,
    metallic: float = 0.0,
    pattern: str = "none",
    pattern_size: list[float] | None = None,
    secondary_color: str | None = None,
    mortar_color: str | None = None,
    mortar_m: float | None = None,
) -> ToolResult:
    """Create or replace a material. base_color is hex '#rrggbb'. pattern: none | brick | tile | planks,
    with pattern_size [unit width, unit height] in metres (oak planks [1.2, 0.18], tiles [0.3, 0.3],
    bricks [0.24, 0.0715]); secondary_color varies the units; mortar_color/mortar_m is the joint."""
    m = pj.load()
    spec = {"name": name or material_id, "base_color": base_color, "roughness": roughness, "metallic": metallic, "pattern": pattern}
    if pattern_size:
        spec["pattern_size"] = pattern_size
    for k, v in (("secondary_color", secondary_color), ("mortar_color", mortar_color), ("mortar_m", mortar_m)):
        if v is not None:
            spec[k] = v
    existed = material_id in m.setdefault("materials", {})
    m["materials"][material_id] = spec
    _save(
        pj,
        m,
        f"{'Changed' if existed else 'New'} material: {name or pretty(material_id)}",
        f"{'update' if existed else 'add'} material {material_id}",
    )
    return ToolResult(f"{'updated' if existed else 'added'} material {material_id}: {spec}")


def paint_room(pj: Project, room_id: str, material_id: str, surface: str = "walls") -> ToolResult:
    """Apply a material to a room's surface: 'walls' (every wall face that faces the room),
    'floor' or 'ceiling'."""
    m = pj.load()
    _mat(m, material_id)
    r, lv = _room(m, room_id)
    if surface == "floor":
        r["floor_material"] = material_id
        n = 1
    elif surface == "ceiling":
        r["ceiling_material"] = material_id
        n = 1
    elif surface == "walls":
        n = 0
        for w in list(lv.get("walls", [])):
            for side, spans in wall_side_spans(lv, w).items():
                mine = [s_ for s_ in spans if s_[0] == room_id]
                if not mine:
                    continue
                L = spans[-1][2]
                if any(s_[0] not in (room_id, None) for s_ in spans):  # wall shared with other rooms: split it
                    cuts = {round(c, 3) for s_ in mine for c in (s_[1], s_[2]) if 0.05 < c < L - 0.05}
                    pieces = split_wall(lv, w, sorted(cuts))
                else:
                    pieces = [w]
                for pw in pieces:
                    if any(s_[0] == room_id for s_ in wall_side_spans(lv, pw)[side] if s_[2] - s_[1] > 0.1):
                        pw.setdefault("finish", {"left": "paint_white", "right": "paint_white"})[side] = material_id
                        n += 1
                break
    else:
        raise ToolError("surface must be walls, floor or ceiling")
    if n == 0:
        raise ToolError(f"no wall faces found facing room {room_id}")
    _save(pj, m, f"{r.get('name') or pretty(room_id)}: {surface} now {pretty(material_id)}", f"{room_id} {surface} -> {material_id}")
    return ToolResult(f"{room_id}: {surface} set to {material_id} ({n} face{'s' if n != 1 else ''})")


def set_wall_finish(pj: Project, wall_id: str, side: str, material_id: str) -> ToolResult:
    """Set the material of one face of one wall. side: left | right | both, or a room id to pick
    the face that looks into that room (easiest when the user clicked a wall inside a room)."""
    m = pj.load()
    _mat(m, material_id)
    coll, w, lv = _find(m, wall_id)
    if coll != "walls":
        raise ToolError(f"{wall_id!r} is not a wall")
    sides = wall_sides(lv, w)
    if side in ("left", "right"):
        chosen = [side]
    elif side == "both":
        chosen = ["left", "right"]
    else:
        chosen = [s for s, r in sides.items() if r == side]
        if not chosen:
            raise ToolError(f"wall {wall_id} does not face room {side!r}; its sides face {sides}")
    fin = w.setdefault("finish", {"left": "paint_white", "right": "paint_white"})
    for s in chosen:
        fin[s] = material_id
    face = sides[chosen[0]] if len(chosen) == 1 else None
    _save(pj, m, f"{_wall_label(lv, w, face)}: now {pretty(material_id)}", f"wall {wall_id} {'+'.join(chosen)} -> {material_id}")
    return ToolResult(f"wall {wall_id}: {', '.join(f'{s} (faces {sides[s]})' for s in chosen)} -> {material_id}")


def add_furniture(
    pj: Project,
    room_id: str,
    kind: str,
    description: str,
    size: list[float],
    material_id: str,
    position: list[float] | None = None,
    rotation_deg: float | None = None,
    secondary_material_id: str | None = None,
    furniture_id: str | None = None,
) -> ToolResult:
    """Add a piece of furniture to a room. kind: desk | table | chair | bed | sofa | wardrobe | shelf |
    cabinet | box. size = [width, depth, height] m (desk ~[1.4, 0.7, 0.75], bed [1.6, 2.0, 0.9],
    sofa [2.2, 0.9, 0.85], wardrobe [2.0, 0.6, 2.2]). position = [x, y] footprint centre in plan metres
    (e.g. the point the user clicked); omitted = room centre. rotation_deg: 0 = front faces -y (south),
    90 = front faces +x (east), 180 = north, 270 = west. If omitted, the back is put to the nearest
    wall."""
    m = pj.load()
    _mat(m, material_id)
    if secondary_material_id:
        _mat(m, secondary_material_id)
    r, lv = _room(m, room_id)
    area, c = _area_centroid(r["polygon"])
    x, y = (position or c)[:2]
    if not _inside((x, y), r["polygon"]):
        raise ToolError(f"position {[round(x, 2), round(y, 2)]} is outside room {room_id}")
    W, D, H = size
    if rotation_deg is None or position is None:
        # nearest wall of the room: back against it, front into the room
        best = None
        for i in range(len(r["polygon"])):
            (x1, y1), (x2, y2) = r["polygon"][i], r["polygon"][(i + 1) % len(r["polygon"])]
            L = math.hypot(x2 - x1, y2 - y1)
            if L < W:
                continue
            t = max(0.0, min(1.0, ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / (L * L)))
            px, py = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
            d = math.hypot(x - px, y - py)
            if best is None or d < best[0]:
                best = (d, px, py, x2 - x1, y2 - y1, L)
        if best:
            d, px, py, dx, dy, L = best
            # inward normal (towards the probe point / room centre)
            nx, ny = -dy / L, dx / L
            if (c[0] - px) * nx + (c[1] - py) * ny < 0:
                nx, ny = -nx, -ny
            if rotation_deg is None:
                # front faces the inward normal n: depth axis b = (-sin, cos) = -n
                rotation_deg = math.degrees(math.atan2(nx, -ny)) % 360
            x, y = px + nx * (D / 2 + 0.05), py + ny * (D / 2 + 0.05)
            if position:  # keep the user's point along the wall
                along = ((position[0] - px) * dx + (position[1] - py) * dy) / L
                x, y = x + dx / L * along, y + dy / L * along
    fid = furniture_id or f"{kind}_{room_id}_{len(lv.get('furniture', [])) + 1}"
    item = {
        "id": fid,
        "room_id": room_id,
        "kind": kind,
        "description": description,
        "position": [round(x, 3), round(y, 3), 0.0],
        "rotation_deg": round(rotation_deg or 0.0, 1),
        "size": size,
        "material": material_id,
    }
    if secondary_material_id:
        item["secondary_material"] = secondary_material_id
    lv.setdefault("furniture", []).append(item)
    _save(pj, m, f"Added {label(m, fid)[0].lower()}{label(m, fid)[1:]}", f"add {kind} {fid} to {room_id}")
    return ToolResult(f"added {fid}: {json.dumps(item)}")


def update_element(pj: Project, element_id: str, fields: dict) -> ToolResult:
    """Change fields of any element by id (furniture position/size/rotation/material, an opening's
    width/height/sill_height, a room's name, a wall's height, a material's colour ...).
    Only the given fields change; the whole model is re-validated."""
    m = pj.load()
    coll, e, lv = _find(m, element_id)
    if "id" in fields and fields["id"] != element_id:
        raise ToolError("ids cannot be changed")
    before = {k: e.get(k) for k in fields}
    shown = dict(before)
    if coll == "walls" and "height" in shown and shown["height"] is None:
        shown["height"] = lv.get("wall_height", 2.7)  # the level's default
    e.update(fields)
    _save(pj, m, _change_sentence(m, element_id, shown, fields), f"update {element_id}: {before} -> {fields}")
    return ToolResult(f"updated {coll[:-1] if coll.endswith('s') else coll} {element_id}: {json.dumps(before)} -> {json.dumps(fields)}")


def remove_element(pj: Project, element_id: str) -> ToolResult:
    """Remove a piece of furniture, an opening (door/window), or a wall/room/roof/panel by id."""
    m = pj.load()
    coll, e, lv = _find(m, element_id)
    if coll in ("level", "materials", "cameras"):
        raise ToolError(f"removing a {coll} is not supported here")
    owner = lv if lv is not None else m
    who = label(m, element_id)
    owner[coll] = [x for x in owner[coll] if x["id"] != element_id]
    if coll == "walls":
        owner["openings"] = [o for o in owner.get("openings", []) if o["wall_id"] != element_id]
    _save(pj, m, f"Removed {who[0].lower()}{who[1:]}", f"remove {coll[:-1]} {element_id}")
    return ToolResult(f"removed {coll[:-1]} {element_id}")


def undo(pj: Project) -> ToolResult:
    """Revert the last change (it can be redone)."""
    try:
        return ToolResult(f"undid: {pj.undo()}")
    except ProjectError as e:
        raise ToolError(str(e)) from e


def redo(pj: Project) -> ToolResult:
    """Re-apply the last undone change."""
    try:
        return ToolResult(f"redid: {pj.redo()}")
    except ProjectError as e:
        raise ToolError(str(e)) from e


def _new_id(m: dict, want: str) -> str:
    try:
        _find(m, want)
    except ToolError:
        return want
    raise ToolError(f"id {want!r} is already used")


def add_roof(
    pj: Project,
    roof_id: str,
    kind: str,
    outline: list[list[float]],
    eave_z: float,
    pitch_deg: float | None = None,
    eave_z2: float | None = None,
    pitch2_deg: float | None = None,
    ridge_z: float | None = None,
    ridge_at: float | None = None,
    material_id: str = "roof_tile",
    thickness: float = 0.3,
) -> ToolResult:
    """Add a roof over a rectangle. kind: gable | hip | shed | flat. outline = 4 plan corners [x, y]
    in order, overhangs included (~0.3-0.5 m past the walls). eave_z = height of the roof's top at
    the eaves (wall top + a little). gable: ridge parallel to outline[0]->outline[1], given by
    pitch_deg (typical 30-50) or ridge_z (+ ridge_at, its distance from that side); eave_z2 /
    pitch2_deg for an asymmetric one. hip: pitch_deg (20-35) on all sides. shed: pitch_deg (3-15)
    rising from side 0-1, or eave_z2. flat: just eave_z (use material roof_flat). Walls below are
    trimmed to the roof, so gable walls can be taller."""
    m = pj.load()
    _mat(m, material_id)
    rf = {"id": _new_id(m, roof_id), "kind": kind, "outline": outline, "eave_z": eave_z, "material": material_id, "thickness": thickness}
    for k, v in (("pitch_deg", pitch_deg), ("eave_z2", eave_z2), ("pitch2_deg", pitch2_deg), ("ridge_z", ridge_z), ("ridge_at", ridge_at)):
        if v is not None:
            rf[k] = v
    try:
        info = roofs.describe(rf)
    except roofs.RoofError as e:
        raise ToolError(str(e)) from e
    m.setdefault("roofs", []).append(rf)
    _save(pj, m, f"Added a {kind} roof", f"add {kind} roof {rf['id']}")
    return ToolResult(f"added {kind} roof {rf['id']}: ridge/top {info['top_z']} m, pitch {info['pitch_deg']} deg")


def add_stair(
    pj: Project,
    level_id: str,
    stair_id: str,
    path: list[list[float]],
    rise: float,
    steps: int,
    width: float = 0.9,
    turn: str = "winders",
    style: str = "open",
    railing: str = "right",
    tread_material_id: str = "floor_oak",
) -> ToolResult:
    """Add a stair going up from a level by ``rise`` (to the next level's floor). path = walking
    line (centre) bottom to top as plan points [x, y]; one point per corner (an L has 3 points, a U
    4). It covers one going per riser and ends one going onto the upper floor, so its length should
    be about steps x 0.26 m. steps = number of risers (rise / 0.18). turn at corners: winders |
    landing. style: open | solid. railing: none | left | right | both (seen walking up). Then call
    fit_stair_well so the floor above gets its opening, and check_stair."""
    m = pj.load()
    _mat(m, tread_material_id)
    lv = next((lv for lv in m["levels"] if lv["id"] == level_id), None)
    if lv is None:
        raise ToolError(f"no level {level_id!r}")
    st = {
        "id": _new_id(m, stair_id),
        "path": path,
        "rise": rise,
        "steps": steps,
        "width": width,
        "turn": turn,
        "style": style,
        "railing": railing,
        "tread_material": tread_material_id,
    }
    lv.setdefault("stairs", []).append(st)
    _save(pj, m, f"Added a stair on {label(m, level_id)}", f"add stair {st['id']} on {level_id}")
    return ToolResult(f"added stair {st['id']}\n" + stairs.checks_text(st, lv, m))


def _stair(m: dict, stair_id: str):
    coll, st, lv = _find(m, stair_id)
    if coll != "stairs":
        raise ToolError(f"{stair_id} is a {coll[:-1] if coll.endswith('s') else coll}, not a stair")
    return st, lv


def _upper(m: dict, st: dict, lv: dict) -> dict | None:
    top = lv.get("elevation", 0.0) + st["rise"]
    return next((u for u in m["levels"] if abs(u.get("elevation", 0.0) - top) < 0.1), None)


def check_stair(pj: Project, stair_id: str) -> ToolResult:
    """Check a stair against the usual rules for homes: riser 14–21 cm, going 21–37 cm,
    2·riser + going 59–65 cm, winders ≥ 10 cm at the narrow end, 2.00 m headroom under the floor
    above. Use after adding or changing a stair; fit_stair_well fixes headroom problems."""
    m = pj.load()
    st, lv = _stair(m, stair_id)
    return ToolResult(stairs.checks_text(st, lv, m))


def fit_stair_well(pj: Project, stair_id: str, headroom: float = 2.0) -> ToolResult:
    """Cut the opening the floor above needs over a stair (where there would be less than
    ``headroom`` metres), replacing the old opening over that stair. Call after adding a stair or
    changing its path, width, rise or steps."""
    m = pj.load()
    st, lv = _stair(m, stair_id)
    up = _upper(m, st, lv)
    if up is None:
        raise ToolError(f"no level at {lv.get('elevation', 0) + st['rise']:.2f} m for {stair_id} to arrive at")
    w = stairs.well(st, lv, headroom)
    if not w:
        return ToolResult(f"{stair_id} needs no opening in {up['id']} (enough headroom everywhere)")
    lay = stairs.layout(st, lv.get("elevation", 0.0))
    probe = [tuple(np.mean(t.polygon, axis=0)) for t in lay.treads]
    keep = [o for o in up.get("floor_openings", []) if not any(_inside(p, o) for p in probe)]
    up["floor_openings"] = keep + [w]
    _save(pj, m, f"Fitted the stair opening in {label(m, up['id'])}", f"stair well for {stair_id} in {up['id']}")
    return ToolResult(f"opening in {up['id']} over {stair_id} fitted ({len(w)} corners); " + stairs.checks_text(st, lv, m).splitlines()[-1])


EDIT_TOOLS = {
    f.__name__: f
    for f in (
        summary,
        describe,
        upsert_material,
        paint_room,
        set_wall_finish,
        add_furniture,
        update_element,
        remove_element,
        add_roof,
        add_stair,
        check_stair,
        fit_stair_well,
        undo,
        redo,
    )
}


def run_edit_tool(pj: Project, name: str, args: dict) -> ToolResult:
    return run_tool(EDIT_TOOLS, pj, name, args)
