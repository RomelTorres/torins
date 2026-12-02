"""Geometry builder (manifold3d) and GLB writer."""

import json
import time
from pathlib import Path

import numpy as np
import pytest

from torins_core import geometry, glb
from torins_core.cli import build_glb
from torins_core.schema import load

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples" / "simple_house.json"


@pytest.fixture(scope="module")
def house():
    return load(str(EXAMPLE)).model_dump(mode="json")


@pytest.fixture(scope="module")
def parts(house):
    return {p.name: p for p in geometry.build(house)}


def test_every_element_becomes_a_part(house, parts):
    lv = house["levels"][0]
    for w in lv["walls"]:
        assert f"wall:{w['id']}" in parts
    for r in lv["rooms"]:
        assert f"floor:{r['id']}" in parts
    for f in lv["furniture"]:
        assert f"furniture:{f['id']}" in parts
    for o in lv["openings"]:
        assert f"{o['type']}:{o['id']}" in parts
    assert "ground" in parts and any(n.startswith("roof:") for n in parts)


def test_wall_faces_get_their_finishes(house, parts):
    w = next(w for w in house["levels"][0]["walls"] if w["finish"]["left"] != w["finish"]["right"])
    p = parts[f"wall:{w['id']}"]
    left, right = p.triangles(w["finish"]["left"]), p.triangles(w["finish"]["right"])
    assert len(left) and len(right)
    nl, _ = geometry.tri_frames(left)
    d = np.subtract(w["end"], w["start"]) / np.linalg.norm(np.subtract(w["end"], w["start"]))
    assert np.allclose(nl[:, :2] @ [-d[1], d[0]], 1, atol=1e-6)  # left finish faces the left side


def test_openings_cut_holes(house, parts):
    lv = house["levels"][0]
    o = next(o for o in lv["openings"] if o["type"] == "window")
    w = next(w for w in lv["walls"] if w["id"] == o["wall_id"])
    s, e = np.array(w["start"]), np.array(w["end"])
    d = (e - s) / np.linalg.norm(e - s)
    c = s + d * o["offset"]  # centre of the window, at sill + height / 2
    z = lv["elevation"] + o["sill_height"] + o["height"] / 2
    tris = parts[f"wall:{w['id']}"].triangles()
    # no wall face crosses the window centre line through the wall
    nrm, cen = geometry.tri_frames(tris)
    hit = (np.abs((cen[:, :2] - c) @ d) < o["width"] / 2 - 0.05) & (np.abs(cen[:, 2] - z) < o["height"] / 2 - 0.05)
    assert not hit.any()


def test_gable_walls_are_trimmed_to_the_roof(parts):
    top = parts["wall:w4"].triangles()[:, :, 2].max()
    assert 5.0 < top < 5.8  # was 6.0 before trimming


def test_glb_round_trip(house, parts, tmp_path):
    path = glb.write(list(parts.values()), house["materials"], tmp_path / "h.glb", house["name"])
    doc = glb.read_glb_json(path.read_bytes())
    names = {n["name"] for n in doc["nodes"]}
    assert "wall:w4" in names and "ground" in names
    wall = next(n for n in doc["nodes"] if n["name"] == "wall:w4")
    assert wall["extras"]["hg_kind"] == "wall" and wall["extras"]["hg_id"] == "w4"
    assert all(m["name"].startswith("hg:") for m in doc["materials"])
    glass = next(m for m in doc["materials"] if m["name"] == "hg:glass")
    assert glass["alphaMode"] == "BLEND"
    # y-up: the roof is high in glTF y
    roof = next(n for n in doc["nodes"] if n["name"].startswith("roof:"))
    acc = doc["accessors"][doc["meshes"][roof["mesh"]]["primitives"][0]["attributes"]["POSITION"]]
    assert acc["max"][1] > 4


def test_build_is_fast(tmp_path):
    build_glb(EXAMPLE, tmp_path / "warm.glb")
    t0 = time.perf_counter()
    _, t = build_glb(EXAMPLE, tmp_path / "h.glb")
    assert time.perf_counter() - t0 < 1.0, t


def test_private_reference_house_builds(tmp_path):
    ref = ROOT / "private" / "reference" / "house.json"
    if not ref.exists():
        pytest.skip("no private reference house")
    _, t = build_glb(ref, tmp_path / "ref.glb")
    assert t["parts"] > 100 and t["total"] < 1000, t
    json.dumps(t)


def test_an_unset_door_opens_into_the_room_and_a_wide_one_is_shut():
    from torins_core.geometry import door_swing

    lv = {"rooms": [{"polygon": [[0, 0], [4, 0], [4, 3], [0, 3]]}]}
    south_west_to_east = {"start": [0, 0], "end": [4, 0], "thickness": 0.3}  # left of it is +y: the room
    east_to_west = {"start": [4, 0], "end": [0, 0], "thickness": 0.3}  # left of it is outside
    door = {"type": "door", "offset": 2, "width": 1.0, "height": 2}
    assert door_swing(door, south_west_to_east, lv) == ("left", 90.0)
    assert door_swing(door, east_to_west, lv) == ("right", 90.0)
    assert door_swing({**door, "swing": "left"}, east_to_west, lv) == ("left", 90.0)  # set: kept
    assert door_swing({**door, "width": 2.5}, east_to_west, lv)[1] == 0.0
    assert door_swing({**door, "width": 2.5, "open_angle_deg": 45}, east_to_west, lv)[1] == 45.0


def test_unfinished_wall_faces_are_render_outside_and_paint_inside():
    from torins_core.geometry import default_face

    lv = {"rooms": [{"polygon": [[0, 0], [4, 0], [4, 3], [0, 3]]}]}
    w = {"start": [0, 0], "end": [4, 0], "thickness": 0.3}  # south wall, running east: left is north (the room)
    assert default_face(w, lv, 1) == "paint_white"
    assert default_face(w, lv, -1) == "plaster_exterior"
    assert default_face(w, {"rooms": []}, -1) == "paint_white"  # no rooms: as before


def test_an_unset_wall_finish_stays_unset_through_the_schema():
    from torins_core.schema import Wall

    w = Wall.model_validate({"id": "w", "start": [0, 0], "end": [4, 0], "thickness": 0.3}).model_dump(mode="json")
    assert w["finish"] == {"left": None, "right": None}
