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
                    faces.setdefault(room, set()).add((w.get("finish") or {}).get(side) or "paint_white")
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
    if m.get("parameters"):
        from torins_core.params import describe_parameters

        lines.append("\nparameters (sliders in the Adjust tab):")
        lines.extend("  " + x for x in describe_parameters(m))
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
            {"wall": w["id"], "side": s, "finish": (w.get("finish") or {}).get(s) or "paint_white"}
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
                        pw.setdefault("finish", {})[side] = material_id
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
    fin = w.setdefault("finish", {})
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
            if _door_in_way(lv, x, y, rotation_deg, W, D):  # slide along the wall, out of the doorway
                ux, uy = dx / L, dy / L
                for k in range(1, int(2 * L / 0.2) + 1):
                    sx = (k // 2 + 1) * 0.2 * (1 if k % 2 else -1)
                    cx, cy = x + ux * sx, y + uy * sx
                    if _inside((cx, cy), r["polygon"]) and not _door_in_way(lv, cx, cy, rotation_deg, W, D):
                        x, y = cx, cy
                        break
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
    door = _door_in_way(lv, x, y, rotation_deg or 0.0, W, D)
    warn = f" WARNING: it stands in the doorway of {door}; move it (update_element position) so the door stays usable" if door else ""
    return ToolResult(f"added {fid}: {json.dumps(item)}{warn}")


def _door_in_way(lv: dict, x: float, y: float, rot: float, W: float, D: float) -> str | None:
    """The door whose way through (its width, 0.8 m out on each side of the wall) a piece of
    furniture centred at (x, y) would stand in."""
    a = math.radians(rot)
    ax, ay, bx, by = math.cos(a), math.sin(a), -math.sin(a), math.cos(a)
    corners = [(x + ax * u + bx * v, y + ay * u + by * v) for u in (-W / 2, W / 2) for v in (-D / 2, D / 2)]
    walls = {w["id"]: w for w in lv.get("walls", [])}
    for o in lv.get("openings", []):
        w = walls.get(o.get("wall_id"))
        if o.get("type") != "door" or not w:
            continue
        (sx, sy), (ex, ey) = w["start"], w["end"]
        L = math.hypot(ex - sx, ey - sy)
        if L < 1e-6:
            continue
        ux, uy = (ex - sx) / L, (ey - sy) / L
        cx, cy = sx + ux * o["offset"], sy + uy * o["offset"]
        hw, hd = o["width"] / 2, 0.8 + w.get("thickness", 0.2) / 2
        # separating axes: the door zone's two axes and the piece's two
        zone = [(cx + ux * s1 * hw - uy * s2 * hd, cy + uy * s1 * hw + ux * s2 * hd) for s1 in (-1, 1) for s2 in (-1, 1)]
        apart = False
        for px_, py_ in ((ux, uy), (-uy, ux), (ax, ay), (bx, by)):
            p1 = [px_ * qx + py_ * qy for qx, qy in corners]
            p2 = [px_ * qx + py_ * qy for qx, qy in zone]
            if max(p1) <= min(p2) + 0.02 or max(p2) <= min(p1) + 0.02:
                apart = True
                break
        if not apart:
            return o["id"]
    return None


def update_element(pj: Project, element_id: str, fields: dict) -> ToolResult:
    """Change fields of any element by id (furniture position/size/rotation/material, an opening's
    width/height/sill_height, a room's name, a wall's height, a material's colour ...). A door's
    "swing": "flip" turns it to open the other way.
    Only the given fields change; the whole model is re-validated."""
    m = pj.load()
    coll, e, lv = _find(m, element_id)
    if "id" in fields and fields["id"] != element_id:
        raise ToolError("ids cannot be changed")
    if fields.get("swing") == "flip" and coll == "openings":  # the other way from how it opens now (unset: into the room)
        from torins_core.geometry import door_swing

        wall = next(w for w in lv.get("walls", []) if w["id"] == e["wall_id"])
        fields = {**fields, "swing": "right" if door_swing(e, wall, lv)[0] == "left" else "left"}
    if coll == "roofs" and e.get("dormer") and set(fields) <= set(DORMER_FIELDS):  # the dormer's own settings
        before = {k: e["dormer"].get(k) for k in fields}
        if note := _rebuild_dormer(m, element_id, fields):
            raise ToolError(note)
        _save(pj, m, f"Dormer {element_id} changed", f"update dormer {element_id}: {before} -> {fields}")
        return ToolResult(f"updated dormer {element_id}: {json.dumps(before)} -> {json.dumps(fields)}, rebuilt")
    before = {k: e.get(k) for k in fields}
    shown = dict(before)
    if coll == "walls" and "height" in shown and shown["height"] is None:
        shown["height"] = lv.get("wall_height", 2.7)  # the level's default
    e.update(fields)
    notes = rebuild_dormers(m, element_id) if coll == "roofs" else []
    _save(pj, m, _change_sentence(m, element_id, shown, fields), f"update {element_id}: {before} -> {fields}")
    text = f"updated {coll[:-1] if coll.endswith('s') else coll} {element_id}: {json.dumps(before)} -> {json.dumps(fields)}"
    dormers = [r["id"] for r in m.get("roofs", []) if (r.get("dormer") or {}).get("on") == element_id]
    if dormers:
        text += f"\ndormers rebuilt to fit: {', '.join(dormers)}"
    return ToolResult("\n".join([text, *notes]))


def remove_element(pj: Project, element_id: str) -> ToolResult:
    """Remove a piece of furniture, an opening (door/window), or a wall/room/roof/panel by id."""
    m = pj.load()
    coll, e, lv = _find(m, element_id)
    if coll in ("level", "materials", "cameras"):
        raise ToolError(f"removing a {coll} is not supported here")
    if coll == "roofs":  # a dormer goes whole; a main roof takes its dormers along
        gone = [r for r in m.get("roofs", []) if r["id"] == element_id and r.get("dormer")]
        gone += [r for r in m.get("roofs", []) if (r.get("dormer") or {}).get("on") == element_id]
        if gone:
            for r in gone:
                _drop_dormer(m, r)
            m["roofs"] = [r for r in m.get("roofs", []) if r["id"] != element_id]
            _save(pj, m, f"Removed {element_id}", f"remove roof {element_id} with dormers {[r['id'] for r in gone]}")
            return ToolResult(
                f"removed {element_id}"
                + (
                    f" and its dormers {', '.join(r['id'] for r in gone if r['id'] != element_id)}"
                    if len(gone) > 1 or gone[0]["id"] != element_id
                    else " (dormer: walls, windows, roof and the hole in the main roof)"
                )
            )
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


def _free_id(m: dict, base: str) -> str:
    """base, or base_2, base_3 ... whichever is free (for parts a tool names itself)."""
    for k in range(1, 1000):
        want = base if k == 1 else f"{base}_{k}"
        try:
            _find(m, want)
        except ToolError:
            return want
    raise ToolError(f"too many elements named {base}")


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
    raised = []
    if kind in ("gable", "shed"):
        lv = _level_under(m, rf, info["top_z"])
        if lv is not None:
            raised = _raise_under(lv, rf, info["top_z"])
    m.setdefault("roofs", []).append(rf)
    _save(pj, m, f"Added a {kind} roof", f"add {kind} roof {rf['id']}")
    text = f"added {kind} roof {rf['id']}: ridge/top {info['top_z']} m, pitch {info['pitch_deg']} deg"
    if raised:
        text += f"\nwalls raised to meet the roof (gable ends): {', '.join(raised)}"
    return ToolResult(text)


def _level_under(m: dict, rf: dict, top_z: float) -> dict | None:
    """The top level with walls under a roof: the one whose gable walls rise to it."""
    fs = roofs.faces(rf)
    best = None
    for lv in m.get("levels", []):
        if lv.get("elevation", 0.0) >= top_z:
            continue
        if any(
            any(_z_on(f, (w["start"][0] + w["end"][0]) / 2, (w["start"][1] + w["end"][1]) / 2) is not None for f in fs)
            for w in lv.get("walls", [])
        ):
            if best is None or lv.get("elevation", 0.0) > best.get("elevation", 0.0):
                best = lv
    return best


def house_outline(level: dict, exclude_rooms=(), cover_rooms=(), overhang: float = 0.5, only_rooms=()) -> list[list[float]]:
    """The plan outline a roof over a level covers: the outside faces of its walls, without the
    rooms in exclude_rooms (a garage under its own roof), with the outdoor rooms in cover_rooms (a
    covered terrace), notches and stubs under 0.6 m smoothed away, grown by the overhang."""
    import manifold3d as m3

    from torins_core import rooms as rm

    region = rm.wall_region(level.get("walls", []))
    if region.is_empty():
        raise ToolError(f"level {level['id']} has no walls to put a roof on")
    filled = rm._union([rm._cs(p) for p in rm._polys(region)])  # the outer contours, holes filled
    fitted = rm.fit(level)
    byid = {r["id"]: r for r in level.get("rooms", [])}
    for rid in list(exclude_rooms) + list(cover_rooms) + list(only_rooms):
        if rid not in byid:
            raise ToolError(f"no room {rid!r} on level {level['id']}; rooms: {', '.join(byid)}")
    if only_rooms:  # just these rooms and the walls around them
        own = rm._union(
            [rm._cs(q) for rid in only_rooms for q in (fitted.get(rid) or {}).get("pieces") or [(fitted.get(rid) or byid[rid])["polygon"]]]
        )
        filled = own.offset(0.6, m3.JoinType.Miter) ^ filled
    for rid in exclude_rooms:
        f = fitted.get(rid) or {"polygon": byid[rid]["polygon"]}
        filled = filled - rm._union([rm._cs(q) for q in f.get("pieces") or [f["polygon"]]])
    for rid in cover_rooms:
        filled = filled + rm._cs(byid[rid]["polygon"])
    j = m3.JoinType.Miter
    filled = filled.offset(-0.3, j).offset(0.3, j)  # the excluded room's outer walls, stubs
    filled = filled.offset(0.3, j).offset(-0.3, j)  # notches
    parts = rm._polys(filled)
    if not parts:
        raise ToolError("nothing left to roof over")
    grown = rm._polys(rm._cs(parts[0]).offset(overhang, j)) if overhang > 0 else parts
    pts = _snap_steps(grown[0])
    # drop collinear corners
    out = []
    for i, q in enumerate(pts):
        a, b = pts[i - 1], pts[(i + 1) % len(pts)]
        if abs((q[0] - a[0]) * (b[1] - a[1]) - (q[1] - a[1]) * (b[0] - a[0])) > 1e-4:
            out.append([round(q[0], 3), round(q[1], 3)])
    return out


def _snap_steps(pts: list, tol: float = 0.12) -> list:
    """Steps smaller than tol in a (nearly) right-angled outline are snapped away: in the
    outline's own frame, x (and y) values closer than tol are set to their mean."""
    q, ang = roofs._frame(pts)
    for ax in (0, 1):
        order = np.argsort(q[:, ax])
        groups, cur = [], [order[0]]
        for k in order[1:]:
            if q[k, ax] - q[cur[-1], ax] < tol:
                cur.append(k)
            else:
                groups.append(cur)
                cur = [k]
        groups.append(cur)
        for g in groups:
            q[g, ax] = float(np.mean(q[g, ax]))
    w = roofs._unframe(q, ang)
    out = []
    for p in w.tolist():
        if not out or math.dist(out[-1], p) > 1e-6:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) < 1e-6:
        out.pop()
    return out


def add_house_roof(
    pj: Project,
    roof_id: str = "roof",
    kind: str = "hip",
    pitch_deg: float | None = None,
    ridge_z: float | None = None,
    overhang: float = 0.5,
    level_id: str = "",
    exclude_rooms: list[str] | None = None,
    cover_rooms: list[str] | None = None,
    only_rooms: list[str] | None = None,
    gable_edges: list[int] | None = None,
    shed_edge: int = 0,
    eave_z: float | None = None,
    material_id: str = "roof_tile",
    thickness: float = 0.3,
) -> ToolResult:
    """One roof over the whole house, its outline taken from the walls: the usual way to roof a
    house, whatever its shape (rectangle, L, T, U; corners must be right angles). kind: hip
    (Walmdach, all sides slope) | gable (Satteldach, "double": two slopes and gable walls at the
    wings' ends) | shed (Pultdach, one slope) | flat. pitch_deg (hip 20-35, gable 30-50, shed
    3-15) or ridge_z. overhang past the walls (0.3-0.8 m). level_id: the top level with walls
    (default). exclude_rooms: rooms under a roof of their own (a garage: then add_roof flat over
    it). cover_rooms: outdoor rooms under this roof (a covered terrace). gable_edges: which
    outline edges are gable ends (see the outline in the reply; default: the ends of the wings).
    shed_edge: the low side. eave_z: default from the wall tops. Gable walls are raised to meet
    the roof. To change it later: update_element, or remove and add again."""
    m = pj.load()
    _mat(m, material_id)
    if kind not in ("hip", "gable", "shed", "flat"):
        raise ToolError(f"kind must be hip, gable, shed or flat, not {kind!r}")
    levels = [lv for lv in m["levels"] if lv.get("walls")]
    if level_id:
        lv = next((x for x in m["levels"] if x["id"] == level_id), None)
        if lv is None:
            raise ToolError(f"no level {level_id!r}; levels: {', '.join(x['id'] for x in m['levels'])}")
    elif levels:
        lv = max(levels, key=lambda x: x.get("elevation", 0.0))
    else:
        raise ToolError("no level has walls yet")
    outline = house_outline(lv, exclude_rooms or [], cover_rooms or [], overhang, only_rooms or [])
    walls = lv.get("walls", [])
    base = lv.get("elevation", 0.0)
    # the eaves sit on the walls under this roof: their usual height (not a gable wall raised
    # for another roof, not a garden wall)
    under = [
        w
        for w in walls
        if _z_on([[*q, 0.0] for q in outline], (w["start"][0] + w["end"][0]) / 2, (w["start"][1] + w["end"][1]) / 2) is not None
    ]
    hs = sorted(round(float(w.get("height") or lv.get("wall_height", 2.7)), 2) for w in (under or walls))
    top = base + max(set(hs), key=lambda h: (sum(1 for x in hs if x == h), -h))
    if pitch_deg is None and ridge_z is None and kind != "flat":
        pitch_deg = {"hip": 25.0, "gable": 38.0, "shed": 8.0}[kind]
    if eave_z is None:
        # the underside meets the outer wall face at the wall top
        t = math.tan(math.radians(pitch_deg)) if pitch_deg else 0.0
        c = math.cos(math.radians(pitch_deg)) if pitch_deg else 1.0
        eave_z = round(top - overhang * t + thickness / c, 3) if kind != "flat" else round(top + thickness, 3)
    rf = {"id": _new_id(m, roof_id), "kind": kind, "outline": outline, "eave_z": eave_z, "material": material_id, "thickness": thickness}
    if kind == "flat":
        rf["trims"] = False  # it sits on its walls; trimming would cut a neighbour's gable wall
    if kind == "flat" and material_id == "roof_tile":
        rf["material"] = "roof_flat" if "roof_flat" in _materials(m) else material_id
    for k, v in (("pitch_deg", pitch_deg), ("ridge_z", ridge_z)):
        if v is not None and kind != "flat":
            rf[k] = v
    if kind == "gable" or (kind == "shed"):
        if kind == "gable" and gable_edges is not None:
            rf["gable_edges"] = gable_edges
        if kind == "shed":
            rf["shed_edge"] = shed_edge
        if kind == "gable" and gable_edges is None and len(outline) == 4:
            rf["gable_edges"] = sorted(roofs._Outline(outline, None, "gable").gables_input())
    try:
        info = roofs.describe(rf)
    except roofs.RoofError as e:
        raise ToolError(f"{e} (outline: {outline})") from e
    raised = []
    if kind in ("gable", "shed"):
        raised = _raise_under(lv, rf, info["top_z"])
    m.setdefault("roofs", []).append(rf)
    _save(pj, m, f"Added a {kind} roof over the house", f"add {kind} roof {rf['id']}")
    edges = "; ".join(f"{i}: {a} -> {outline[(i + 1) % len(outline)]}" for i, a in enumerate(outline))
    lines = [
        f"added {kind} roof {rf['id']} over level {lv['id']}: eaves {eave_z} m, top {info['top_z']} m, pitch {sorted(set(info['pitch_deg']))} deg, {info['faces']} faces",
        f"outline edges ({overhang} m overhang): {edges}",
    ]
    if rf.get("gable_edges") is not None or kind == "gable":
        ge = rf.get("gable_edges")
        if ge is None:
            ge = sorted(roofs._Outline(outline, None, "gable").gables_input())
        lines.append(f"gable ends: edges {ge} (change with gable_edges)")
    if raised:
        lines.append(f"walls raised to meet the roof: {', '.join(raised)}")
    return ToolResult("\n".join(lines))


def _raise_under(lv: dict, rf: dict, top_z: float) -> list[str]:
    """Walls under the roof whose top would leave a gap to it (gable and shed end walls) are
    made tall enough; the roof trims them to its underside."""
    out = []
    base = lv.get("elevation", 0.0)
    want = round(top_z - base + 0.2, 2)
    fs = roofs.faces(rf)
    for w in lv.get("walls", []):
        h = w.get("height") or lv.get("wall_height", 2.7)
        if h >= want:
            continue
        # the roof's underside above the wall's middle: if well above the wall top, raise it
        mx, my = (w["start"][0] + w["end"][0]) / 2, (w["start"][1] + w["end"][1]) / 2
        zs = [_z_on(f, mx, my) for f in fs]
        zs = [z for z in zs if z is not None]
        if zs and min(zs) - rf.get("thickness", 0.3) > base + h + 0.3:
            w["height"] = want
            out.append(w["id"])
    return out


def _z_on(face: list, x: float, y: float) -> float | None:
    """Height of a planar roof face over (x, y), or None when the point is not under it."""
    p = np.asarray(face, dtype=np.float64)
    c = False
    for i in range(len(p)):
        (xa, ya), (xb, yb) = p[i - 1, :2], p[i, :2]
        if (ya > y) != (yb > y) and x < xa + (y - ya) * (xb - xa) / (yb - ya):
            c = not c
    if not c:
        return None
    n = np.cross(p[1] - p[0], p[2] - p[0])
    for k in range(2, len(p) - 1):
        if abs(n[2]) > 1e-9:
            break
        n = np.cross(p[k] - p[0], p[k + 1] - p[0])
    if abs(n[2]) < 1e-9:
        return None
    return float(p[0, 2] - (n[0] * (x - p[0, 0]) + n[1] * (y - p[0, 1])) / n[2])


def _level(m: dict, level_id: str) -> dict:
    lv = next((x for x in m["levels"] if x["id"] == level_id), None)
    if lv is None:
        raise ToolError(f"no level {level_id!r}; levels: {', '.join(x['id'] for x in m['levels'])}")
    return lv


def add_wall(
    pj: Project,
    level_id: str,
    start: list[float],
    end: list[float],
    thickness: float = 0.24,
    height: float | None = None,
    base: float = 0.0,
    material_id: str = "",
    wall_id: str = "w",
) -> ToolResult:
    """Add one wall: a garden wall, a stub, a parapet, a wall the extraction missed. start/end =
    plan points of its centre line [x, y]; height above the level floor (default: the level's
    wall height); base > 0 lifts its bottom (infill above an opening). material_id paints both
    faces (set_wall_finish for one side). Rooms are refitted to the walls on the next model write."""
    m = pj.load()
    lv = _level(m, level_id)
    if math.dist(start, end) < 0.05:
        raise ToolError("start and end are the same point (use add_pillar for a pillar)")
    w = {"id": _free_id(m, wall_id), "start": [float(v) for v in start[:2]], "end": [float(v) for v in end[:2]], "thickness": thickness}
    if height is not None:
        w["height"] = height
    if base:
        w["base"] = base
    if material_id:
        _mat(m, material_id)
        w["finish"] = {"left": material_id, "right": material_id}
    lv.setdefault("walls", []).append(w)
    _save(pj, m, f"Added a wall on {lv.get('name') or lv['id']}", f"add wall {w['id']}")
    return ToolResult(f"added wall {w['id']} ({math.dist(start, end):.2f} m long, {thickness} m thick)")


def add_pillar(
    pj: Project,
    level_id: str,
    at: list[float],
    size: float = 0.36,
    height: float | None = None,
    material_id: str = "brick_red",
    pillar_id: str = "pillar",
) -> ToolResult:
    """Add a square pillar (brick pier, column under a terrace roof or carport) centred at the
    plan point at = [x, y]; size = its side in metres; height above the level floor (default: up
    to the underside of the roof above, or the level's wall height)."""
    m = pj.load()
    lv = _level(m, level_id)
    _mat(m, material_id)
    x, y = float(at[0]), float(at[1])
    z0 = float(lv.get("elevation", 0.0))
    if height is None:
        unders = []
        for rf in m.get("roofs", []):
            for f in roofs.faces(rf):
                z = _z_on(f, x, y)
                if z is not None:
                    pz = np.asarray(f, dtype=np.float64)
                    n = np.cross(pz[1] - pz[0], pz[2] - pz[0])
                    cosn = abs(n[2]) / (np.linalg.norm(n) or 1)
                    unders.append(z - float(rf.get("thickness", 0.3)) / max(cosn, 0.2))
        height = (min(unders) - z0) if unders else float(lv.get("wall_height", 2.7))
    ground = min(z0, float(m.get("ground_elevation", 0.0)))
    top = z0 + height
    h2 = size / 2
    pts = [
        [x - h2, y - h2, round(top, 3)],
        [x + h2, y - h2, round(top, 3)],
        [x + h2, y + h2, round(top, 3)],
        [x - h2, y + h2, round(top, 3)],
    ]
    pid = _new_id(m, pillar_id) if pillar_id != "pillar" else _free_id(m, "pillar")
    m.setdefault("panels", []).append(
        {"id": pid, "points": pts, "thickness": round(top - ground, 3), "material": material_id, "edge_material": material_id}
    )
    _save(pj, m, f"Added a pillar on {lv.get('name') or lv['id']}", f"add pillar {pid}")
    return ToolResult(f"added pillar {pid} ({size} x {size} m, {top - ground:.2f} m tall) at [{x}, {y}]")


def set_notes(pj: Project, notes: list[str], mode: str = "replace") -> ToolResult:
    """The house's notes (what was assumed, what is unsure, sources): mode replace (the whole
    list) or append."""
    m = pj.load()
    meta = m.setdefault("meta", {})
    if mode == "append":
        meta["notes"] = list(meta.get("notes") or []) + list(notes)
    elif mode == "replace":
        meta["notes"] = list(notes)
    else:
        raise ToolError("mode is replace or append")
    _save(pj, m, "Notes updated", "notes")
    return ToolResult(f"{len(meta['notes'])} notes")


def set_ground(pj: Project, ground_elevation: float) -> ToolResult:
    """The garden's height relative to the ground floor (0 = floor at garden level). A house
    whose floor is 3 steps up (about 0.45 m) has ground_elevation -0.45; then add_entrance_steps
    at its doors. Levels below the ground are basements."""
    m = pj.load()
    if not -3.5 <= ground_elevation <= 3.5:
        raise ToolError("ground_elevation is in metres relative to the ground floor (usually -1.0 .. 0)")
    m["ground_elevation"] = ground_elevation
    _save(pj, m, f"Ground at {ground_elevation:+.2f} m", "ground")
    return ToolResult(f"ground at {ground_elevation:+.2f} m (the floor is {-ground_elevation:.2f} m above the garden)")


def add_skylight(
    pj: Project, roof_id: str, at: list[float], width: float = 0.78, length: float = 1.18, skylight_id: str = "skylight"
) -> ToolResult:
    """A roof window: a hole in the roof at plan point at = [x, y] with glass in it, width across
    the slope and length up it (standard sizes 0.55x0.98, 0.78x0.98, 0.78x1.18, 1.14x1.18)."""
    m = pj.load()
    rf = next((r for r in m.get("roofs", []) if r["id"] == roof_id), None)
    if rf is None:
        raise ToolError(f"no roof {roof_id!r}; roofs: {', '.join(r['id'] for r in m.get('roofs', [])) or 'none'}")
    x, y = float(at[0]), float(at[1])
    face = next((f for f in roofs.faces(rf) if _z_on(f, x, y) is not None), None)
    if face is None:
        raise ToolError(f"[{x}, {y}] is not under roof {roof_id}")
    p = np.asarray(face, dtype=np.float64)
    n = np.cross(p[1] - p[0], p[2] - p[0])
    k = 2
    while np.linalg.norm(n) < 1e-9 and k < len(p) - 1:
        n = np.cross(p[k] - p[0], p[k + 1] - p[0])
        k += 1
    n = n / np.linalg.norm(n)
    n = n if n[2] > 0 else -n
    if n[2] > 0.999:
        up, across = np.array([0.0, 1.0, 0.0]), np.array([1.0, 0.0, 0.0])  # a flat roof
    else:
        up = np.array([0.0, 0.0, 1.0]) - n * n[2]
        up /= np.linalg.norm(up)
        across = np.cross(up, n)
    c = np.array([x, y, _z_on(face, x, y)])
    corners = [c + across * sx * width / 2 + up * sy * length / 2 for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    hole = [[round(float(q[0]), 3), round(float(q[1]), 3)] for q in corners]
    rf.setdefault("skylights", []).append(hole)  # the roof cuts it and puts glass in it, wherever the roof moves
    _save(pj, m, f"Added a roof window in {roof_id}", f"add skylight in {roof_id}")
    return ToolResult(f"added a {width} x {length} m roof window in {roof_id} at [{x}, {y}]")


def set_facade(pj: Project, material_id: str) -> ToolResult:
    """The material of the whole outside of the house: every outside wall face without a finish of
    its own (gable walls and dormer fronts too), in one step. E.g. brick_red for red clinker,
    plaster_exterior for render, or a material from use_material / match_material. Single walls
    that differ: set_wall_finish."""
    m = pj.load()
    _mat(m, material_id)
    before = m.get("facade")
    m["facade"] = material_id
    _save(pj, m, f"Facade: now {pretty(material_id)}", f"facade {before} -> {material_id}")
    own = sum(
        1
        for lv in m.get("levels", [])
        for w in lv.get("walls", [])
        if (w.get("finish") or {}).get("left") or (w.get("finish") or {}).get("right")
    )
    note = f" ({own} walls keep a finish of their own: set_wall_finish to change them)" if own else ""
    return ToolResult(f"facade -> {material_id}: every outside wall face without a finish of its own{note}")


DORMER_FIELDS = (
    "level_id",
    "front",
    "front_height",
    "kind",
    "pitch_deg",
    "windows",
    "window_width",
    "window_height",
    "sill_height",
    "cheek_material_id",
)


def add_dormer(
    pj: Project,
    roof_id: str,
    level_id: str,
    front: list[list[float]],
    front_height: float = 2.3,
    kind: str = "shed",
    pitch_deg: float | None = None,
    windows: int = 1,
    window_width: float = 1.0,
    window_height: float = 1.2,
    sill_height: float | None = None,
    cheek_material_id: str = "",
    dormer_id: str = "dormer",
) -> ToolResult:
    """A dormer (Gaube) in one step: its front wall with windows, the two side walls (cheeks), its
    own small roof, and the hole in the main roof under it. front = the two plan points [x, y] of
    the outside face of the dormer front, left and right as seen from outside (often on the outer
    wall line below); front_height = top of the front wall above level_id's floor (the attic);
    kind shed (Schleppgaube, a wide flat dormer, default pitch 12) or gable (Giebelgaube, pitch
    ~40). The dormer runs back into roof_id until its roof meets it. Windows are spread evenly
    over the front; sill_height (above the floor) defaults to just above the main roof. The front
    takes the facade; the cheeks the main roof's material unless cheek_material_id is given.
    The dormer is one element (its id): when roof_id changes it is rebuilt to fit;
    update_element(dormer_id, {"front_height": ...}) changes it, remove_element removes it whole."""
    m = pj.load()
    rf = next((r for r in m.get("roofs", []) if r["id"] == roof_id), None)
    if rf is None:
        raise ToolError(f"no roof {roof_id!r}; roofs: {', '.join(r['id'] for r in m.get('roofs', [])) or 'none'}")
    if rf.get("dormer"):
        raise ToolError(f"{roof_id} is a dormer's roof; give the main roof it sits in")
    spec = {
        "on": roof_id,
        "level_id": level_id,
        "front": [[float(v) for v in q[:2]] for q in front],
        "front_height": float(front_height),
        "kind": kind,
        "pitch_deg": pitch_deg,
        "windows": int(windows),
        "window_width": float(window_width),
        "window_height": float(window_height),
        "sill_height": sill_height,
        "cheek_material_id": cheek_material_id or None,
    }
    did = _free_id(m, dormer_id)
    text = _make_dormer(m, spec, did)
    _save(pj, m, f"Added a {kind} dormer to {roof_id}", f"add dormer {did}")
    return ToolResult(text + "\nCheck it with project_model on a photo that shows it.")


def _make_dormer(m: dict, spec: dict, did: str) -> str:
    """Build the dormer spec describes into m, as roof did with its walls, windows and the hole in
    its main roof. Raises ToolError (m may then be half changed: build on a copy)."""
    rf = next((r for r in m.get("roofs", []) if r["id"] == spec["on"]), None)
    if rf is None:
        raise ToolError(f"no roof {spec['on']!r}")
    kind, front_height, windows = spec["kind"], float(spec["front_height"]), int(spec.get("windows") or 0)
    if kind not in ("shed", "gable"):
        raise ToolError("kind: shed or gable")
    lv = _level(m, spec["level_id"])
    f0, f1 = np.asarray(spec["front"][0][:2], dtype=float), np.asarray(spec["front"][1][:2], dtype=float)
    width = float(np.linalg.norm(f1 - f0))
    if width < 0.8:
        raise ToolError("the front is under 0.8 m wide")
    u = (f1 - f0) / width
    fs = roofs.faces(rf)

    def zm(q) -> float | None:  # the main roof's top over plan point q
        zs = [z for f in fs if (z := _z_on(f, float(q[0]), float(q[1]))) is not None]
        return max(zs) if zs else None

    mid = (f0 + f1) / 2
    n = np.array([-u[1], u[0]])
    a, b = zm(mid + n * 0.6), zm(mid - n * 0.6)
    if a is None and b is None:
        raise ToolError(f"the front {spec['front']} is not under roof {spec['on']}")
    if b is not None and (a is None or b > a):
        n = -n  # n points into the house, up the main roof
    z0 = float(lv.get("elevation", 0.0))
    rt = 0.2  # the dormer roof's thickness
    top = z0 + front_height
    pitch = float(spec["pitch_deg"]) if spec.get("pitch_deg") is not None else (12.0 if kind == "shed" else 40.0)
    tp = math.tan(math.radians(pitch))
    over, side = 0.3, 0.15
    z_front = zm(mid + n * 0.02)
    wh = float(spec.get("window_height") or 1.2)
    if z_front is not None and z_front >= top + rt:
        raise ToolError(
            f"the main roof is at {z_front:.2f} m over the front: front_height must reach above {z_front - z0:.2f} m"
            f" ({z_front - z0 + 0.15 + min(wh, 1.0) + 0.15:.2f} m for windows)"
        )

    def meet(z_of_s) -> float:  # how far back the dormer reaches: where the main roof comes up to it
        s = 0.05
        while s < 20:
            z = zm(mid + n * s)
            if z is None:
                raise ToolError("the dormer runs past the main roof's ridge before meeting it: lower front_height or pitch_deg")
            if z >= z_of_s(s):
                return s
            s += 0.02
        raise ToolError("the dormer never meets the main roof")

    if kind == "shed":
        depth = meet(lambda s: top + rt + s * tp)
        back = depth + 0.1
        outline = [f0 - u * side - n * over, f1 + u * side - n * over, f1 + u * side + n * back, f0 - u * side + n * back]
        drf = {"kind": "shed", "eave_z": round(top + rt - over * tp, 3), "eave_z2": round(top + rt + back * tp, 3)}
        wall_top = top + rt + back * tp
    else:
        ridge = top + rt + (width / 2 + side) * tp
        depth = meet(lambda s: top + rt)
        back = meet(lambda s: ridge) + 0.1
        outline = [f0 - u * side - n * over, f0 - u * side + n * back, f1 + u * side + n * back, f1 + u * side - n * over]
        drf = {"kind": "gable", "eave_z": round(top + rt, 3), "pitch_deg": pitch}
        wall_top = ridge
    rmat = rf.get("material") or "roof_tile"
    drf = {"id": did, "outline": [_pt(q) for q in outline], **drf, "material": rmat, "thickness": rt}
    try:
        roofs.describe(drf)
    except roofs.RoofError as e:
        raise ToolError(str(e)) from e
    hole = [_pt(q) for q in (f0 - n * 0.01, f1 - n * 0.01, f1 + n * depth, f0 + n * depth)]
    rf.setdefault("holes", []).append(hole)
    t = 0.2
    h = round(wall_top - z0 + 0.3, 2)  # the dormer roof trims them
    cheek = spec.get("cheek_material_id") or rmat
    _mat(m, cheek)
    walls = lv.setdefault("walls", [])
    fw = {"id": _free_id(m, f"{did}_front"), "start": _pt(f0 + n * t / 2), "end": _pt(f1 + n * t / 2), "thickness": t, "height": h}
    walls.append(fw)
    ids = [fw["id"]]
    for c, out in ((f0 + u * t / 2, -u), (f1 - u * t / 2, u)):
        w = {"id": _free_id(m, f"{did}_cheek"), "start": _pt(c), "end": _pt(c + n * depth), "thickness": t, "height": h}
        outer_left = float(np.dot(np.array([-n[1], n[0]]), out)) > 0
        w["finish"] = {"left": cheek, "right": "paint_white"} if outer_left else {"left": "paint_white", "right": cheek}
        walls.append(w)
        ids.append(w["id"])
    drf["dormer"] = {**{k: spec.get(k) for k in ("on", *DORMER_FIELDS)}, "walls": ids, "hole": hole}
    m.setdefault("roofs", []).append(drf)
    rows = []
    if windows > 0:
        from torins_core.plan_build import _openings

        low = (z_front - z0 + 0.15) if z_front is not None else 0.9  # the main roof in front hides what is below
        sill = max(float(spec["sill_height"]) if spec.get("sill_height") is not None else 0.0, low)
        wh = min(wh, front_height - sill - 0.15)
        if wh < 0.4:
            raise ToolError(
                f"no room for windows: the main roof reaches {low:.2f} m up the front; front_height at least {low + 0.55:.2f} m"
            )
        ww = float(spec.get("window_width") or 1.0)
        items = [
            {
                "kind": "window",
                "at": _pt(f0 + u * width * (i + 0.5) / windows + n * t / 2),
                "width": ww,
                "height": wh,
                "sill_height": round(sill, 2),
                "wall_id": fw["id"],
            }
            for i in range(windows)
        ]
        rows = _openings(m, lv, items, lambda pt: (float(pt[0]), float(pt[1])))
    return (
        f"{kind} dormer {did} in {spec['on']}: front {fw['id']} ({width:.2f} m wide, top {top:.2f} m), cheeks {ids[1]}, {ids[2]},"
        f" its roof {did} ({pitch} deg), reaching {depth:.2f} m back" + ("; windows:\n" + "\n".join(rows) if rows else "")
    )


def _drop_dormer(m: dict, drf: dict) -> None:
    """Remove a dormer from m: its walls and their openings, the hole in its main roof, its roof."""
    d = drf.get("dormer") or {}
    ids = set(d.get("walls") or [])
    for lv in m.get("levels", []):
        lv["walls"] = [w for w in lv.get("walls", []) if w["id"] not in ids]
        lv["openings"] = [o for o in lv.get("openings", []) if o["wall_id"] not in ids]
    main = next((r for r in m.get("roofs", []) if r["id"] == d.get("on")), None)
    if main is not None and d.get("hole"):
        main["holes"] = [h for h in main.get("holes", []) if h != d["hole"]]
    m["roofs"] = [r for r in m.get("roofs", []) if r["id"] != drf["id"]]


def _rebuild_dormer(m: dict, did: str, changes: dict | None = None) -> str | None:
    """Rebuild a dormer in m (after its main roof changed, or with changes to its spec). On failure
    m keeps the old dormer and the reason is returned."""
    import copy

    drf = next(r for r in m["roofs"] if r["id"] == did)
    spec = {**drf["dormer"], **(changes or {})}
    trial = copy.deepcopy(m)
    _drop_dormer(trial, next(r for r in trial["roofs"] if r["id"] == did))
    try:
        _make_dormer(trial, spec, did)
    except ToolError as e:
        return f"dormer {did} could not be rebuilt ({e}); it is as it was"
    m.clear()
    m.update(trial)
    return None


def rebuild_dormers(m: dict, roof_id: str) -> list[str]:
    """Rebuild the dormers in a main roof that changed; the notes of those that no longer fit."""
    notes = []
    for did in [r["id"] for r in m.get("roofs", []) if (r.get("dormer") or {}).get("on") == roof_id]:
        if note := _rebuild_dormer(m, did):
            notes.append(note)
    return notes


def _pt(q) -> list[float]:
    return [round(float(q[0]), 3), round(float(q[1]), 3)]


def add_entrance_steps(
    pj: Project,
    door_id: str,
    steps: int | None = None,
    tread: float = 0.30,
    width: float | None = None,
    material_id: str = "concrete_grey",
    steps_id: str = "steps",
) -> ToolResult:
    """Steps from the garden up to an outside door, when the floor is above the ground
    (set_ground first). steps: number of risers (default: about 16 cm each); tread: depth of each
    step; width: default the door's width + 0.4 m. Built as solid blocks in front of the door."""
    from torins_core import rooms as rm

    m = pj.load()
    lv, op = None, None
    for x in m["levels"]:
        op = next((o for o in x.get("openings", []) if o["id"] == door_id), None)
        if op:
            lv = x
            break
    if op is None:
        raise ToolError(f"no door {door_id!r}")
    rise = float(lv.get("elevation", 0.0)) + float(op.get("sill_height", 0.0)) - float(m.get("ground_elevation", 0.0))
    if rise < 0.08:
        raise ToolError(f"the door is only {rise:.2f} m above the ground: no steps needed (set_ground if the garden is lower)")
    w = next(x for x in lv["walls"] if x["id"] == op["wall_id"])
    a, b = np.asarray(w["start"], float), np.asarray(w["end"], float)
    u = (b - a) / np.linalg.norm(b - a)
    nrm = np.array([-u[1], u[0]])
    filled = rm._union([rm._cs(q) for q in rm._polys(rm.wall_region(lv["walls"]))])
    mid = a + u * float(op["offset"])
    t = float(w.get("thickness", 0.15)) / 2
    from torins_core.photo_fit import _inside_cs

    out_side = next((s for s in (1, -1) if not _inside_cs(filled, mid + nrm * s * (t + 0.15))), None)
    if out_side is None:
        raise ToolError(f"{door_id} is not in an outside wall")
    n_out = nrm * out_side
    k = steps or max(1, round(rise / 0.165))
    h = rise / k
    wd = width or float(op["width"]) + 0.4
    _mat(m, material_id)
    ground = float(m.get("ground_elevation", 0.0))
    made = []
    for i in range(k):  # step i (from the top): its top at rise - i*h, reaching i+1 treads out
        top = ground + rise - i * h
        d0, d1 = t + i * tread, t + (i + 1) * tread
        if i == 0:
            d0 = t
        q = [mid + n_out * d0 - u * wd / 2, mid + n_out * d1 - u * wd / 2, mid + n_out * d1 + u * wd / 2, mid + n_out * d0 + u * wd / 2]
        pts = [[round(float(p[0]), 3), round(float(p[1]), 3), round(top, 3)] for p in q]
        if sum(pts[j - 1][0] * pts[j][1] - pts[j][0] * pts[j - 1][1] for j in range(4)) < 0:
            pts = pts[::-1]  # counter-clockwise from above: the face looks up, the block hangs below
        pid = _free_id(m, f"{steps_id}_{i}")
        m.setdefault("panels", []).append(
            {"id": pid, "points": pts, "thickness": round(top - ground + 0.05, 3), "material": material_id, "edge_material": material_id}
        )
        made.append(pid)
    _save(pj, m, f"Added {k} steps at {door_id}", f"add steps {door_id}")
    return ToolResult(f"added {k} steps of {h * 100:.0f} cm at {door_id} ({wd:.2f} m wide, {k * tread:.2f} m out)")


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
        add_house_roof,
        add_wall,
        add_pillar,
        add_skylight,
        add_dormer,
        set_facade,
        add_entrance_steps,
        set_ground,
        set_notes,
        add_stair,
        check_stair,
        fit_stair_well,
        undo,
        redo,
    )
}


from torins_core.params import PARAM_TOOLS  # noqa: E402  (params uses the helpers above)

EDIT_TOOLS.update(PARAM_TOOLS)


def run_edit_tool(pj: Project, name: str, args: dict) -> ToolResult:
    return run_tool(EDIT_TOOLS, pj, name, args)
