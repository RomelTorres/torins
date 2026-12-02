"""Technical drawings generated from the model (S3): floor plans as SVG sheets.

A sheet is the model drawn at a known scale on paper (A4 / A3, landscape), in the house's own
frame, so a generated plan and the standard sheet of a scan (``extract.standardize_page``) can
be laid over each other. Everything is in paper millimetres; one style after ISO 128 / DIN 1356:

- walls cut 1.0 m above the floor: the wall solids of the 3D model (openings already cut) sliced
  with manifold3d, filled, 0.5 mm outline, so corners and openings are exactly as in 3D
- visible lines 0.25 mm (door leaves and swings, window panes, treads, furniture), beyond the
  cut 0.13 mm dashed (windows above the cut, stair treads above it, the roof outline)
- room name and floor area, overall dimensions, north arrow, scale bar and a title block

Every shape that stands for an element carries ``data-id`` (and ``data-kind``), so a click in
the app selects the same thing as in 3D. Layers are ``<g class="layer-…">`` groups the app can
hide: rooms, labels, furniture, stairs, roof, dims.

Definitions live in ``drawings/drawings.json`` (in the history); a plan per level is there by
default. Output is made again from the model whenever it is asked for, so it is never stale.
"Keep a copy" freezes the rendered SVG in ``drawings/saved/``.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

import manifold3d as mf
import numpy as np

from torins_core import geometry, stairs
from torins_core import roofs as R
from torins_core.project import DRAWINGS, Project
from torins_core.tools import ToolError, ToolResult

PAPERS = {"A4": (297.0, 210.0), "A3": (420.0, 297.0)}  # landscape, mm
SCALES = (50, 100, 200)
CUT = 1.0  # plan cut above the level floor, m
MARGIN = 10.0
TITLE_W, TITLE_H = 110.0, 26.0
DIM_SPACE = 14.0  # room for dimension lines outside the drawing, mm
SAVED = "drawings/saved"

STYLE = """
svg.torins-drawing { background: #fff; }
.torins-drawing .paper { fill: #fff; stroke: none; }
.torins-drawing .frame { fill: none; stroke: #000; stroke-width: 0.35; }
.torins-drawing .cut { fill: #3a3a3a; stroke: none; }
.torins-drawing .cut-outline { fill: none; stroke: #000; stroke-width: 0.5; stroke-linejoin: miter; }
.torins-drawing .visible { fill: none; stroke: #000; stroke-width: 0.25; }
.torins-drawing .thin { fill: none; stroke: #000; stroke-width: 0.18; }
.torins-drawing .beyond { fill: none; stroke: #000; stroke-width: 0.13; stroke-dasharray: 1.5 1; }
.torins-drawing .room { fill: #f4f1ea; stroke: none; }
.torins-drawing .room.outdoor { fill: #eef3ea; }
.torins-drawing .opening-gap { fill: #fff; stroke: none; }
.torins-drawing .glass { fill: none; stroke: #000; stroke-width: 0.18; }
.torins-drawing text { font-family: Inter, Arial, Helvetica, sans-serif; fill: #000; }
.torins-drawing .label { font-size: 2.6px; text-anchor: middle; }
.torins-drawing .label .area { font-size: 2.2px; fill: #444; }
.torins-drawing .dim { fill: none; stroke: #000; stroke-width: 0.18; }
.torins-drawing .dim-text { font-size: 2.4px; text-anchor: middle; }
.torins-drawing .title-text { font-size: 3px; }
.torins-drawing .title-big { font-size: 5px; font-weight: 600; }
.torins-drawing .small { font-size: 2.2px; fill: #444; }
.torins-drawing .arrow { fill: #000; stroke: none; }
"""


# The same style as presentation attributes: the PDF / PNG output (fpdf2) ignores <style>, and CSS in
# the app still overrides attributes (for the dark theme).
ATTRS = {
    "paper": {"fill": "#fff"},
    "frame": {"fill": "none", "stroke": "#000", "stroke-width": "0.35"},
    "cut": {"fill": "#3a3a3a"},
    "cut-outline": {"fill": "none", "stroke": "#000", "stroke-width": "0.5"},
    "visible": {"fill": "none", "stroke": "#000", "stroke-width": "0.25"},
    "thin": {"fill": "none", "stroke": "#000", "stroke-width": "0.18"},
    "beyond": {"fill": "none", "stroke": "#000", "stroke-width": "0.13", "stroke-dasharray": "1.5 1"},
    "room": {"fill": "#f4f1ea"},
    "outdoor": {"fill": "#eef3ea"},
    "opening-gap": {"fill": "#fff"},
    "glass": {"fill": "none", "stroke": "#000", "stroke-width": "0.18"},
    "label": {"font-size": "2.6", "text-anchor": "middle"},
    "area": {"font-size": "2.2", "fill": "#444"},
    "dim": {"fill": "none", "stroke": "#000", "stroke-width": "0.18"},
    "dim-text": {"font-size": "2.4", "text-anchor": "middle"},
    "title-text": {"font-size": "3"},
    "title-big": {"font-size": "5", "font-weight": "600"},
    "small": {"font-size": "2.2", "fill": "#444"},
    "arrow": {"fill": "#000"},
    "unsure": {"fill": "#b8742f"},
    "unsure-mark": {"fill": "none", "stroke": "#c05a00", "stroke-width": "0.35", "stroke-dasharray": "1 0.6"},
    "face": {"fill": "#fff", "stroke": "#000", "stroke-width": "0.18", "stroke-linejoin": "round"},
    "face-glass": {"fill": "#dfe8ee"},
    "face-roof": {"fill": "#f1e4d9"},
    "face-dark": {"fill": "#e6e6e6"},
    "ground": {"fill": "none", "stroke": "#000", "stroke-width": "0.7"},
    "thin-face": {"stroke-width": "0.13"},
    "cut-outline-fill": {"stroke": "#000", "stroke-width": "0.35"},
    "section-line": {"fill": "none", "stroke": "#000", "stroke-width": "0.35", "stroke-dasharray": "6 1.2 0.6 1.2"},
    "section-name": {"font-size": "4", "font-weight": "600", "text-anchor": "middle"},
    "below": {"fill": "#fff"},
}
_CLASS = re.compile(r'class="([a-z -]+)"')


def _inline(svg_body: str) -> str:
    def sub(m: re.Match) -> str:
        attrs: dict[str, str] = {}
        for c in m.group(1).split():
            attrs.update(ATTRS.get(c, {}))
        return m.group(0) + "".join(f' {k}="{v}"' for k, v in attrs.items())

    return _CLASS.sub(sub, svg_body)


# ------------------------------------------------------------------------------ definitions


def _defaults(model: dict) -> list[dict]:
    plans = [
        {
            "id": f"plan-{lv['id']}",
            "type": "plan",
            "level": lv["id"],
            "scale": "auto",
            "paper": "A3",
            "title": f"Floor plan {lv.get('name') or lv['id']}",
        }
        for lv in model["levels"]
        if lv.get("walls")
    ]
    elevations = [
        {"id": f"elev-{f}", "type": "elevation", "facing": f, "scale": "auto", "paper": "A3", "title": f"{FACING_NAMES[f]} elevation"}
        for f in "SENW"
    ]
    sect = default_section(model) if plans else None
    return plans + (elevations if plans else []) + ([sect] if sect else [])


def load_defs(pj: Project) -> dict:
    p = pj.root / DRAWINGS
    data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    data.setdefault("drawings", [])
    data.setdefault("saved", [])
    return data


def _save_defs(pj: Project, data: dict, message: str, extra: list[str] | None = None) -> None:
    p = pj.root / DRAWINGS
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    pj.commit_files(message, [DRAWINGS, *(extra or [])])


def definitions(pj: Project, model: dict | None = None) -> list[dict]:
    """The drawings of the house: the stored ones, plus a default plan for every level that has none."""
    model = model or _model(pj)
    stored = load_defs(pj)["drawings"]
    have = {(d["type"], d.get("level") or d.get("facing") or d.get("name")) for d in stored}
    levels = {lv["id"] for lv in model["levels"]}
    out = [d for d in stored if d["type"] != "plan" or d.get("level") in levels]
    out += [d for d in _defaults(model) if (d["type"], d.get("level") or d.get("facing") or d.get("name")) not in have]
    order = {lv["id"]: i for i, lv in enumerate(sorted(model["levels"], key=lambda lv: lv["elevation"]))}
    face_order = {f: i for i, f in enumerate("SENW")}
    type_order = {"plan": 0, "elevation": 1, "section": 2}
    return sorted(
        out, key=lambda d: (type_order.get(d["type"], 3), order.get(d.get("level"), 99), face_order.get(d.get("facing"), 9), d["id"])
    )


def _model(pj: Project) -> dict:
    return pj.house().model_dump(mode="json")


def find(pj: Project, drawing_id: str, model: dict | None = None) -> dict:
    for d in definitions(pj, model):
        if d["id"] == drawing_id:
            return d
    raise ToolError(f"no drawing {drawing_id!r}; list_drawings shows them")


# ------------------------------------------------------------------------------ geometry helpers


def _area(poly) -> float:
    return abs(sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly)))) / 2


def _inside(p, poly) -> bool:
    x, y = p
    hit = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i - 1][:2], poly[i][:2]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def label_point(poly) -> tuple[float, float]:
    """A point well inside the polygon for its label: the area centroid when it is inside, else
    the inside point on a horizontal line through the middle that is farthest from the edges."""
    a = 0.0
    cx = cy = 0.0
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i - 1][:2], poly[i][:2]
        c = x1 * y2 - x2 * y1
        a += c
        cx += (x1 + x2) * c
        cy += (y1 + y2) * c
    if abs(a) > 1e-9:
        c = (cx / (3 * a), cy / (3 * a))
        if _inside(c, poly):
            return c
    ys = [p[1] for p in poly]
    y = (min(ys) + max(ys)) / 2
    xs = sorted(
        x1 + (y - y1) * (x2 - x1) / (y2 - y1)
        for (x1, y1), (x2, y2) in ((poly[i - 1][:2], poly[i][:2]) for i in range(len(poly)))
        if (y1 > y) != (y2 > y)
    )
    best = max(zip(xs[::2], xs[1::2], strict=False), key=lambda s: s[1] - s[0], default=(min(p[0] for p in poly), max(p[0] for p in poly)))
    return ((best[0] + best[1]) / 2, y)


def _slice(mesh: geometry.Mesh, z: float) -> list[np.ndarray]:
    if not len(mesh.tris):
        return []
    try:
        cs = mesh.manifold().slice(z)
    except Exception:  # a degenerate solid: no cut rather than no drawing
        return []
    return [np.asarray(p, dtype=float) for p in cs.to_polygons() if len(p) >= 3]


def _union(polys: list[np.ndarray]) -> list[np.ndarray]:
    if not polys:
        return []
    try:
        cs = mf.CrossSection.batch_boolean([mf.CrossSection([p.tolist()]) for p in polys], mf.OpType.Add)
        return [np.asarray(p, dtype=float) for p in cs.to_polygons() if len(p) >= 3]
    except Exception:
        return polys


def _fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".") if abs(v) < 1e6 else "0"


def _m(v: float) -> str:
    """A length in metres as printed on German plans: 2,49 / 11,615."""
    s = f"{v:.3f}".rstrip("0")
    if s.endswith("."):
        s += "00"
    elif len(s.split(".")[1]) == 1:
        s += "0"
    return s.replace(".", ",")


# ------------------------------------------------------------------------------ the sheet


class Sheet:
    """Model metres -> paper mm, and the SVG pieces."""

    def __init__(self, paper: str, scale: int, center: tuple[float, float], area: tuple[float, float, float, float]):
        self.W, self.H = PAPERS[paper]
        self.paper, self.scale = paper, scale
        self.k = 1000.0 / scale  # mm per m
        x0, y0, x1, y1 = area  # drawing area on paper, mm
        self.ox = (x0 + x1) / 2 - center[0] * self.k
        self.oy = (y0 + y1) / 2 + center[1] * self.k
        self.out: list[str] = []

    def P(self, x: float, y: float) -> tuple[float, float]:
        return self.ox + x * self.k, self.oy - y * self.k

    def to_model(self, u: float, v: float) -> tuple[float, float]:
        return (u - self.ox) / self.k, (self.oy - v) / self.k

    def pts(self, poly) -> str:
        return " ".join(f"{_fmt(a)},{_fmt(b)}" for a, b in (self.P(p[0], p[1]) for p in poly))

    def path(self, polys, closed: bool = True) -> str:
        z = " Z" if closed else ""
        return " ".join("M" + " L".join(f"{_fmt(a)},{_fmt(b)}" for a, b in (self.P(p[0], p[1]) for p in poly)) + z for poly in polys)

    def add(self, s: str) -> None:
        self.out.append(s)


def _attrs(el_id: str | None, kind: str | None) -> str:
    return (f" data-id={quoteattr(el_id)}" if el_id else "") + (f" data-kind={quoteattr(kind)}" if kind else "")


def _level_extent(model: dict, lv: dict) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for w in lv.get("walls", []):
        for p in (w["start"], w["end"]):
            xs.append(p[0])
            ys.append(p[1])
    for r in lv.get("rooms", []):
        for p in r["polygon"]:
            xs.append(p[0])
            ys.append(p[1])
    if not xs:
        return (0.0, 0.0, 1.0, 1.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _roofs_over(model: dict, lv: dict) -> list[dict]:
    """Roofs drawn dashed over this plan: those whose eaves lie above this level's floor and below
    the next level's floor (the top level gets the main roof, a lower one a garage roof)."""
    levels = sorted(model["levels"], key=lambda x: x["elevation"])
    above = [x["elevation"] for x in levels if x["elevation"] > lv["elevation"] and x.get("walls")]
    top = min(above) if above else math.inf
    out = []
    for rf in model.get("roofs", []):
        try:
            low = min(p[2] for f in R.faces(rf) for p in f)
        except Exception:
            continue
        if lv["elevation"] < low <= top + 0.3 and not (above and low > top):
            out.append(rf)
    return out


def render(model: dict, d: dict, version: str = "", sections: list[dict] | None = None) -> tuple[str, dict]:
    """The SVG of one drawing definition and facts about it (scale, paper, the mm<->m transform)."""
    if d["type"] == "elevation":
        return render_elevation(model, d, version)
    if d["type"] == "section":
        return render_section(model, d, version)
    if d["type"] != "plan":
        raise ToolError(f"{d['type']} drawings are not made yet; plans and elevations are")
    lv = next((x for x in model["levels"] if x["id"] == d.get("level")), None)
    if lv is None:
        raise ToolError(f"drawing {d['id']}: no level {d.get('level')!r}")
    paper = d.get("paper") or "A3"
    if paper not in PAPERS:
        raise ToolError(f"paper is one of {', '.join(PAPERS)}")
    W, H = PAPERS[paper]
    area = (MARGIN + DIM_SPACE, MARGIN + 4, W - MARGIN - 4, H - MARGIN - TITLE_H - DIM_SPACE)
    x0, y0, x1, y1 = _level_extent(model, lv)
    for rf in _roofs_over(model, lv):
        for f in R.faces(rf):
            x0, x1 = min([x0] + [p[0] for p in f]), max([x1] + [p[0] for p in f])
            y0, y1 = min([y0] + [p[1] for p in f]), max([y1] + [p[1] for p in f])
    span_x, span_y = (x1 - x0) * 1000, (y1 - y0) * 1000  # mm at 1:1
    aw, ah = area[2] - area[0], area[3] - area[1]
    scale = d.get("scale", "auto")
    if scale in (None, "auto"):
        scale = next((s for s in SCALES if span_x / s <= aw and span_y / s <= ah), SCALES[-1])
    scale = int(scale)
    sh = Sheet(paper, scale, ((x0 + x1) / 2, (y0 + y1) / 2), area)

    sh.add(f'<rect class="paper" x="0" y="0" width="{_fmt(W)}" height="{_fmt(H)}"/>')
    sh.add(f'<rect class="frame" x="{MARGIN}" y="{MARGIN}" width="{_fmt(W - 2 * MARGIN)}" height="{_fmt(H - 2 * MARGIN)}"/>')
    _rooms(sh, lv)
    _furniture(sh, lv)
    _stairs(sh, lv)
    _walls(sh, lv)
    _openings(sh, lv)
    _roof(sh, model, lv)
    _section_lines(sh, sections or [], _level_extent(model, lv))
    _labels(sh, lv)
    _dims(sh, lv)
    _north(sh, W)
    _scale_bar(sh, H)
    _title(sh, model, d, f"Floor at {lv['elevation']:+.2f} m · cut at +{CUT:.2f} m above it", W, H, version)
    _legend(sh, model, {lv["id"]}, W, H)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" class="torins-drawing" width="{_fmt(W)}mm" height="{_fmt(H)}mm" '
        f'viewBox="0 0 {_fmt(W)} {_fmt(H)}" data-drawing={quoteattr(d["id"])}>'
        f'<style>{STYLE}</style><g font-family="Inter, Arial, Helvetica, sans-serif">' + _inline("".join(sh.out)) + "</g></svg>"
    )
    info = {"id": d["id"], "scale": scale, "paper": paper, "width_mm": W, "height_mm": H, "mm_per_m": sh.k, "origin_mm": [sh.ox, sh.oy]}
    return svg, info


def _rooms(sh: Sheet, lv: dict) -> None:
    sh.add('<g class="layer-rooms">')
    for r in lv.get("rooms", []):
        cls = "room outdoor" if r.get("outdoor") else "room"
        sh.add(f'<polygon class="{cls}" points="{sh.pts(r["polygon"])}"{_attrs(r["id"], "room")}/>')
    sh.add("</g>")


def _walls(sh: Sheet, lv: dict) -> None:
    walls = lv.get("walls", [])
    adj = geometry.wall_end_adjustments(walls)
    z = lv["elevation"] + CUT
    cut_all: list[np.ndarray] = []
    sh.add('<g class="layer-walls">')
    for w in walls:
        mesh = geometry.wall_mesh(w, lv, adj[w["id"]])
        polys = _slice(mesh, z)
        if polys:
            cut_all += polys
            cls = "cut unsure" if _unsure(w) else "cut"
            sh.add(f'<path class="{cls}" fill-rule="evenodd" d="{sh.path(polys)}"{_attrs(w["id"], "wall")}/>')
        else:  # a low wall (parapet) or one that starts above the cut
            fp = geometry.wall_footprint(w, adj[w["id"]])
            cls = "beyond" if (w.get("base") or 0) > CUT else "visible"
            sh.add(f'<polygon class="{cls}" points="{sh.pts(fp)}"{_attrs(w["id"], "wall")}/>')
    union = _union(cut_all)
    if union:
        sh.add(f'<path class="cut-outline" d="{sh.path(union)}" pointer-events="none"/>')
    sh.add("</g>")


def _openings(sh: Sheet, lv: dict) -> None:
    walls = {w["id"]: w for w in lv.get("walls", [])}
    sh.add('<g class="layer-openings">')
    for o in lv.get("openings", []):
        w = walls.get(o["wall_id"])
        if not w:
            continue
        s, e = np.asarray(w["start"], float), np.asarray(w["end"], float)
        L = float(np.linalg.norm(e - s))
        if L < 1e-6:
            continue
        dvec = (e - s) / L
        n = np.array([-dvec[1], dvec[0]])
        t = w["thickness"]
        a = s + dvec * (o["offset"] - o["width"] / 2)
        b = a + dvec * o["width"]
        sill = o.get("sill_height", 0.0) or 0.0
        cut_through = sill < CUT < sill + o["height"]
        g = [f"<g{_attrs(o['id'], o['type'])}>"]
        # a transparent hit area over the opening, so a click finds it
        hit = [a - n * t / 2, b - n * t / 2, b + n * t / 2, a + n * t / 2]
        g.append(f'<polygon class="opening-gap" fill-opacity="0" points="{sh.pts(hit)}"/>')
        if _unsure(o):
            g.append(f'<polygon class="unsure-mark" points="{sh.pts(hit)}"/>')
        if o["type"] == "door":
            leaf_w = o["width"]
            swing, angle = geometry.door_swing(o, w, lv)
            side = n if swing == "left" else -n
            if o.get("hinge", "start") == "start":
                hinge, along = a, dvec
            else:
                hinge, along = b, -dvec
            hinge = hinge + side * t / 2
            th = math.radians(angle)
            tip = hinge + (along * math.cos(th) + side * math.sin(th)) * leaf_w
            closed = hinge + along * leaf_w
            g.append(f'<polyline class="visible" points="{sh.pts([hinge, tip])}"/>')
            (ax, ay), (bx, by) = sh.P(*closed), sh.P(*tip)
            r = leaf_w * sh.k
            # paper y points down: the sweep flips with the turn direction in model space
            cross = along[0] * side[1] - along[1] * side[0]
            sweep = 0 if cross > 0 else 1
            large = 1 if th > math.pi else 0
            if th > 0.02:  # a shut door (garage, sliding) has no swing to draw
                g.append(f'<path class="thin" d="M{_fmt(ax)},{_fmt(ay)} A{_fmt(r)},{_fmt(r)} 0 {large} {sweep} {_fmt(bx)},{_fmt(by)}"/>')
        elif cut_through:  # a window in the cut: frame lines at the faces, glass in the middle
            for off in (-t / 2, t / 2):
                g.append(f'<polyline class="thin" points="{sh.pts([a + n * off, b + n * off])}"/>')
            for off in (-0.02, 0.02):
                g.append(f'<polyline class="glass" points="{sh.pts([a + n * off, b + n * off])}"/>')
        else:  # above the cut (or a low opening below it): dashed
            g.append(f'<polygon class="beyond" points="{sh.pts(hit)}"/>')
        g.append("</g>")
        sh.add("".join(g))
    sh.add("</g>")


def _stairs(sh: Sheet, lv: dict) -> None:
    sh.add('<g class="layer-stairs">')
    z_cut = lv["elevation"] + CUT
    for st in lv.get("stairs", []):
        try:
            lay = stairs.layout(st, lv["elevation"])
        except Exception:
            continue
        g = [f"<g{_attrs(st['id'], 'stair')}>"]
        outline = [p for p in lay.left.pts] + [p for p in lay.right.pts[::-1]]
        g.append(f'<polygon class="opening-gap" fill-opacity="0" points="{sh.pts(outline)}"/>')
        g.append(f'<polyline class="visible" points="{sh.pts(lay.left.pts)}"/>')
        g.append(f'<polyline class="visible" points="{sh.pts(lay.right.pts)}"/>')
        cut_at = None
        for tr in lay.treads:
            cls = "visible" if tr.top <= z_cut else "beyond"
            if tr.top > z_cut and cut_at is None:
                cut_at = tr
            g.append(f'<polygon class="{cls}" points="{sh.pts(tr.polygon)}"/>')
        # walking line: a dot at the bottom, an arrow at the top
        pts = lay.path.pts
        g.append(f'<polyline class="thin" points="{sh.pts(pts)}"/>')
        u, v = sh.P(*pts[0])
        g.append(f'<circle class="arrow" cx="{_fmt(u)}" cy="{_fmt(v)}" r="0.7"/>')
        g.append(_arrow_head(sh, pts[-2], pts[-1]))
        if cut_at is not None:  # the cut line: a break across the stair where the plan cuts it
            p0, p1 = cut_at.front
            mid = (np.asarray(p0) + np.asarray(p1)) / 2
            dvec = np.asarray(p1) - np.asarray(p0)
            g.append(
                f'<polyline class="visible" points="{sh.pts([np.asarray(p0) - dvec * 0.1, mid + 0.12 * np.array([-dvec[1], dvec[0]]), np.asarray(p1) + dvec * 0.1])}"/>'
            )
        g.append("</g>")
        sh.add("".join(g))
    sh.add("</g>")


def _arrow_head(sh: Sheet, a, b, size: float = 1.6) -> str:
    (ax, ay), (bx, by) = sh.P(*a), sh.P(*b)
    d = np.array([bx - ax, by - ay])
    L = float(np.linalg.norm(d))
    if L < 1e-9:
        return ""
    d /= L
    n = np.array([-d[1], d[0]])
    tip = np.array([bx, by])
    p1, p2 = tip - d * size + n * size * 0.4, tip - d * size - n * size * 0.4
    return f'<polygon class="arrow" points="{_fmt(tip[0])},{_fmt(tip[1])} {_fmt(p1[0])},{_fmt(p1[1])} {_fmt(p2[0])},{_fmt(p2[1])}"/>'


def _furniture(sh: Sheet, lv: dict) -> None:
    sh.add('<g class="layer-furniture">')
    for f in lv.get("furniture", []):
        x, y = f["position"][0], f["position"][1]
        w, dd = f["size"][0], f["size"][1]
        a = math.radians(f.get("rotation_deg", 0.0))
        c, s = math.cos(a), math.sin(a)
        corners = [
            (x + c * u - s * v, y + s * u + c * v) for u, v in ((-w / 2, -dd / 2), (w / 2, -dd / 2), (w / 2, dd / 2), (-w / 2, dd / 2))
        ]
        sh.add(f'<polygon class="thin" points="{sh.pts(corners)}"{_attrs(f["id"], "furniture")}/>')
    sh.add("</g>")


def _roof(sh: Sheet, model: dict, lv: dict) -> None:
    sh.add('<g class="layer-roof">')
    for rf in _roofs_over(model, lv):
        try:
            fs = R.faces(rf)
        except Exception:
            continue
        outline = _union([np.asarray([p[:2] for p in f], float) for f in fs])
        g = [f"<g{_attrs(rf['id'], 'roof')}>"]
        g.append(f'<path class="beyond" d="{sh.path(outline)}"/>')
        try:
            for a3, b3 in R.ridges(rf):
                g.append(f'<polyline class="beyond" points="{sh.pts([a3, b3])}"/>')
        except Exception:
            pass
        g.append("</g>")
        sh.add("".join(g))
    sh.add("</g>")


def _ccw(poly) -> list[list[float]]:
    pts = [[float(p[0]), float(p[1])] for p in poly]
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1], strict=True)) < 0:
        pts.reverse()
    return pts


def net_area(room: dict, walls: mf.CrossSection | None) -> float:
    """The floor area inside the walls, as plans print it (room polygons usually run to the wall
    centres): the polygon minus the wall footprints."""
    poly = mf.CrossSection([_ccw(room["polygon"])])  # clockwise would be empty under manifold's fill rule
    try:
        return float((poly - walls).area()) if walls is not None else float(poly.area())
    except Exception:
        return _area(room["polygon"])


def wall_section(lv: dict) -> mf.CrossSection | None:
    walls = lv.get("walls", [])
    if not walls:
        return None
    adj = geometry.wall_end_adjustments(walls)
    try:
        parts = [mf.CrossSection([_ccw(geometry.wall_footprint(w, adj[w["id"]]))]) for w in walls]
        return mf.CrossSection.batch_boolean(parts, mf.OpType.Add)
    except Exception:
        return None


def _labels(sh: Sheet, lv: dict) -> None:
    sh.add('<g class="layer-labels">')
    walls = wall_section(lv)
    for r in lv.get("rooms", []):
        x, y = label_point(r["polygon"])
        u, v = sh.P(x, y)
        area = net_area(r, walls)
        sh.add(
            f'<text class="label" x="{_fmt(u)}" y="{_fmt(v)}" data-area="{area:.2f}" data-gross="{_area(r["polygon"]):.2f}"{_attrs(r["id"], "room")}>'
            f"<tspan>{escape(r.get('name') or r['id'])}</tspan>"
            f'<tspan class="area" x="{_fmt(u)}" dy="3.2">{f"{area:.2f}".replace(".", ",")} m²</tspan></text>'
        )
    sh.add("</g>")


def _dims(sh: Sheet, lv: dict) -> None:
    """Overall dimensions below and left of the plan, with the outer wall corners as a chain."""
    walls = lv.get("walls", [])
    if not walls:
        return
    x0, y0, x1, y1 = _level_extent({}, lv)
    pts = [p for w in walls for p in (w["start"], w["end"])]
    t_max = max(w["thickness"] for w in walls)
    xs = sorted({round(p[0], 3) for p in pts if abs(p[1] - y0) < t_max * 1.5})
    ys = sorted({round(p[1], 3) for p in pts if abs(p[0] - x0) < t_max * 1.5})
    sh.add('<g class="layer-dims">')
    # below: the chain along the south side, then the overall length
    _, v0 = sh.P(x0, y0)
    for row, stops in ((v0 + 6, [x0, *xs, x1]), (v0 + 11, [x0, x1])):
        stops = sorted(set(round(s, 3) for s in stops))
        _dim_chain(sh, [(sh.P(s, y0)[0], row) for s in stops], stops, horizontal=True)
    u0, _ = sh.P(x0, y0)
    for col, stops in ((u0 - 6, [y0, *ys, y1]), (u0 - 11, [y0, y1])):
        stops = sorted(set(round(s, 3) for s in stops))
        _dim_chain(sh, [(col, sh.P(x0, s)[1]) for s in stops], stops, horizontal=False)
    sh.add("</g>")


def _dim_chain(sh: Sheet, marks: list[tuple[float, float]], values: list[float], horizontal: bool) -> None:
    keep = [0]
    for i in range(1, len(values)):  # stops closer than 0.3 m clutter the chain: keep the outer one
        if values[i] - values[keep[-1]] >= 0.3 or i == len(values) - 1:
            if i == len(values) - 1 and len(keep) > 1 and values[i] - values[keep[-1]] < 0.3:
                keep.pop()
            keep.append(i)
    marks, values = [marks[i] for i in keep], [values[i] for i in keep]
    if len(marks) < 2:
        return
    (a, b), (c, d) = marks[0], marks[-1]
    sh.add(f'<line class="dim" x1="{_fmt(a)}" y1="{_fmt(b)}" x2="{_fmt(c)}" y2="{_fmt(d)}"/>')
    for u, v in marks:  # oblique ticks (architectural style)
        sh.add(f'<line class="dim" x1="{_fmt(u - 0.9)}" y1="{_fmt(v + 0.9)}" x2="{_fmt(u + 0.9)}" y2="{_fmt(v - 0.9)}"/>')
    for (u1, v1), (u2, v2), s1, s2 in zip(marks, marks[1:], values, values[1:], strict=False):
        length = abs(s2 - s1)
        if length < 0.05:
            continue
        mu, mv = (u1 + u2) / 2, (v1 + v2) / 2
        if horizontal:
            sh.add(f'<text class="dim-text" x="{_fmt(mu)}" y="{_fmt(mv - 0.8)}">{_m(length)}</text>')
        else:
            sh.add(
                f'<text class="dim-text" x="{_fmt(mu - 0.8)}" y="{_fmt(mv)}" transform="rotate(-90 {_fmt(mu - 0.8)} {_fmt(mv)})">{_m(length)}</text>'
            )


def _north(sh: Sheet, W: float) -> None:
    cx, cy = W - MARGIN - 12, MARGIN + 14
    sh.add(
        f'<g class="layer-north"><circle class="thin" cx="{cx}" cy="{cy}" r="6"/>'
        f'<polygon class="arrow" points="{cx},{cy - 7} {cx - 2.5},{cy + 4} {cx},{cy + 2} {cx + 2.5},{cy + 4}"/>'
        f'<text class="dim-text" x="{cx}" y="{cy - 8.5}">N</text></g>'
    )


def _scale_bar(sh: Sheet, H: float) -> None:
    x, y = MARGIN + 6, H - MARGIN - 6
    step = 1.0 if sh.scale <= 100 else 2.0
    n = 5
    parts = [f'<g class="layer-scale"><text class="small" x="{x}" y="{_fmt(y - 2.5)}">0</text>']
    for i in range(n):
        u = x + i * step * sh.k
        fill = "#000" if i % 2 == 0 else "#fff"
        parts.append(
            f'<rect x="{_fmt(u)}" y="{_fmt(y)}" width="{_fmt(step * sh.k)}" height="1.2" fill="{fill}" stroke="#000" stroke-width="0.15"/>'
        )
    parts.append(
        f'<text class="small" x="{_fmt(x + n * step * sh.k)}" y="{_fmt(y - 2.5)}" text-anchor="middle">{_fmt(n * step)} m</text></g>'
    )
    sh.add("".join(parts))


def _title(sh: Sheet, model: dict, d: dict, subtitle: str, W: float, H: float, version: str) -> None:
    x, y = W - MARGIN - TITLE_W, H - MARGIN - TITLE_H
    today = _dt.date.today().isoformat()
    rows = [
        f'<rect class="frame" x="{_fmt(x)}" y="{_fmt(y)}" width="{TITLE_W}" height="{TITLE_H}"/>',
        f'<line class="thin" x1="{_fmt(x)}" y1="{_fmt(y + 9)}" x2="{_fmt(x + TITLE_W)}" y2="{_fmt(y + 9)}"/>',
        f'<text class="title-big" x="{_fmt(x + 3)}" y="{_fmt(y + 6.5)}">{escape(model.get("name") or "House")}</text>',
        f'<text class="title-text" x="{_fmt(x + 3)}" y="{_fmt(y + 14)}">{escape(d.get("title") or d["id"])}</text>',
        f'<text class="small" x="{_fmt(x + 3)}" y="{_fmt(y + 19)}">{escape(subtitle)}</text>',
        f'<text class="small" x="{_fmt(x + 3)}" y="{_fmt(y + 23.5)}">Scale 1:{sh.scale} · {sh.paper} · {today}'
        + (f" · version {escape(version)}" if version else "")
        + "</text>",
    ]
    sh.add('<g class="layer-title">' + "".join(rows) + "</g>")


# ------------------------------------------------------------------------------ underlay (compare with the scan)


def underlay(pj: Project, info: dict, level_id: str) -> dict | None:
    """Where the standard sheet of this level's floor plan lies on the paper: the image and its
    rectangle in paper mm, for the compare view. None when the level has no standard sheet."""
    from torins_core import extract

    try:
        ws = extract.Sources(pj)
    except Exception:
        return None
    for pid, p in ws.state.get("pages", {}).items():
        std = p.get("std")
        if p.get("level") != level_id or not std:
            continue
        img = pj.root / std["file"]
        if not img.exists():
            continue
        k, (ox, oy) = info["mm_per_m"], info["origin_mm"]
        ppm = std["px_per_m"]
        left_m = -std["origin_px"][0] / ppm
        top_m = std["origin_px"][1] / ppm
        return {
            "page": pid,
            "image": str(img),
            "x": ox + left_m * k,
            "y": oy - top_m * k,
            "width": std["size"][0] / ppm * k,
            "height": std["size"][1] / ppm * k,
        }
    return None


# ------------------------------------------------------------------------------ keep, export


def _version(pj: Project) -> str:
    try:
        return pj.log(1)[0]["sha"][:7]
    except Exception:
        return ""


def render_id(pj: Project, drawing_id: str) -> tuple[str, dict]:
    model = _model(pj)
    d = find(pj, drawing_id, model)
    sections = [x for x in definitions(pj, model) if x["type"] == "section"]
    svg, info = render(model, d, _version(pj), sections)
    if d["type"] == "plan":
        info["underlay"] = underlay(pj, info, d["level"])
    return svg, info


def keep(pj: Project, drawing_id: str, title: str = "") -> dict:
    svg, info = render_id(pj, drawing_id)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    rel = f"{SAVED}/{drawing_id}-{stamp}.svg"
    (pj.root / SAVED).mkdir(parents=True, exist_ok=True)
    (pj.root / rel).write_text(svg, encoding="utf-8")
    data = load_defs(pj)
    d = find(pj, drawing_id)
    entry = {
        "id": f"kept-{drawing_id}-{stamp}",
        "of": drawing_id,
        "title": title or f"{d.get('title') or drawing_id} ({stamp[:8]})",
        "file": rel,
        "at": stamp,
    }
    data["saved"].append(entry)
    _save_defs(pj, data, f"Keep a copy of {d.get('title') or drawing_id}", [rel])
    return entry


def saved_svg(pj: Project, kept_id: str) -> str:
    for s in load_defs(pj)["saved"]:
        if s["id"] == kept_id:
            return (pj.root / s["file"]).read_text(encoding="utf-8")
    raise ToolError(f"no kept copy {kept_id!r}")


def svg_of(pj: Project, any_id: str) -> str:
    return saved_svg(pj, any_id) if any_id.startswith("kept-") else render_id(pj, any_id)[0]


def _for_pdf(svg: str) -> str:
    """The SVG as fpdf2 takes it: presentation attributes only (the <style> block repeats them), no empty paths, and
    no fill on a <tspan> (fpdf2 cannot colour part of a text; the area line prints black)."""
    svg = re.sub(r"<style>.*?</style>", "", svg, flags=re.S)
    svg = re.sub(r"<path\b[^>]*\bd=\"\s*\"[^>]*/>", "", svg)  # empty paths (nothing to draw; fpdf2 rejects them)
    svg = re.sub(r"(<tspan\b[^>]*?)\s+fill=\"[^\"]*\"", r"\1", svg)
    # fpdf2's built-in fonts know Latin-1 only: "Section A–A" or a room named "Kinder’s" would fail
    return "".join(c if ord(c) < 256 else _LATIN1.get(c, "?") for c in svg.translate(_PDF_TEXT))


_PDF_TEXT = str.maketrans({"–": "-", "—": "-", "‘": "'", "’": "'", "‚": ",", "“": '"', "”": '"', "„": '"', "−": "-", "×": "x", "→": "->"})
_LATIN1 = {"…": "...", "€": "EUR", "≈": "~", "≤": "<=", "≥": ">="}


def to_pdf(svgs: list[str]) -> bytes:
    """Vector PDF, one page per sheet (fpdf2)."""
    import warnings

    from fpdf import FPDF
    from fpdf.svg import SVGObject

    pdf = FPDF(unit="pt")
    pdf.set_creator("Torins")
    for svg in svgs:
        with warnings.catch_warnings():  # fpdf2 warns about attributes it ignores (data-*, class)
            warnings.simplefilter("ignore")
            o = SVGObject(_for_pdf(svg))
            pdf.add_page(format=(o.width, o.height))
            o.draw_to_page(pdf)
    return bytes(pdf.output())


def to_png(svg: str, max_size: int = 1600) -> bytes:
    """The sheet as a PNG, max_size px on its long side: the PDF page rasterised (pypdfium2)."""
    import io

    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(to_pdf([svg]))
    try:
        page = doc[0]
        img = page.render(scale=max_size / max(page.get_size()), fill_color=(255, 255, 255, 255)).to_pil().convert("RGB")
    finally:
        doc.close()
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def export(pj: Project, ids: list[str], dest: str | Path, fmt: str = "pdf") -> list[Path]:
    """Write drawings to dest: a PDF (all sheets in one file) or one SVG per sheet. dest is a file
    for one PDF, else a folder."""
    dest = Path(dest).expanduser()
    if not ids:
        ids = [d["id"] for d in definitions(pj)]
    svgs = [svg_of(pj, i) for i in ids]
    if fmt == "pdf":
        if dest.is_dir():
            dest = dest / f"{_safe(pj.name)} drawings.pdf"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(to_pdf(svgs))
        return [dest]
    if fmt != "svg":
        raise ToolError("format is pdf or svg")
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for i, svg in zip(ids, svgs, strict=True):
        p = dest / f"{_safe(i)}.svg"
        p.write_text(svg, encoding="utf-8")
        out.append(p)
    return out


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "house"


# ------------------------------------------------------------------------------ agent tools


def list_drawings(pj: Project) -> ToolResult:
    """The technical drawings of the house: a floor plan per level by default (cut 1.0 m above the
    floor, with doors, windows, stairs, rooms with net areas, dimensions) and four elevations (each
    side seen from outside), plus kept copies. Parts the model marks as assumed or unsure are
    drawn dashed in orange.
    view_drawing shows one; add_drawing adds or changes a definition."""
    model = _model(pj)
    lines = [
        f"{d['id']}: {d.get('title')} ({_where(d)}, scale {d.get('scale', 'auto')}, {d.get('paper', 'A3')})" for d in definitions(pj, model)
    ]
    kept = load_defs(pj)["saved"]
    if kept:
        lines.append("Kept copies (frozen, do not follow the model):")
        lines += [f"{s['id']}: {s['title']}" for s in kept]
    return ToolResult("\n".join(lines) or "No levels with walls yet, so no drawings.")


def view_drawing(pj: Project, drawing_id: str, max_size: int = 1600) -> ToolResult:
    """Look at a drawing (a plan from list_drawings, or a kept copy) as an image. Use it to check
    the model the way a plan reader would: wall joints, door swings, room areas, dimensions."""
    if not 400 <= max_size <= 3000:
        raise ToolError("max_size is 400 to 3000")
    svg = svg_of(pj, drawing_id)
    import cv2

    from torins_core import extract

    img = cv2.imdecode(np.frombuffer(to_png(svg, max_size), np.uint8), cv2.IMREAD_COLOR)
    path = extract.Sources(pj).view(f"{drawing_id}_drawing", img)
    info = "" if drawing_id.startswith("kept-") else json.dumps({k: v for k, v in render_id(pj, drawing_id)[1].items() if k != "underlay"})
    return ToolResult(f"{drawing_id} {info}".strip(), images=[path])


def add_drawing(
    pj: Project,
    level_id: str = "",
    facing: str = "",
    look: str = "",
    at: float = 0.0,
    name: str = "",
    title: str = "",
    scale: str = "auto",
    paper: str = "A3",
) -> ToolResult:
    """Add or change a drawing. Give one of:
    - level_id: the floor plan of a level (cut 1.0 m above its floor);
    - facing N | E | S | W: the elevation of that side, seen from outside;
    - look N | E | S | W and at: a section, a vertical cut through the house; looking W or E the cut
      is the plane x = at, looking N or S the plane y = at (metres). name is its letter (A, B ...);
      the cut line shows on the plans.
    title; scale auto | 50 | 100 | 200 (auto takes the largest that fits); paper A4 | A3, landscape.
    By default there is a plan per level, four elevations and section A across the main roof."""
    model = _model(pj)
    if sum(map(bool, (level_id, facing, look))) != 1:
        raise ToolError("give one of level_id (a floor plan), facing (an elevation) or look with at (a section)")
    if str(scale) != "auto" and (not str(scale).isdigit() or int(scale) not in SCALES):
        raise ToolError(f"scale is auto or one of {SCALES}")
    if paper not in PAPERS:
        raise ToolError(f"paper is one of {', '.join(PAPERS)}")
    sc = scale if str(scale) == "auto" else int(scale)
    if level_id:
        lv = next((x for x in model["levels"] if x["id"] == level_id), None)
        if lv is None:
            raise ToolError(f"no level {level_id!r}")
        d = {
            "id": f"plan-{level_id}",
            "type": "plan",
            "level": level_id,
            "scale": sc,
            "paper": paper,
            "title": title or f"Floor plan {lv.get('name') or level_id}",
        }
    elif look:
        lk = look.upper()
        if lk not in LOOKS:
            raise ToolError("look is N, E, S or W")
        nm = (name or "A").strip()[:3]
        d = {
            "id": f"sect-{nm}",
            "type": "section",
            "name": nm,
            "look": lk,
            "at": float(at),
            "scale": sc,
            "paper": paper,
            "title": title or f"Section {nm}–{nm}",
        }
    else:
        f = facing.upper()
        if f not in FACINGS:
            raise ToolError("facing is N, E, S or W")
        d = {
            "id": f"elev-{f}",
            "type": "elevation",
            "facing": f,
            "scale": sc,
            "paper": paper,
            "title": title or f"{FACING_NAMES[f]} elevation",
        }
    data = load_defs(pj)
    data["drawings"] = [x for x in data["drawings"] if x["id"] != d["id"]] + [d]
    _save_defs(pj, data, f"Drawing {d['title']}")
    return ToolResult(f"{d['id']}: {d['title']}, scale {d['scale']}, {paper}")


def keep_drawing(pj: Project, drawing_id: str, title: str = "") -> ToolResult:
    """Freeze a copy of a drawing as it is now (e.g. "before the renovation"); it stays as it is
    when the model changes."""
    e = keep(pj, drawing_id, title)
    return ToolResult(f"kept as {e['id']}: {e['title']}")


DRAWING_TOOLS = {f.__name__: f for f in (list_drawings, view_drawing, add_drawing, keep_drawing)}


# ------------------------------------------------------------------------------ how sure


def _unsure(el: dict) -> bool:
    """Assumed, or read with low confidence: drawn in a second colour so a reader checks it."""
    src = el.get("source") or {}
    return src.get("kind") == "assumed" or (src.get("confidence") is not None and src["confidence"] < 0.5)


def _unsure_ids(model: dict, levels: set[str] | None = None) -> set[str]:
    out = set()
    for lv in model["levels"]:
        if levels is not None and lv["id"] not in levels:
            continue
        for key in ("walls", "openings", "rooms", "stairs"):
            out |= {e["id"] for e in lv.get(key, []) if _unsure(e)}
    out |= {r["id"] for r in model.get("roofs", []) if _unsure(r)}
    return out


def _legend(sh: Sheet, model: dict, levels: set[str] | None, W: float, H: float) -> None:
    n = len(_unsure_ids(model, levels))
    if not n:
        return
    x, y = W - MARGIN - TITLE_W, H - MARGIN - TITLE_H - 7
    sh.add(
        f'<g class="layer-legend"><rect class="unsure-mark" x="{_fmt(x)}" y="{_fmt(y)}" width="6" height="3"/>'
        f'<text class="small" x="{_fmt(x + 8)}" y="{_fmt(y + 2.6)}">Assumed or unsure ({n}): check on site</text></g>'
    )


# ------------------------------------------------------------------------------ elevations

FACINGS = {  # the facade seen, the viewer in front of it: (screen right, depth into the picture)
    "S": ((1.0, 0.0), (0.0, 1.0)),
    "N": ((-1.0, 0.0), (0.0, -1.0)),
    "E": ((0.0, 1.0), (-1.0, 0.0)),
    "W": ((0.0, -1.0), (1.0, 0.0)),
}
FACING_NAMES = {"N": "North", "E": "East", "S": "South", "W": "West"}
SKIP_PARTS = {"ground", "ceiling", "furniture", "stair"}
FILL_BY_MATERIAL = {"glass": "face-glass", "roof_tile": "face-roof", "roof_flat": "face-dark", "concrete": "face-dark"}


def _tri_area(t) -> float:
    return ((t[1][0] - t[0][0]) * (t[2][1] - t[0][1]) - (t[2][0] - t[0][0]) * (t[1][1] - t[0][1])) / 2


def _faces_toward(parts, right, depth, unsure: set[str]):
    """The faces of every part that look at the viewer, merged per plane: (depth, polygons in
    (u, z), fill class, element id, kind, unsure)."""
    r = np.array([right[0], right[1], 0.0])
    dv = np.array([depth[0], depth[1], 0.0])
    out = []
    for part in parts:
        if part.kind in SKIP_PARTS:
            continue
        for mat, arrs in part.groups.items():
            tris = np.concatenate(arrs) if arrs else np.zeros((0, 3, 3))
            if not len(tris):
                continue
            n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
            ln = np.linalg.norm(n, axis=1)
            ok = ln > 1e-10
            tris, n = tris[ok], n[ok] / ln[ok, None]
            facing = n @ dv < -1e-3
            tris, n = tris[facing], n[facing]
            if not len(tris):
                continue
            off = np.einsum("ij,ij->i", n, tris[:, 0])
            key = np.round(np.column_stack([n * 20, off * 50]))  # same plane, same key
            uv = np.stack([tris @ r, tris[..., 2]], axis=-1)  # (m, 3, 2)
            dep = (tris @ dv).mean(axis=1)
            _, inv = np.unique(key, axis=0, return_inverse=True)
            inv = inv.ravel()
            for g in range(int(inv.max()) + 1):
                sel = inv == g
                polys = [_ccw(t) for t in uv[sel] if abs(_tri_area(t)) > 1e-8]
                if not polys:
                    continue
                try:
                    cs = mf.CrossSection(polys, mf.FillRule.Positive)
                    merged = [np.asarray(q, float) for q in cs.to_polygons() if len(q) >= 3]
                except Exception:
                    merged = [np.asarray(q, float) for q in polys]
                if merged:
                    out.append((float(dep[sel].mean()), merged, FILL_BY_MATERIAL.get(mat, ""), part.id, part.kind, part.id in unsure))
    return out


def render_elevation(model: dict, d: dict, version: str = "") -> tuple[str, dict]:
    facing = (d.get("facing") or "S").upper()
    if facing not in FACINGS:
        raise ToolError("facing is N, E, S or W")
    right, depth = FACINGS[facing]
    faces = _faces_toward(geometry.build(model), right, depth, _unsure_ids(model))
    if not faces:
        raise ToolError("nothing to draw yet: the model has no walls")
    ground = float(model.get("ground_elevation") or 0.0)
    # what lies below the ground (a basement, foundations) is not seen: clip every face to it
    us = [p[0] for f in faces for q in f[1] for p in q]
    above = mf.CrossSection.square((max(us) - min(us) + 4, 1000.0)).translate((min(us) - 2, ground))
    clipped = []
    for f in faces:
        try:
            cs = mf.CrossSection([_ccw(q) for q in f[1]], mf.FillRule.Positive) ^ above
            polys = [np.asarray(q, float) for q in cs.to_polygons() if len(q) >= 3]
        except Exception:
            polys = f[1]
        if polys:
            clipped.append((f[0], polys, *f[2:]))
    faces = clipped
    us = [p[0] for f in faces for q in f[1] for p in q]
    zs = [p[1] for f in faces for q in f[1] for p in q]
    u0, u1, z0, z1 = min(us), max(us), max(min(zs), ground - 0.3), max(zs)
    paper = d.get("paper") or "A3"
    if paper not in PAPERS:
        raise ToolError(f"paper is one of {', '.join(PAPERS)}")
    W, H = PAPERS[paper]
    area = (MARGIN + DIM_SPACE, MARGIN + 6, W - MARGIN - 30, H - MARGIN - TITLE_H - 10)
    aw, ah = area[2] - area[0], area[3] - area[1]
    scale = d.get("scale", "auto")
    if scale in (None, "auto"):
        scale = next((s_ for s_ in SCALES if (u1 - u0) * 1000 / s_ <= aw and (z1 - z0) * 1000 / s_ <= ah), SCALES[-1])
    scale = int(scale)
    sh = Sheet(paper, scale, ((u0 + u1) / 2, (z0 + z1) / 2), area)
    sh.add(f'<rect class="paper" x="0" y="0" width="{_fmt(W)}" height="{_fmt(H)}"/>')
    sh.add(f'<rect class="frame" x="{MARGIN}" y="{MARGIN}" width="{_fmt(W - 2 * MARGIN)}" height="{_fmt(H - 2 * MARGIN)}"/>')
    sh.add('<g class="layer-facade">')
    for _dep, polys, cls, el_id, kind, unsure in sorted(faces, key=lambda f: -f[0]):  # far first
        c = " ".join(x for x in ("face", cls, "unsure-mark" if unsure else "") if x)
        sh.add(f'<path class="{c}" fill-rule="evenodd" d="{sh.path(polys)}"{_attrs(el_id, kind)}/>')
    sh.add("</g>")
    # the ground: what lies below it (a basement) is hidden; a heavy line on top
    (a, gy), (b, _) = sh.P(u0 - 1.5, ground), sh.P(u1 + 1.5, ground)
    sh.add(f'<line class="ground" x1="{_fmt(a)}" y1="{_fmt(gy)}" x2="{_fmt(b)}" y2="{_fmt(gy)}"/>')
    _level_marks(sh, model, u1, z1, ground)
    _scale_bar(sh, H)
    title = d.get("title") or f"{FACING_NAMES[facing]} elevation"
    _title(sh, model, {**d, "title": title}, f"The {FACING_NAMES[facing].lower()} side, seen from outside", W, H, version)
    _legend(sh, model, None, W, H)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" class="torins-drawing" width="{_fmt(W)}mm" height="{_fmt(H)}mm" '
        f'viewBox="0 0 {_fmt(W)} {_fmt(H)}" data-drawing={quoteattr(d["id"])}>'
        f'<style>{STYLE}</style><g font-family="Inter, Arial, Helvetica, sans-serif">' + _inline("".join(sh.out)) + "</g></svg>"
    )
    info = {
        "id": d["id"],
        "scale": scale,
        "paper": paper,
        "width_mm": W,
        "height_mm": H,
        "mm_per_m": sh.k,
        "origin_mm": [sh.ox, sh.oy],
        "facing": facing,
    }
    return svg, info


def _level_marks(sh: Sheet, model: dict, u_right: float, z_top: float, ground: float) -> None:
    """Height marks right of the facade: each floor with walls, the ground and the highest point."""
    marks = [(ground, "Ground")] if all(abs(lv["elevation"] - ground) > 0.05 for lv in model["levels"]) else []
    seen = set()
    for lv in sorted(model["levels"], key=lambda x: x["elevation"]):
        if lv.get("walls") and lv["elevation"] >= ground - 0.05 and round(lv["elevation"], 2) not in seen:
            seen.add(round(lv["elevation"], 2))
            marks.append((lv["elevation"], lv.get("name") or lv["id"]))
    marks.append((z_top, "Top"))
    x = sh.P(u_right, 0)[0] + 6
    sh.add('<g class="layer-dims">')
    for z, name in marks:
        _, y = sh.P(0, z)
        sh.add(f'<line class="thin" x1="{_fmt(x - 3)}" y1="{_fmt(y)}" x2="{_fmt(x + 18)}" y2="{_fmt(y)}"/>')
        sh.add(f'<polygon class="arrow" points="{_fmt(x)},{_fmt(y)} {_fmt(x - 1.2)},{_fmt(y - 1.8)} {_fmt(x + 1.2)},{_fmt(y - 1.8)}"/>')
        label = "±0,00" if abs(z) < 0.005 else f"{z:+.2f}".replace(".", ",")
        sh.add(f'<text class="small" x="{_fmt(x + 2)}" y="{_fmt(y - 0.8)}">{label} {escape(name)}</text>')
    sh.add("</g>")


# ------------------------------------------------------------------------------ sections

LOOKS = {"N": FACINGS["S"], "S": FACINGS["N"], "E": FACINGS["W"], "W": FACINGS["E"]}  # looking north sees south faces


def _plane(look: str, at: float) -> tuple[tuple, tuple, float]:
    right, dv = LOOKS[look]
    return right, dv, (dv[0] + dv[1]) * at  # depth = dv . p; the plane is depth == c


def default_section(model: dict) -> dict | None:
    """A-A: across the main roof (so its profile shows), through the stair when there is one."""
    xs = [p[0] for lv in model["levels"] for w in lv.get("walls", []) for p in (w["start"], w["end"])]
    ys = [p[1] for lv in model["levels"] for w in lv.get("walls", []) for p in (w["start"], w["end"])]
    if not xs:
        return None
    along_x = True
    for rf in model.get("roofs", []):
        try:
            rid = R.ridges(rf)
        except Exception:
            rid = []
        if rid:
            (a, b) = rid[0]
            along_x = abs(b[0] - a[0]) >= abs(b[1] - a[1])
            break
    look = "W" if along_x else "N"
    stairs_ = [st for lv in model["levels"] for st in lv.get("stairs", [])]
    if stairs_:
        pts = stairs_[0]["path"]
        at = sum(p[0 if along_x else 1] for p in pts) / len(pts)
    else:
        at = (min(xs) + max(xs)) / 2 if along_x else (min(ys) + max(ys)) / 2
    return {
        "id": "sect-A",
        "type": "section",
        "name": "A",
        "look": look,
        "at": round(at, 3),
        "scale": "auto",
        "paper": "A3",
        "title": "Section A–A",
    }


def _clip_behind(tris: np.ndarray, dv3: np.ndarray, c: float) -> np.ndarray:
    """Keep the parts of triangles that lie at depth >= c (behind the cut plane)."""
    if not len(tris):
        return tris
    dep = tris @ dv3  # (m, 3)
    keep = (dep >= c - 1e-9).all(axis=1)
    part = ~keep & (dep >= c - 1e-9).any(axis=1)
    out = [tris[keep]]
    for t, dp in zip(tris[part], dep[part], strict=True):
        poly = []
        for i in range(3):
            a, b, da, db = t[i], t[(i + 1) % 3], dp[i], dp[(i + 1) % 3]
            if da >= c:
                poly.append(a)
            if (da >= c) != (db >= c):
                poly.append(a + (b - a) * (c - da) / (db - da))
        for k in range(1, len(poly) - 1):
            out.append(np.array([[poly[0], poly[k], poly[k + 1]]]))
    return np.concatenate(out) if out else tris[:0]


def _cut_polys(part, right, dv, c) -> list[np.ndarray]:
    """Where the cut plane goes through the part's solids, in (u, z)."""
    # rows: screen right, up, towards the viewer (a proper rotation); the plane is w = 0
    m = np.array([[right[0], right[1], 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [-dv[0], -dv[1], 0.0, c]])
    out = []
    for mesh in part.solids:
        if not len(mesh.tris):
            continue
        d = mesh.verts[:, :2] @ np.asarray(dv)
        if d.min() > c or d.max() < c:
            continue
        try:
            cs = mesh.manifold().transform(m).slice(0.0)
        except Exception:
            continue
        out += [np.asarray(q, float) for q in cs.to_polygons() if len(q) >= 3]
    return out


def render_section(model: dict, d: dict, version: str = "") -> tuple[str, dict]:
    look = (d.get("look") or "W").upper()
    if look not in LOOKS:
        raise ToolError("look is N, E, S or W (the direction the viewer looks)")
    at = float(d.get("at", 0.0))
    right, dv, c = _plane(look, at)
    dv3 = np.array([dv[0], dv[1], 0.0])
    parts = [p for p in geometry.build(model) if p.kind not in ("ground", "furniture")]
    beyond = []
    for p in parts:
        q = geometry.Part(p.kind, p.id, p.level, p.extras)
        for mat, arrs in p.groups.items():
            tris = _clip_behind(np.concatenate(arrs), dv3, c) if arrs else np.zeros((0, 3, 3))
            if len(tris):
                q.add(mat, tris)
        beyond.append(q)
    unsure = _unsure_ids(model)
    faces = _faces_toward(beyond, right, dv, unsure)
    cuts = [(p.id, p.kind, polys) for p in parts if (polys := _cut_polys(p, right, dv, c))]
    if not faces and not cuts:
        raise ToolError(f"the section at {at} m cuts nothing; list_drawings shows where it is")
    ground = float(model.get("ground_elevation") or 0.0)
    pts = [p for f in faces for q in f[1] for p in q] + [p for _, _, polys in cuts for q in polys for p in q]
    us, zs = [p[0] for p in pts], [p[1] for p in pts]
    u0, u1, z0, z1 = min(us), max(us), min(zs), max(zs)
    paper = d.get("paper") or "A3"
    if paper not in PAPERS:
        raise ToolError(f"paper is one of {', '.join(PAPERS)}")
    W, H = PAPERS[paper]
    area = (MARGIN + DIM_SPACE, MARGIN + 6, W - MARGIN - 30, H - MARGIN - TITLE_H - 10)
    aw, ah = area[2] - area[0], area[3] - area[1]
    scale = d.get("scale", "auto")
    if scale in (None, "auto"):
        scale = next((s_ for s_ in SCALES if (u1 - u0) * 1000 / s_ <= aw and (z1 - z0) * 1000 / s_ <= ah), SCALES[-1])
    scale = int(scale)
    sh = Sheet(paper, scale, ((u0 + u1) / 2, (z0 + z1) / 2), area)
    sh.add(f'<rect class="paper" x="0" y="0" width="{_fmt(W)}" height="{_fmt(H)}"/>')
    sh.add(f'<rect class="frame" x="{MARGIN}" y="{MARGIN}" width="{_fmt(W - 2 * MARGIN)}" height="{_fmt(H - 2 * MARGIN)}"/>')
    sh.add('<g class="layer-beyond">')
    for _dep, polys, cls, el_id, kind, uns in sorted(faces, key=lambda f: -f[0]):
        cl = " ".join(x for x in ("face", "thin-face", cls, "unsure-mark" if uns else "") if x)
        sh.add(f'<path class="{cl}" fill-rule="evenodd" d="{sh.path(polys)}"{_attrs(el_id, kind)}/>')
    sh.add("</g>")
    (a, gy), (b, _) = sh.P(u0 - 1.5, ground), sh.P(u1 + 1.5, ground)
    sh.add(f'<line class="ground" x1="{_fmt(a)}" y1="{_fmt(gy)}" x2="{_fmt(b)}" y2="{_fmt(gy)}"/>')
    sh.add('<g class="layer-cut">')
    for el_id, kind, polys in cuts:
        cl = "cut unsure" if el_id in unsure else "cut"
        sh.add(f'<path class="{cl} cut-outline-fill" fill-rule="evenodd" d="{sh.path(polys)}"{_attrs(el_id, kind)}/>')
    sh.add("</g>")
    _level_marks(sh, model, u1, z1, ground)
    _scale_bar(sh, H)
    name = d.get("name") or "A"
    axis = "x" if look in "EW" else "y"
    _title(
        sh,
        model,
        {**d, "title": d.get("title") or f"Section {name}–{name}"},
        f"Cut at {axis} = {at:.2f} m, looking {FACING_NAMES[look].lower()}",
        W,
        H,
        version,
    )
    _legend(sh, model, None, W, H)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" class="torins-drawing" width="{_fmt(W)}mm" height="{_fmt(H)}mm" '
        f'viewBox="0 0 {_fmt(W)} {_fmt(H)}" data-drawing={quoteattr(d["id"])}>'
        f'<style>{STYLE}</style><g font-family="Inter, Arial, Helvetica, sans-serif">' + _inline("".join(sh.out)) + "</g></svg>"
    )
    info = {
        "id": d["id"],
        "scale": scale,
        "paper": paper,
        "width_mm": W,
        "height_mm": H,
        "mm_per_m": sh.k,
        "origin_mm": [sh.ox, sh.oy],
        "look": look,
        "at": at,
    }
    return svg, info


def _section_lines(sh: Sheet, sections: list[dict], extent: tuple[float, float, float, float]) -> None:
    """The cut line of each section across a plan: dash-dot, with arrows the way it looks and its letter."""
    if not sections:
        return
    x0, y0, x1, y1 = extent
    sh.add('<g class="layer-sections">')
    for s_ in sections:
        look, at, name = s_.get("look", "W"), float(s_.get("at", 0)), s_.get("name") or "A"
        if look in "EW":
            a, b = (at, y0 - 1.2), (at, y1 + 1.2)
        else:
            a, b = (x0 - 1.2, at), (x1 + 1.2, at)
        sh.add(f'<polyline class="section-line" points="{sh.pts([a, b])}"{_attrs(s_["id"], "section")}/>')
        dx, dy = {"N": (0, 1), "S": (0, -1), "E": (1, 0), "W": (-1, 0)}[look]
        for end in (a, b):
            tip = (end[0] + dx * 0.8, end[1] + dy * 0.8)
            sh.add(_arrow_head(sh, end, tip, 2.0))
            sh.add(f'<polyline class="visible" points="{sh.pts([end, tip])}"/>')
            u, v = sh.P(end[0] - dy * 0.5 + dx * 0.4, end[1] + dx * 0.5 + dy * 0.4)
            sh.add(f'<text class="section-name" x="{_fmt(u)}" y="{_fmt(v)}">{escape(name)}</text>')
    sh.add("</g>")


def _where(d: dict) -> str:
    if d["type"] == "plan":
        return f"plan of level {d.get('level')}"
    if d["type"] == "elevation":
        return f"elevation, facing {d.get('facing')}"
    axis = "x" if d.get("look") in ("E", "W") else "y"
    return f"section at {axis} = {d.get('at')} m, looking {d.get('look')}"
