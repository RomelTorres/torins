"""Stairs from parameters: tread shapes, winders, landings, and the usual safety checks.

A stair is given by its walking line (``path``, bottom to top, in plan metres), its width, the
rise to the next floor and the number of risers. The walking line is the centre line; the
stair's two sides are the path offset by half the width.

Convention: the path covers one going per riser. Tread i (0-based) sits at height (i+1)·h and
spans stations [i·g, (i+1)·g]; the last riser lands on the upper floor at (n-1)·g, so the path
ends one going into the upper floor.

At each corner of the path the treads turn:
* ``winders``: the nosing lines fan around the corner over a window of about one stair width,
  like a "gewendelte" stair: wedge-shaped treads, straight treads away from the corners.
* ``landing``: a square landing (width × width) at the corner; the other treads share the rest.

Checks follow the usual rules for homes (DIN 18065 / building codes): riser 14–21 cm, going
21–37 cm, 2·riser + going 59–65 cm, winders at least 10 cm deep at the narrow end, and 2.00 m
headroom under the floor above (unless a floor opening is over the stair).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def _v(p) -> np.ndarray:
    return np.asarray(p, dtype=np.float64)[:2]


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else v


def _left(d: np.ndarray) -> np.ndarray:
    return np.array([-d[1], d[0]])


class Polyline:
    def __init__(self, pts: list[np.ndarray]):
        self.pts = [_v(p) for p in pts]
        self.seg = [float(np.linalg.norm(b - a)) for a, b in zip(self.pts, self.pts[1:], strict=False)]
        self.cum = [0.0]
        for s in self.seg:
            self.cum.append(self.cum[-1] + s)

    @property
    def length(self) -> float:
        return self.cum[-1]

    def at(self, s: float) -> np.ndarray:
        s = min(max(s, 0.0), self.length)
        for j, ln in enumerate(self.seg):
            if s <= self.cum[j + 1] or j == len(self.seg) - 1:
                t = (s - self.cum[j]) / ln if ln > 1e-12 else 0.0
                return self.pts[j] + (self.pts[j + 1] - self.pts[j]) * t
        return self.pts[-1]

    def between(self, s0: float, s1: float) -> list[np.ndarray]:
        """Points from s0 to s1 (s0 <= s1), including the vertices in between."""
        out = [self.at(s0)]
        out += [p for p, c in zip(self.pts[1:-1], self.cum[1:-1], strict=False) if s0 + 1e-9 < c < s1 - 1e-9]
        out.append(self.at(s1))
        return out


def offset(path: list[np.ndarray], d: float) -> list[np.ndarray]:
    """The path offset sideways by d (left > 0), with mitred corners."""
    dirs = [_unit(b - a) for a, b in zip(path, path[1:], strict=False)]
    out = [path[0] + _left(dirs[0]) * d]
    for k in range(1, len(path) - 1):
        n0, n1 = _left(dirs[k - 1]), _left(dirs[k])
        m = _unit(n0 + n1)
        cos = float(np.dot(m, n0))
        out.append(path[k] + m * (d / max(cos, 0.2)))
    out.append(path[-1] + _left(dirs[-1]) * d)
    return out


@dataclass
class Tread:
    index: int
    polygon: list[np.ndarray]  # plan polygon
    top: float  # absolute z of the walking surface
    kind: str  # straight | winder | landing
    inner_going: float  # depth at the narrow side
    front: tuple[np.ndarray, np.ndarray]  # nosing line (left point, right point)


@dataclass
class Layout:
    path: Polyline
    left: Polyline
    right: Polyline
    width: float
    riser: float
    going: float  # on the walking line, for the regular treads
    stations: list[float]  # nosing stations on the walking line (n + 1 values incl. both ends)
    treads: list[Tread] = field(default_factory=list)
    left_at: list[float] = field(default_factory=list)  # side positions of each nosing line
    right_at: list[float] = field(default_factory=list)
    turns: list[int] = field(default_factory=list)  # +1 left turn, -1 right turn, per corner


def _corners(path: Polyline) -> list[tuple[float, int]]:
    out = []
    for k in range(1, len(path.pts) - 1):
        a, b, c = path.pts[k - 1], path.pts[k], path.pts[k + 1]
        u, v = b - a, c - b
        turn = float(u[0] * v[1] - u[1] * v[0])
        if abs(turn) > 1e-9:
            out.append((path.cum[k], 1 if turn > 0 else -1))
    return out


def _side_map(path: Polyline, side: Polyline, sign: int, s: float) -> float:  # noqa: ARG001
    """Perpendicular correspondence: side position level with walking-line station s."""
    j = next((j for j in range(len(path.seg)) if s <= path.cum[j + 1] + 1e-12), len(path.seg) - 1)
    p = path.at(s)
    a, b = side.pts[j], side.pts[j + 1]
    sd = _unit(b - a)
    t = float(np.dot(p - a, sd))
    return side.cum[j] + min(max(t, 0.0), side.seg[j])


def layout(st: dict, z0: float) -> Layout:
    path = Polyline([_v(p) for p in st["path"]])
    w = float(st.get("width", 0.9))
    n = int(st["steps"])
    h = float(st["rise"]) / n
    left = Polyline(offset(path.pts, w / 2))
    right = Polyline(offset(path.pts, -w / 2))
    corners = _corners(path)
    L = path.length
    landing = st.get("turn", "winders") == "landing" and corners

    # nosing stations on the walking line
    if landing:
        # each corner: a landing of depth w on the walking line; the free parts between the
        # landings share the n - k regular goings (rounded to whole treads per part)
        cs = [c for c, _ in corners]
        cuts = [0.0] + [x for c in cs for x in (c - w / 2, c + w / 2)] + [L]
        free = [max(cuts[2 * i + 1] - cuts[2 * i], 0.0) for i in range(len(cs) + 1)]
        m = n - len(cs)
        raw = [m * f / max(sum(free), 1e-9) for f in free]
        counts = [int(r) for r in raw]
        for i in sorted(range(len(raw)), key=lambda i: raw[i] - counts[i], reverse=True)[: m - sum(counts)]:
            counts[i] += 1
        stations = [0.0]
        for i, (f, k) in enumerate(zip(free, counts, strict=True)):
            stations += [cuts[2 * i] + f * (j + 1) / k for j in range(k)]
            if i < len(cs):
                stations.append(cuts[2 * i + 2])  # the landing ends here
        g = sum(free) / max(m, 1)
    else:
        g = L / n
        stations = [i * g for i in range(n + 1)]

    # side positions of every nosing line: perpendicular, except around corners (winders)
    def side_positions(side: Polyline, sign: int) -> list[float]:
        perp = [_side_map(path, side, sign, s) for s in stations]
        if landing:
            return perp
        out = list(perp)
        for c, _ in corners:
            j = next(j for j in range(1, len(path.pts) - 1) if abs(path.cum[j] - c) < 1e-9)
            before = path.seg[j - 1] / (1 if j == 1 else 2)
            after = path.seg[j] / (1 if j == len(path.seg) - 1 else 2)
            a = min(w, before, after)
            lo, hi = c - a, c + a
            f_lo, f_hi = _side_map(path, side, sign, lo), _side_map(path, side, sign, hi)
            for i, s in enumerate(stations):
                if lo < s < hi:
                    out[i] = f_lo + (f_hi - f_lo) * (s - lo) / (hi - lo)
        return out

    la, ra = side_positions(left, 1), side_positions(right, -1)
    lay = Layout(path, left, right, w, h, g, stations, left_at=la, right_at=ra, turns=[t for _, t in corners])
    for i in range(n - 1):
        s0, s1 = stations[i], stations[i + 1]
        lp = left.between(la[i], la[i + 1])
        rp = right.between(ra[i], ra[i + 1])
        poly = lp + rp[::-1]
        dl, dr = la[i + 1] - la[i], ra[i + 1] - ra[i]
        is_landing = landing and any(abs(s0 - (c - w / 2)) < 1e-6 and abs(s1 - (c + w / 2)) < 1e-6 for c, _ in corners)
        straight = abs(dl - dr) < 0.02 and abs(dl - (s1 - s0)) < 0.02
        kind = "landing" if is_landing else ("straight" if straight else "winder")
        lay.treads.append(Tread(i, poly, z0 + (i + 1) * h, kind, min(dl, dr), (left.at(la[i]), right.at(ra[i]))))
    return lay


# --------------------------------------------------------------------------- checks


def _inside(p, poly) -> bool:
    x, y = p
    c = False
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def checks(st: dict, lv: dict, model: dict) -> list[dict]:
    """Safety / comfort checks for one stair: [{code, ok, message}]."""
    lay = layout(st, lv.get("elevation", 0.0))
    h, g = lay.riser, lay.going
    out = []

    def add(code, ok, msg):
        out.append({"code": code, "ok": bool(ok), "message": msg})

    add("riser", 0.14 <= h <= 0.21, f"riser {h * 100:.1f} cm (14–21 cm)")
    add("going", 0.21 <= g <= 0.37, f"going {g * 100:.1f} cm on the walking line (21–37 cm)")
    add("step_ratio", 0.59 <= 2 * h + g <= 0.65, f"2·riser + going = {(2 * h + g) * 100:.1f} cm (59–65 cm)")
    winders = [t for t in lay.treads if t.kind == "winder"]
    if winders:
        narrow = min(t.inner_going for t in winders)
        add("winder_narrow", narrow >= 0.10, f"winders at least {narrow * 100:.1f} cm deep at the narrow end (≥ 10 cm)")
    # headroom: under the next level's floor, except where a floor opening is
    top_z = lv.get("elevation", 0.0) + st["rise"]
    upper = next((u for u in model.get("levels", []) if abs(u.get("elevation", 0.0) - top_z) < 0.1), None)
    if upper is not None:
        ceiling = lv.get("elevation", 0.0) + lv.get("wall_height", 2.5)
        holes = upper.get("floor_openings", [])
        rooms = [r["polygon"] for r in upper.get("rooms", [])]
        worst = None
        for t in lay.treads:
            c = np.mean(t.polygon, axis=0)
            for p in [c, *(c + (q - c) * 0.9 for q in t.polygon)]:  # just inside the edges
                p = tuple(p)
                if any(_inside(p, r) for r in rooms) and not any(_inside(p, hp) for hp in holes):
                    clear = ceiling - t.top
                    if worst is None or clear < worst[0]:
                        worst = (clear, t.index)
        if worst is None:
            add("headroom", True, "headroom: the floor above is open over the whole stair")
        else:
            add("headroom", worst[0] >= 2.0 - 1e-6, f"headroom {worst[0]:.2f} m at tread {worst[1] + 1} (≥ 2.00 m)")
    return out


def checks_text(st: dict, lv: dict, model: dict) -> str:
    return "\n".join(("ok   " if c["ok"] else "FAIL ") + c["message"] for c in checks(st, lv, model))


def well(st: dict, lv: dict, headroom: float = 2.0, margin: float = 0.02) -> list[list[float]]:
    """The floor opening the level above needs over this stair: the union of the treads with less
    than ``headroom`` under that floor (and everything up to the last riser), as one polygon."""
    import manifold3d as mf

    z0 = lv.get("elevation", 0.0)
    lay = layout(st, z0)
    ceiling = z0 + lv.get("wall_height", 2.5)
    polys = [t.polygon for t in lay.treads if ceiling - t.top < headroom]
    if not polys:
        return []
    cs = mf.CrossSection.batch_boolean(
        [mf.CrossSection([np.asarray(p, dtype=np.float64)], mf.FillRule.NonZero).offset(margin, mf.JoinType.Miter) for p in polys],
        mf.OpType.Add,
    ).simplify(0.005)
    parts = sorted(cs.decompose(), key=lambda c: -c.area())
    if not parts:
        return []
    ring = max(parts[0].to_polygons(), key=lambda r: abs(_area(r)))
    return [[round(float(x), 3), round(float(y), 3)] for x, y in ring]


def _area(ring) -> float:
    a = 0.0
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        a += x1 * y2 - x2 * y1
    return a / 2
