import math

import numpy as np
import pytest

from torins_core import geometry, roofs
from torins_core.schema import validate


def gable(**kw):
    return {"id": "g", "kind": "gable", "outline": [[0, 0], [8, 0], [8, 6], [0, 6]], "eave_z": 3.0, **kw}


def test_symmetric_gable_from_pitch():
    f = roofs.faces(gable(pitch_deg=45))
    assert len(f) == 2
    ridge = f[0][2]
    assert ridge[1] == pytest.approx(3.0) and ridge[2] == pytest.approx(6.0)  # 3 m across at 45 degrees
    assert roofs.describe(gable(pitch_deg=45))["pitch_deg"] == [45.0, 45.0]


def test_asymmetric_gable_from_ridge():
    f = roofs.faces(gable(eave_z2=4.0, ridge_z=7.0, ridge_at=2.0))
    assert f[0][2][1] == pytest.approx(2.0) and f[0][2][2] == pytest.approx(7.0)
    p = roofs.describe(gable(eave_z2=4.0, ridge_z=7.0, ridge_at=2.0))["pitch_deg"]
    assert p[0] == pytest.approx(math.degrees(math.atan(4 / 2)), abs=0.1)
    assert p[1] == pytest.approx(math.degrees(math.atan(3 / 4)), abs=0.1)


def test_hip_and_pyramid():
    hip = {"id": "h", "kind": "hip", "outline": [[0, 0], [10, 0], [10, 6], [0, 6]], "eave_z": 3, "pitch_deg": 30}
    f = roofs.faces(hip)
    assert [len(x) for x in f] == [4, 3, 4, 3]
    assert len(roofs.ridges(hip)) == 5
    pyr = dict(hip, outline=[[0, 0], [6, 0], [6, 6], [0, 6]])
    assert [len(x) for x in roofs.faces(pyr)] == [3, 3, 3, 3]


def test_shed_flat_and_errors():
    shed = {"id": "s", "kind": "shed", "outline": [[0, 0], [4, 0], [4, 3], [0, 3]], "eave_z": 2.4, "pitch_deg": 10}
    assert roofs.faces(shed)[0][2][2] == pytest.approx(2.4 + 3 * math.tan(math.radians(10)), abs=1e-3)
    with pytest.raises(roofs.RoofError):
        roofs.faces(gable())  # neither pitch nor ridge
    with pytest.raises(roofs.RoofError):
        roofs.faces(gable(ridge_z=2.0))  # ridge below the eaves
    with pytest.raises(roofs.RoofError):
        roofs.faces({"id": "x", "kind": "flat", "outline": [[0, 0], [4, 0], [5, 3], [0, 3]], "eave_z": 3})


def test_parametric_roof_builds_and_trims_walls():
    house = {
        "schema_version": 2,
        "name": "Roof test",
        "levels": [
            {
                "id": "L0",
                "elevation": 0,
                "wall_height": 6.0,
                "walls": [{"id": "w", "start": [0, 3], "end": [8, 3]}],  # under the ridge line
                "rooms": [{"id": "r", "name": "Room", "polygon": [[0, 0], [8, 0], [8, 6], [0, 6]]}],
            }
        ],
        "roofs": [gable(pitch_deg=45)],
    }
    model = validate(house).model_dump(mode="json")
    parts = geometry.build(model)
    roof = [p for p in parts if p.kind == "roof"]
    assert len(roof) == 1 and roof[0].id == "g"  # one part per roof, all faces
    wall = next(p for p in parts if p.kind == "wall")
    assert wall.triangles()[:, :, 2].max() <= 6.0 - 0.3 + 0.01  # trimmed to the underside at the ridge


def test_a_roof_beside_or_below_a_wall_leaves_it_whole():
    """A flat garage roof against the house (up to its face), and a balcony slab under the wall above it, cut
    nothing from the house's walls; the garage's own wall under the flat roof is trimmed."""
    house = {
        "schema_version": 2,
        "name": "Lean-to test",
        "levels": [
            {
                "id": "L0",
                "elevation": 0,
                "wall_height": 2.6,
                "walls": [
                    {"id": "house", "start": [0, 0], "end": [0, 6], "thickness": 0.36, "height": 6.0},
                    {"id": "garage", "start": [-3, 0], "end": [-3, 6], "thickness": 0.24, "height": 3.5},
                ],
                "rooms": [{"id": "r", "name": "Room", "polygon": [[0, 0], [6, 0], [6, 6], [0, 6]]}],
            },
            {
                "id": "L1",
                "elevation": 2.85,
                "wall_height": 2.5,
                "walls": [{"id": "upper", "start": [0, 7], "end": [0, 10], "thickness": 0.24}],
                "rooms": [],
            },
        ],
        "roofs": [
            {"id": "garage_roof", "kind": "flat", "outline": [[-3.2, -0.2], [-0.18, -0.2], [-0.18, 6.2], [-3.2, 6.2]], "eave_z": 2.75},
            {"id": "balcony", "kind": "flat", "outline": [[-1.2, 7], [0.2, 7], [0.2, 10], [-1.2, 10]], "eave_z": 2.85, "thickness": 0.2},
        ],
    }
    model = validate(house).model_dump(mode="json")
    walls = {p.id: p.triangles() for p in geometry.build(model) if p.kind == "wall"}
    assert walls["house"][:, :, 2].max() == pytest.approx(6.0)  # the house wall rises past the garage roof
    assert walls["house"][:, :, 0].min() == pytest.approx(-0.18)  # with its whole thickness
    assert walls["upper"][:, :, 0].min() == pytest.approx(-0.12)  # the wall standing on the slab
    assert walls["garage"][:, :, 2].max() <= 2.75 - 0.3 + 0.01  # the garage's own wall is trimmed


def test_a_gable_wall_under_a_cross_gable_rises_to_it():
    """A cross gable rising out of the main roof's slope: the wall at its end reaches its ridge,
    not the main roof's slope behind it."""
    house = {
        "schema_version": 2,
        "name": "Cross gable",
        "levels": [
            {
                "id": "L0",
                "elevation": 0,
                "wall_height": 3.0,
                "walls": [{"id": "west", "start": [0, 0], "end": [0, 10], "thickness": 0.3, "height": 12.0}],
                "rooms": [{"id": "r", "name": "Room", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]]}],
            }
        ],
        "roofs": [
            # main gable, ridge along x at y = 5, 9 m high
            {
                "id": "main",
                "kind": "gable",
                "outline": [[-0.4, -0.4], [10.4, -0.4], [10.4, 10.4], [-0.4, 10.4]],
                "eave_z": 3.0,
                "ridge_z": 8.4,
            },
            # cross gable over the south part, ridge along x at y = 2, 6 m high, its gable end at x = -0.5
            {"id": "cross", "kind": "gable", "outline": [[-0.5, -0.4], [3, -0.4], [3, 4.4], [-0.5, 4.4]], "eave_z": 3.0, "ridge_z": 6.0},
        ],
    }
    model = validate(house).model_dump(mode="json")
    wall = next(p for p in geometry.build(model) if p.kind == "wall").triangles().reshape(-1, 3)
    south = wall[wall[:, 1] < 0.5]  # at the south end the main roof is at ~3.5 m, the cross gable at ~3.4
    mid = wall[np.abs(wall[:, 1] - 2.0) < 0.3]  # under the cross gable's ridge (6 m), above the main slope (~5.4)
    assert south[:, 2].max() < 4.0
    assert mid[:, 2].max() > 5.5


def test_a_wall_face_above_a_lower_roof_is_facade():
    """A higher roof beside a lower one: the end wall between them shows the facade above the
    lower roof, though rooms lie on both sides of it."""
    house = {
        "schema_version": 2,
        "name": "Step",
        "facade": "brick_red",
        "levels": [
            {
                "id": "L0",
                "elevation": 0,
                "wall_height": 3.0,
                "walls": [{"id": "step", "start": [4, 0], "end": [4, 8], "thickness": 0.2, "height": 12.0}],
                "rooms": [
                    {"id": "a", "name": "A", "polygon": [[0, 0], [4, 0], [4, 8], [0, 8]]},
                    {"id": "b", "name": "B", "polygon": [[4, 0], [10, 0], [10, 8], [4, 8]]},
                ],
            }
        ],
        "roofs": [
            {"id": "high", "kind": "gable", "outline": [[-0.4, -0.4], [4.1, -0.4], [4.1, 8.4], [-0.4, 8.4]], "eave_z": 3.0, "ridge_z": 8.0},
            {"id": "low", "kind": "gable", "outline": [[4.1, -0.4], [10.4, -0.4], [10.4, 8.4], [4.1, 8.4]], "eave_z": 3.0, "ridge_z": 5.0},
        ],
    }
    model = validate(house).model_dump(mode="json")
    wall = next(p for p in geometry.build(model) if p.kind == "wall")
    brick = wall.triangles("brick_red").reshape(-1, 3)
    assert len(brick) and brick[:, 2].max() > 6.5  # the gable end above the low roof is brick


def test_an_upper_storey_does_not_reach_down_to_the_garden():
    """Ground floor at garden level, a storey above it: the upper walls start at their own floor."""
    room = {"id": "r", "name": "R", "polygon": [[0, 0], [4, 0], [4, 4], [0, 4]]}

    def level(i, z):
        return {
            "id": i,
            "elevation": z,
            "wall_height": 2.5,
            "walls": [{"id": f"{i}_w", "start": [0, 0], "end": [4, 0], "thickness": 0.2}],
            "rooms": [{**room, "id": f"{i}_r"}],
        }

    house = {
        "schema_version": 2,
        "name": "Two",
        "ground_elevation": 0.0,
        "levels": [level("KG", -2.5), level("EG", 0.0), level("OG", 2.75)],
    }
    model = validate(house).model_dump(mode="json")
    low = {p.id: p.triangles().reshape(-1, 3)[:, 2].min() for p in geometry.build(model) if p.kind == "wall"}
    assert low["OG_w"] > 2.7 and low["EG_w"] > -0.1
    house["ground_elevation"] = -0.3  # a raised ground floor stands on its plinth
    model = validate(house).model_dump(mode="json")
    low = {p.id: p.triangles().reshape(-1, 3)[:, 2].min() for p in geometry.build(model) if p.kind == "wall"}
    assert low["EG_w"] < -0.25 and low["OG_w"] > 2.7


def test_add_roof_and_stair_tools(tmp_path):
    import json
    from pathlib import Path

    from torins_core.edit import run_edit_tool
    from torins_core.project import Project

    ex = Path(__file__).resolve().parents[3] / "examples" / "simple_house.json"
    pj = Project.create(tmp_path / "T.house", json.loads(ex.read_text(encoding="utf-8")))
    r = run_edit_tool(
        pj,
        "add_roof",
        {
            "roof_id": "shed1",
            "kind": "shed",
            "outline": [[0, -3], [4, -3], [4, -1], [0, -1]],
            "eave_z": 2.4,
            "pitch_deg": 8,
            "material_id": "roof_flat",
        },
    )
    assert not r.is_error and "shed" in r.text, r.text
    bad = run_edit_tool(pj, "add_roof", {"roof_id": "g2", "kind": "gable", "outline": [[0, 0], [4, 0], [4, 3], [0, 3]], "eave_z": 3})
    assert bad.is_error and "pitch_deg or ridge_z" in bad.text
    assert run_edit_tool(
        pj, "add_roof", {"roof_id": "shed1", "kind": "flat", "outline": [[0, 0], [1, 0], [1, 1], [0, 1]], "eave_z": 3}
    ).is_error  # id taken
    lv = pj.load()["levels"][0]["id"]
    s = run_edit_tool(pj, "add_stair", {"level_id": lv, "stair_id": "st1", "path": [[1, 1], [1, 4.4]], "rise": 2.6, "steps": 14})
    assert not s.is_error and "riser" in s.text, s.text
