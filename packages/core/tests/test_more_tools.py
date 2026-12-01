"""add_wall, add_pillar, set_notes, set_ground, add_skylight, add_entrance_steps; argument errors."""

import sys
from pathlib import Path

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
    glass = next(p for p in m["panels"] if p["material"] == "glass")
    zs = [q[2] for q in glass["points"]]
    assert max(zs) - min(zs) > 0.3  # it lies in the sloping face
    _parts(pj)
    with pytest.raises(Exception, match="not under roof"):
        edit.add_skylight(pj, "roof", [50, 50])


def test_bad_arguments_list_the_accepted_ones(pj):
    res = edit.run_edit_tool(
        pj, "add_roof", {"roof_id": "r", "kind": "hip", "outline": [[0, 0], [1, 0], [1, 1], [0, 1]], "eave_z": 3, "holes": []}
    )
    assert res.is_error and "accepted" in res.text and "pitch_deg" in res.text
    res = edit.run_edit_tool(pj, "add_house_roof", {"kind": "hip", "pitch": 30})
    assert "did you mean pitch_deg" in res.text
