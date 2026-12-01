"""Roofs over any right-angled outline: hip, gable, shed, flat; and add_house_roof."""

import math

import numpy as np
import pytest

from torins_core import roofs

SHAPES = {
    "rect": [[0, 0], [10, 0], [10, 6], [0, 6]],
    "L": [[0, 0], [10, 0], [10, 4], [4, 4], [4, 9], [0, 9]],
    "T": [[0, 0], [12, 0], [12, 4], [8, 4], [8, 10], [4, 10], [4, 4], [0, 4]],
    "U": [[0, 0], [12, 0], [12, 9], [8, 9], [8, 4], [4, 4], [4, 9], [0, 9]],
    "jog": [[0, 0], [10, 0], [10, 3], [11, 3], [11, 6], [0, 6]],
    "Z": [[0, 0], [7, 0], [7, 4], [12, 4], [12, 8], [5, 8], [5, 4], [0, 4]],
}


def _area(pts):
    p = np.asarray(pts, dtype=float)[:, :2]
    return abs(float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))) / 2


def _rot(pts, deg, d=(3.0, -2.0)):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return [[x * c - y * s + d[0], x * s + y * c + d[1]] for x, y in pts]


def _heights_ok(rf, outline):
    """Every face lies in one plane; the roof is continuous: at random points inside, all faces
    covering the point agree (no overlaps at different heights)."""
    import manifold3d as m3

    fs = roofs.faces(rf)
    for f in fs:
        p = np.asarray(f)
        c = p.mean(axis=0)
        n = np.linalg.svd(p - c)[2][-1]  # best-fit plane
        assert np.all(np.abs((p - c) @ n) < 2e-4), "face not planar (points are stored to 0.1 mm)"
    union = m3.CrossSection.batch_boolean(
        [m3.CrossSection([[tuple(q[:2]) for q in (f if _signed(f) > 0 else f[::-1])]]) for f in fs], m3.OpType.Add
    )
    assert abs(union.area() - _area(outline)) < 1e-3, "faces leave gaps"
    assert abs(sum(_area(f) for f in fs) - _area(outline)) < 1e-3, "faces overlap"


def _signed(f):
    return sum(f[i - 1][0] * f[i][1] - f[i][0] * f[i - 1][1] for i in range(len(f)))


@pytest.mark.parametrize("kind", ["hip", "gable", "shed", "flat"])
@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("deg", [0, 30, 90, 211])
@pytest.mark.parametrize("ccw", [True, False])
def test_faces_cover_the_outline_exactly(kind, shape, deg, ccw):
    ol = _rot(SHAPES[shape], deg)
    ol = ol if ccw else ol[::-1]
    rf = {"kind": kind, "outline": ol, "eave_z": 3.0, "pitch_deg": None if kind == "flat" else 30}
    if kind == "gable" and shape == "rect":
        rf["gable_edges"] = [1, 3]  # a rectangle through the general path
    _heights_ok(rf, ol)
    d = roofs.describe(rf)
    assert d["eave_z"] == pytest.approx(3.0, abs=1e-3)
    if kind != "flat":
        assert set(d["pitch_deg"]) <= {30.0, 90.0} or kind == "gable"
        assert all(abs(p - 30) < 0.2 for p in d["pitch_deg"])


def test_hip_matches_the_rectangle_roof():
    rect = SHAPES["rect"]
    old = roofs.describe({"kind": "hip", "outline": rect, "eave_z": 3, "pitch_deg": 30})
    new = roofs.outline_faces("hip", rect, 3, 30)
    assert max(p[2] for f in new for p in f) == pytest.approx(old["top_z"], abs=1e-3)
    assert len(new) == 4


def test_l_hip_ridges_and_height():
    rf = {"kind": "hip", "outline": SHAPES["L"], "eave_z": 3, "pitch_deg": 30}
    top = 3 + 2 * math.tan(math.radians(30))  # the narrower wing (4 m) sets the ridge
    assert roofs.describe(rf)["top_z"] == pytest.approx(top, abs=1e-3)
    lines = {tuple(sorted((tuple(round(v, 2) for v in a[:2]), tuple(round(v, 2) for v in b[:2])))) for a, b in roofs.ridges(rf)}
    # 2 ridges and 5 hips; the valley from the inner corner (4,4) is not a ridge
    assert len(lines) == 7
    assert ((2.0, 2.0), (8.0, 2.0)) in lines and ((2.0, 2.0), (2.0, 7.0)) in lines
    assert not any((4.0, 4.0) in seg for seg in lines)


def test_gable_ends_are_the_wings_ends():
    ob = roofs._Outline(SHAPES["L"], None, "gable")
    assert ob.gables_input() == {1, 4}  # x=10 end of the long wing and y=9 end of the other
    ob = roofs._Outline(SHAPES["T"], None, "gable")
    assert ob.gables_input() == {1, 4, 7}
    ob = roofs._Outline(SHAPES["rect"], None, "gable")
    assert ob.gables_input() == {1, 3}  # the short sides
    ob = roofs._Outline([[0, 0], [5, 0], [5, 5], [0, 5]], None, "gable")
    assert len(ob.gables_input()) == 2  # a square: one pair


def test_gable_l_is_a_cross_gable():
    rf = {"kind": "gable", "outline": SHAPES["L"], "eave_z": 3, "pitch_deg": 40}
    fs = roofs.faces(rf)
    _heights_ok(rf, SHAPES["L"])
    # the gable ends rise vertically: the outline edges x=10 and y=9 carry roof points above the eaves
    end = [p for f in fs for p in f if abs(p[0] - 10) < 1e-6 and p[2] > 3.01]
    assert end, "no gable peak over the x=10 end"
    # ridges: one along each wing, plus the hip over the outer corner; no valley
    assert len(roofs.ridges(rf)) == 3


def test_shed_rises_from_its_edge():
    rf = {"kind": "shed", "outline": SHAPES["L"], "eave_z": 3, "pitch_deg": 10, "shed_edge": 0}
    (f,) = roofs.faces(rf)
    low = [p for p in f if abs(p[1]) < 1e-6]
    assert low and all(p[2] == pytest.approx(3) for p in low)
    assert max(p[2] for p in f) == pytest.approx(3 + 9 * math.tan(math.radians(10)), abs=1e-3)


def test_ridge_z_instead_of_pitch():
    rf = {"kind": "hip", "outline": SHAPES["L"], "eave_z": 3, "ridge_z": 5}
    assert roofs.describe(rf)["top_z"] == pytest.approx(5, abs=0.05)


def test_bad_outlines_say_why():
    with pytest.raises(roofs.RoofError, match="right-angled"):
        roofs.faces({"kind": "hip", "outline": [[0, 0], [10, 0], [7, 5], [0, 5], [0, 2]], "eave_z": 3, "pitch_deg": 30})
    with pytest.raises(roofs.RoofError, match="gable_edges"):
        roofs.faces({"kind": "gable", "outline": SHAPES["L"], "eave_z": 3, "pitch_deg": 30, "gable_edges": [9]})


def test_add_house_roof(tmp_path):
    import json

    from torins_core import edit
    from torins_core.project import Project

    sys_path = __import__("pathlib").Path(__file__).parents[3] / "spec"
    import sys

    sys.path.insert(0, str(sys_path))
    import roof_gallery

    for kind in ("hip", "gable", "shed", "flat"):
        p = roof_gallery.make(tmp_path, "garage", kind)
        m = Project(p).load()
        main = next(r for r in m["roofs"] if r["id"] == "roof")
        xs = [q[0] for q in main["outline"]]
        # the garage (x 11..14.5) is left out: the house roof stops at its wall plus the overhang
        assert max(xs) == pytest.approx(11 + 0.5, abs=0.05), (kind, main["outline"])
        assert min(xs) == pytest.approx(-0.5, abs=0.05)
        g = next(r for r in m["roofs"] if r["id"] == "roof_garage")
        assert g["kind"] == "flat" and max(q[0] for q in g["outline"]) == pytest.approx(14.7, abs=0.05)
        if kind == "gable":
            raised = [w for w in m["levels"][0]["walls"] if (w.get("height") or 0) > 2.7]
            assert len(raised) == 2, "both gable walls reach the roof"
        assert json.loads(json.dumps(m))  # valid
    pj = Project(roof_gallery.make(tmp_path, "L", "hip"))
    with pytest.raises(Exception, match="no room"):
        edit.add_house_roof(pj, "r2", "hip", exclude_rooms=["nope"])


@pytest.mark.parametrize("shape", ["rect", "L", "T", "U", "jog", "L-rotated", "garage"])
@pytest.mark.parametrize("kind", ["hip", "gable", "shed", "flat"])
def test_house_roofs_build_clean(tmp_path, shape, kind):
    """Every wall survives the roof trim (a gable wall once vanished whole) and nothing rises
    through the roof (an attic ceiling once showed along a valley)."""
    import sys
    from pathlib import Path

    from torins_core import geometry
    from torins_core.edit import _z_on
    from torins_core.project import Project

    sys.path.insert(0, str(Path(__file__).parents[3] / "spec"))
    import roof_gallery

    d = Project(roof_gallery.make(tmp_path, shape, kind)).house().model_dump(mode="json")
    fs = [f for rf in d["roofs"] for f in roofs.faces(rf)]
    parts = geometry.build(d)
    walls = {p.id: p for p in parts if p.kind == "wall"}
    for w in d["levels"][0]["walls"]:
        assert w["id"] in walls and len(walls[w["id"]].triangles()), f"wall {w['id']} trimmed away"
    for p in parts:
        if p.kind in ("roof", "ground"):
            continue
        for q in p.triangles().reshape(-1, 3):
            zs = [z for f in fs if (z := _z_on(f, q[0], q[1])) is not None]
            assert not zs or q[2] <= max(zs) + 0.05, f"{p.kind} {p.id} above the roof at {q}"
