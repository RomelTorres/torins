"""Generate test houses with every roof kind over several plan shapes (for looking at the roofs).

    packages/core/.venv/bin/python spec/roof_gallery.py OUT_DIR

Each house: exterior walls along a right-angled outline (24 cm, 2.7 m), one room, a door and a
window per wall, a roof by add_house_roof. Shapes: rectangle, L, T, U, a jog, a rotated L, a
rectangle with a garage under its own flat roof. Kinds: hip, gable, shed, flat.
"""

from __future__ import annotations

import json
import math
import shutil
import sys
from pathlib import Path

from torins_core import edit
from torins_core.project import Project

SHAPES = {
    "rect": [[0, 0], [11, 0], [11, 8], [0, 8]],
    "L": [[0, 0], [13, 0], [13, 6], [6, 6], [6, 12], [0, 12]],
    "T": [[0, 0], [16, 0], [16, 6], [11, 6], [11, 13], [5, 13], [5, 6], [0, 6]],
    "U": [[0, 0], [15, 0], [15, 11], [10, 11], [10, 5], [5, 5], [5, 11], [0, 11]],
    "jog": [[0, 0], [12, 0], [12, 4], [13.5, 4], [13.5, 9], [0, 9]],
    "L-rotated": "L",
    "garage": [[0, 0], [11, 0], [11, 8], [0, 8]],
}
KINDS = {"hip": 28, "gable": 40, "shed": 10, "flat": None}


def walls_for(outline, t=0.24):
    """Exterior walls whose outer faces follow the outline (counter-clockwise)."""
    n = len(outline)
    a2 = sum(outline[i - 1][0] * outline[i][1] - outline[i][0] * outline[i - 1][1] for i in range(n))
    pts = outline if a2 > 0 else outline[::-1]
    # centre line: the outline moved inward by t/2 (right-angled, so corners move diagonally)
    import manifold3d as m3

    cs = m3.CrossSection([[tuple(p) for p in pts]]).offset(-t / 2, m3.JoinType.Miter)
    c = max(cs.to_polygons(), key=len)
    out = []
    for i in range(len(c)):
        a, b = c[i], c[(i + 1) % len(c)]
        out.append({"id": f"w{i}", "start": [round(a[0], 3), round(a[1], 3)], "end": [round(b[0], 3), round(b[1], 3)], "thickness": t})
    return out, [[round(x, 3), round(y, 3)] for x, y in c]


def rotate(pts, deg, about=(0, 0)):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return [
        [round(about[0] + (x - about[0]) * c - (y - about[1]) * s, 3), round(about[1] + (x - about[0]) * s + (y - about[1]) * c, 3)]
        for x, y in pts
    ]


def make(out: Path, shape: str, kind: str) -> Path:
    ol = SHAPES[shape]
    if ol == "L":
        ol = rotate(SHAPES["L"], 30)
    path = out / f"{shape}-{kind}.house"
    shutil.rmtree(path, ignore_errors=True)
    pj = Project.create(path)
    m = pj.load()
    lv = m["levels"][0]
    walls, inner = walls_for(ol)
    rooms = [{"id": "r_main", "name": "Living", "polygon": inner}]
    if shape == "garage":  # a 3.5 m garage on the east side, sharing the house's east wall
        g_walls, g_inner = walls_for([[10.76, 0], [14.5, 0], [14.5, 6.5], [10.76, 6.5]])
        for w in g_walls:
            w["id"] = "g" + w["id"]
        walls += [w for w in g_walls if not (abs(w["start"][0] - w["end"][0]) < 1e-6 and w["start"][0] < 11)]
        rooms.append({"id": "r_garage", "name": "Garage", "polygon": [[11, 0.12], [14.38, 0.12], [14.38, 6.38], [11, 6.38]]})
    lv["walls"], lv["rooms"] = walls, rooms
    ops = []
    for i, w in enumerate(walls):
        L = math.dist(w["start"], w["end"])
        if L > 3 and w["id"].startswith("w"):
            if i == 0:
                ops.append({"id": f"d{i}", "wall_id": w["id"], "type": "door", "offset": L / 2, "width": 1.0, "height": 2.1})
            else:
                ops.append(
                    {"id": f"o{i}", "wall_id": w["id"], "type": "window", "offset": L / 2, "width": 1.4, "height": 1.3, "sill_height": 0.9}
                )
    lv["openings"] = ops
    m["roofs"] = []
    pj.save(m, "test house") if hasattr(pj, "save") else None
    kw = {"exclude_rooms": ["r_garage"]} if shape == "garage" else {}
    res = edit.add_house_roof(pj, "roof", kind, pitch_deg=KINDS[kind], overhang=0.5, **kw)
    if shape == "garage":
        edit.add_house_roof(pj, "roof_garage", "flat", overhang=0.2, only_rooms=["r_garage"])
    (path / "roof.txt").write_text(res.text)
    return path


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for shape in SHAPES:
        for kind in KINDS:
            try:
                p = make(out, shape, kind)
                made.append({"house": str(p), "shape": shape, "kind": kind, "roof": (p / "roof.txt").read_text()})
                print("ok  ", shape, kind, (p / "roof.txt").read_text().splitlines()[0][:110])
            except Exception as e:  # noqa: BLE001 - report and go on
                made.append({"shape": shape, "kind": kind, "error": str(e)})
                print("FAIL", shape, kind, e)
    (out / "index.json").write_text(json.dumps(made, indent=1))
