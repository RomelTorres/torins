"""Building from plan pixels, batch edits, the schema tool, the colour profile."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from torins_core.extract import EXTRACT_TOOLS
from torins_core.project import Project
from torins_core.tools import run_tool


def image_pdf(png, dest, dpi: int) -> None:
    """A one-page PDF holding the PNG losslessly, at dpi (one image px per 1/dpi inch)."""
    from fpdf import FPDF

    h, w = cv2.imread(str(png)).shape[:2]
    pdf = FPDF(unit="pt")
    pdf.add_page(format=(w * 72 / dpi, h * 72 / dpi))
    pdf.image(str(png), 0, 0, w * 72 / dpi, h * 72 / dpi)
    pdf.output(str(dest))


EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"
ORG = (200, 1000)  # page px of model (0, 0); 100 px per metre


def run(pj, name, ok=True, **args):
    r = run_tool(EXTRACT_TOOLS, pj, name, args)
    assert r.is_error != ok, r.text
    return r


@pytest.fixture
def pj(tmp_path):
    """An empty-walled house and a coloured 1:100 plan of a 10 x 6 m box: brown walls 30 cm,
    a 1.2 m blue window in the south wall at x 3..4.2 m, a 1 m door gap in the east wall."""
    m = json.loads(EX.read_text(encoding="utf-8"))
    for lv in m["levels"]:
        lv["walls"], lv["openings"], lv["rooms"], lv["furniture"] = [], [], [], []
    m["levels"] = m["levels"][:1]
    m["roofs"] = []
    p = Project.create(tmp_path / "T.house", m)
    img = np.full((1200, 1600, 3), (235, 245, 250), np.uint8)
    brown = (40, 72, 110)  # BGR of #6e4828
    P = lambda x, y: (int(ORG[0] + x * 100), int(ORG[1] - y * 100))  # noqa: E731
    for a, b in [((0, 0), (10, 0)), ((10, 0), (10, 6)), ((10, 6), (0, 6)), ((0, 6), (0, 0))]:
        cv2.line(img, P(*a), P(*b), brown, 30)
    cv2.rectangle(img, (500, 985), (620, 1015), (220, 160, 120), -1)  # glass, x 3..4.2 m
    cv2.rectangle(img, (1180, 700), (1220, 800), (235, 245, 250), -1)  # door gap, y 2..3 m
    png = tmp_path / "plan.png"
    cv2.imwrite(str(png), img)
    image_pdf(png, tmp_path / "plans.pdf", dpi=200)
    run(p, "add_sources", paths=[str(tmp_path / "plans.pdf")])
    run(p, "normalize_page", page="d0p1", deskew=False)
    run(p, "calibrate_scale", page="d0p1", p1=[200, 1100], p2=[1200, 1100], meters=10)
    run(p, "calibrate_scale", page="d0p1", p1=[100, 1000], p2=[100, 400], meters=6)
    run(p, "set_origin", page="d0p1", origin_px=list(ORG), level_id=m["levels"][0]["id"])
    return p


def test_build_from_plan_pixels(pj):
    r = run(
        pj,
        "build_from_plan",
        page="d0p1",
        thickness=0.3,
        walls=[
            ["s", [199, 1001], [1202, 999]],  # a pixel or two off, as read
            ["e", [1200, 1000], [1200, 400], 30],  # thickness in page px by mistake: 0.30 m
            {"id": "n", "start": [1200, 400], "end": [200, 401]},
            ["w", [203, 402], [200, 1000], 0.36],
        ],
        openings=[
            {"kind": "window", "edges": [[500, 1000], [620, 1000]]},
            {"kind": "door", "at": [1200, 750], "width": 1.0, "id": "d_e"},
        ],
    )
    lv = pj.load()["levels"][0]
    w = {x["id"]: x for x in lv["walls"]}
    assert w["s"]["start"][1] == w["s"]["end"][1]  # straightened
    assert w["s"]["start"] == w["w"]["end"], "corner closed"
    assert w["w"]["thickness"] == 0.36 and w["e"]["thickness"] == 0.3
    o = {x["id"]: x for x in lv["openings"]}
    win = next(x for x in lv["openings"] if x["type"] == "window")
    assert win["wall_id"] == "s" and win["width"] == pytest.approx(1.2, abs=0.02)
    assert win["offset"] == pytest.approx(3.6, abs=0.03) and win["sill_height"] == 0.9
    # the east wall runs south to north: 2.5 m up is 2.5 m from its start
    assert o["d_e"]["wall_id"] == "e" and o["d_e"]["offset"] == pytest.approx(2.5, abs=0.03)
    assert "Check with overlay_plan" in r.text and "Thickness of e read as page px" in r.text


def test_build_from_plan_says_what_is_wrong(pj):
    assert "no wall" in run(pj, "build_from_plan", ok=False, page="d0p1", openings=[{"kind": "door", "at": [700, 700], "width": 1}]).text
    run(pj, "build_from_plan", page="d0p1", walls=[["s", [200, 1000], [1200, 1000]]])
    assert "already used" in run(pj, "build_from_plan", ok=False, page="d0p1", walls=[["s", [200, 900], [1200, 900]]]).text
    assert "kind is one of" in run(pj, "add_openings", ok=False, level_id="L0", openings=[{"kind": "hatch", "at": [5, 0], "width": 1}]).text
    assert "does not fit" in run(pj, "add_openings", ok=False, level_id="L0", openings=[{"kind": "door", "at": [5, 0], "width": 12}]).text


def test_add_openings_and_batch_edits(pj):
    run(pj, "build_from_plan", page="d0p1", walls=[["s", [200, 1000], [1200, 1000]], ["e", [1200, 1000], [1200, 400]]])
    run(
        pj,
        "add_openings",
        level_id="L0",
        openings=[{"kind": "window", "at": [2, 0.05], "width": 1.0}, {"kind": "window", "at": [10, 4], "width": 1.0}],
    )
    r = run(pj, "update_elements", kind="windows", fields={"frame_material": "floor_oak"})
    assert r.text.startswith("updated 2")
    assert all(o["frame_material"] == "floor_oak" for o in pj.load()["levels"][0]["openings"])
    run(pj, "update_elements", ids=["s"], fields={"height": 3.0})
    assert pj.load()["levels"][0]["walls"][0]["height"] == 3.0


def test_add_furniture_list_is_all_or_nothing(pj):
    m = pj.load()
    m["levels"][0]["rooms"] = [{"id": "r1", "name": "Room", "polygon": [[0, 0], [10, 0], [10, 6], [0, 6]]}]
    pj.save(m, "room")
    item = {
        "room_id": "r1",
        "kind": "table",
        "description": "table",
        "size": [1.2, 0.8, 0.75],
        "material_id": "floor_oak",
        "position": [5, 3],
    }
    assert "2 pieces" in run(pj, "add_furniture_list", items=[item, {**item, "position": [2, 2]}]).text
    r = run(pj, "add_furniture_list", ok=False, items=[{**item, "position": [3, 3]}, {**item, "colour": "red"}])
    assert "nothing added" in r.text and "accepted" in r.text
    assert len(pj.load()["levels"][0]["furniture"]) == 2


def test_model_schema(pj):
    assert "Opening" in run(pj, "model_schema").text
    t = run(pj, "model_schema", part="window").text
    assert "offset" in t and "sill_height" in t and "required" in t
    assert "thickness" in run(pj, "model_schema", part="walls").text
    run(pj, "model_schema", ok=False, part="spaceship")


def test_colour_profile_finds_walls_and_glass(pj):
    t = run(pj, "profile", page="d0p1", p1=[150, 1000], p2=[1250, 1000], wall_color="#6e4828").text
    runs = t.split("\n")[1].split()
    kinds = [x for x in runs if x in ("W", "G", ".")]
    assert kinds[:4] == [".", "W", "G", "W"], t
    g = runs[runs.index("G") + 1]
    a, b = (float(v) for v in g.split(".."))
    assert a == pytest.approx(500, abs=4) and b == pytest.approx(620, abs=4)
    t = run(pj, "profile", page="d0p1", p1=[1200, 1050], p2=[1200, 350], wall_color="auto").text
    assert t.split("\n")[1].count("W ") == 2, t  # the door gap splits the east wall


def test_set_origin_names_a_level_that_is_not_there_yet(pj):
    assert "no such level yet" in run(pj, "set_origin", page="d0p1", origin_px=list(ORG), level_id="L7").text


def test_a_page_in_colour_uses_its_wall_colour_by_default(pj):
    # the fixture is in colour: no wall_color needed, and the answer says which colour it took
    t = run(pj, "detect_walls", page="d0p1").text
    assert "the page is in colour" in t.splitlines()[0], t[:300]
    kinds = [
        x for x in run(pj, "profile", page="d0p1", p1=[150, 1000], p2=[1250, 1000]).text.split("\n")[1].split() if x in ("W", "G", ".")
    ]
    assert kinds[:4] == [".", "W", "G", "W"]
    # "none" keeps the greyscale detector
    assert "the page is in colour" not in run(pj, "detect_walls", page="d0p1", wall_color="none").text.splitlines()[0]


def test_a_first_model_straight_from_detect_walls(pj):
    assert "detect_walls" in run(pj, "build_from_plan", ok=False, page="d0p1", walls="detected").text
    found = run(pj, "detect_walls", page="d0p1")
    assert "walls='detected'" in found.text
    r = run(pj, "build_from_plan", page="d0p1", walls="detected")
    walls = pj.load()["levels"][0]["walls"]
    assert len(walls) >= 4, r.text
    xs = sorted({round(c, 1) for w in walls for c in (w["start"][0], w["end"][0])})
    ys = sorted({round(c, 1) for w in walls for c in (w["start"][1], w["end"][1])})
    # the box's walls, their ends carried to the centre lines they meet: corners at 0 / 10 and 0 / 6 m
    assert xs[0] == pytest.approx(0, abs=0.1) and xs[-1] == pytest.approx(10, abs=0.1)
    assert ys[0] == pytest.approx(0, abs=0.1) and ys[-1] == pytest.approx(6, abs=0.1)
    assert all(w["thickness"] == pytest.approx(0.3, abs=0.06) for w in walls)
    assert all(w["id"].startswith("w") for w in walls)


def test_lists_sent_as_text_are_read(pj):
    run(pj, "build_from_plan", page="d0p1", walls='[["s", [200, 1000], [1200, 1000]]]')
    assert pj.load()["levels"][0]["walls"][0]["id"] == "s"


def test_the_first_plan_takes_over_the_empty_starting_level(tmp_path):
    m = {"name": "N", "levels": [{"id": "L0", "name": "Ground floor"}], "schema_version": 2}  # a new house
    from torins_core.plan_build import _level

    lv = _level(m, "EG", create=True)
    assert [x["id"] for x in m["levels"]] == ["EG"] and lv["name"] == "Ground floor"
    lv["walls"] = [{"id": "w1", "start": [0, 0], "end": [4, 0]}]
    _level(m, "OG", create=True)
    assert [x["id"] for x in m["levels"]] == ["EG", "OG"]


def test_openings_straight_from_detect_walls_gaps(pj):
    found = run(pj, "detect_walls", page="d0p1")
    assert "openings='detected'" in found.text
    r = run(pj, "build_from_plan", page="d0p1", walls="detected", openings="detected")
    lv = pj.load()["levels"][0]
    walls = {w["id"]: w for w in lv["walls"]}
    ops = sorted(lv["openings"], key=lambda o: o["type"])
    assert [o["type"] for o in ops] == ["door", "window"], r.text
    door, win = ops
    # the glazed gap in the south wall is a window, the empty one in the east wall a door
    assert win["width"] == pytest.approx(1.2, abs=0.1) and door["width"] == pytest.approx(1.0, abs=0.1)
    south = walls[win["wall_id"]]
    assert {round(south["start"][1], 1), round(south["end"][1], 1)} == {0.0}
    assert abs(south["end"][0] - south["start"][0]) == pytest.approx(10, abs=0.1)  # one wall through the window
    mid = south["start"][0] + win["offset"] * (1 if south["end"][0] > south["start"][0] else -1)
    assert mid == pytest.approx(3.6, abs=0.1)
    assert walls[door["wall_id"]]["start"][0] == pytest.approx(10, abs=0.1)
    assert len(walls) == 4


def test_gap_numbers_on_walls_built_by_hand(pj):
    run(pj, "detect_walls", page="d0p1")
    hand = [["s", [200, 1000], [1200, 1000], 0.3], ["e", [1200, 1000], [1200, 400], 0.3]]
    r = run(pj, "build_from_plan", page="d0p1", walls=hand, openings="detected")
    ops = pj.load()["levels"][0]["openings"]
    assert {(o["wall_id"], o["type"]) for o in ops} == {("s", "window"), ("e", "door")}, r.text
    assert "openings:" in run(pj, "build_from_plan", ok=False, page="d0p1", openings="bad").text
    assert "no gap" in run(pj, "build_from_plan", ok=False, page="d0p1", openings=[99]).text


def test_add_rooms_names_the_spaces_the_walls_enclose(pj):
    # the box plus an inside wall at x = 4 m: two spaces. Detector rows ("h"/"v" first) and p1/p2 are taken as walls
    r = run(
        pj,
        "build_from_plan",
        page="d0p1",
        thickness=0.3,
        walls=[
            ["h", [200, 1000], [1200, 1000], 30],
            {"p1": [1200, 1000], "p2": [1200, 400]},
            ["h", [1200, 400], [200, 400]],
            ["v", [200, 400], [200, 1000]],
            {"id": "mid", "start": [600, 400], "end": [600, 1000], "thickness": 0.12},
        ],
    )
    assert "NEXT: add_rooms" in r.text
    r = run(pj, "add_rooms", page="d0p1", rooms=[{"name": "Kitchen", "at": [400, 700]}, {"name": "Nowhere", "at": [100, 100]}])
    rooms = pj.load()["levels"][0]["rooms"]
    assert sorted(x["name"] for x in rooms) == ["Kitchen", "Room 1"]
    kitchen = next(x for x in rooms if x["name"] == "Kitchen")
    assert _area(kitchen["polygon"]) == pytest.approx((4 - 0.15 - 0.06) * (6 - 0.3), abs=0.05)
    assert "skipped 'Nowhere'" in r.text and "1 unnamed" in r.text
    r = run(pj, "add_rooms", page="d0p1", rooms=[{"name": "Wohnküche", "at": [7.0, 3.0]}])  # metres with a page; an umlaut
    assert "renamed 'Room 1' -> 'Wohnküche'" in r.text
    r = run(pj, "add_rooms", page="d0p1", rooms=[{"name": "Living room", "at": [900, 700]}])  # names the rest
    assert "renamed 'Wohnküche' -> 'Living room'" in r.text
    assert sorted(x["name"] for x in pj.load()["levels"][0]["rooms"]) == ["Kitchen", "Living room"]


def test_an_opening_given_across_the_wall_is_explained(pj):
    run(pj, "build_from_plan", page="d0p1", walls=[["s", [200, 1000], [1200, 1000]]])
    r = run(pj, "build_from_plan", page="d0p1", ok=False, openings=[{"kind": "door", "start": [700, 985], "end": [700, 1015]}])
    assert "run across wall s" in r.text
    run(pj, "build_from_plan", page="d0p1", openings=[{"kind": "door", "start": [650, 1000], "end": [740, 1000]}])
    assert pj.load()["levels"][0]["openings"][0]["width"] == pytest.approx(0.9, abs=0.02)


def _area(poly):
    return abs(sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly)))) / 2


def test_room_ids_are_ascii():
    from torins_core.plan_build import _ascii_id

    assert (
        _ascii_id("Küche") == "kueche"
        and _ascii_id("Baño") == "bano"
        and _ascii_id("WC / Dusche") == "wc_dusche"
        and _ascii_id("★") == "room"
    )
