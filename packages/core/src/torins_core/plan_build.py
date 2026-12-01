"""Building from a plan without hand arithmetic, and edits in batches.

Agents read walls and openings off a plan picture in pixels. Converting those to metres (origin,
scale, y pointing up) and openings to a distance along their wall (which way does the wall run?)
is where both test agents spent time and made mistakes; one wrote a 160-line script for it.
build_from_plan takes the pixels as they are read.

- build_from_plan: walls by their page-pixel end points, openings by their page-pixel centre (or
  both edges); the opening's wall and offset are found.
- add_openings: the same for openings at plan-metre points, on walls that exist.
- add_furniture_list, update_elements: many pieces or many elements in one change.
- model_schema: the fields of each part of the house model.
"""

from __future__ import annotations

import json
import math

from torins_core.edit import _find, _free_id, _new_id, _save, add_furniture
from torins_core.project import Project
from torins_core.tools import ToolError, ToolResult

KINDS = ("door", "window", "opening")
DEFAULTS = {"door": (2.01, 0.0), "window": (1.26, 0.9), "opening": (2.01, 0.0)}  # height, sill


def _level(m: dict, level_id: str, create: bool = False) -> dict:
    for lv in m.get("levels", []):
        if lv["id"] == level_id:
            return lv
    if not create:
        raise ToolError(f"no level {level_id!r}; levels: {[lv['id'] for lv in m.get('levels', [])]}")
    # A new house starts with one empty level ("L0"); the first plan names its own level (EG, KG...):
    # take that level over rather than leave an empty one under the house.
    levels = m.get("levels", [])
    if len(levels) == 1 and not any(levels[0].get(k) for k in ("walls", "openings", "rooms", "stairs", "furniture")):
        old = levels[0]["id"]
        if json.dumps(m).count(f'"{old}"') == 1:  # nothing else refers to it
            levels[0]["id"] = level_id
            if levels[0].get("name") in (None, "", old):
                levels[0]["name"] = level_id
            return levels[0]
    lv = {"id": level_id, "name": level_id, "elevation": 0.0, "walls": [], "openings": [], "rooms": []}
    m.setdefault("levels", []).append(lv)
    return lv


def _get(item, keys: tuple[str, ...], default=None):
    """A field of a dict item, or the i-th entry of a list item."""
    if isinstance(item, dict):
        for k in keys:
            if k in item:
                return item[k]
        return default
    return default


def _detected(pj: Project, page: str, which) -> list[dict]:
    """Walls from the page's last detect_walls: all straight candidates ("detected") or those with
    the given numbers. Ends are carried to the centre line of the wall they run into, so corners
    and T-junctions close; thickness comes from the detected band."""
    f = pj.cache / "detected" / f"{page}.json"
    if not f.exists():
        raise ToolError(f"run detect_walls on {page} first: walls='detected' builds what it found")
    found = json.loads(f.read_text(encoding="utf-8"))["walls"]
    if which == "detected":
        idx = [i for i, s in enumerate(found) if s["o"] in ("h", "v") and s["t"]]
        # walls share a few thicknesses; a band far thicker or thinner than the long ones is furniture,
        # a car or a parasol drawn in the wall colour
        long_t = sorted(found[i]["t"] for i in idx if found[i]["len"] > 4 * found[i]["t"]) or sorted(found[i]["t"] for i in idx)
        if long_t:
            med = long_t[len(long_t) // 2]
            idx = [i for i in idx if 0.45 * med <= found[i]["t"] <= 2.2 * med]
    else:
        idx = [int(i) for i in which]
        bad = [i for i in idx if not 0 <= i < len(found) or found[i]["o"] not in ("h", "v")]
        if bad:
            raise ToolError(f"no straight wall candidate {bad} in the last detect_walls of {page} (0..{len(found) - 1}, h or v)")
    segs = [{"o": found[i]["o"], "a": list(found[i]["a"]), "b": list(found[i]["b"]), "t": float(found[i]["t"] or 6), "n": i} for i in idx]
    for s in segs:
        ax = 0 if s["o"] == "h" else 1  # the coordinate along the wall
        for end in ("a", "b"):
            p = s[end]
            best = None
            for o in segs:
                if o["o"] == s["o"]:
                    continue
                at = o["a"][ax]  # the crossing wall's centre line
                lo, hi = sorted((o["a"][1 - ax], o["b"][1 - ax]))
                if not lo - s["t"] <= p[1 - ax] <= hi + s["t"]:
                    continue
                d = abs(at - p[ax])
                if d <= (o["t"] + s["t"]) / 2 + 4 and (best is None or d < best[0]):
                    best = (d, at)
            if best:
                p[ax] = best[1]
    return [
        {"id": f"w{s['n']}", "start": s["a"], "end": s["b"], "thickness_px": s["t"]} for s in segs if math.dist(s["a"], s["b"]) > s["t"]
    ]


def _wall_items(walls) -> list[dict]:
    out = []
    for i, w in enumerate(walls or []):
        if isinstance(w, list | tuple):  # [id, [x, y], [x, y], thickness?]
            if len(w) < 3:
                raise ToolError(f"wall {i}: give [id, [x, y], [x, y], thickness] or a dict")
            w = {"id": w[0], "start": w[1], "end": w[2], **({"thickness": w[3]} if len(w) > 3 else {})}
        if not isinstance(w, dict):
            raise ToolError(f"wall {i}: give a dict or [id, start, end, thickness]")
        out.append(w)
    return out


def _snap(a: list[float], b: list[float], tol: float = 0.03) -> tuple[list[float], list[float]]:
    """Make a nearly horizontal or vertical wall exactly so (reading pixels leaves a pixel or two)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L == 0:
        return a, b
    if abs(dy) / L < tol:
        y = (a[1] + b[1]) / 2
        return [a[0], y], [b[0], y]
    if abs(dx) / L < tol:
        x = (a[0] + b[0]) / 2
        return [x, a[1]], [x, b[1]]
    return a, b


def _join_ends(walls: list[dict], tol: float) -> None:
    """End points that nearly meet become one point (their mean), so corners close."""
    ends = [(w, k) for w in walls for k in ("start", "end")]
    for i, (w, k) in enumerate(ends):
        group = [(w2, k2) for w2, k2 in ends[i:] if math.dist(w[k], w2[k2]) <= tol]
        if len(group) > 1:
            x = sum(g[0][g[1]][0] for g in group) / len(group)
            y = sum(g[0][g[1]][1] for g in group) / len(group)
            for w2, k2 in group:
                w2[k2] = [round(x, 3), round(y, 3)]


def _place(lv: dict, at: tuple[float, float], wall_id: str | None, width: float) -> tuple[dict, float, float]:
    """The wall an opening at plan point `at` sits in, the offset of its centre from the wall's
    start, and how far the point is from the wall's centre line."""
    best = None
    for w in lv.get("walls", []):
        if wall_id and w["id"] != wall_id:
            continue
        (x1, y1), (x2, y2) = w["start"], w["end"]
        L = math.hypot(x2 - x1, y2 - y1)
        if L == 0:
            continue
        t = ((at[0] - x1) * (x2 - x1) + (at[1] - y1) * (y2 - y1)) / L
        if t < -0.05 or t > L + 0.05:
            continue
        d = abs((at[0] - x1) * (y2 - y1) - (at[1] - y1) * (x2 - x1)) / L
        if best is None or d < best[2]:
            best = (w, t, d)
    if best is None:
        raise ToolError(f"no wall runs past {[round(v, 2) for v in at]}" + (f" (wall {wall_id})" if wall_id else ""))
    w, t, d = best
    L = math.hypot(w["end"][0] - w["start"][0], w["end"][1] - w["start"][1])
    if d > w.get("thickness", 0.15) / 2 + 0.35:
        raise ToolError(f"the nearest wall to {[round(v, 2) for v in at]} is {w['id']}, {d:.2f} m away: put the point on the wall")
    if width > L + 0.01:
        raise ToolError(f"a {width} m opening does not fit wall {w['id']} ({L:.2f} m)")
    t = min(max(t, width / 2), L - width / 2)
    return w, t, d


def _openings(m: dict, lv: dict, items, to_m) -> list[str]:
    """Add openings; to_m turns an item's points into plan metres."""
    rows = []
    for i, o in enumerate(items or []):
        if not isinstance(o, dict):
            raise ToolError(f"opening {i}: give a dict, e.g. {{'kind': 'window', 'at': [x, y], 'width': 1.2}}")
        kind = _get(o, ("kind", "type"), "door")
        if kind not in KINDS:
            raise ToolError(f"opening {i}: kind is one of {KINDS}, got {kind!r}")
        edges = _get(o, ("edges", "edges_px"))
        at = _get(o, ("at", "center", "centre", "center_px", "at_px"))
        width = _get(o, ("width",))
        if edges:
            a, b = to_m(edges[0]), to_m(edges[1])
            at_m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            width = width or round(math.dist(a, b), 3)
        elif at is not None:
            at_m = to_m(at)
        else:
            raise ToolError(f"opening {i}: give 'at' (its centre) or 'edges' (its two ends)")
        if not width:
            raise ToolError(f"opening {i}: give 'width' (m) or 'edges'")
        w, t, _ = _place(lv, at_m, _get(o, ("wall_id", "wall")), float(width))
        h0, s0 = DEFAULTS[kind]
        oid = _get(o, ("id",)) or _free_id(m, f"{kind}_{w['id']}")
        _new_id(m, oid)
        op = {
            "id": oid,
            "wall_id": w["id"],
            "type": kind,
            "offset": round(t, 3),
            "width": round(float(width), 3),
            "height": float(_get(o, ("height",), h0)),
            "sill_height": float(_get(o, ("sill_height", "sill"), s0)),
        }
        for k in ("hinge", "swing", "open_angle_deg", "frame_material", "leaf_material"):
            if k in o:
                op[k] = o[k]
        lv.setdefault("openings", []).append(op)
        rows.append(f"  {oid}: {kind} {op['width']} m in {w['id']} at {op['offset']} m from its start")
    return rows


def build_from_plan(
    pj: Project,
    page: str,
    walls: list | str | None = None,
    openings: list | None = None,
    level_id: str = "",
    thickness: float = 0.24,
    join_px: float = 6,
) -> ToolResult:
    """Walls and openings straight from page pixels: the page's scale and origin turn them into
    metres (calibrate_scale and set_origin first). One change.

    walls: [id, [x, y], [x, y], thickness_m] or {"id", "start", "end", "thickness"?, "height"?,
    "finish"?}, end points in page px on the wall's centre line. Nearly level or plumb walls are
    straightened; ends within join_px of each other become one corner. walls="detected" builds
    every straight candidate of the page's last detect_walls (a quick first model to correct), and
    a list of numbers, e.g. [0, 3, 7], builds just those candidates.
    openings: {"kind": door|window|opening, "at": [x, y] centre px (or "edges": [[x, y], [x, y]],
    its two ends, which also give the width), "width"? m, "height"? m, "sill_height"? m, "id"?,
    "wall_id"? (else the nearest wall)}. Defaults: doors 2.01 m high, windows 1.26 m at 0.9 m.
    level_id: the page's level (set_origin) unless given; a new id makes a new level."""
    from torins_core.extract import Sources, _to_model

    p = Sources(pj).page(page)
    lid = level_id or p.get("level")
    if not lid:
        raise ToolError(f"which level does {page} draw? give level_id or set_origin(..., level_id)")
    px_m = p.get("px_per_m")
    if not px_m or "origin_px" not in p:
        raise ToolError(f"{page} needs calibrate_scale and set_origin first")

    def to_m(pt):
        x, y = _to_model(p, pt)
        return (round(x, 3), round(y, 3))

    if isinstance(walls, str) and walls != "detected":
        raise ToolError("walls: a list of walls, a list of detect_walls numbers, or 'detected'")
    detected = walls == "detected" or (isinstance(walls, list) and bool(walls) and all(isinstance(i, int) for i in walls))
    if walls == "detected" or (isinstance(walls, list) and walls and all(isinstance(i, int) for i in walls)):
        walls = _detected(pj, page, walls)
        for w in walls:
            w["thickness"] = round(max(0.08, w.pop("thickness_px") / px_m), 2)
    m = pj.load()
    lv = _level(m, lid, create=True)
    new = []
    for w in _wall_items(walls):
        wid = str(w.get("id") or "")
        if not wid or detected:
            wid = _free_id(m, wid or "w")
        _new_id(m, wid)
        a, b = _snap(list(to_m(w["start"])), list(to_m(w["end"])))
        wall = {"id": wid, "start": a, "end": b, "thickness": float(w.get("thickness", thickness))}
        for k in ("height", "base", "finish", "trim_to_roof"):
            if k in w:
                wall[k] = w[k]
        lv.setdefault("walls", []).append(wall)
        new.append(wall)
    _join_ends(new, join_px / px_m)
    rows = [f"  {w['id']}: {w['start']} -> {w['end']} ({math.dist(w['start'], w['end']):.2f} m, {w['thickness']} thick)" for w in new]
    rows += _openings(m, lv, openings, to_m)
    if not rows:
        raise ToolError("give walls and/or openings")
    _save(pj, m, f"Built {len(new)} walls and {len(rows) - len(new)} openings from {page}", f"build_from_plan {page}")
    return ToolResult(f"level {lid}, from {page} (plan metres):\n" + "\n".join(rows) + "\nCheck with overlay_plan.")


def add_openings(pj: Project, level_id: str, openings: list) -> ToolResult:
    """Doors, windows and plain openings at plan-metre points, on walls that exist: the wall and the
    offset along it are found. Each: {"kind": door|window|opening, "at": [x, y] (its centre, on
    the wall) or "edges": [[x, y], [x, y]], "width"? m, "height"? m, "sill_height"? m, "id"?,
    "wall_id"?, "frame_material"?, "leaf_material"?}."""
    m = pj.load()
    lv = _level(m, level_id)
    rows = _openings(m, lv, openings, lambda pt: (float(pt[0]), float(pt[1])))
    if not rows:
        raise ToolError("give openings")
    _save(pj, m, f"Added {len(rows)} openings", f"add_openings {level_id}")
    return ToolResult("\n".join(rows))


def add_furniture_list(pj: Project, items: list[dict]) -> ToolResult:
    """Several pieces of furniture in one change: a list of add_furniture's arguments (room_id,
    kind, description, size, material_id, position?, rotation_deg?, secondary_material_id?,
    furniture_id?). Stops at the first bad piece and adds none."""
    if not items:
        raise ToolError("give items")
    import inspect

    known = set(inspect.signature(add_furniture).parameters) - {"pj"}
    m0 = pj.load()
    rows = []
    try:
        for i, it in enumerate(items):
            bad = set(it) - known
            if bad:
                raise ToolError(f"item {i}: unknown {sorted(bad)}; accepted: {sorted(known)}")
            rows.append(add_furniture(pj, **it).text.split(":")[0])
    except (ToolError, TypeError) as e:
        if rows:
            pj.save(m0, "undo a partial furniture list")
        raise ToolError(f"nothing added: {e}") from e
    return ToolResult(f"{len(rows)} pieces: " + ", ".join(r.removeprefix("added ") for r in rows))


SETS = {"windows": ("openings", "window"), "doors": ("openings", "door"), "openings": ("openings", None)}
SETS |= {k: (k, None) for k in ("walls", "rooms", "furniture", "roofs", "panels")}


def update_elements(pj: Project, fields: dict, ids: list[str] | None = None, kind: str = "", level_id: str = "") -> ToolResult:
    """Change the same fields on many elements in one change: the given ids, or every element of a
    kind (windows | doors | openings | walls | rooms | furniture | roofs | panels), optionally on
    one level. E.g. all window frames anthracite: kind="windows", fields={"frame_material":
    "frame_anthracite"}."""
    m = pj.load()
    targets = []
    if ids:
        for i in ids:
            coll, e, _ = _find(m, i)
            targets.append(e)
    elif kind:
        if kind not in SETS:
            raise ToolError(f"kind is one of {sorted(SETS)}")
        coll, typ = SETS[kind]
        owners = [m] if coll in ("roofs",) else [lv for lv in m["levels"] if not level_id or lv["id"] == level_id]
        targets = [e for o in owners for e in o.get(coll, []) if typ is None or e.get("type") == typ]
    else:
        raise ToolError("give ids or kind")
    if not targets:
        raise ToolError("nothing matches")
    if "id" in fields:
        raise ToolError("ids cannot be changed")
    for e in targets:
        e.update(fields)
    _save(pj, m, f"Changed {', '.join(fields)} on {len(targets)} elements", f"update_elements {json.dumps(fields)}")
    return ToolResult(f"updated {len(targets)}: {', '.join(e['id'] for e in targets)}")


def model_schema(pj: Project, part: str = "") -> ToolResult:
    """The house model's fields (what write_model, update_element and the other tools accept):
    without part, the parts; with part (e.g. wall, opening, roof, room, level, furniture, material,
    stair, panel, house), that part's fields with type, default and meaning."""
    from torins_core.schema import House

    s = House.model_json_schema()
    defs = {**s.get("$defs", {}), "House": s}
    names = {k.lower(): k for k in defs}
    alias = {"furniture": "furnitureitem", "window": "opening", "door": "opening"}
    if not part:
        return ToolResult("parts: " + ", ".join(sorted(defs)) + "\nmodel_schema(part=...) for one part's fields")
    key = names.get(alias.get(part.lower(), part.lower())) or names.get(part.lower().rstrip("s"))
    if not key:
        raise ToolError(f"no part {part!r}; parts: {', '.join(sorted(defs))}")

    def typ(f):
        if "$ref" in f:
            return f["$ref"].split("/")[-1]
        if "anyOf" in f:
            return " | ".join(typ(x) for x in f["anyOf"])
        if "enum" in f:
            return " | ".join(json.dumps(v) for v in f["enum"])
        if "const" in f:
            return json.dumps(f["const"])
        if f.get("type") == "array":
            return f"list[{typ(f.get('items', {}))}]"
        if f.get("type") == "object" and "additionalProperties" in f:
            return f"dict[str, {typ(f['additionalProperties'])}]"
        return f.get("type", "any")

    d = defs[key]
    req = set(d.get("required", []))
    rows = [f"{key}: {d.get('description', '').strip()}".rstrip(": ")]
    for name, f in d.get("properties", {}).items():
        bits = [typ(f)]
        if name in req:
            bits.append("required")
        elif "default" in f:
            bits.append(f"default {json.dumps(f['default'])}")
        lim = [f"{k} {f[k]}" for k in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems") if k in f]
        rows.append(f"  {name}: {', '.join(bits + lim)}" + (f" -- {f['description']}" if f.get("description") else ""))
    return ToolResult("\n".join(rows))


PLAN_TOOLS = {f.__name__: f for f in (build_from_plan, add_openings, add_furniture_list, update_elements, model_schema)}
