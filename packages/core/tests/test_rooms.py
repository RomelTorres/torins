"""Rooms fit their walls; floors and ceilings reach the walls (no ground or sky showing at the edges)."""

from torins_core import rooms


def _area(poly) -> float:
    return abs(rooms._signed(poly))


def _box(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


# an 8 x 6 m house (30 cm outer walls) split by a 15 cm wall at x=4
WALLS = [
    {"id": "n", "start": [0, 6], "end": [8, 6], "thickness": 0.3},
    {"id": "s", "start": [0, 0], "end": [8, 0], "thickness": 0.3},
    {"id": "w", "start": [0, 0], "end": [0, 6], "thickness": 0.3},
    {"id": "e", "start": [8, 0], "end": [8, 6], "thickness": 0.3},
    {"id": "m", "start": [4, 0], "end": [4, 6], "thickness": 0.15},
]
SPACE = (4 - 0.15 - 0.075) * (6 - 0.3)  # 3.775 x 5.7


def test_spaces_are_what_the_walls_enclose():
    sp = rooms.spaces(WALLS)
    assert len(sp) == 2 and all(abs(_area(p) - SPACE) < 0.01 for p in sp)


def test_small_gaps_between_wall_ends_still_close_a_space():
    walls = [dict(w) for w in WALLS]
    walls[0] = {**walls[0], "start": [0.2, 6]}  # a 5 cm gap at the north-west corner
    assert len(rooms.spaces(walls)) == 2


def test_a_room_drawn_short_becomes_its_space():
    lv = {"walls": WALLS, "rooms": [{"id": "a", "polygon": _box(0.5, 0.5, 3.5, 5.5)}, {"id": "b", "polygon": _box(4.5, 0.5, 7, 2)}]}
    f = rooms.fit(lv)
    assert f["a"]["how"] == f["b"]["how"] == "space"
    assert abs(_area(f["b"]["polygon"]) - SPACE) < 0.01  # drawn 3.75 m², the space is 21.5


def test_rooms_sharing_an_open_space_fill_it_between_them():
    walls = [w for w in WALLS if w["id"] != "m"]  # one open space
    lv = {"walls": walls, "rooms": [{"id": "liv", "polygon": _box(0.5, 0.5, 4.5, 5.5)}, {"id": "din", "polygon": _box(5, 1, 7.5, 5)}]}
    f = rooms.fit(lv)
    total = (8 - 0.3) * (6 - 0.3)
    a, b = _area(f["liv"]["polygon"]), _area(f["din"]["polygon"])
    assert f["liv"]["how"] == "clipped" and abs(a + b - total) < 0.05  # no gap
    assert a > b  # each keeps its own side


def test_a_terrace_outside_the_walls_stays_as_drawn():
    terrace = _box(8.3, 0, 12, 6)
    lv = {"walls": WALLS, "rooms": [{"id": "t", "polygon": terrace, "outdoor": True}, {"id": "x", "polygon": _box(9, 1, 11, 5)}]}
    f = rooms.fit(lv)
    assert f["t"] == {"polygon": terrace, "how": "kept", "space": None} and f["x"]["how"] == "kept"


def test_floors_reach_under_the_walls_without_overlapping():
    lv = {"walls": WALLS, "rooms": [{"id": "a", "polygon": _box(0.5, 0.5, 3.5, 5.5)}, {"id": "b", "polygon": _box(4.5, 0.5, 7, 2)}]}
    sl = rooms.slabs(lv)
    a, b = sum(_area(p) for p in sl["a"]), sum(_area(p) for p in sl["b"])
    footprint = 8.3 * 6.3
    assert abs(a + b - footprint) < 0.05  # the whole house, walls included, once
    assert a > SPACE + 1 and b > SPACE + 1  # each reaches under its walls


def test_write_model_fits_rooms_and_says_so(tmp_path):
    import json

    from torins_core.extract import write_model
    from torins_core.project import Project

    pj = Project.create(tmp_path / "H.house")
    m = pj.load()
    m["levels"][0]["walls"] = WALLS
    m["levels"][0]["rooms"] = [{"id": "a", "name": "Kind", "polygon": _box(0.5, 0.5, 2, 2)}]
    res = write_model(pj, json.loads(json.dumps(m)))
    assert "fitted" in res.text and "Kind" in res.text
    assert abs(_area(pj.load()["levels"][0]["rooms"][0]["polygon"]) - SPACE) < 0.01


def test_concave_floors_are_whole():
    """A floor outline whose left turn comes after its right turns (a notch) must not be taken for
    convex: a fan of triangles then covers the wrong area and the ground shows through."""
    import numpy as np

    from torins_core import geometry as g

    for poly in (
        [[4.71, 4.035], [4.66, 4.035], [4.66, 5.565], [4.71, 5.565], [4.71, 5.615], [1.885, 5.615], [1.885, 3.985], [4.71, 3.985]],
        [[0, 0], [4, 0], [4, 1], [1, 1], [1, 3], [0, 3]],
    ):
        s = g.prism(poly, -0.02, 0).soup()
        nrm, cen = g.tri_frames(s)
        top = s[(nrm[:, 2] > 0.9) & (np.abs(cen[:, 2]) < 1e-3)]
        area = sum(0.5 * np.linalg.norm(np.cross(t[1] - t[0], t[2] - t[0])) for t in top)
        assert abs(area - g.signed_area(poly)) < 1e-6


def test_write_model_doubts_a_scale_with_giant_doors(tmp_path):
    import json

    from torins_core.extract import write_model
    from torins_core.project import Project

    pj = Project.create(tmp_path / "H.house")
    m = pj.load()
    m["levels"][0]["walls"] = WALLS
    m["levels"][0]["openings"] = [
        {"id": f"d{i}", "wall_id": w, "type": "door", "offset": 2.0, "width": 1.8, "height": 2.0} for i, w in enumerate(("n", "s", "m"))
    ]
    res = write_model(pj, json.loads(json.dumps(m)))
    assert "SCALE?" in res.text and "1.80 m" in res.text


def test_coloured_plan_walls_by_colour():
    import numpy as np

    from torins_core.extract import _wall_colour

    img = np.full((100, 100, 3), 235, np.uint8)
    img[10:20, :] = (72, 88, 104)  # brown walls (BGR)
    img[40:45, 30:40] = (20, 20, 20)  # a small dark sofa
    assert _wall_colour(img) == "#685848"


def test_an_image_named_floor_plan_is_a_plan():
    from torins_core.extract import PLAN_NAME

    assert all(PLAN_NAME.search(n) for n in ("floorplan", "Floor_Plan_EG", "Grundriss EG", "plan"))
    assert not any(PLAN_NAME.search(n) for n in ("front", "livingroom", "planting", "airplane"))


def test_two_disagreeing_scale_calibrations_do_not_give_nan(tmp_path):
    """Two calibrations on one axis 6 % apart: both are >2 % from their median, none 'agree'."""
    import math

    import cv2
    import numpy as np

    from torins_core.extract import add_sources, calibrate_scale
    from torins_core.project import Project

    pj = Project.create(tmp_path / "H.house")
    img = np.full((400, 600), 255, np.uint8)
    cv2.rectangle(img, (50, 50), (550, 350), 0, 6)
    f = tmp_path / "grundriss.png"
    cv2.imwrite(str(f), img)
    add_sources(pj, [str(f)])
    page = "d0p1"
    calibrate_scale(pj, page, [50, 50], [550, 50], 5.0)
    res = calibrate_scale(pj, page, [50, 60], [550, 60], 5.3)
    assert "nan" not in res.text.lower() and "OUTLIER" in res.text
    from torins_core.extract import Sources

    assert not math.isnan(Sources(pj).page(page)["px_per_m_x"])


def test_a_terrace_drawn_short_of_the_wall_still_reaches_it():
    """Drawn from x=8.25 (10 cm short of the east wall's outer face at 8.15): no grass strip."""
    lv = {
        "walls": WALLS,
        "rooms": [{"id": "a", "polygon": _box(0.2, 0.2, 3.8, 5.8)}, {"id": "t", "polygon": _box(8.25, 0, 12, 6), "outdoor": True}],
    }
    sl = rooms.slabs(lv)
    t = rooms._union([rooms._cs(p) for p in sl["t"]])
    strip = rooms._cs(_box(8.15, 0.5, 8.25, 5.5))  # the gap between the wall face and the terrace
    assert (strip - t).area() < 1e-4
    # it does not reach into the house, and it stays put on the open sides
    assert (t ^ rooms._cs(_box(0.15, 0.15, 7.85, 5.85))).area() < 1e-6  # (under the walls is fine)
    xs = [q[0] for p in sl["t"] for q in p]
    assert max(xs) == 12
