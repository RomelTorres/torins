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

import cv2
import numpy as np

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


def _last_detect(pj: Project, page: str) -> dict:
    f = pj.cache / "detected" / f"{page}.json"
    if not f.exists():
        raise ToolError(f"run detect_walls on {page} first: 'detected' builds what it found")
    return json.loads(f.read_text(encoding="utf-8"))


def _detected(pj: Project, page: str, which, gaps=None, px_m: float = 0, ink=None) -> tuple[list[dict], list[dict]]:
    """Walls from the page's last detect_walls: all straight candidates ("detected") or those with
    the given numbers. Ends are carried to the centre line of the wall they run into, so corners
    and T-junctions close; thickness comes from the detected band.

    gaps ("detected" or gap numbers): the gaps between collinear pieces become openings, and the
    two pieces either side one wall through the opening. Returns (walls, opening items)."""
    last = _last_detect(pj, page)
    found = last["walls"]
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
    items = _gap_openings(last.get("gaps", []), segs, gaps, px_m, ink) if gaps is not None else []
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
    walls = [
        {"id": f"w{s['n']}", "start": s["a"], "end": s["b"], "thickness_px": s["t"]} for s in segs if math.dist(s["a"], s["b"]) > s["t"]
    ]
    return walls, items


def _gap_ends(g: dict) -> tuple[list[float], list[float]]:
    if g["o"] == "h":
        return [g["s"], g["c"]], [g["e"], g["c"]]
    return [g["c"], g["s"]], [g["c"], g["e"]]


def _gap_openings(gaps: list[dict], segs: list[dict], which, px_m: float, ink=None) -> list[dict]:
    """Openings for detect_walls gaps. A gap between two of the chosen pieces joins them into one
    wall (segs is changed in place) with the opening in it. Kind: in an outside wall (one side
    has no wall beyond it) a window when something is drawn across the gap (glass, sill lines) and
    a door when it is empty; inside walls get doors. "detected" keeps gaps 0.5-3.5 m
    wide between two chosen pieces; numbers take those gaps whatever their width."""
    if which == "detected":
        pick = list(range(len(gaps)))
    else:
        pick = []
        for g in which:
            n = int(str(g).lstrip("gG"))
            if not 0 <= n < len(gaps):
                raise ToolError(f"no gap g{n} in the last detect_walls (g0..g{len(gaps) - 1})")
            pick.append(n)

    def beside(g, end):  # the chosen piece of g's line that ends (end="e") or starts ("s") at the gap
        at = g["s"] if end == "e" else g["e"]
        ax = 0 if g["o"] == "h" else 1
        for s in segs:
            if s["o"] != g["o"] or abs(s["a"][1 - ax] - g["c"]) > max(3.0, s["t"] / 2):
                continue
            lo, hi = sorted((s["a"][ax], s["b"][ax]))
            if abs((hi if end == "e" else lo) - at) <= 3:
                return s
        return None

    def outside(g) -> bool:
        """No wall (or opening in a wall: the other gaps count) on one side of the gap's middle."""
        ax = 0 if g["o"] == "h" else 1
        mid = (g["s"] + g["e"]) / 2
        spans = [(s["o"], s["a"][1 - ax], *sorted((s["a"][ax], s["b"][ax])), s["t"]) for s in segs]
        spans += [(o["o"], o["c"], o["s"], o["e"], 6.0) for o in gaps if o is not g]
        sides = [False, False]
        for o, c, lo, hi, t in spans:
            if o == g["o"] and lo <= mid <= hi and abs(c - g["c"]) > t:
                sides[c > g["c"]] = True
        return not all(sides)

    items = []
    for n in pick:
        g = gaps[n]
        width_m = (g["e"] - g["s"]) / px_m if px_m else 0
        left, right = beside(g, "e"), beside(g, "s")
        if which == "detected" and (not left or not right or left is right or not 0.5 <= width_m <= 3.5):
            continue
        if left and right and left is not right:  # one wall through the opening
            ax = 0 if g["o"] == "h" else 1
            ends = sorted([left["a"], left["b"], right["a"], right["b"]], key=lambda p: p[ax])
            left["a"], left["b"] = list(ends[0]), list(ends[-1])
            left["t"] = max(left["t"], right["t"])
            segs.remove(right)
        a, b = _gap_ends(g)
        glass = ink is None or ink(g, left["t"] if left else 10.0)
        items.append({"kind": "window" if outside(g) and glass else "door", "edges": [a, b], "gap": f"g{n}"})
    return items


def _wall_items(walls) -> list[dict]:
    out = []
    for i, w in enumerate(walls or []):
        if isinstance(w, list | tuple):  # [id, [x, y], [x, y], thickness?]
            if len(w) < 3:
                raise ToolError(f"wall {i}: give [id, [x, y], [x, y], thickness] or a dict")
            # a detect_walls row copied as is: its first item is the direction (h/v/d), not an id
            wid = None if w[0] in ("h", "v", "d") else w[0]
            w = {"id": wid, "start": w[1], "end": w[2], **({"thickness": w[3]} if len(w) > 3 else {})}
        if not isinstance(w, dict):
            raise ToolError(f"wall {i}: give a dict or [id, start, end, thickness]")
        w = dict(w)
        for a, b in (("p1", "p2"), ("a", "b"), ("from", "to"), ("start_px", "end_px")):
            if "start" not in w and a in w and b in w:
                w["start"], w["end"] = w.pop(a), w.pop(b)
        if "start" not in w or "end" not in w:
            raise ToolError(f"wall {i}: give 'start' and 'end' (page px on its centre line), got {sorted(w)}")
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
    """Add openings; to_m turns an item's points into plan metres. A detected gap that fits no wall
    is skipped with a note rather than stopping the build."""
    rows = []
    for i, o in enumerate(items or []):
        if isinstance(o, dict) and "gap" in o:
            try:
                rows += [r + f" (gap {o['gap']})" for r in _openings(m, lv, [{k: v for k, v in o.items() if k != "gap"}], to_m)]
            except ToolError as e:
                rows.append(f"  skipped gap {o['gap']}: {e}")
            continue
        if not isinstance(o, dict):
            raise ToolError(f"opening {i}: give a dict, e.g. {{'kind': 'window', 'at': [x, y], 'width': 1.2}}")
        kind = _get(o, ("kind", "type"), "door")
        if kind not in KINDS:
            raise ToolError(f"opening {i}: kind is one of {KINDS}, got {kind!r}")
        edges = _get(o, ("edges", "edges_px"))
        for a, b in (("start", "end"), ("p1", "p2"), ("from", "to")):
            if not edges and a in o and b in o:
                edges = [o[a], o[b]]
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
        if edges:
            wd = (w["end"][0] - w["start"][0], w["end"][1] - w["start"][1])
            ed = (b[0] - a[0], b[1] - a[1])
            if abs(wd[0] * ed[0] + wd[1] * ed[1]) < 0.5 * math.hypot(*wd) * math.hypot(*ed):
                raise ToolError(
                    f"opening {i}: its two ends run across wall {w['id']} (face to face), not along it: give the two ends "
                    "of the gap along the wall, or 'at' (its centre) and 'width' (m)"
                )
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
    openings: list | str | None = None,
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
    openings="detected" turns the last detect_walls gaps (0.5-3.5 m, between two wall pieces) into
    windows in outside walls and doors inside; [2, 5] or ["g2", "g5"] takes just those gaps. With
    detected walls, the pieces either side of a gap become one wall through the opening.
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
    if isinstance(openings, str) and openings != "detected":
        raise ToolError("openings: a list of openings, a list of detect_walls gap numbers, or 'detected'")
    detected = walls == "detected" or (isinstance(walls, list) and bool(walls) and all(isinstance(i, int) for i in walls))
    gap_ids = openings == "detected" or (
        isinstance(openings, list)
        and bool(openings)
        and all(isinstance(g, int) or (isinstance(g, str) and g.lstrip("gG").isdigit()) for g in openings)
    )
    gaps = openings if gap_ids else None

    def glazed(g, t) -> bool:
        """Something window-like drawn across the gap, within the wall's thickness: two lines the
        whole width of the gap with a lighter one between (frame and glass), or a coloured fill
        (glass). An empty gap, or a door's step, arrow or swing, is not."""
        from torins_core.extract import _colour_page

        def across(a):  # the band within the wall, rows along the wall
            r = max(1, int(t / 2) - 1)
            c, s0, e0 = int(round(g["c"])), int(g["s"]) + 2, int(g["e"]) - 1
            return a[max(0, c - r) : c + r + 1, s0:e0] if g["o"] == "h" else np.swapaxes(a[s0:e0, max(0, c - r) : c + r + 1], 0, 1)

        band = across(Sources(pj).norm_image(page)).astype(np.float32)
        if band.size == 0 or band.shape[1] < 3:
            return False
        light = float(np.percentile(band, 95))
        cover = (band < light - 15).mean(axis=1)
        rows = np.nonzero(cover >= 0.6)[0]
        if 2 <= len(rows) <= len(cover) / 2 and (cover[rows[0] : rows[-1] + 1] < 0.3).any():
            return True  # a few thin lines along the gap with empty rows between
        try:
            hsv = cv2.cvtColor(across(_colour_page(Sources(pj), page)), cv2.COLOR_BGR2HSV)
        except ToolError:
            return False
        return float((hsv[..., 1] > 60).mean()) > 0.5

    if detected:
        walls, found_openings = _detected(pj, page, walls, gaps, px_m, glazed)
        for w in walls:
            w["thickness"] = round(max(0.08, w.pop("thickness_px") / px_m), 2)
    elif gap_ids:  # walls by hand (or already built): the gaps only give openings
        found_openings = _detected(pj, page, "detected", gaps, px_m, glazed)[1]
    if gap_ids:
        openings = found_openings
    m = pj.load()
    lv = _level(m, lid, create=True)
    new, px_thick = [], []
    for w in _wall_items(walls):
        wid = str(w.get("id") or "")
        if not wid or detected:
            wid = _free_id(m, wid or "w")
        _new_id(m, wid)
        a, b = _snap(list(to_m(w["start"])), list(to_m(w["end"])))
        t = float(w["thickness_px"]) / px_m if "thickness_px" in w else float(w.get("thickness", thickness))
        if t > 1.0:  # no house wall is a metre thick: page pixels, like the ends (a slip smaller models make)
            px_thick.append(wid)
            t = max(0.08, t / px_m)
        wall = {"id": wid, "start": a, "end": b, "thickness": round(t, 2)}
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
    n_open = sum(1 for r in rows[len(new) :] if not r.lstrip().startswith("skipped"))
    _save(pj, m, f"Built {len(new)} walls and {n_open} openings from {page}", f"build_from_plan {page}")
    note = f"\nThickness of {', '.join(px_thick)} read as page px (give metres, e.g. 0.24)." if px_thick else ""
    nxt = (
        f"\nNEXT: add_rooms(page={page!r}, rooms=[{{'name': ..., 'at': [x, y]}}, ...]), a point in each room (its label on the plan)."
        if new and not lv.get("rooms")
        else ""
    )
    return ToolResult(f"level {lid}, from {page} (plan metres):\n" + "\n".join(rows) + note + "\nCheck with overlay_plan." + nxt)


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


def _ascii_id(name: str) -> str:
    """'Küche' -> 'kueche', 'Baño' -> 'bano': ids are ASCII letters, digits, _ and -."""
    import unicodedata

    s = name.lower().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return "_".join("".join(c if c.isalnum() else " " for c in s).split())[:24] or "room"


def add_rooms(pj: Project, level_id: str = "", rooms: list | None = None, page: str = "") -> ToolResult:
    """Rooms from the walls: every space the walls of a level enclose becomes a room, shaped to the
    walls. Name them by pointing into each: rooms=[{"name": "Kitchen", "at": [x, y]}, ...], a point
    inside the room, e.g. where its label is printed on the plan. With page, the points are that
    page's px (and the level is the page's); without, plan metres. A point in a space that already
    has a room renames it. Spaces you do not name are called "Room 1", "Room 2" ... (rename later
    with update_element). "outdoor": true for a terrace or balcony (needs a polygon instead:
    write_model). One change."""
    from torins_core.extract import Sources, _to_model
    from torins_core.geometry import point_in_poly
    from torins_core.rooms import _signed, fit, spaces

    to_m = lambda pt: (float(pt[0]), float(pt[1]))  # noqa: E731
    if page:
        pg = Sources(pj).page(page)
        if not pg.get("px_per_m") or "origin_px" not in pg:
            raise ToolError(f"{page} needs calibrate_scale and set_origin first")
        level_id = level_id or pg.get("level") or ""
        to_m = lambda pt: _to_model(pg, pt)  # noqa: E731
    m = pj.load()
    if not level_id:
        level_id = m["levels"][0]["id"] if len(m.get("levels", [])) == 1 else ""
    if not level_id:
        raise ToolError("give level_id (or page)")
    lv = _level(m, level_id)
    sp = spaces(lv.get("walls", []))
    if not sp:
        raise ToolError(f"the walls of {level_id} enclose no space yet: close the outline first (overlay_plan shows the gaps)")
    owner = {f["space"]: rid for rid, f in fit(lv).items() if f["space"] is not None}
    named: dict[int, str] = {}
    rows = []
    for i, r in enumerate(rooms or []):
        if not isinstance(r, dict) or not r.get("name") or r.get("at") is None:
            raise ToolError(f"room {i}: give {{'name': ..., 'at': [x, y]}}, got {r!r}")
        pt = to_m(r["at"])
        hit = next((k for k, poly in enumerate(sp) if point_in_poly(pt, poly)), None)
        if hit is None and page:  # plan metres given with a page (read off the standard sheet): take them as metres
            raw = (float(r["at"][0]), float(r["at"][1]))
            hit = next((k for k, poly in enumerate(sp) if point_in_poly(raw, poly)), None)
        if hit is None:
            rows.append(f"  skipped {r['name']!r}: {[round(v, 2) for v in pt]} m is in no enclosed space (inside a wall, or outside)")
            continue
        named[hit] = " ".join(str(r["name"]).split())[:60]
    n_new = n_renamed = 0
    k = 1
    for idx, poly in enumerate(sp):
        name = named.get(idx)
        if idx in owner:
            room = next(x for x in lv["rooms"] if x["id"] == owner[idx])
            if name and room.get("name") != name:
                rows.append(f"  {room['id']}: renamed {room.get('name')!r} -> {name!r}")
                room["name"] = name
                n_renamed += 1
            continue
        if not name:
            while any(x.get("name") == f"Room {k}" for x in lv.get("rooms", [])):
                k += 1
            name = f"Room {k}"
            k += 1
        rid = _free_id(m, "room_" + _ascii_id(name))
        _new_id(m, rid)
        lv.setdefault("rooms", []).append({"id": rid, "name": name, "polygon": poly})
        rows.append(f"  {rid}: {name!r}, {abs(_signed(poly)):.1f} m2")
        n_new += 1
    if not n_new and not n_renamed:
        return ToolResult("every enclosed space already has a room" + ("\n" + "\n".join(rows) if rows else ""))
    _save(pj, m, f"Added {n_new} rooms" + (f", renamed {n_renamed}" if n_renamed else ""), f"add_rooms {level_id}")
    unnamed = sum(1 for r in rows if "'Room " in r)
    tail = f"\n{unnamed} unnamed: give their names with add_rooms again (a point inside each)." if unnamed else ""
    return ToolResult(f"level {level_id}:\n" + "\n".join(rows) + tail + "\n" + _after_rooms(pj))


def _after_rooms(pj: Project) -> str:
    """The step after the rooms: with outside photos, a camera on one first, so the roof is built
    against the photo; without, the roof."""
    from torins_core.extract import Sources, survey_gaps

    g = survey_gaps(Sources(pj))
    photos = Sources(pj).state.get("photos", {})
    if g["outside"] and not any(photos[k].get("camera") for k in g["outside"]):
        return (
            f"Next, when every level has its rooms: fit a camera to an outside photo ({', '.join(g['outside'][:3])}:"
            " photo_landmarks, calibrate_photo, refine_photo_camera, project_model), then the roof as the photos show it."
        )
    return "Next, when every level has its rooms: the roof as described (add_house_roof), checked on the photos, then stairs."


PLAN_TOOLS = {f.__name__: f for f in (build_from_plan, add_openings, add_rooms, add_furniture_list, update_elements, model_schema)}
