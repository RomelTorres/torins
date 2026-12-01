"""Rooms that fit the walls: the spaces the walls enclose, and floors and ceilings that reach them.

A room's polygon comes from whoever drew it (an agent reading a plan, a person), and is rarely
exactly on the wall faces: a little short leaves a strip of ground showing between floor and wall
and a slot of sky above the wall, a lot short makes a 3 m² bedroom. The walls are the better
evidence, so:

- spaces(): the regions the walls enclose (holes in the union of the wall footprints, with small
  gaps between wall ends closed);
- fit(): each room becomes the space it mostly lies in; rooms sharing one space (an open-plan
  living/dining room) are each clipped to it; a room in no space (a terrace) stays as drawn;
- slab(): a room's floor/ceiling outline, reaching under the walls to meet the neighbours.
"""

from __future__ import annotations

import manifold3d as m3

CLOSE = 0.15  # m: gaps between wall ends up to twice this are closed when finding spaces
MIN_SPACE = 0.4  # m²: smaller holes are slivers where walls meet, not spaces
UNDER = 0.30  # m: how far a floor may reach under the walls around it
GAP = 0.15  # m: a terrace drawn this far short of a wall still reaches it


def _cs(poly) -> m3.CrossSection:
    pts = [(float(p[0]), float(p[1])) for p in poly]
    if len(pts) >= 3 and _signed(pts) < 0:
        pts = pts[::-1]
    return m3.CrossSection([pts], m3.FillRule.Positive)


def _signed(pts) -> float:
    return sum(pts[i - 1][0] * pts[i][1] - pts[i][0] * pts[i - 1][1] for i in range(len(pts))) / 2


def _polys(cs: m3.CrossSection) -> list[list[list[float]]]:
    """The outer contours of a cross-section (holes dropped), largest first, rounded to mm."""
    out = []
    for part in cs.decompose():
        cons = [c for c in part.to_polygons() if len(c) >= 3]
        if not cons:
            continue
        outer = max(cons, key=lambda c: abs(_signed(c)))
        out.append(([[round(float(x), 3), round(float(y), 3)] for x, y in outer], abs(_signed(outer))))
    return [p for p, _ in sorted(out, key=lambda t: -t[1])]


def _union(css: list[m3.CrossSection]) -> m3.CrossSection:
    return m3.CrossSection.batch_boolean(css, m3.OpType.Add) if css else m3.CrossSection()


def wall_region(walls: list[dict]) -> m3.CrossSection:
    """The union of the walls' footprints (with their mitred ends), small gaps closed."""
    from torins_core.geometry import wall_end_adjustments, wall_footprint

    if not walls:
        return m3.CrossSection()
    adj = wall_end_adjustments(walls)
    feet = [_cs([(float(p[0]), float(p[1])) for p in wall_footprint(w, adj[w["id"]])]) for w in walls]
    u = _union(feet)
    return u.offset(CLOSE, m3.JoinType.Miter).offset(-CLOSE, m3.JoinType.Miter)


def spaces(walls: list[dict]) -> list[list[list[float]]]:
    """The regions the walls enclose, as polygons on the wall faces (largest first)."""
    region = wall_region(walls)
    if region.is_empty():
        return []
    out = []
    for part in region.decompose():
        cons = part.to_polygons()
        if len(cons) < 2:
            continue
        outer = max(cons, key=lambda c: abs(_signed(c)))
        for c in cons:
            if c is outer or len(c) < 3 or abs(_signed(c)) < MIN_SPACE:
                continue
            out.append([[round(float(x), 3), round(float(y), 3)] for x, y in c])
    return sorted(out, key=lambda p: -abs(_signed(p)))


def _with_slivers(region: m3.CrossSection) -> m3.CrossSection:
    """The wall region with the small holes where walls meet filled in (too small to be a room,
    but ground would show through them)."""
    if region.is_empty():
        return region
    small = []
    for part in region.decompose():
        cons = part.to_polygons()
        if len(cons) < 2:
            continue
        outer = max(cons, key=lambda c: abs(_signed(c)))
        small += [_cs(c) for c in cons if c is not outer and len(c) >= 3 and abs(_signed(c)) < MIN_SPACE]
    return region + _union(small) if small else region


def unclaimed(level: dict, fitted: dict[str, dict] | None = None) -> list[float]:
    """Areas (m²) of enclosed spaces that no room lies in: a closet or room not drawn yet."""
    fitted = fitted if fitted is not None else fit(level)
    used = {f["space"] for f in fitted.values() if f["space"] is not None}
    return [round(abs(_signed(p)), 1) for i, p in enumerate(spaces(level.get("walls", []))) if i not in used]


def _area(cs: m3.CrossSection) -> float:
    return float(cs.area()) if not cs.is_empty() else 0.0


def fit(level: dict) -> dict[str, dict]:
    """For each room of a level: {"polygon": fitted polygon, "how": "space" | "clipped" | "kept",
    "space": index or None}. Outdoor rooms and rooms in no enclosed space are kept as drawn."""
    walls = level.get("walls", [])
    sp = spaces(walls)
    sp_cs = [_cs(p) for p in sp]
    rooms = [r for r in level.get("rooms", []) if len(r.get("polygon", [])) >= 3]
    best: dict[str, tuple[int, float]] = {}
    for r in rooms:
        if r.get("outdoor"):
            continue
        rc = _cs(r["polygon"])
        ra = _area(rc)
        if ra <= 0:
            continue
        scores = [(i, _area(rc ^ s)) for i, s in enumerate(sp_cs)]
        if not scores:
            continue
        i, ov = max(scores, key=lambda t: t[1])
        # it belongs to a space when most of it lies there, or it covers most of that space
        if ov >= 0.5 * ra or ov >= 0.5 * _area(sp_cs[i]):
            best[r["id"]] = (i, ov)
    share: dict[int, list[str]] = {}
    for rid, (i, _) in best.items():
        share.setdefault(i, []).append(rid)
    out: dict[str, dict] = {}
    for r in rooms:
        if r["id"] not in best:
            out[r["id"]] = {"polygon": r["polygon"], "how": "kept", "space": None}
            continue
        i = best[r["id"]][0]
        if len(share[i]) == 1:
            out[r["id"]] = {"polygon": sp[i], "how": "space", "space": i}
        # rooms sharing a space are set below
    for i, rids in share.items():
        if len(rids) < 2:
            continue
        own = {rid: _cs(next(r for r in rooms if r["id"] == rid)["polygon"]) ^ sp_cs[i] for rid in rids}
        for rid, cs in _share_out(own, sp_cs[i]).items():
            parts = _polys(cs)
            orig = next(r for r in rooms if r["id"] == rid)["polygon"]
            # the stored outline is one polygon (the main piece); floors use every piece
            out[rid] = {"polygon": parts[0] if parts else orig, "pieces": parts or [orig], "how": "clipped", "space": i}
    return out


def _share_out(own: dict[str, m3.CrossSection], space: m3.CrossSection, step: float = 0.1, reach: float = 4.0) -> dict:
    """Rooms that share one open space: each keeps what it drew inside the space, and the rest of
    the space goes to whichever room is nearest (all grow together, step by step), so together
    they fill it with no gap and no overlap."""
    taken = _union(list(own.values()))
    got = dict(own)
    d = 0.0
    while d < reach and _area(space - taken) > 1e-3:
        d += step
        for rid, cs in own.items():
            new = (cs.offset(d, m3.JoinType.Miter) ^ space) - taken
            if not new.is_empty():
                got[rid] = got[rid] + new
                taken = taken + new
    return got


def slabs(level: dict, fitted: dict[str, dict] | None = None) -> dict[str, list[list[list[float]]]]:
    """Floor/ceiling outlines per room: the fitted polygon plus the strip under the walls around it,
    so floors and ceilings meet the walls with no gap. The strip is shared between the rooms on
    either side: all rooms grow into it together in small steps and each step's new ground goes to
    whoever reaches it first (about half a wall each). Rooms kept as drawn (terraces) keep their
    outline but reach the walls beside them."""
    fitted = fitted if fitted is not None else fit(level)
    region = _with_slivers(wall_region(level.get("walls", [])))
    grow = {rid: _union([_cs(q) for q in f.get("pieces") or [f["polygon"]]]) for rid, f in fitted.items() if f["how"] != "kept"}
    out: dict[str, list] = {rid: [f["polygon"]] for rid, f in fitted.items() if f["how"] == "kept" or region.is_empty()}
    if region.is_empty() or not grow:
        return {**out, **{rid: [fitted[rid]["polygon"]] for rid in grow}}
    taken = _union(list(grow.values()))
    got = dict(grow)
    steps = 6
    for k in range(1, steps + 1):
        d = UNDER * k / steps
        for rid, rc in grow.items():
            new = (rc.offset(d, m3.JoinType.Miter) ^ region) - taken
            if not new.is_empty():
                got[rid] = got[rid] + new
                taken = taken + new
    for rid, cs in got.items():
        out[rid] = _polys(cs) or [fitted[rid]["polygon"]]
    # rooms kept as drawn (a terrace, a room in no enclosed space) also reach the walls next to
    # them: under what the rooms left of the walls, and across a gap of up to GAP to a wall
    inside = _union([_cs(q) for q in spaces(level.get("walls", []))])  # never into the house
    near = region.offset(GAP, m3.JoinType.Miter) - inside
    for rid, f in fitted.items():
        if f["how"] == "kept":
            rc = _cs(f["polygon"])
            extra = _toward_walls(f["polygon"], near, UNDER + GAP) - taken
            if not extra.is_empty():
                taken = taken + extra
                out[rid] = _polys(rc + extra) or [f["polygon"]]
    return out


def _toward_walls(poly, near: m3.CrossSection, reach: float) -> m3.CrossSection:
    """What a room kept as drawn (a terrace) may add to reach its walls: each edge swept outward by
    `reach`, kept only where a wall runs along most of that edge. An edge that faces the garden adds
    nothing, not even a sliver where its end comes near a wall."""
    pts = [(float(p[0]), float(p[1])) for p in poly]
    if _signed(pts) < 0:
        pts = pts[::-1]
    out = []
    for i in range(len(pts)):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % len(pts)]
        L = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        if L < 1e-6:
            continue
        nx, ny = (y2 - y1) / L * reach, -(x2 - x1) / L * reach  # outward for a counter-clockwise outline
        strip = _cs([(x1, y1), (x2, y2), (x2 + nx, y2 + ny), (x1 + nx, y1 + ny)]) ^ near
        if strip.is_empty():
            continue
        # how much of the edge the wall strip covers: its extent along the edge
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        ts = [(px - x1) * ux + (py - y1) * uy for c in strip.to_polygons() for px, py in c]
        if ts and (min(L, max(ts)) - max(0.0, min(ts))) >= 0.5 * L:
            out.append(strip)
    return _union(out)
