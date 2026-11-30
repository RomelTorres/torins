"""Regenerate spec/fixtures: small models that every Torins validator (Python, TypeScript) must agree on.

    python spec/make_fixtures.py

valid/*.json are models. invalid/*.json are {"expect": [error codes], "model": {...}}.
"""

import copy
import json
from pathlib import Path

HERE = Path(__file__).parent / "fixtures"

BASE = {
    "schema_version": 2,
    "name": "One room",
    "levels": [{
        "id": "L0", "name": "Ground", "elevation": 0, "wall_height": 2.6,
        "walls": [
            {"id": "s", "start": [0, 0], "end": [5, 0], "thickness": 0.3},
            {"id": "e", "start": [5, 0], "end": [5, 4], "thickness": 0.3},
            {"id": "n", "start": [5, 4], "end": [0, 4], "thickness": 0.3},
            {"id": "w", "start": [0, 4], "end": [0, 0], "thickness": 0.3},
        ],
        "openings": [
            {"id": "door", "wall_id": "s", "type": "door", "offset": 1.0, "width": 0.9, "height": 2.1},
            {"id": "win", "wall_id": "n", "type": "window", "offset": 2.5, "width": 1.2, "height": 1.2, "sill_height": 0.9},
        ],
        "rooms": [{"id": "room", "name": "Room", "polygon": [[0, 0], [5, 0], [5, 4], [0, 4]]}],
        "furniture": [{"id": "table", "room_id": "room", "kind": "table", "description": "table",
                       "position": [2.5, 2, 0], "size": [1.6, 0.9, 0.75], "material": "floor_oak"}],
    }],
}


def mutate(f):
    d = copy.deepcopy(BASE)
    f(d)
    return d


L = lambda d: d["levels"][0]
VALID = {
    "one_room": BASE,
    "v1_without_version": mutate(lambda d: d.pop("schema_version")),
    "with_roof_and_provenance": mutate(lambda d: (
        d.update(roofs=[{"id": "roof", "points": [[0, 0, 2.6], [5, 0, 2.6], [5, 2, 4.0], [0, 2, 4.0]]}]),
        L(d)["walls"][0].update(source={"kind": "plan", "ref": "p1 px[100,600]", "confidence": 0.9}))),
    "parametric_roofs": mutate(lambda d: d.update(roofs=[
        {"id": "gable", "kind": "gable", "outline": [[-0.3, -0.3], [5.3, -0.3], [5.3, 4.3], [-0.3, 4.3]], "eave_z": 2.6, "pitch_deg": 40},
        {"id": "asym", "kind": "gable", "outline": [[6, 0], [9, 0], [9, 4], [6, 4]], "eave_z": 2.6, "eave_z2": 3.2,
         "ridge_z": 5.0, "ridge_at": 2.5},
        {"id": "hip", "kind": "hip", "outline": [[10, 0], [16, 0], [16, 4], [10, 4]], "eave_z": 2.6, "pitch_deg": 30},
        {"id": "shed", "kind": "shed", "outline": [[0, -3], [5, -3], [5, -1], [0, -1]], "eave_z": 2.4, "eave_z2": 2.6},
        {"id": "flat", "kind": "flat", "outline": [[0, 5], [3, 5], [3, 8], [0, 8]], "eave_z": 2.9}])),
    "custom_material": mutate(lambda d: (
        d.update(materials={"sage": {"base_color": "#9fb59a", "pattern": "none"}}),
        L(d)["walls"][0].update(finish={"left": "sage", "right": "brick_red"}))),
}
INVALID = {
    "duplicate_id": (["duplicate_id"], lambda d: L(d)["openings"].append(dict(L(d)["openings"][0]))),
    "unknown_wall": (["unknown_wall"], lambda d: L(d)["openings"][0].update(wall_id="nope")),
    "opening_outside_wall": (["opening_outside_wall"], lambda d: L(d)["openings"][0].update(offset=4.8)),
    "opening_above_wall": (["opening_above_wall"], lambda d: L(d)["openings"][1].update(sill_height=2.0)),
    "unknown_material": (["unknown_material"], lambda d: L(d)["walls"][0].update(finish={"left": "unobtainium", "right": "paint_white"})),
    "unknown_room": (["unknown_room"], lambda d: L(d)["furniture"][0].update(room_id="attic")),
    "zero_length": (["zero_length"], lambda d: L(d)["walls"].append({"id": "dot", "start": [1, 1], "end": [1, 1]})),
    "roof_vertical": (["roof_vertical"], lambda d: d.update(roofs=[{"id": "r", "points": [[0, 0, 0], [5, 0, 0], [5, 0, 3], [0, 0, 3]]}])),
    "roof_not_planar": (["roof_not_planar"], lambda d: d.update(roofs=[{"id": "r", "points": [[0, 0, 3], [5, 0, 3], [5, 3, 5], [0, 3, 6]]}])),
    "roof_gable_no_pitch": (["roof_params"], lambda d: d.update(roofs=[
        {"id": "r", "kind": "gable", "outline": [[0, 0], [5, 0], [5, 4], [0, 4]], "eave_z": 2.6}])),
    "roof_not_rectangle": (["roof_params"], lambda d: d.update(roofs=[
        {"id": "r", "kind": "hip", "outline": [[0, 0], [5, 0], [6, 4], [0, 4]], "eave_z": 2.6, "pitch_deg": 30}])),
    "roof_ridge_below_eaves": (["roof_params"], lambda d: d.update(roofs=[
        {"id": "r", "kind": "gable", "outline": [[0, 0], [5, 0], [5, 4], [0, 4]], "eave_z": 3.0, "ridge_z": 2.5}])),
    "structure_negative_thickness": (["structure"], lambda d: L(d)["walls"][0].update(thickness=-1)),
    "structure_unknown_field": (["structure"], lambda d: L(d)["walls"][0].update(colour="red")),
    "structure_bad_color": (["structure"], lambda d: d.update(materials={"x": {"base_color": "red"}})),
    "future_version": (["structure"], lambda d: d.update(schema_version=99)),
    "two_errors": (["unknown_wall", "unknown_room"], lambda d: (L(d)["openings"][0].update(wall_id="nope"),
                                                                L(d)["furniture"][0].update(room_id="attic"))),
}

if __name__ == "__main__":
    for sub in ("valid", "invalid"):
        (HERE / sub).mkdir(parents=True, exist_ok=True)
        for f in (HERE / sub).glob("*.json"):
            f.unlink()
    for name, model in VALID.items():
        (HERE / "valid" / f"{name}.json").write_text(json.dumps(model, indent=1) + "\n", newline="\n")
    for name, (expect, f) in INVALID.items():
        (HERE / "invalid" / f"{name}.json").write_text(json.dumps({"expect": expect, "model": mutate(f)}, indent=1) + "\n", newline="\n")
    print(f"{len(VALID)} valid, {len(INVALID)} invalid fixtures")
