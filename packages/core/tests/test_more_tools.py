"""add_wall, add_pillar, set_notes, set_ground, add_skylight, add_entrance_steps; argument errors."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "spec"))
import roof_gallery  # noqa: E402

from torins_core import edit, geometry  # noqa: E402
from torins_core.project import Project  # noqa: E402


@pytest.fixture
def pj(tmp_path):
    return Project(roof_gallery.make(tmp_path, "rect", "hip"))


def _parts(pj):
    return geometry.build(pj.house().model_dump(mode="json"))


def test_wall_and_pillar(pj):
    edit.add_wall(pj, "L0", [11, 2], [15, 2], thickness=0.24, height=1.2, material_id="brick_red")
    edit.add_pillar(pj, "L0", [13, 6], size=0.36)
    m = pj.load()
    w = m["levels"][0]["walls"]
    assert w[-1]["height"] == 1.2 and w[-1]["finish"]["left"] == "brick_red"
    pil = next(p for p in m["panels"] if p["id"] == "pillar")
    top = pil["points"][0][2]
    assert 2.4 < top < 3.2  # up to the roof's underside over the garden, not through it
    assert pil["material"] == pil["edge_material"] == "brick_red"
    edit.add_pillar(pj, "L0", [13, 7])
    assert any(p["id"] == "pillar_2" for p in pj.load()["panels"])
    assert sum(p.kind == "wall" for p in _parts(pj)) == len(w)
    with pytest.raises(Exception, match="no level"):
        edit.add_wall(pj, "L9", [0, 0], [1, 0])


def test_notes_and_ground(pj):
    edit.set_notes(pj, ["scale assumed from a door"])
    edit.set_notes(pj, ["pitch from ph6"], mode="append")
    m = pj.load()
    assert m["meta"]["notes"] == ["scale assumed from a door", "pitch from ph6"]
    edit.set_ground(pj, -0.45)
    assert pj.load()["ground_elevation"] == -0.45


def test_steps_at_the_door(pj):
    with pytest.raises(Exception, match="no steps needed"):
        edit.add_entrance_steps(pj, "d0")
    edit.set_ground(pj, -0.5)
    res = edit.add_entrance_steps(pj, "d0")
    assert "3 steps" in res.text
    m = pj.load()
    steps = [p for p in m["panels"] if p["id"].startswith("steps")]
    assert len(steps) == 3
    tops = sorted({p["points"][0][2] for p in steps})
    assert tops[-1] == pytest.approx(0.0, abs=1e-3) and tops[0] == pytest.approx(-0.5 + 0.5 / 3, abs=1e-3)

    # outside the house (the rectangle 0..11 x 0..8), touching it
    def outside(q):
        return q[0] <= 0.01 or q[0] >= 10.99 or q[1] <= 0.01 or q[1] >= 7.99

    assert all(outside(q) for p in steps for q in p["points"])
    assert any(p.kind == "panel" for p in _parts(pj))


def test_skylight(pj):
    edit.add_skylight(pj, "roof", [5.5, 2.5])
    m = pj.load()
    rf = m["roofs"][0]
    assert len(rf["skylights"]) == 1
    glass = [tri for p in _parts(pj) if p.kind == "roof" for tri in p.groups.get("glass", [])]
    zs = np.concatenate(glass)[:, :, 2]
    assert zs.max() - zs.min() > 0.3  # it lies in the sloping face
    # a steeper roof: the glass goes with it
    edit.update_element(pj, "roof", {"pitch_deg": 45})
    glass2 = [tri for p in _parts(pj) if p.kind == "roof" for tri in p.groups.get("glass", [])]
    assert np.concatenate(glass2)[:, :, 2].max() > zs.max() + 0.1
    with pytest.raises(Exception, match="not under roof"):
        edit.add_skylight(pj, "roof", [50, 50])


def test_bad_arguments_list_the_accepted_ones(pj):
    res = edit.run_edit_tool(
        pj, "add_roof", {"roof_id": "r", "kind": "hip", "outline": [[0, 0], [1, 0], [1, 1], [0, 1]], "eave_z": 3, "holes": []}
    )
    assert res.is_error and "accepted" in res.text and "pitch_deg" in res.text
    res = edit.run_edit_tool(pj, "add_house_roof", {"kind": "hip", "pitch": 30})
    assert "did you mean pitch_deg" in res.text


def _gable(tmp_path):
    return Project(roof_gallery.make(tmp_path, "rect", "gable"))


@pytest.mark.parametrize("kind", ["shed", "gable"])
def test_dormer(tmp_path, kind):
    pj = _gable(tmp_path)
    res = edit.add_dormer(pj, "roof", "L0", [[3, 0], [6, 0]], front_height=4.0, kind=kind, windows=2)
    assert "dormer_front" in res.text
    m = pj.load()
    main = next(r for r in m["roofs"] if r["id"] == "roof")
    assert len(main["holes"]) == 1
    assert any(r["id"] == "dormer" and r["kind"] == kind and r["dormer"]["on"] == "roof" for r in m["roofs"])
    lv = m["levels"][0]
    cheeks = [w for w in lv["walls"] if "cheek" in w["id"]]
    assert len(cheeks) == 2 and all("roof_tile" in w["finish"].values() for w in cheeks)
    wins = [o for o in lv["openings"] if o["wall_id"] == "dormer_front"]
    assert len(wins) == 2
    roof_at_front = max(z for f in roofs_faces(main) if (z := edit._z_on(f, 4.5, 0.05)) is not None)
    assert all(o["sill_height"] > roof_at_front for o in wins)  # above the main roof, seen from outside
    _parts(pj)
    with pytest.raises(Exception, match="front_height"):
        edit.add_dormer(pj, "roof", "L0", [[7, 0], [9, 0]], front_height=1.5)


def roofs_faces(rf):
    from torins_core import roofs

    return roofs.faces(rf)


def test_facade_and_gable_walls(tmp_path):
    pj = _gable(tmp_path)
    m = pj.load()
    m["roofs"] = []
    for w in m["levels"][0]["walls"]:
        w.pop("height", None)
    pj.save(m, "no roof")
    res = edit.add_roof(pj, "r", "gable", [[-0.5, -0.5], [11.5, -0.5], [11.5, 8.5], [-0.5, 8.5]], eave_z=2.9, pitch_deg=40)
    assert "walls raised" in res.text  # the two gable ends rise to the roof
    walls = [p for p in _parts(pj) if p.kind == "wall"]
    assert all("brick_red" not in p.groups for p in walls)
    edit.set_facade(pj, "brick_red")
    walls = [p for p in _parts(pj) if p.kind == "wall"]
    assert pj.load()["facade"] == "brick_red"
    assert all("brick_red" in p.groups and "plaster_exterior" not in p.groups for p in walls)  # gable ends too


def test_poor_camera_fits_are_flagged():
    from torins_core.extract import fit_warnings

    ph = {"size": [1600, 1200], "type": "aerial"}
    assert fit_warnings(ph, {"rms_px": 5.0, "position": [0, -20, 12]}) == []
    assert "POOR FIT" in fit_warnings(ph, {"rms_px": 26.7, "position": [0, -20, 12]})[0]
    assert "IMPLAUSIBLE" in fit_warnings(ph, {"rms_px": 5.0, "position": [0, -20, 0.6]})[0]
    # a drone camera level with the gutters, however small its error (run 3's ph1)
    low = {"rms_px": 5.0, "position": [-15.6, 27.1, 3.4], "forward": [0.7, -0.71, -0.04]}
    assert "IMPLAUSIBLE" in fit_warnings(ph, low, eaves=2.95)[0]
    level = {**low, "position": [-15.6, 27.1, 5.5]}  # a drone just above the gutters, looking level: can be
    assert fit_warnings(ph, level, eaves=2.95) == []
    assert "IMPLAUSIBLE" in fit_warnings(ph, {**level, "forward": [0.6, -0.6, 0.5]}, eaves=2.95)[0]  # looking up
    assert fit_warnings(ph, {**level, "position": [-15.6, 27.1, 12], "forward": [0.6, -0.6, -0.5]}, eaves=2.95) == []


def test_a_dormer_is_one_element_that_follows_its_roof(tmp_path):
    pj = _gable(tmp_path)
    edit.add_dormer(pj, "roof", "L0", [[3, 0], [6, 0]], front_height=4.0, windows=2)
    m = pj.load()
    depth0 = abs(next(w for w in m["levels"][0]["walls"] if w["id"] == "dormer_cheek")["end"][1])
    # a steeper main roof: the dormer is rebuilt, reaching less far back
    res = edit.update_element(pj, "roof", {"pitch_deg": 50})
    assert "dormers rebuilt" in res.text
    m = pj.load()
    depth1 = abs(next(w for w in m["levels"][0]["walls"] if w["id"] == "dormer_cheek")["end"][1])
    assert depth1 < depth0
    assert len(next(r for r in m["roofs"] if r["id"] == "roof")["holes"]) == 1  # the old hole went with the old dormer
    # its own settings
    edit.update_element(pj, "dormer", {"windows": 1, "front_height": 4.3})
    m = pj.load()
    assert len([o for o in m["levels"][0]["openings"] if o["wall_id"] == "dormer_front"]) == 1
    # a change that does not fit keeps the dormer as it was
    with pytest.raises(Exception, match="as it was"):
        edit.update_element(pj, "dormer", {"front_height": 1.0})
    # removed whole: walls, windows, roof and the hole
    edit.remove_element(pj, "dormer")
    m = pj.load()
    assert not any(w["id"].startswith("dormer") for w in m["levels"][0]["walls"])
    assert not any(o["wall_id"].startswith("dormer") for o in m["levels"][0]["openings"])
    assert [r["id"] for r in m["roofs"]] == ["roof"] and not m["roofs"][0]["holes"]
    _parts(pj)
