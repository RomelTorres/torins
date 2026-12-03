"""House model -> triangle meshes, without Blender.

A port of the housegen Blender builder to numpy + manifold3d (exact, fast mesh booleans):
walls with mitred junctions and openings, doors and windows, floors and ceilings, stair wells,
roofs with holes that trim the walls and ceilings below them, panels, stairs and railings,
parametric furniture, and the ground with basement pits.

Each element becomes a ``Part``: triangles grouped by material, plus the ``hg_*`` metadata the
viewer uses for selection ("wall:w1" -> house.json). After a boolean, a triangle's material is
recovered from the plane it lies on (e.g. a wall's left face), so materials never have to be
carried through the booleans. Cut faces (reveals, trims) get the element's edge material.

Units are metres; x east, y north, z up. ``build(house)`` returns the parts; ``glb.write`` turns
them into a GLB.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import manifold3d as mf
import numpy as np

from torins_core.roofs import faces as roof_faces
from torins_core.roofs import ridges as roof_ridges
from torins_core.rooms import slabs as room_slabs

# Raise when the same model builds into different shapes (bakes made before are then stale).
# 2: floors and ceilings reach the walls (rooms.slabs).
GEOMETRY_VERSION = 14  # 14: only a raised ground floor reaches down to the garden, never the storey above one at ground level; 13: a roof touching a wall by a sliver does not cut it; 12: dormer roofs spare nothing behind their hole; wall faces above the roofs are facade; 11: walls under a cross gable rise to it; 10: a roof trims only walls under it, not those beside or on it; 9: roof windows get their glass from the roof; 8: the house facade material; 7: outside faces with no finish are the facade render; 6: unset doors open into the room, wide ones shut; 2: floors and ceilings reach the walls; 3: terraces too, roofs over any outline; 4: trims under valleys; 5: terraces grow only toward walls, raised floors stand on a plinth

TOL = 0.02  # m: endpoint snapping tolerance for wall junctions
FRAME_W = 0.05  # window/door frame profile width
WALL_EDGE = "wall_edge"


# --------------------------------------------------------------------------- parts


@dataclass
class Part:
    kind: str
    id: str
    level: str = ""
    extras: dict = field(default_factory=dict)
    groups: dict[str, list[np.ndarray]] = field(default_factory=dict)  # material -> [(m, 3, 3) triangles]
    solids: list[Mesh] = field(default_factory=list)  # closed solids, for cuts (sections); walls, slabs, roofs

    @property
    def name(self) -> str:
        return f"{self.kind}:{self.id}" if self.kind != "ground" else "ground"

    def add(self, material: str, tris: np.ndarray) -> None:
        if len(tris):
            self.groups.setdefault(material, []).append(np.asarray(tris, dtype=np.float64).reshape(-1, 3, 3))

    def triangles(self, material: str | None = None) -> np.ndarray:
        arrs = [a for m, g in self.groups.items() if material in (None, m) for a in g]
        return np.concatenate(arrs) if arrs else np.zeros((0, 3, 3))


# --------------------------------------------------------------------------- small vector helpers


def v2(p) -> np.ndarray:
    return np.array([p[0], p[1]], dtype=np.float64)


def _x3(a, b):
    """a x b as a 3-tuple (the hot paths here deal in 3-vectors, where numpy's call overhead
    costs more than the work)."""
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm3(x, y, z) -> float:
    return math.sqrt(x * x + y * y + z * z)


def cross2(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def unit(v: np.ndarray) -> np.ndarray:
    a = v if isinstance(v, np.ndarray) else np.asarray(v, dtype=np.float64)
    if a.shape == (3,):
        x, y, z = float(a[0]), float(a[1]), float(a[2])
        n = _norm3(x, y, z)
        return np.array([x / n, y / n, z / n]) if n > 1e-12 else a
    if a.shape == (2,):
        x, y = float(a[0]), float(a[1])
        n = math.hypot(x, y)
        return np.array([x / n, y / n]) if n > 1e-12 else a
    n = float(np.linalg.norm(a))
    return a / n if n > 1e-12 else a


def newell(pts: np.ndarray) -> np.ndarray:
    """Unit normal of a planar 3D polygon (right-hand rule over the point order)."""
    k = len(pts)
    nx = ny = nz = 0.0
    for i in range(k):
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[(i + 1) % k]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    n = _norm3(nx, ny, nz)
    return np.array([nx / n, ny / n, nz / n]) if n > 1e-12 else np.array([0.0, 0.0, 1.0])


def signed_area(poly2) -> float:
    p = np.asarray(poly2, dtype=np.float64)
    q = np.roll(p, -1, axis=0)
    return float(np.sum(p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]) / 2)


def point_in_poly(p, poly) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i][0], poly[i][1]
        x1, y1 = poly[(i + 1) % n][0], poly[(i + 1) % n][1]
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < (x1 - x0) * (p[1] - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


# --------------------------------------------------------------------------- solids


@dataclass
class Mesh:
    """Indexed triangle mesh with outward-facing (CCW) triangles."""

    verts: np.ndarray  # (n, 3)
    tris: np.ndarray  # (m, 3) int

    def soup(self) -> np.ndarray:
        return self.verts[self.tris]

    def manifold(self) -> mf.Manifold:
        return mf.Manifold(mf.Mesh(vert_properties=self.verts.astype(np.float32), tri_verts=self.tris.astype(np.uint32)))


def _plane_basis(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    nx, ny, nz = float(n[0]), float(n[1]), float(n[2])
    if abs(nx) < 0.9:
        u = _x3((1.0, 0.0, 0.0), (nx, ny, nz))
    else:
        u = _x3((0.0, 1.0, 0.0), (nx, ny, nz))
    lu = _norm3(*u)
    u = tuple(x / lu for x in u)
    v = _x3((nx, ny, nz), u)  # n x u; with u unit and n unit, v is unit too
    return np.array(u), np.array(v)  # u x v = n


def _convex3(pts: np.ndarray, n: np.ndarray) -> bool:
    """True when the planar polygon turns only one way about n (collinear points allowed)."""
    k = len(pts)
    nx, ny, nz = float(n[0]), float(n[1]), float(n[2])
    sign = 0
    for i in range(k):
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[(i + 1) % k]
        x2, y2, z2 = pts[(i + 2) % k]
        e1x, e1y, e1z = x1 - x0, y1 - y0, z1 - z0
        e2x, e2y, e2z = x2 - x1, y2 - y1, z2 - z1
        d = (e1y * e2z - e1z * e2y) * nx + (e1z * e2x - e1x * e2z) * ny + (e1x * e2y - e1y * e2x) * nz
        if d > 1e-12:
            sign |= 1
        elif d < -1e-12:
            sign |= 2
        if sign == 3:  # turned both ways (whichever came first)
            return False
    return True


def _triangulate(poly3: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Triangles (indices) of a planar polygon, CCW about n."""
    k = len(poly3)
    if k == 3:
        return np.array([[0, 1, 2]])
    if _convex3(poly3, n):  # the common case (rooms, treads, beams): a fan, no triangulator
        t = np.array([[0, i, i + 1] for i in range(1, k - 1)], dtype=np.int64)
    else:
        u, v = _plane_basis(n)
        p2 = np.stack([poly3 @ u, poly3 @ v], axis=1)
        # the triangulator wants a counter-clockwise outline; the basis may mirror the polygon
        cw = float(np.sum(p2[:, 0] * np.roll(p2[:, 1], -1) - np.roll(p2[:, 0], -1) * p2[:, 1])) < 0
        q = p2[::-1] if cw else p2
        t = np.asarray(mf.triangulate([q]), dtype=np.int64).reshape(-1, 3)
        if not len(t):
            return t
        if cw:
            t = k - 1 - t
        # every triangle CCW about n (not just the first: a mirrored basis flips them all)
        a, b, c = poly3[t[:, 0]], poly3[t[:, 1]], poly3[t[:, 2]]
        flip = np.einsum("ij,j->i", np.cross(b - a, c - a), n) < 0
        t[flip] = t[flip][:, ::-1]
        return t
    a, b, c = poly3[t[0, 0]], poly3[t[0, 1]], poly3[t[0, 2]]
    e1, e2 = b - a, c - a
    if ((e1[1] * e2[2] - e1[2] * e2[1]) * n[0] + (e1[2] * e2[0] - e1[0] * e2[2]) * n[1] + (e1[0] * e2[1] - e1[1] * e2[0]) * n[2]) < 0:
        t = t[:, ::-1]
    return t


def sweep(base, offset) -> Mesh:
    """Closed solid between a planar polygon ``base`` and ``base + offset`` (offset not in its plane)."""
    b = np.asarray(base, dtype=np.float64)
    if b.shape[1] == 2:
        b = np.concatenate([b, np.zeros((len(b), 1))], axis=1)
    off = np.asarray(offset, dtype=np.float64)
    m = newell(b)
    if float(m @ off) < 0:
        b = b[::-1].copy()
        m = -m  # flipping the point order flips the normal
    k = len(b)
    tri = _triangulate(b, m)
    verts = np.concatenate([b, b + off])
    faces = [tri[:, ::-1], tri + k]  # base faces away from offset, top towards it
    i = np.arange(k)
    j = (i + 1) % k
    faces += [np.stack([i, j, j + k], axis=1), np.stack([i, j + k, i + k], axis=1)]
    return Mesh(verts, np.concatenate(faces))


def prism(poly2, z0: float, z1: float) -> Mesh:
    p = np.asarray(poly2, dtype=np.float64)[:, :2]
    return sweep(np.concatenate([p, np.full((len(p), 1), z0)], axis=1), (0, 0, z1 - z0))


def box(origin, a, b, la: float, lb: float, z0: float, z1: float) -> Mesh:
    """Box spanning origin + [0, la]*a + [0, lb]*b (a, b unit 2D vectors), z0..z1."""
    o, a, b = v2(origin), v2(a), v2(b)
    return prism([o, o + a * la, o + a * la + b * lb, o + b * lb], z0, z1)


def beam(a3, b3, size: float) -> Mesh | None:
    """Square bar from 3D point a to b."""
    ax, ay, az = float(a3[0]), float(a3[1]), float(a3[2])
    bx, by, bz = float(b3[0]), float(b3[1]), float(b3[2])
    dx, dy, dz = bx - ax, by - ay, bz - az
    n = _norm3(dx, dy, dz)
    if n < 1e-6:
        return None
    dx, dy, dz = dx / n, dy / n, dz / n
    up = (0.0, 0.0, 1.0) if abs(dz) < 0.95 else (1.0, 0.0, 0.0)
    u = _x3((dx, dy, dz), up)
    lu = _norm3(*u)
    s = size / 2 / lu
    u = (u[0] * s, u[1] * s, u[2] * s)  # already the half-size offset
    v = _x3((dx, dy, dz), (u[0] / s, u[1] / s, u[2] / s))  # d x unit(u): unit, since d is unit and perpendicular
    v = (v[0] * s, v[1] * s, v[2] * s)
    ring = np.array(
        [
            [ax - u[0] - v[0], ay - u[1] - v[1], az - u[2] - v[2]],
            [ax + u[0] - v[0], ay + u[1] - v[1], az + u[2] - v[2]],
            [ax + u[0] + v[0], ay + u[1] + v[1], az + u[2] + v[2]],
            [ax - u[0] + v[0], ay - u[1] + v[1], az - u[2] + v[2]],
        ]
    )
    return sweep(ring, (dx * n, dy * n, dz * n))


def subtract(m: Mesh, cutters: list[Mesh]) -> Mesh:
    if not cutters:
        return m
    try:
        res = mf.Manifold.batch_boolean([m.manifold()] + [c.manifold() for c in cutters], mf.OpType.Subtract)
        out = res.to_mesh()
    except Exception:  # a degenerate input: keep the uncut solid rather than lose the element
        return m
    v = np.asarray(out.vert_properties, dtype=np.float64)[:, :3]
    t = np.asarray(out.tri_verts, dtype=np.int64).reshape(-1, 3)
    if not len(t) and len(m.tris):
        return Mesh(v, t)  # fully cut away
    return Mesh(v, t)


def intersect(m: Mesh, other: Mesh) -> Mesh:
    try:
        out = mf.Manifold.batch_boolean([m.manifold(), other.manifold()], mf.OpType.Intersect).to_mesh()
    except Exception:
        return Mesh(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64))
    return Mesh(np.asarray(out.vert_properties, dtype=np.float64)[:, :3], np.asarray(out.tri_verts, dtype=np.int64).reshape(-1, 3))


def tri_frames(soup: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unit normals and centroids of triangles (m, 3, 3)."""
    e1, e2 = soup[:, 1] - soup[:, 0], soup[:, 2] - soup[:, 0]
    n = np.stack(
        (
            e1[:, 1] * e2[:, 2] - e1[:, 2] * e2[:, 1],
            e1[:, 2] * e2[:, 0] - e1[:, 0] * e2[:, 2],
            e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0],
        ),
        axis=1,
    )
    ln = np.sqrt(np.einsum("ij,ij->i", n, n))[:, None]
    return n / np.where(ln < 1e-15, 1, ln), soup.mean(axis=1)


def bbox(m: Mesh) -> tuple[np.ndarray, np.ndarray]:
    if not len(m.verts):
        return np.zeros(3), np.zeros(3)
    return m.verts.min(axis=0), m.verts.max(axis=0)


def xy_overlap(a, b) -> bool:
    (a0, a1), (b0, b1) = a, b
    return a0[0] < b1[0] and b0[0] < a1[0] and a0[1] < b1[1] and b0[1] < a1[1] and a1[2] > b0[2]


# --------------------------------------------------------------------------- wall junctions


def _wall_dir(w) -> np.ndarray:
    return unit(v2(w["end"]) - v2(w["start"]))


def _parallel(w1, w2) -> bool:
    return abs(cross2(_wall_dir(w1), _wall_dir(w2))) < 0.02


def _touch(p, w):
    """'end' if p is at an endpoint of w, 'mid' if on its interior, else None."""
    # plain floats: called for every wall end against every wall, where numpy's per-call cost on
    # 2-vectors outweighs the arithmetic
    px, py = float(p[0]), float(p[1])
    sx, sy = float(w["start"][0]), float(w["start"][1])
    ex, ey = float(w["end"][0]), float(w["end"][1])
    if math.hypot(px - sx, py - sy) < TOL or math.hypot(px - ex, py - ey) < TOL:
        return "end"
    dx, dy = ex - sx, ey - sy
    dd = dx * dx + dy * dy
    if dd <= 0:
        return None
    t = ((px - sx) * dx + (py - sy) * dy) / dd
    if 0 < t < 1 and math.hypot(sx + dx * t - px, sy + dy * t - py) < TOL:
        return "mid"
    return None


def wall_end_adjustments(walls: list[dict]) -> dict:
    """Per wall, how to finish each end so junctions close cleanly.

    * straight continuation          -> 0
    * T-stem (ends on another wall)  -> trim by half the through-wall's thickness
    * L-corner (exactly two walls)   -> ("miter", other, crossed): cut along the bisector
    * 3+ walls meeting at ends       -> lower-index wall extends, others trim (approximate)
    """
    adj = {}
    for i, w in enumerate(walls):
        res: list = [0.0, 0.0]
        for k, p in enumerate((w["start"], w["end"])):
            p = v2(p)
            others = [(j, o, t) for j, o in enumerate(walls) if j != i and (t := _touch(p, o))]
            if not others:
                continue
            if any(t == "end" and _parallel(w, o) for _, o, t in others):
                continue
            through = [o for _, o, t in others if t == "mid"]
            ends = [o for _, o, t in others if t == "end"]
            pairs = [(a, b) for x, a in enumerate(ends) for b in ends[x + 1 :] if _parallel(a, b)]
            if through or pairs:
                th = [o["thickness"] for o in through] + [o["thickness"] for a, b in pairs for o in (a, b)]
                res[k] = -max(th) / 2
                continue
            if len(others) == 1:
                _, o, _ = others[0]
                o_starts_here = np.linalg.norm(v2(o["start"]) - p) < TOL
                res[k] = ("miter", o, (k == 1) != o_starts_here)
                continue
            primary = min([i] + [j for j, _, _ in others])
            res[k] = max(o["thickness"] for _, o, _ in others) / 2 if primary == i else -walls[primary]["thickness"] / 2
        adj[w["id"]] = res
    return adj


# --------------------------------------------------------------------------- walls and openings


def wall_footprint(w, ends) -> list[np.ndarray]:
    s, e = v2(w["start"]), v2(w["end"])
    d = unit(e - s)
    n = np.array([-d[1], d[0]])
    t = w["thickness"]

    def end_points(k):
        base = s if k == 0 else e
        info = ends[k]
        if isinstance(info, tuple):
            _, o, crossed = info
            do = _wall_dir(o)
            no = np.array([-do[1], do[0]])
            os_ = v2(o["start"])
            out = []
            for side in (-1, 1):  # right, left
                p0 = base + n * side * t / 2
                q0 = os_ + no * (side * (-1 if crossed else 1)) * o["thickness"] / 2
                den = cross2(d, do)
                out.append(p0 if abs(den) < 1e-6 else p0 + d * (cross2(q0 - p0, do) / den))
            return out
        b = base - d * info if k == 0 else base + d * info
        return [b - n * t / 2, b + n * t / 2]

    (sr, sl), (er, el) = end_points(0), end_points(1)
    return [sr, er, el, sl]


def wall_mesh(w, lv, ends, foot: float | None = None) -> Mesh:
    """`foot`: where a wall without a base starts when its floor is raised above the garden (the
    plinth down to the ground); by default just under the floor."""
    z0 = lv["elevation"]
    z1 = z0 + (w.get("height") or lv["wall_height"])
    base = w.get("base") or 0.0
    bottom = z0 + base if base > 0 else (foot if foot is not None else z0) - 0.02
    solid = prism(wall_footprint(w, ends), bottom, z1)
    s, e = v2(w["start"]), v2(w["end"])
    d = unit(e - s)
    n = np.array([-d[1], d[0]])
    t = w["thickness"]
    cutters = []
    for o in lv.get("openings", []):
        if o["wall_id"] != w["id"]:
            continue
        c = s + d * (o["offset"] - o["width"] / 2)
        sill = o.get("sill_height", 0.0)
        oz0 = z0 + sill if sill > 0 else z0 - 0.05
        cutters.append(box(c - n * (t / 2 + 0.1), d, n, o["width"], t + 0.2, oz0, z0 + sill + o["height"]))
    return subtract(solid, cutters)


def default_face(w, lv, side: int, facade: str | None = None) -> str:
    """The material of a wall face with no finish set: the facade (the house's, else the render)
    where no room of the level lies on that side (side 1: left of start→end, -1: right), white
    paint inside. On a level without rooms every face is paint."""
    rooms = [r["polygon"] for r in lv.get("rooms", []) if len(r.get("polygon") or []) >= 3]
    if not rooms:
        return "paint_white"
    s, e = v2(w["start"]), v2(w["end"])
    d = unit(e - s)
    n = np.array([-d[1], d[0]]) * side
    probes = [s + (e - s) * f + n * (w["thickness"] / 2 + 0.4) for f in (0.25, 0.5, 0.75)]
    inside = any(point_in_poly(q, poly) for q in probes for poly in rooms)
    return "paint_white" if inside else facade or "plaster_exterior"


def wall_part(w, lv, mesh: Mesh, facade: str | None = None) -> Part:
    s, e = v2(w["start"]), v2(w["end"])
    d = unit(e - s)
    n = np.array([-d[1], d[0]])
    t = w["thickness"]
    fin = w.get("finish") or {}
    soup = mesh.soup()
    nrm, cen = tri_frames(soup)
    off = (cen[:, :2] - s) @ n
    nd = nrm[:, :2] @ n
    left = (nd > 0.99) & (np.abs(off - t / 2) < 2e-3)
    right = (nd < -0.99) & (np.abs(off + t / 2) < 2e-3)
    p = Part("wall", w["id"], lv["id"], {"hg_trim": bool(w.get("trim_to_roof", True))})
    p.add(fin.get("left") or default_face(w, lv, 1, facade), soup[left])
    p.add(fin.get("right") or default_face(w, lv, -1, facade), soup[right])
    p.add(WALL_EDGE, soup[~(left | right)])
    return p


def door_swing(o, w, lv) -> tuple[str, float]:
    """(swing, open angle) of a door. Unset, a door opens into the room it leads to (an outside
    door opens inwards, as doors do), and a door wider than 2 m (a garage door, a sliding glass
    door) is drawn shut."""
    angle = o.get("open_angle_deg")
    angle = float(angle) if angle is not None else 0.0 if o["width"] > 2.0 else 90.0
    if o.get("swing"):
        return o["swing"], angle
    s, e = v2(w["start"]), v2(w["end"])
    d = unit(e - s)
    n = np.array([-d[1], d[0]])
    mid = s + d * o["offset"]
    probe = w["thickness"] / 2 + 0.4
    rooms = [r["polygon"] for r in lv.get("rooms", []) if len(r.get("polygon", [])) >= 3]
    room_left = any(point_in_poly(mid + n * probe, poly) for poly in rooms)
    room_right = any(point_in_poly(mid - n * probe, poly) for poly in rooms)
    return ("right" if room_right and not room_left else "left"), angle


def opening_parts(o, w, lv) -> list[Part]:
    s, e = v2(w["start"]), v2(w["end"])
    d = unit(e - s)
    n = np.array([-d[1], d[0]])
    t = w["thickness"]
    z0 = lv["elevation"] + o.get("sill_height", 0.0)
    z1 = z0 + o["height"]
    W = o["width"]
    lo = s + d * (o["offset"] - W / 2)
    frame = o.get("frame_material") or "frame_white"
    f = FRAME_W
    out = []
    if o["type"] == "window":
        depth = 0.08
        back = lo - n * depth / 2
        p = Part("window", o["id"], lv["id"])
        for m in (
            box(back, d, n, f, depth, z0, z1),
            box(back + d * (W - f), d, n, f, depth, z0, z1),
            box(back + d * f, d, n, W - 2 * f, depth, z0, z0 + f),
            box(back + d * f, d, n, W - 2 * f, depth, z1 - f, z1),
        ):
            p.add(frame, m.soup())
        if W > 1.4:
            p.add(frame, box(back + d * (W / 2 - f / 2), d, n, f, depth, z0 + f, z1 - f).soup())
        p.add("glass", box(lo + d * f - n * 0.006, d, n, W - 2 * f, 0.012, z0 + f, z1 - f).soup())
        out.append(p)
    elif o["type"] == "door":
        depth = t + 0.02
        back = lo - n * depth / 2
        p = Part("door", o["id"], lv["id"])
        for m in (
            box(back, d, n, f, depth, z0, z1),
            box(back + d * (W - f), d, n, f, depth, z0, z1),
            box(back + d * f, d, n, W - 2 * f, depth, z1 - f, z1),
        ):
            p.add(frame, m.soup())
        out.append(p)
        leaf_t, leaf_w = 0.04, W - 2 * f - 0.006
        swing, angle = door_swing(o, w, lv)
        side = n if swing == "left" else -n
        if o.get("hinge", "start") == "start":
            hinge, along = lo + d * (f + 0.003), d
        else:
            hinge, along = lo + d * (W - f - 0.003), -d
        hinge = hinge + side * (t / 2 - 0.01)
        th = math.radians(angle)
        a = along * math.cos(th) + side * math.sin(th)
        b = -side * math.cos(th) + along * math.sin(th)
        leaf = Part("door_leaf", o["id"], lv["id"])
        leaf.add(o.get("leaf_material") or "door_wood", box(hinge, a, b, leaf_w, leaf_t, z0 + 0.01, z1 - f - 0.003).soup())
        out.append(leaf)
    else:  # an "opening": just the hole
        pass
    return out


# --------------------------------------------------------------------------- furniture


def furniture_part(f, lv) -> Part:
    W, D, H = f["size"]
    x, y, z = f["position"]
    th = math.radians(f.get("rotation_deg", 0.0))
    a = np.array([math.cos(th), math.sin(th)])  # width axis
    b = np.array([-a[1], a[0]])  # depth axis, front at v=0
    origin = np.array([x, y]) - a * W / 2 - b * D / 2
    zb = lv["elevation"] + z
    primary = f.get("material") or "placeholder"
    secondary = f.get("secondary_material") or primary
    p = Part("furniture", f["id"], lv["id"], {"hg_description": f.get("description", "")})

    def part(u0, v0, z0, u1, v1, z1, mi=0):
        p.add(secondary if mi else primary, box(origin + a * u0 + b * v0, a, b, u1 - u0, v1 - v0, zb + z0, zb + z1).soup())

    def legs(h, s=0.05, inset=0.03):
        for u in (inset, W - inset - s):
            for v in (inset, D - inset - s):
                part(u, v, 0, u + s, v + s, h)

    k = f.get("kind", "box")
    t = 0.03
    if k == "desk":
        part(0, 0, H - t, W, D, H)
        part(0.02, 0.02, 0, 0.045, D - 0.02, H - t)
        part(W - 0.045, 0.02, 0, W - 0.02, D - 0.02, H - t)
        part(0.045, D - 0.04, H * 0.35, W - 0.045, D - 0.02, H - t)
    elif k == "table":
        part(0, 0, H - t, W, D, H)
        legs(H - t, 0.06, 0.06)
    elif k == "chair":
        seat = min(0.46, H * 0.5)
        part(0, 0, seat - 0.04, W, D, seat, 1)
        legs(seat - 0.04, 0.035, 0.02)
        part(0.02, D - 0.04, seat, W - 0.02, D - 0.01, H)
    elif k == "bed":
        part(0, 0, 0.08, W, D, 0.32)
        legs(0.08, 0.06, 0.02)
        part(0.04, 0.04, 0.32, W - 0.04, D - 0.06, 0.52, 1)
        part(0, D - 0.06, 0, W, D, H)
    elif k == "sofa":
        arm = min(0.16, W * 0.15)
        part(0, 0, 0.05, W, D, 0.25)
        part(arm, 0.02, 0.25, W - arm, D - 0.2, 0.44, 1)
        part(0, D - 0.2, 0.25, W, D, H, 1)
        part(0, 0, 0.25, arm, D - 0.2, 0.62, 1)
        part(W - arm, 0, 0.25, W, D - 0.2, 0.62, 1)
    elif k == "wardrobe":
        part(0, 0.02, 0, W, D, H)
        n = max(1, round(W / 0.5))
        for i in range(n):
            u0 = W * i / n
            part(u0 + 0.004, 0, 0.05, u0 + W / n - 0.004, 0.02, H - 0.02)
            hu = u0 + (W / n - 0.06 if i % 2 == 0 else 0.04)
            part(hu, -0.02, H * 0.45, hu + 0.02, 0, H * 0.6, 1)
    elif k == "shelf":
        part(0, 0, 0, t, D, H)
        part(W - t, 0, 0, W, D, H)
        part(t, D - 0.01, 0, W - t, D, H)
        z_ = 0.0
        while z_ <= H - t + 1e-6:
            part(t, 0, z_, W - t, D - 0.01, z_ + t)
            z_ += 0.36
        part(t, 0, H - t, W - t, D - 0.01, H)
    elif k == "cabinet":
        part(0, 0.03, 0.08, W, D, H - t)
        part(0, 0, H - t, W, D, H, 1)
        part(0.03, 0.05, 0, W - 0.03, D, 0.08)
    else:
        part(0, 0, 0, W, D, H)
    return p


# --------------------------------------------------------------------------- stairs


def _clean_poly(poly) -> list[np.ndarray]:
    out: list[np.ndarray] = []
    for q in poly:
        q = v2(q)
        if not out or np.linalg.norm(q - out[-1]) > 1e-3:
            out.append(q)
    if len(out) > 1 and np.linalg.norm(out[0] - out[-1]) < 1e-3:
        out.pop()
    return out


def _side_profile(side, at: list[float], z: list[float]) -> list[np.ndarray]:
    """3D points along a stair side: the nosing positions ``at`` with heights ``z``, plus the
    side's corner vertices in between (heights interpolated)."""
    pts = []
    for k in range(len(at)):
        if k:
            for vtx, c in zip(side.pts[1:-1], side.cum[1:-1], strict=False):
                if at[k - 1] + 1e-6 < c < at[k] - 1e-6:
                    t = (c - at[k - 1]) / (at[k] - at[k - 1])
                    pts.append(np.array([vtx[0], vtx[1], z[k - 1] + (z[k] - z[k - 1]) * t]))
        p = side.at(at[k])
        pts.append(np.array([p[0], p[1], z[k]]))
    return pts


def _rail_line(lay, sgn: int, z0: float, n: int, inset: float = 0.06, step: float = 0.04):
    """Handrail segments along one side, rounded around the corners (radius ~ half the width) and
    rising with the walking line, so it climbs evenly even where winders bunch up at a newel.
    Yields (a3, b3, baluster_at_a)."""
    path = lay.path
    d_side = lay.width / 2 - inset
    r = max(lay.width / 2, d_side + 0.05)
    corners = [path.cum[k] for k in range(1, len(path.pts) - 1)]
    dirs = [unit(b - a) for a, b in zip(path.pts, path.pts[1:], strict=False)]
    last = lay.stations[n - 1]

    def normal(sv: float) -> np.ndarray:
        j = next((j for j in range(len(path.seg)) if sv <= path.cum[j + 1] + 1e-12), len(path.seg) - 1)
        d = dirs[j]
        for k, c in enumerate(corners):
            if abs(sv - c) < r:
                t = (sv - (c - r)) / (2 * r)
                t = t * t * (3 - 2 * t)
                d = unit(dirs[k] * (1 - t) + dirs[k + 1] * t)
        return np.array([-d[1], d[0]]) * sgn

    def z(sv: float) -> float:
        return z0 + min(sv / lay.going + 1, n) * lay.riser + 0.9 if lay.going > 0 else z0

    pts = []
    sv = 0.0
    while sv < last + 1e-9:
        p = path.at(sv) + normal(sv) * d_side
        pts.append(np.array([p[0], p[1], z(min(sv, last))]))
        sv += step
    since = 1.0
    for a3, b3 in zip(pts, pts[1:], strict=False):
        since += float(np.linalg.norm(b3[:2] - a3[:2]))
        post = since >= 0.12
        if post:
            since = 0.0
        yield a3, b3, post
    if pts:  # end post
        yield pts[-1], pts[-1] + np.array([0, 0, 1e-3]), True


def stair_parts(st, lv) -> list[Part]:
    """Treads (straight, winders, landings), stringers and railings from the stair's parameters."""
    from torins_core.stairs import layout

    z0 = lv["elevation"]
    lay = layout(st, z0)
    n = int(st["steps"])
    h = lay.riser
    open_ = st.get("style", "open") == "open"
    tread_mat = st.get("tread_material") or "floor_oak"
    th = float(st.get("tread_thickness", 0.05))
    steps = Part("stair", st["id"], lv["id"])
    for t in lay.treads:
        poly = _clean_poly(t.polygon)
        if len(poly) < 3 or abs(signed_area(poly)) < 1e-4:
            continue
        steps.add(tread_mat, prism(poly, (t.top - th) if open_ else z0, t.top).soup())

    # Side profiles: nosing heights from the first nosing (floor) to the top floor.
    stations = range(n)  # nosing k at station k: front of tread k (k = n-1: the top floor edge)
    zs = [z0 + min(k + 1, n) * h for k in stations]
    sides = {"left": (lay.left, lay.left_at[:n], 1), "right": (lay.right, lay.right_at[:n], -1)}
    if open_ and st.get("stringers", True):
        for side, at, sgn in sides.values():
            top = _side_profile(side, at, [z + 0.04 for z in zs])
            for a, b in zip(top, top[1:], strict=False):
                d = b[:2] - a[:2]
                if np.linalg.norm(d) < 1e-4:
                    continue
                nrm = np.array([-d[1], d[0]]) / np.linalg.norm(d) * sgn  # outwards
                depth = 0.28
                ab, bb = max(a[2] - depth, z0), max(b[2] - depth, z0)
                quad = [np.array([a[0], a[1], ab]), np.array([b[0], b[1], bb]), b, a]
                steps.add(tread_mat, sweep(quad, (nrm[0] * 0.045, nrm[1] * 0.045, 0)).soup())

    rail = Part("railing", st["id"], lv["id"])
    which = {"left": [1], "right": [-1], "both": [1, -1]}.get(st.get("railing", "right"), [])
    for sgn in which:
        for a3, b3, post in _rail_line(lay, sgn, z0, n):
            m = beam(a3, b3, 0.045)
            if m:
                rail.add("steel", m.soup())
            if post:  # balusters about every 12 cm (the usual maximum gap)
                m = beam(np.array([a3[0], a3[1], a3[2] - 0.86]), a3, 0.02)
                if m:
                    rail.add("steel", m.soup())
    return [steps] + ([rail] if rail.groups else [])


# --------------------------------------------------------------------------- roofs and panels


def roof_meshes(rf) -> tuple[Mesh, list[Mesh], np.ndarray]:
    """(roof slab, trim cutters, upward normal)."""
    pts = np.asarray(rf["points"], dtype=np.float64)
    n = newell(pts)
    if n[2] < 0:
        n = -n
    t = rf.get("thickness", 0.3)
    under = pts - n * t
    holes = [prism(h, -100, 100) for h in rf.get("holes") or []]
    lights = [prism(h, -100, 100) for h in rf.get("skylights") or []]
    slab = subtract(sweep(under, n * t), holes + lights)
    cutters: list[Mesh] = []
    if rf.get("trims", True):
        # Everything above the underside, inside the roof's footprint, twice: the underside
        # itself (offset along the normal: up the slope in plan, which closes the gap at a ridge
        # between hand-made faces) and the top face's plan outline dropped vertically onto the
        # underside plane (which reaches into valleys, where the first pulls away). Each grown
        # 5 cm in the roof plane so cutters of neighbouring faces overlap. What shows through a
        # hole (a dormer) is not trimmed; under a skylight it is.
        below = pts - np.array([0.0, 0.0, t / max(abs(float(n[2])), 0.05)])
        import manifold3d as m3

        for base in (under, below):
            # a true outward offset in plan (a face can be non-convex, or touch itself where a
            # valley reaches the ridge), lifted back onto the face's plane
            xy = [(float(x), float(y)) for x, y in base[:, :2]]
            cs = m3.CrossSection([xy], m3.FillRule.NonZero).offset(0.05, m3.JoinType.Miter)
            for poly in cs.to_polygons():
                q = np.asarray(poly, dtype=np.float64)
                if len(q) < 3:
                    continue
                z = base[0, 2] - (n[0] * (q[:, 0] - base[0, 0]) + n[1] * (q[:, 1] - base[0, 1])) / n[2]
                cutters.append(subtract(sweep(np.column_stack([q, z]), (0, 0, 40)), holes))
    return slab, cutters, n


def roof_part(rf, slab: Mesh, n: np.ndarray) -> Part:
    pts = np.asarray(rf["points"], dtype=np.float64)
    soup = slab.soup()
    nrm, cen = tri_frames(soup)
    dn = nrm @ n
    on_top = np.abs((cen - pts[0]) @ n) < 2e-3
    top = (dn > 0.9) & on_top
    bottom = dn < -0.9
    downhill = np.array([n[0], n[1], 0.0])
    ridge = np.zeros(len(soup), dtype=bool)
    if np.linalg.norm(downhill) > 1e-6:
        ridge = ~top & ~bottom & ((nrm @ unit(downhill)) < -0.7)
    mat = rf.get("material") or "roof_tile"
    p = Part("roof", rf["id"])
    p.add(mat, soup[top | ridge])
    p.add(rf.get("underside_material") or "wood_panel", soup[bottom])
    p.add(rf.get("edge_material") or "frame_white", soup[~(top | ridge | bottom)])
    if rf.get("skylights"):  # the glass of each roof window, in this face's plane wherever the face is now
        t = rf.get("thickness", 0.3)
        pane = sweep(pts - n * (t - 0.04), n * max(t - 0.12, 0.04))
        for h in rf["skylights"]:
            g = intersect(pane, prism(h, -100, 100))
            if len(g.tris):
                p.add("glass", g.soup())
    return p


def panel_part(pn) -> Part:
    pts = np.asarray(pn["points"], dtype=np.float64)
    n = newell(pts)
    t = pn.get("thickness", 0.1)
    soup = sweep(pts - n * t, n * t).soup()
    nrm, _ = tri_frames(soup)
    dn = nrm @ n
    front, back = dn > 0.9, dn < -0.9
    mat = pn.get("material") or "brick_red"
    p = Part("panel", pn["id"])
    p.add(mat, soup[front])
    p.add(pn.get("back_material") or mat, soup[back])
    p.add(pn.get("edge_material") or WALL_EDGE, soup[~(front | back)])
    return p


# --------------------------------------------------------------------------- the house


def _open_air_faces(wp: Part, w: dict, faces: list[np.ndarray], facade: str) -> None:
    """Faces painted as inside (a room behind them) that look out above the roofs (the end wall of
    a higher gable standing over a lower roof) are the facade there."""
    if not faces or any((w.get("finish") or {}).values()):
        return
    for mat in ("paint_white", WALL_EDGE):
        if mat in wp.groups:
            _to_facade(wp, mat, faces, facade)


def _to_facade(wp: Part, mat: str, faces: list[np.ndarray], facade: str) -> None:
    tris = np.concatenate(wp.groups[mat])
    nrm, _ = tri_frames(tris)

    def top(q) -> float | None:
        tops = []
        for f in faces:
            if point_in_poly(q[:2], f[:, :2]):
                n = np.cross(f[1] - f[0], f[2] - f[0])
                if abs(n[2]) > 1e-9:
                    tops.append(f[0, 2] - (n[0] * (q[0] - f[0, 0]) + n[1] * (q[1] - f[0, 1])) / n[2])
        return max(tops) if tops else None

    out = np.zeros(len(tris), dtype=bool)
    for i, t in enumerate(tris):
        if abs(nrm[i, 2]) > 0.3:  # tops and bottoms stay
            continue
        for v in t:  # a corner out in the open air beside the face (straddling the roof line counts)
            q = v + nrm[i] * 0.3
            z = top(q)
            if z is not None and q[2] > z + 0.05:
                out[i] = True
                break
    if out.any():
        if (~out).any():
            wp.groups[mat] = [tris[~out]]
        else:
            del wp.groups[mat]
        wp.add(facade, tris[out])


def build(house: dict) -> list[Part]:
    """All parts of a (validated, defaults-filled) house model dict."""
    parts: list[Part] = []
    xs: list[float] = []
    ys: list[float] = []
    walls_m: list[tuple[dict, dict, Mesh, list[np.ndarray]]] = []  # wall, level, solid, footprint
    floors: list[tuple[dict, dict, Mesh]] = []  # room, level, slab
    ceilings: list[tuple[dict, dict, Mesh]] = []

    # A ground floor raised above the garden (ground_elevation below it) stands on a plinth: its
    # walls and outdoor floors (terraces) reach down to the ground.
    g_z = house.get("ground_elevation")
    # The lowest level at or above the garden is the ground floor; only it can be raised (a level
    # right at the garden means the one above it is an upper storey, not a raised ground floor).
    on_ground = [lv["elevation"] for lv in house["levels"] if g_z is not None and lv["elevation"] > g_z - 1e-6]
    lowest = min(on_ground) if on_ground else None
    raised = lowest if lowest is not None and 1e-6 < lowest - g_z <= 3.5 else None

    for lv in house["levels"]:
        walls = lv.get("walls", [])
        adj = wall_end_adjustments(walls)
        by_id = {w["id"]: w for w in walls}
        foot = g_z if raised is not None and abs(lv["elevation"] - raised) < 1e-6 else None
        for w in walls:
            walls_m.append((w, lv, wall_mesh(w, lv, adj[w["id"]], foot), wall_footprint(w, adj[w["id"]])))
            xs += [w["start"][0], w["end"][0]]
            ys += [w["start"][1], w["end"][1]]
        for o in lv.get("openings", []):
            if o["wall_id"] in by_id:
                parts += opening_parts(o, by_id[o["wall_id"]], lv)
        z0 = lv["elevation"]
        zc = z0 + lv["wall_height"]
        try:  # floors and ceilings reach the walls (rooms.py), whatever the drawn polygons
            outlines = room_slabs(lv)
        except Exception:  # a degenerate wall set must not stop the build
            outlines = {}
        for r in lv.get("rooms", []):
            for poly in outlines.get(r["id"], [r["polygon"]]):
                low = foot - 0.02 if foot is not None and r.get("outdoor") else z0 - 0.02
                floors.append((r, lv, prism(poly, low, z0)))
                if not r.get("outdoor"):
                    ceilings.append((r, lv, prism(poly, zc, zc + 0.03)))
        for f in lv.get("furniture", []):
            parts.append(furniture_part(f, lv))
        for st in lv.get("stairs", []):
            parts += stair_parts(st, lv)

    # Stair wells: cut from this level's floors and the ceilings just below.
    for lv in house["levels"]:
        e = lv["elevation"]
        for poly in lv.get("floor_openings", []):
            cut = prism(poly, e - 0.6, e + 0.05)
            cb = bbox(cut)
            for lst in (floors, ceilings):
                for i, (r, rl, m) in enumerate(lst):
                    b = bbox(m)
                    if xy_overlap(b, cb) and b[0][2] > e - 0.6 and b[1][2] < e + 0.05:
                        lst[i] = (r, rl, subtract(m, [cut]))

    # Roofs and panels; roofs trim the walls and ceilings below them.
    import manifold3d as m3

    cutters = []
    under_roof: list[tuple[float, m3.CrossSection]] = []  # per roof: its top, its plan outline
    roof_low: list[float] = []  # per roof: its lowest point (the eaves)
    top_faces: list[np.ndarray] = []  # every roof face's top surface
    under_space: list[tuple[int, Mesh]] = []  # (roof, the space below one of its faces)
    for ri, rf in enumerate(house.get("roofs", [])):
        whole = Part("roof", rf["id"], "", {"hg_roof_kind": rf.get("kind") or "face"})
        faces = roof_faces(rf)
        plan = m3.CrossSection([[(float(p[0]), float(p[1])) for p in f] for f in faces], m3.FillRule.NonZero)
        under_roof.append((max(float(p[2]) for f in faces for p in f), plan))
        roof_low.append(min(float(p[2]) for f in faces for p in f))
        top_faces += [np.asarray(f, dtype=np.float64) for f in faces]
        for face in faces:
            frf = {**rf, "points": face}
            slab, face_cutters, n = roof_meshes(frf)
            if rf.get("trims", True) and not rf.get("dormer"):  # the space under this face, kept from the
                # other roofs' cuts (a dormer has its hole for that: behind it, its roof lies on the main one)
                fp = np.asarray(face, dtype=np.float64)
                under_space.append((ri, sweep(fp - n * frf.get("thickness", 0.3), (0, 0, -200))))
            whole.solids.append(slab)
            for mat, tris in roof_part(frf, slab, n).groups.items():
                for t in tris:
                    whole.add(mat, t)
            xs += [p[0] for p in face]
            ys += [p[1] for p in face]
            for cutter in face_cutters:
                if len(cutter.tris):
                    cutters.append((cutter, bbox(cutter), ri))
        for a3, b3 in roof_ridges(rf):  # ridge tiles cover the seam where faces meet
            lift = np.array([0, 0, 0.05])
            m = beam(np.asarray(a3) + lift, np.asarray(b3) + lift, 0.2)
            if m:
                whole.add(rf.get("material") or "roof_tile", m.soup())
        parts.append(whole)
    for pn in house.get("panels", []):
        if pn["id"].startswith("skylight") and pn.get("material") == "glass":
            continue  # a roof window's glass, from before the roof made it itself
        parts.append(panel_part(pn))

    # A roof cuts nothing that another roof covers from above: under a cross gable rising out of
    # the main roof, the gable wall stays up to the cross gable, not to the main roof's slope.
    # Only a roof that rises out of the other (its eaves below the other's top) spares it: an
    # overhang floating above a garage roof does not.
    spaces = [(ri, sp, bbox(sp)) for ri, sp in under_space]
    for i, (c, cb, ri) in enumerate(cutters):
        keep = [m for rj, m, mb in spaces if rj != ri and roof_low[rj] < under_roof[ri][0] - 0.05 and xy_overlap(cb, mb)]
        if keep:
            cutters[i] = (subtract(c, keep), cb, ri)

    def trim(m: Mesh, foot: list[np.ndarray] | None = None) -> Mesh:
        """Cut what rises above the roofs. A wall is cut only by a roof it stands under: one
        whose plan it overlaps and whose top is above the wall's bottom; so a flat garage roof
        or a balcony slab beside a house leaves the walls above and next to it whole."""
        b = bbox(m)
        ok = set(range(len(under_roof)))
        if foot is not None:
            wf = m3.CrossSection([[(float(p[0]), float(p[1])) for p in foot]], m3.FillRule.NonZero)
            ok = {i for i, (top, plan) in enumerate(under_roof) if top > b[0][2] + 0.1 and (wf ^ plan).area() > max(1e-3, 0.1 * wf.area())}
        hits = [c for c, cb, ri in cutters if ri in ok and xy_overlap(b, cb)]
        return subtract(m, hits) if hits else m

    for w, lv, m, foot in walls_m:
        tm = trim(m, foot) if w.get("trim_to_roof", True) else m
        wp = wall_part(w, lv, tm, house.get("facade"))
        _open_air_faces(wp, w, top_faces, house.get("facade") or "plaster_exterior")
        wp.solids.append(tm)
        parts.append(wp)
    for r, lv, m in floors:
        soup = m.soup()
        nrm, cen = tri_frames(soup)
        p = Part("floor", r["id"], lv["id"], {"hg_room_name": r.get("name", "")})
        top = (nrm[:, 2] > 0.9) & (np.abs(cen[:, 2] - lv["elevation"]) < 1e-3)
        p.add(r.get("floor_material") or "floor_oak", soup[top])
        if r.get("outdoor"):  # a raised terrace's sides
            sides = np.abs(nrm[:, 2]) < 0.1
            if sides.any():
                p.add(r.get("floor_material") or "floor_oak", soup[sides])
        p.solids.append(m)
        parts.append(p)
    for r, lv, m in ceilings:
        p = Part("ceiling", r["id"], lv["id"])
        tm = trim(m)
        p.add(r.get("ceiling_material") or "paint_white", tm.soup())
        p.solids.append(tm)
        parts.append(p)

    # Ground, dug out over basement rooms and stairs going down into them.
    if xs:
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        span = max(max(xs) - min(xs), max(ys) - min(ys))
    else:
        cx = cy = 0.0
        span = 10.0
    z_min = house.get("ground_elevation")
    if z_min is None:
        z_min = min(lv["elevation"] for lv in house["levels"])
    g = span * 4 + 40
    ground = box((cx - g / 2, cy - g / 2), (1, 0), (0, 1), g, g, z_min - 0.3, z_min - 0.02)
    pits = []
    for lv in house["levels"]:
        if lv["elevation"] < z_min - 0.5:
            pits += [prism(r["polygon"], z_min - 1.0, z_min + 0.1) for r in lv.get("rooms", [])]
            for st in lv.get("stairs", []):
                xs_ = [p[0] for p in st["path"]]
                ys_ = [p[1] for p in st["path"]]
                w2 = st.get("width", 0.9) / 2
                rect = [
                    (min(xs_) - w2, min(ys_) - w2),
                    (max(xs_) + w2, min(ys_) - w2),
                    (max(xs_) + w2, max(ys_) + w2),
                    (min(xs_) - w2, max(ys_) + w2),
                ]
                pits.append(prism(rect, z_min - 1.0, z_min + 0.1))
    gp = Part("ground", "ground")
    gp.add("ground_grass", subtract(ground, pits).soup())
    parts.append(gp)
    return parts
