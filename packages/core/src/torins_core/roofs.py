"""Roofs from parameters: gable, hip, shed and flat roofs over a rectangle, as planar faces.

A parametric roof gives the plan ``outline`` it covers (4 corners of a rectangle, overhangs
included) and heights of its top surface:

* gable: ridge parallel to outline[0]→outline[1]. Eaves at ``eave_z`` (side 0-1) and
  ``eave_z2`` (side 2-3, default eave_z). Either ``pitch_deg`` (and ``pitch2_deg`` for the other
  side) or ``ridge_z`` with ``ridge_at`` (distance of the ridge from side 0-1, default: centre).
* hip: all four sides slope at ``pitch_deg`` (or up to ``ridge_z``) from ``eave_z``; the ridge
  runs along the longer side; a square outline gives a pyramid.
* shed: one plane from ``eave_z`` along side 0-1, rising across at ``pitch_deg`` (or to
  ``eave_z2`` at side 2-3).
* flat: at ``eave_z``.

Hip, gable, shed and flat roofs also take any right-angled outline (more than 4 corners: an L, T
or U house under one roof), see outline_faces below. gable_edges picks the gable ends there
(default: the ends of the wings), shed_edge the low side of a shed roof.

``kind = "face"`` (the default) is one hand-made planar face given by its 3D ``points``.
Every roof becomes faces; geometry builds each face as a slab, and the faces trim walls below.
"""

from __future__ import annotations

import math

import numpy as np

PARAMETRIC = ("gable", "hip", "shed", "flat")


class RoofError(ValueError):
    pass


def _rect(outline) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
    """(A, u, v, length along u, span along v) of a rectangular outline; raises if it isn't one."""
    if outline is None or len(outline) != 4:
        raise RoofError("outline needs 4 corners (a rectangle)")
    p = [np.asarray(q, dtype=np.float64)[:2] for q in outline]
    ab, ad = p[1] - p[0], p[3] - p[0]
    la, ls = float(np.linalg.norm(ab)), float(np.linalg.norm(ad))
    if la < 0.1 or ls < 0.1:
        raise RoofError("outline is too small")
    u, v = ab / la, ad / ls
    if abs(float(np.dot(u, v))) > 0.02 or float(np.linalg.norm(p[0] + ab + ad - p[2])) > 0.02:
        raise RoofError("outline must be a rectangle (corners in order)")
    return p[0], u, v, la, ls


def _p3(p2: np.ndarray, z: float) -> list[float]:
    return [round(float(p2[0]), 4), round(float(p2[1]), 4), round(float(z), 4)]


def faces(rf: dict) -> list[list[list[float]]]:
    """Top-surface faces (3D point lists) of any roof."""
    kind = rf.get("kind") or "face"
    if kind == "face":
        pts = rf.get("points")
        if not pts or len(pts) < 3:
            raise RoofError("a face roof needs at least 3 points")
        return [pts]
    if kind not in PARAMETRIC:
        raise RoofError(f"unknown roof kind {kind!r}")
    e1 = rf.get("eave_z")
    if e1 is None:
        raise RoofError(f"a {kind} roof needs eave_z")
    ol = rf.get("outline")
    if ol is not None and (len(ol) != 4 or rf.get("gable_edges") is not None or rf.get("shed_edge") is not None):
        if kind == "flat":
            return [[_p3(np.asarray(q, dtype=np.float64), e1) for q in ol]]
        return outline_faces(kind, ol, e1, rf.get("pitch_deg"), rf.get("ridge_z"), rf.get("gable_edges"), rf.get("shed_edge") or 0)
    a, u, v, length, span = _rect(ol)
    pitch, pitch2 = rf.get("pitch_deg"), rf.get("pitch2_deg")
    corners = [a, a + u * length, a + u * length + v * span, a + v * span]
    A, B, C, D = corners

    if kind == "flat":
        return [[_p3(q, e1) for q in corners]]

    if kind == "shed":
        e2 = rf.get("eave_z2")
        if e2 is None:
            if pitch is None:
                raise RoofError("a shed roof needs pitch_deg or eave_z2")
            e2 = e1 + span * math.tan(math.radians(pitch))
        return [[_p3(A, e1), _p3(B, e1), _p3(C, e2), _p3(D, e2)]]

    if kind == "gable":
        e2 = rf.get("eave_z2", None)
        e2 = e1 if e2 is None else e2
        if pitch is not None:
            t1 = math.tan(math.radians(pitch))
            t2 = math.tan(math.radians(pitch2 if pitch2 is not None else pitch))
            x = (e2 - e1 + span * t2) / (t1 + t2)
            rz = e1 + x * t1
        elif rf.get("ridge_z") is not None:
            rz = rf["ridge_z"]
            x = rf.get("ridge_at")
            x = span / 2 if x is None else x
        else:
            raise RoofError("a gable roof needs pitch_deg or ridge_z")
        if not 0.05 < x < span - 0.05:
            raise RoofError(f"the ridge must lie inside the outline (at {x:.2f} m of {span:.2f} m)")
        if rz <= max(e1, e2) + 0.05:
            raise RoofError(f"the ridge ({rz:.2f} m) must be above the eaves ({e1:.2f} / {e2:.2f} m)")
        RA, RB = A + v * x, B + v * x
        return [
            [_p3(A, e1), _p3(B, e1), _p3(RB, rz), _p3(RA, rz)],
            [_p3(RA, rz), _p3(RB, rz), _p3(C, e2), _p3(D, e2)],
        ]

    # hip: ridge along the longer side
    if span > length:
        A, B, C, D = B, C, D, A
        length, span = span, length
        u, v = (B - A) / length, (D - A) / span
    if pitch is not None:
        rz = e1 + span / 2 * math.tan(math.radians(pitch))
    elif rf.get("ridge_z") is not None:
        rz = rf["ridge_z"]
    else:
        raise RoofError("a hip roof needs pitch_deg or ridge_z")
    if rz <= e1 + 0.05:
        raise RoofError("the ridge must be above the eaves")
    R1 = A + u * (span / 2) + v * (span / 2)
    R2 = A + u * (length - span / 2) + v * (span / 2)
    if length - span < 0.01:  # pyramid
        top = _p3((A + C) / 2, rz)
        return [[_p3(p, e1), _p3(q, e1), top] for p, q in ((A, B), (B, C), (C, D), (D, A))]
    return [
        [_p3(A, e1), _p3(B, e1), _p3(R2, rz), _p3(R1, rz)],
        [_p3(B, e1), _p3(C, e1), _p3(R2, rz)],
        [_p3(C, e1), _p3(D, e1), _p3(R1, rz), _p3(R2, rz)],
        [_p3(D, e1), _p3(A, e1), _p3(R1, rz)],
    ]


def describe(rf: dict) -> dict:
    """Derived numbers for a parametric roof: ridge height, pitches per face."""
    out = {"faces": len(faces(rf))}
    zs = [p[2] for f in faces(rf) for p in f]
    out["top_z"], out["eave_z"] = round(max(zs), 3), round(min(zs), 3)
    pitches = []
    for f in faces(rf):
        p = np.asarray(f, dtype=np.float64)
        n = np.zeros(3)
        for i in range(len(p)):
            a, b = p[i], p[(i + 1) % len(p)]
            n += [(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1])]
        n /= np.linalg.norm(n) or 1
        pitches.append(round(math.degrees(math.acos(min(1.0, abs(n[2])))), 1))
    out["pitch_deg"] = pitches
    return out


def ridges(rf: dict) -> list[tuple[list[float], list[float]]]:
    """Ridge and hip lines (3D segments) of a parametric roof, for ridge tiles. Faces: none."""
    kind = rf.get("kind") or "face"
    if kind not in ("gable", "hip"):
        return []
    fs = faces(rf)
    ol = rf.get("outline") or []
    if len(ol) != 4 or rf.get("gable_edges") is not None:
        return outline_ridges(kind, ol, fs, rf.get("gable_edges"))
    if kind == "gable":
        return [(fs[0][3], fs[0][2])]
    if len(fs) == 4 and len(fs[0]) == 3:  # pyramid: every face is a triangle to the top
        return [(f[0], f[2]) for f in fs]
    r1, r2 = fs[0][3], fs[0][2]
    b, c = fs[1][0], fs[1][1]
    d, a = fs[3][0], fs[3][1]
    return [(r1, r2), (a, r1), (d, r1), (b, r2), (c, r2)]


# --------------------------------------------------------------------------- roofs over any outline
# Hip, gable and shed roofs over a right-angled outline (an L, T or U house, a wing with a jog: any
# outline whose corners are all 90 deg) under one roof.
#
# A hip roof is the straight skeleton of the outline lifted at the pitch. For right-angled
# outlines the straight skeleton is the L-infinity Voronoi diagram of the outline's edges: the
# roof's height over a point is e + tan(pitch) * (L-inf distance to the nearest sloped edge), and
# the face of each edge line is where that line's plane is the roof. Both are half-plane booleans.
# A gable roof is the same with its gable-end edges not sloped (they rise vertically: the gable
# walls), so an L with two gabled wings gets the usual cross gable with a hip outside and a valley
# inside. A shed roof is one plane rising away from one edge.


def _frame(outline) -> tuple[np.ndarray, float]:
    """The outline as points in a frame whose axes follow its longest edge, and that angle."""
    p = np.asarray(outline, dtype=np.float64)[:, :2]
    e = np.roll(p, -1, axis=0) - p
    k = int(np.argmax(np.linalg.norm(e, axis=1)))
    ang = math.atan2(e[k, 1], e[k, 0])
    c, s = math.cos(-ang), math.sin(-ang)
    return p @ np.array([[c, s], [-s, c]]), ang


def _unframe(q: np.ndarray, ang: float) -> np.ndarray:
    c, s = math.cos(ang), math.sin(ang)
    return q @ np.array([[c, s], [-s, c]])


def _orthogonal(q: np.ndarray, tol: float = 0.03) -> tuple[np.ndarray, list[int]]:
    """Snap a nearly right-angled outline (in its own frame) to exact axis-parallel edges and drop
    collinear corners. Returns the points and, per kept edge, the index of the input edge it
    starts with. Raises when an edge is clearly diagonal."""
    q = q.copy()
    n = len(q)
    horiz = []
    for i in range(n):
        d = q[(i + 1) % n] - q[i]
        if abs(d[1]) <= tol * max(1.0, abs(d[0])) and abs(d[0]) > 1e-6:
            horiz.append(True)
        elif abs(d[0]) <= tol * max(1.0, abs(d[1])) and abs(d[1]) > 1e-6:
            horiz.append(False)
        else:
            raise RoofError(
                "a roof over a non-rectangular outline needs right-angled corners only (every edge "
                "parallel to one of two axes); use several roofs or face roofs for other shapes"
            )
    for i in range(n):  # an edge fixes the shared coordinate of its two ends
        j = (i + 1) % n
        if horiz[i]:
            q[i, 1] = q[j, 1] = (q[i, 1] + q[j, 1]) / 2
        else:
            q[i, 0] = q[j, 0] = (q[i, 0] + q[j, 0]) / 2
    keep = [i for i in range(n) if horiz[i - 1] != horiz[i]]
    if len(keep) < 4:
        raise RoofError("the outline needs at least 4 corners")
    return q[keep], keep


def _halfplane(w: np.ndarray, c: float, box: tuple[float, float, float, float]):
    """{p : w.p + c >= 0} inside box, as a CrossSection."""
    import manifold3d as m3

    x0, y0, x1, y1 = box
    poly = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if float(np.hypot(*w)) < 1e-12:
        return m3.CrossSection([poly]) if c >= -1e-9 else m3.CrossSection()
    out = []
    for i in range(4):  # Sutherland-Hodgman against one line
        a, b = np.array(poly[i - 1]), np.array(poly[i])
        fa, fb = float(w @ a + c), float(w @ b + c)
        if fa >= 0:
            out.append(tuple(a))
        if (fa >= 0) != (fb >= 0):
            t = fa / (fa - fb)
            out.append(tuple(a + (b - a) * t))
    if len(out) < 3:
        return m3.CrossSection()
    return m3.CrossSection([out])


class _Outline:
    """A right-angled outline in its own frame: points q (counter-clockwise), edges with inward
    normals, which edges slope, and the map back to the input's edge numbers."""

    def __init__(self, outline, gable_edges=None, kind: str = "hip"):
        q, self.ang = _frame(outline)
        q, keep = _orthogonal(q)
        n_in = len(outline)
        flipped = sum(q[i - 1, 0] * q[i, 1] - q[i, 0] * q[i - 1, 1] for i in range(len(q))) < 0
        # input edge numbers covered by each kept edge (collinear input edges merge)
        cover = []
        for k, start in enumerate(keep):
            end = keep[(k + 1) % len(keep)]
            cover.append({(start + t) % n_in for t in range((end - start) % n_in or n_in)})
        if flipped:
            q = q[::-1]
            # edge k of the reversed outline is edge (m-2-k) mod m of the original
            m = len(q)
            cover = [cover[(m - 2 - k) % m] for k in range(m)]
        self.q = q
        self.edges = []
        for i in range(len(q)):
            a, b = q[i], q[(i + 1) % len(q)]
            L = float(np.linalg.norm(b - a))
            u = (b - a) / L
            self.edges.append({"a": a, "u": u, "n": np.array([-u[1], u[0]]), "L": L, "input": cover[i]})
        self.gables: set[int] = set()
        if kind == "gable":
            if gable_edges is None:
                self.gables = self._auto_gables()
            else:
                want = set(int(g) for g in gable_edges)
                bad = want - set(range(n_in))
                if bad:
                    raise RoofError(f"gable_edges {sorted(bad)} are not edges of the outline (0..{n_in - 1})")
                self.gables = {i for i, e in enumerate(self.edges) if e["input"] & want}
            if len(self.gables) == len(self.edges):
                raise RoofError("every edge is a gable end: nothing slopes")

    def _convex(self, i: int) -> bool:
        """Is the corner at the start of edge i convex?"""
        a, b = self.edges[i - 1]["u"], self.edges[i]["u"]
        return float(a[0] * b[1] - a[1] * b[0]) > 0

    def _depth(self, p: np.ndarray, n: np.ndarray) -> float:
        """How far the outline reaches from p (on an edge) inward along n."""
        best = math.inf
        for e in self.edges:
            a, b = e["a"], e["a"] + e["u"] * e["L"]
            d = b - a
            den = n[0] * d[1] - n[1] * d[0]
            if abs(den) < 1e-12:
                continue
            w = a - p
            t = (w[0] * d[1] - w[1] * d[0]) / den  # along the ray
            s = (w[0] * n[1] - w[1] * n[0]) / den  # along the edge
            if t > 1e-6 and -1e-9 <= s <= 1 + 1e-9:
                best = min(best, t)
        return best

    def _auto_gables(self) -> set[int]:
        """The ends of the wings: edges between two convex corners with clearly more building
        behind them than they are long (a rectangle: its short sides; an L, T or U: the ends of
        its arms). A square gets one pair."""
        m = len(self.edges)
        out = set()
        for i, e in enumerate(self.edges):
            if not (self._convex(i) and self._convex((i + 1) % m)):
                continue
            depth = min(self._depth(e["a"] + e["u"] * e["L"] * f, e["n"]) for f in (0.25, 0.5, 0.75))
            if e["L"] < 0.8 * depth:
                out.add(i)
        if not out and m == 4:
            out = {1, 3}
        return out

    def gables_input(self) -> set[int]:
        """The gable ends as edge numbers of the input outline."""
        return {k for i in self.gables for k in self.edges[i]["input"]}

    @property
    def sloped(self) -> list[dict]:
        return [e for i, e in enumerate(self.edges) if i not in self.gables]

    def height(self, p: np.ndarray) -> float:
        """L-inf distance from p (inside) to the nearest sloped edge."""
        best = math.inf
        for e in self.sloped:
            d = p - e["a"]
            s = float(e["u"] @ d)
            best = min(best, max(abs(float(e["n"] @ d)), -s, s - e["L"]))
        return best

    def to_world(self, pts2: np.ndarray) -> np.ndarray:
        return _unframe(pts2, self.ang)

    def to_frame(self, pts2: np.ndarray) -> np.ndarray:
        return _unframe(pts2, -self.ang)


def _outer(cs) -> list:
    out = []
    for part in cs.decompose():
        if part.area() < 1e-4:
            continue
        cons = [c for c in part.to_polygons() if len(c) >= 3]
        out.append(max(cons, key=lambda c: abs(sum(c[k - 1][0] * c[k][1] - c[k][0] * c[k - 1][1] for k in range(len(c))))))
    return out


def outline_faces(kind: str, outline, eave_z: float, pitch_deg=None, ridge_z=None, gable_edges=None, shed_edge: int = 0) -> list:
    """Faces (3D point lists) of a hip, gable or shed roof over a right-angled outline."""
    import manifold3d as m3

    ol_ = _Outline(outline, gable_edges, kind)
    q = ol_.q
    P = m3.CrossSection([[tuple(v) for v in q]])
    x0, y0 = q.min(axis=0) - 1
    x1, y1 = q.max(axis=0) + 1
    box = (float(x0), float(y0), float(x1), float(y1))

    def lift(pts2: np.ndarray, z: np.ndarray) -> list:
        w = ol_.to_world(pts2)
        return _clean([[round(float(a), 4), round(float(b), 4), round(float(c), 4)] for (a, b), c in zip(w, z, strict=True)])

    if kind == "shed":
        if not 0 <= shed_edge < len(outline):
            raise RoofError(f"shed_edge must be an edge of the outline (0..{len(outline) - 1})")
        e = next(e for e in ol_.edges if shed_edge in e["input"])
        perp = q @ e["n"] - float(e["n"] @ e["a"])
        if pitch_deg is not None:
            t = math.tan(math.radians(pitch_deg))
        elif ridge_z is not None and ridge_z > eave_z:
            t = (ridge_z - eave_z) / float(perp.max() - perp.min())
        else:
            raise RoofError("a shed roof needs pitch_deg or ridge_z (its high side)")
        return [lift(q, eave_z + t * (perp - float(perp.min())))]  # low side: the outermost line that way

    sloped = ol_.sloped
    if pitch_deg is not None:
        t = math.tan(math.radians(pitch_deg))
    elif ridge_z is not None:
        if ridge_z <= eave_z + 0.05:
            raise RoofError("the ridge must be above the eaves")
        # the highest point: the largest height over a fine grid, refined around its best cell
        g = np.stack(np.meshgrid(np.linspace(x0 + 1, x1 - 1, 120), np.linspace(y0 + 1, y1 - 1, 120)), -1).reshape(-1, 2)
        inside = [p for p in g if P.contains(tuple(p))] if hasattr(P, "contains") else [p for p in g if _inside(q, p)]
        hmax = max(ol_.height(p) for p in inside)
        t = (ridge_z - eave_z) / hmax
    else:
        raise RoofError(f"a {kind} roof needs pitch_deg or ridge_z")
    lines: dict[tuple, dict] = {}
    for e in sloped:  # collinear edges on one side share one face plane
        key = (round(float(e["n"][0]), 6), round(float(e["n"][1]), 6), round(float(e["n"] @ e["a"]), 4))
        lines.setdefault(key, e)
    terms = []  # per sloped edge j: (its 4 linear terms of D_j)
    for ej in sloped:
        nj, cj = ej["n"], -float(ej["n"] @ ej["a"])
        uj, sj = ej["u"], -float(ej["u"] @ ej["a"])
        terms.append([(nj, cj), (-nj, -cj), (-uj, -sj), (uj, sj - ej["L"])])
    out = []
    for ei in lines.values():
        ni, ci = ei["n"], -float(ei["n"] @ ei["a"])  # perp_i(p) = ni.p + ci
        face = P ^ _halfplane(ni, ci, box)
        reach = []
        for tj in terms:
            # D_j = max of the 4 terms. The face: every D_j >= perp_i (no edge nearer) ...
            face = face ^ m3.CrossSection.batch_boolean([_halfplane(w - ni, c - ci, box) for w, c in tj], m3.OpType.Add)
            # ... and some D_j <= perp_i (an edge exactly that far: the roof is at this plane)
            r = _halfplane(ni - tj[0][0], ci - tj[0][1], box)
            for w, c in tj[1:]:
                r = r ^ _halfplane(ni - w, ci - c, box)
            reach.append(r)
            if face.is_empty():
                break
        face = face ^ m3.CrossSection.batch_boolean(reach, m3.OpType.Add)
        for outer in _outer(face):
            pts2 = np.asarray(outer, dtype=np.float64)
            out.append(lift(pts2, eave_z + t * np.maximum(0.0, pts2 @ ni + ci)))
    return out


def _clean(pts: list) -> list:
    """A face's points without repeats and without points on a straight run (in plan)."""
    out = []
    for p in pts:
        if not out or math.dist(out[-1], p) > 1e-3:
            out.append(p)
    while len(out) > 1 and math.dist(out[0], out[-1]) <= 1e-3:
        out.pop()
    changed = True
    while changed and len(out) > 3:
        changed = False
        for i in range(len(out)):
            a, b, c = np.array(out[i - 1]), np.array(out[i]), np.array(out[(i + 1) % len(out)])
            la, lc = np.linalg.norm(b - a), np.linalg.norm(c - b)
            if la < 1e-9 or lc < 1e-9 or (np.linalg.norm(np.cross(b - a, c - b)) / (la * lc) < 2e-3 and float((b - a) @ (c - b)) > 0):
                del out[i]
                changed = True
                break
    return out


def _inside(q: np.ndarray, p: np.ndarray) -> bool:
    x, y, c = p[0], p[1], False
    for i in range(len(q)):
        (xa, ya), (xb, yb) = q[i - 1], q[i]
        if (ya > y) != (yb > y) and x < xa + (y - ya) * (xb - xa) / (yb - ya):
            c = not c
    return c


def _on_segment(P: np.ndarray, C: np.ndarray, D: np.ndarray, L: float) -> bool:
    return np.linalg.norm(np.cross(D - C, P - C)) / L < 0.01 and -0.01 <= float((P - C) @ (D - C)) / L <= L + 0.01


def outline_ridges(kind: str, outline, faces3: list, gable_edges=None) -> list[tuple[list[float], list[float]]]:
    """Ridge and hip lines (not valleys, not gable verges) between the faces of such a roof."""
    if kind == "shed":
        return []
    ol_ = _Outline(outline, gable_edges, kind)
    eave = min(p[2] for f in faces3 for p in f)
    segs = []
    for f in faces3:
        for k in range(len(f)):
            a, b = f[k - 1], f[k]
            if max(a[2], b[2]) < eave + 1e-3 or math.dist(a[:2], b[:2]) < 0.05:
                continue
            pa, pb = ol_.to_frame(np.array([a[:2], b[:2]]))
            mid, d = (pa + pb) / 2, (pb - pa) / np.linalg.norm(pb - pa)
            nrm = np.array([-d[1], d[0]]) * 0.05
            if not (_inside(ol_.q, mid + nrm) and _inside(ol_.q, mid - nrm)):
                continue  # on the outline (a gable verge)
            h = ol_.height(mid)
            if ol_.height(mid + nrm) < h - 1e-4 and ol_.height(mid - nrm) < h - 1e-4:
                segs.append((list(a), list(b)))
    # drop duplicates and pieces lying on a longer collinear segment (faces split along a ridge)
    out = []
    for a, b in sorted(segs, key=lambda s: -math.dist(s[0], s[1])):
        A, B = np.array(a), np.array(b)
        covered = False
        for c, d in out:
            C, D = np.array(c), np.array(d)
            L = np.linalg.norm(D - C)
            if _on_segment(A, C, D, L) and _on_segment(B, C, D, L):
                covered = True
                break
        if not covered:
            out.append((a, b))
    return out
