"""A ground floor raised above the garden stands on a plinth: no gap under walls or terraces."""

import json
from pathlib import Path

from torins_core import geometry

SAMPLE = Path(__file__).resolve().parents[1] / "src" / "torins_core" / "data" / "sample_house.json"


def test_walls_and_terraces_reach_the_garden():
    house = json.loads(SAMPLE.read_text())
    g = house["ground_elevation"]
    assert g < -0.1
    parts = geometry.build(house)
    for p in parts:
        if p.kind == "wall" or (p.kind == "floor" and p.id == "r_terrace"):
            z = p.triangles().reshape(-1, 3)[:, 2]
            assert z.min() <= g, (p.kind, p.id, z.min())


def test_a_house_on_the_ground_is_unchanged():
    house = json.loads(SAMPLE.read_text())
    house["ground_elevation"] = 0.0
    for p in geometry.build(house):
        if p.kind == "wall":
            assert p.triangles().reshape(-1, 3)[:, 2].min() >= -0.03
