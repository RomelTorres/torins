import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pypdfium2
import pytest

from torins_core import drawings as D
from torins_core.drawings import DRAWING_TOOLS
from torins_core.project import Project
from torins_core.tools import run_tool

EX = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"
NS = "{http://www.w3.org/2000/svg}"


@pytest.fixture
def pj(tmp_path):
    return Project.create(tmp_path / "T.house", json.loads(EX.read_text(encoding="utf-8")))


def run(pj, name, **args):
    r = run_tool(DRAWING_TOOLS, pj, name, args)
    assert not r.is_error, r.text
    return r


def test_default_plan_per_level_with_every_element(pj):
    model = pj.house().model_dump(mode="json")
    defs = D.definitions(pj)
    assert [d["facing"] for d in defs if d["type"] == "elevation"] == list("SENW")
    defs = [d for d in defs if d["type"] == "plan"]
    assert [d["level"] for d in defs] == [lv["id"] for lv in sorted(model["levels"], key=lambda x: x["elevation"]) if lv.get("walls")]
    lv = model["levels"][0]
    t = time.perf_counter()
    svg, info = D.render_id(pj, defs[0]["id"])
    assert time.perf_counter() - t < 0.3  # inside the rebuild budget
    root = ET.fromstring(svg)
    ids = {e.get("data-id") for e in root.iter() if e.get("data-id")}
    assert {w["id"] for w in lv["walls"]} <= ids
    assert {o["id"] for o in lv.get("openings", [])} <= ids
    assert {r["id"] for r in lv.get("rooms", [])} <= ids
    # room labels state the net area: the polygon less the walls on it
    walls = D.wall_section(lv)
    for r in lv["rooms"]:
        label = next(e for e in root.iter(f"{NS}text") if e.get("data-id") == r["id"])
        net = D.net_area(r, walls)
        assert float(label.get("data-gross")) == pytest.approx(D._area(r["polygon"]), abs=0.005)
        assert 0 < net < D._area(r["polygon"]) and float(label.get("data-area")) == pytest.approx(net, abs=0.005)
        assert f"{net:.2f}".replace(".", ",") in "".join(label.itertext())
    # walls are cut: a filled path, at the scale the info says
    assert info["scale"] in D.SCALES and info["mm_per_m"] == 1000 / info["scale"]
    assert any(e.get("class") == "cut" for e in root.iter(f"{NS}path"))


def test_net_area_is_inside_the_walls():
    # a 4 x 3 m room to the centres of 0.2 m walls: 3.8 x 2.8 m inside
    lv = {
        "elevation": 0.0,
        "wall_height": 2.5,
        "walls": [
            {"id": f"w{i}", "start": a, "end": b, "thickness": 0.2}
            for i, (a, b) in enumerate([([0, 0], [4, 0]), ([4, 0], [4, 3]), ([4, 3], [0, 3]), ([0, 3], [0, 0])])
        ],
    }
    room = {"id": "r", "polygon": [[0, 0], [4, 0], [4, 3], [0, 3]]}
    assert D.net_area(room, D.wall_section(lv)) == pytest.approx(3.8 * 2.8, abs=1e-6)
    room["polygon"].reverse()  # drawn clockwise: the same area
    assert D.net_area(room, D.wall_section(lv)) == pytest.approx(3.8 * 2.8, abs=1e-6)


def test_paper_mapping_and_label_point():
    sq = [[0, 0], [4, 0], [4, 3], [0, 3]]
    assert D.label_point(sq) == pytest.approx((2, 1.5))
    ell = [[0, 0], [6, 0], [6, 1], [1, 1], [1, 6], [0, 6]]  # an L: the centroid is outside
    p = D.label_point(ell)
    assert D._inside(p, ell)
    sh = D.Sheet("A3", 100, (0, 0), (0, 0, 420, 297))
    assert sh.to_model(*sh.P(1.5, -2.0)) == pytest.approx((1.5, -2.0))


def test_view_add_keep_and_export(pj, tmp_path):
    assert "plan-" in run(pj, "list_drawings").text
    lv = pj.load()["levels"][0]["id"]
    run(pj, "add_drawing", level_id=lv, title="Ground floor", scale="50", paper="A3")
    did = f"plan-{lv}"
    assert D.find(pj, did)["scale"] == 50 and "Ground floor" in D.render_id(pj, did)[0]
    assert run(pj, "view_drawing", drawing_id=did, max_size=800).images
    # keep a copy; it stays as it was when the model changes
    kept = D.keep(pj, did, "before")
    before = D.saved_svg(pj, kept["id"])
    m = pj.load()
    m["levels"][0]["rooms"][0]["name"] = "Renamed room"
    pj.save(m, "rename")
    assert "Renamed room" in D.svg_of(pj, did) and D.saved_svg(pj, kept["id"]) == before
    assert "before" in run(pj, "list_drawings").text
    # the definitions and the kept copy are in the history
    assert any("Keep a copy" in c["message"] for c in pj.log(10))
    # export: one PDF with a page per sheet, or SVG files
    out = D.export(pj, [did, kept["id"]], tmp_path, "pdf")
    assert len(pypdfium2.PdfDocument(out[0])) == 2
    svgs = D.export(pj, [did], tmp_path / "svg", "svg")
    assert re.search(r"Scale 1:50", svgs[0].read_text(encoding="utf-8"))


def test_errors(pj):
    r = run_tool(DRAWING_TOOLS, pj, "view_drawing", {"drawing_id": "plan-nope"})
    assert r.is_error and "list_drawings" in r.text
    r = run_tool(DRAWING_TOOLS, pj, "add_drawing", {"level_id": pj.load()["levels"][0]["id"], "scale": "75"})
    assert r.is_error


def test_elevations_hide_what_is_behind_and_below(pj):
    model = pj.house().model_dump(mode="json")
    t = time.perf_counter()
    svg, info = D.render_id(pj, "elev-S")
    assert time.perf_counter() - t < 1.0
    root = ET.fromstring(svg)
    ids = {e.get("data-id") for e in root.iter() if e.get("data-id")}
    lv = model["levels"][0]
    south = [
        w
        for w in lv["walls"]
        if abs(w["start"][1] - w["end"][1]) < 1e-6 and w["start"][1] == min(p[1] for x in lv["walls"] for p in (x["start"], x["end"]))
    ]
    assert south and {w["id"] for w in south} <= ids
    # the openings in the south walls are seen; nothing reaches below the ground line
    assert {o["id"] for o in lv.get("openings", []) if o["wall_id"] in {w["id"] for w in south}} <= ids
    ground_y = info["origin_mm"][1] - (model.get("ground_elevation") or 0) * info["mm_per_m"]
    ys = [
        float(y)
        for e in root.iter(f"{NS}path")
        if "face" in (e.get("class") or "")
        for _x, y in re.findall(r"[ML]([-\d.]+),([-\d.]+)", e.get("d"))
    ]
    assert ys and max(ys) <= ground_y + 0.01


def test_unsure_elements_are_marked(pj):
    m = pj.load()
    w = m["levels"][0]["walls"][0]
    w["source"] = {"kind": "assumed", "note": "not on the plan"}
    pj.save(m, "assume a wall")
    svg, _ = D.render_id(pj, D.definitions(pj)[0]["id"])
    assert "Assumed or unsure (1)" in svg
    el = next(e for e in ET.fromstring(svg).iter() if e.get("data-id") == w["id"])
    assert "unsure" in el.get("class")


def test_add_elevation(pj):
    run(pj, "add_drawing", facing="w", scale="100", title="Street side")
    assert D.find(pj, "elev-W")["scale"] == 100 and "Street side" in D.svg_of(pj, "elev-W")
    assert run_tool(DRAWING_TOOLS, pj, "add_drawing", {"facing": "X"}).is_error
    assert run_tool(DRAWING_TOOLS, pj, "add_drawing", {}).is_error


def test_section_cuts_the_walls_and_shows_what_is_behind(pj):
    d = D.find(pj, "sect-A")
    svg, info = D.render_id(pj, "sect-A")
    root = ET.fromstring(svg)
    cut = {e.get("data-id") for e in root.iter(f"{NS}path") if "cut" in (e.get("class") or "").split()}
    model = pj.house().model_dump(mode="json")
    lv = model["levels"][0]
    axis = 0 if d["look"] in "EW" else 1
    crossing = {w["id"] for w in lv["walls"] if min(w["start"][axis], w["end"][axis]) < d["at"] < max(w["start"][axis], w["end"][axis])}
    assert crossing and crossing <= cut
    # the cut line is on the plans
    assert 'data-kind="section"' in D.render_id(pj, D.definitions(pj)[0]["id"])[0]


def test_add_section(pj):
    assert not run_tool(DRAWING_TOOLS, pj, "add_drawing", {"look": "n", "at": 2.0, "name": "B"}).is_error
    assert D.find(pj, "sect-B")["look"] == "N" and "Section B–B" in D.svg_of(pj, "sect-B")
    assert "section at y = 2.0 m" in run(pj, "list_drawings").text
    assert run_tool(DRAWING_TOOLS, pj, "add_drawing", {"look": "W", "facing": "S"}).is_error


def test_pdf_takes_text_outside_latin1():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" viewBox="0 0 100 50"><text x="5" y="20" font-size="5">Section A–A · Kinder’s room 12 m² …</text></svg>'
    assert D.to_pdf([svg]).startswith(b"%PDF")
