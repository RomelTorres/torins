"""Furniture placed against a wall keeps out of the doorways."""

from torins_core import edit
from torins_core.project import Project


def _house():
    return {
        "schema_version": 2,
        "name": "Door",
        "levels": [
            {
                "id": "L0",
                "elevation": 0,
                "wall_height": 2.5,
                "walls": [{"id": "s", "start": [0, 0], "end": [3, 0], "thickness": 0.2}],
                "openings": [{"id": "d", "wall_id": "s", "type": "door", "offset": 1.5, "width": 0.9, "height": 2.0}],
                "rooms": [{"id": "r", "name": "R", "polygon": [[0, 0], [3, 0], [3, 4], [0, 4]]}],
            }
        ],
    }


def test_a_shelf_by_the_door_wall_slides_out_of_the_doorway(tmp_path):
    pj = Project.create(tmp_path / "D.house", _house())
    res = edit.add_furniture(pj, "r", "shelf", "shelf", [0.8, 0.4, 1.8], "floor_oak", position=[1.5, 0.3])
    assert "WARNING" not in res.text
    f = pj.load()["levels"][0]["furniture"][0]
    assert abs(f["position"][0] - 1.5) > 0.8  # beside the door, not in front of it


def test_furniture_placed_in_a_doorway_is_flagged(tmp_path):
    pj = Project.create(tmp_path / "D.house", _house())
    res = edit.add_furniture(pj, "r", "box", "box", [0.5, 0.5, 0.5], "floor_oak", position=[1.5, 0.5], rotation_deg=0)
    assert "doorway of d" in res.text
