"""Build the showcase house (examples/showcase.json) with the same tools the agents use: an L-shaped
bungalow with a garage, a terrace in the corner, a hip roof, real materials and furniture.

    packages/core/.venv/bin/python spec/showcase.py [OUT.house]

Used for the README pictures and as the example a new user can open.
"""

from __future__ import annotations

import itertools
import json
import shutil
import sys
from pathlib import Path

from torins_core import edit, material_tools, plan_build
from torins_core.project import Project

ROOT = Path(__file__).resolve().parents[1]
EXT, INT = 0.36, 0.12

# centre lines; the outline runs counter-clockwise, so each outer wall's right side is outside
OUTER = [(0, 0), (14, 0), (14, 8), (7, 8), (7, 14), (0, 14)]
GARAGE = [(14, 0), (17.5, 0), (17.5, 6), (14, 6)]
INNER = [
    ((0, 3.5), (14, 3.5)),
    ((3.5, 3.5), (3.5, 8)),
    ((7, 3.5), (7, 8)),
    ((5, 0), (5, 3.5)),
    ((8.5, 0), (8.5, 3.5)),
    ((0, 8), (7, 8)),
    ((3.5, 8), (3.5, 14)),
]
ROOMS = [
    ("r_bed", "Bedroom", [(0, 0), (5, 0), (5, 3.5), (0, 3.5)], "oak"),
    ("r_bath", "Bathroom", [(5, 0), (8.5, 0), (8.5, 3.5), (5, 3.5)], "tiles"),
    ("r_office", "Office", [(8.5, 0), (14, 0), (14, 3.5), (8.5, 3.5)], "oak"),
    ("r_hall", "Hall", [(0, 3.5), (3.5, 3.5), (3.5, 8), (0, 8)], "tiles"),
    ("r_kitchen", "Kitchen", [(3.5, 3.5), (7, 3.5), (7, 8), (3.5, 8)], "tiles"),
    ("r_living", "Living room", [(7, 3.5), (14, 3.5), (14, 8), (7, 8)], "oak"),
    ("r_guest", "Guest room", [(0, 8), (3.5, 8), (3.5, 14), (0, 14)], "oak"),
    ("r_kids", "Kids' room", [(3.5, 8), (7, 8), (7, 14), (3.5, 14)], "oak"),
    ("r_garage", "Garage", [(14, 0), (17.5, 0), (17.5, 6), (14, 6)], "concrete"),
]
TERRACE = [(7.2, 8.2), (13.5, 8.2), (13.5, 12.5), (7.2, 12.5)]


def walls() -> list[dict]:
    out = []
    ring = OUTER + OUTER[:1]
    for i, (a, b) in enumerate(itertools.pairwise(ring)):
        out.append(
            {
                "id": f"ext{i}",
                "start": list(a),
                "end": list(b),
                "thickness": EXT,
                "finish": {"left": "paint_white", "right": "facade"},
            }
        )
    g = GARAGE
    for i, (a, b) in enumerate(itertools.pairwise(g)):
        out.append(
            {
                "id": f"gar{i}",
                "start": list(a),
                "end": list(b),
                "thickness": 0.3,
                "finish": {"left": "plaster_exterior", "right": "facade"},
            }
        )
    for i, (a, b) in enumerate(INNER):
        out.append(
            {"id": f"int{i}", "start": list(a), "end": list(b), "thickness": INT}
        )
    return out


def main() -> int:
    out = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "private" / "showcase.house"
    )
    shutil.rmtree(out, ignore_errors=True)
    floor = {"oak": "floor_oak", "tiles": "tile_white", "concrete": "concrete_grey"}
    model = {
        "schema_version": 2,
        "name": "Sunny bungalow",
        "meta": {
            "notes": [
                "The Torins showcase: built by spec/showcase.py with the agents' tools."
            ]
        },
        "materials": {"facade": {"name": "Facade", "base_color": "#b5523b"}},
        "levels": [
            {
                "id": "L0",
                "name": "Ground floor",
                "elevation": 0.0,
                "wall_height": 2.7,
                "walls": walls(),
                "openings": [],
                "rooms": [
                    {
                        "id": i,
                        "name": n,
                        "polygon": [list(p) for p in poly],
                        "floor_material": floor[f],
                    }
                    for i, n, poly, f in ROOMS
                ]
                + [
                    {
                        "id": "r_terrace",
                        "name": "Terrace",
                        "polygon": [list(p) for p in TERRACE],
                        "floor_material": "concrete_grey",
                        "outdoor": True,
                    }
                ],
            }
        ],
    }
    pj = Project.create(out, model)

    def ok(r):
        if r.is_error if hasattr(r, "is_error") else False:
            raise SystemExit(r.text)
        print(r.text.splitlines()[0][:150])

    # real materials (the built-in starter set: no download)
    ok(
        material_tools.use_material(
            pj, "polyhaven:red_brick_03", "facade", "Red clinker brick"
        )
    )
    ok(
        material_tools.use_material(
            pj, "polyhaven:clay_roof_tiles", "roof_tile", "Clay roof tiles"
        )
    )
    ok(
        material_tools.use_material(
            pj, "polyhaven:herringbone_parquet", "floor_oak", "Oak herringbone"
        )
    )
    ok(
        material_tools.use_material(
            pj, "polyhaven:long_white_tiles", "tile_white", "White tiles"
        )
    )
    ok(
        material_tools.use_material(
            pj, "polyhaven:gravel_concrete", "concrete_grey", "Concrete"
        )
    )
    ok(
        edit.upsert_material(
            pj, "frame_anthracite", "#3a3d40", "Anthracite frames", roughness=0.4
        )
    )
    ok(
        edit.upsert_material(
            pj, "paint_sage", "#9caf88", "Sage green paint", roughness=0.9
        )
    )
    ok(
        edit.upsert_material(
            pj, "fabric_grey", "#8a8d91", "Grey fabric", roughness=0.95
        )
    )
    ok(
        edit.upsert_material(
            pj, "laminate_white_matt", "#ecebe7", "White matt laminate", roughness=0.6
        )
    )

    D, W = "door", "window"
    ok(
        plan_build.add_openings(
            pj,
            "L0",
            [
                {
                    "kind": D,
                    "at": [0, 5.75],
                    "width": 1.1,
                    "id": "front_door",
                    "leaf_material": "frame_anthracite",
                },
                {
                    "kind": W,
                    "at": [10.5, 8],
                    "width": 2.6,
                    "height": 2.3,
                    "sill_height": 0.0,
                    "id": "terrace_door",
                },  # glazed patio door
                {
                    "kind": W,
                    "at": [7, 11],
                    "width": 1.6,
                    "height": 1.4,
                    "sill_height": 0.8,
                },
                {"kind": W, "at": [12.6, 8], "width": 1.2},
                {"kind": W, "at": [2.5, 0], "width": 1.4},
                {
                    "kind": W,
                    "at": [6.75, 0],
                    "width": 0.8,
                    "height": 0.8,
                    "sill_height": 1.4,
                },
                {"kind": W, "at": [11.25, 0], "width": 1.8},
                {"kind": W, "at": [14, 7], "width": 1.0},
                {"kind": W, "at": [1.75, 14], "width": 1.2},
                {"kind": W, "at": [5.25, 14], "width": 1.2},
                {"kind": W, "at": [0, 11], "width": 1.2},
                {
                    "kind": D,
                    "at": [15.75, 0],
                    "width": 2.5,
                    "height": 2.2,
                    "id": "garage_door",
                    "leaf_material": "frame_anthracite",
                },
                {"kind": D, "at": [1.75, 3.5], "width": 0.9},
                {"kind": D, "at": [6.0, 3.5], "width": 0.8},
                {"kind": D, "at": [10, 3.5], "width": 0.9},
                {"kind": "opening", "at": [3.5, 6.0], "width": 1.0},
                {"kind": "opening", "at": [7, 5.75], "width": 2.0},
                {"kind": D, "at": [1.75, 8], "width": 0.9},
                {"kind": D, "at": [5.25, 8], "width": 0.9},
            ],
        )
    )
    ok(
        plan_build.update_elements(
            pj, {"frame_material": "frame_anthracite"}, kind="windows"
        )
    )
    ok(edit.set_ground(pj, -0.45))
    ok(edit.add_entrance_steps(pj, "front_door"))
    ok(
        edit.add_house_roof(
            pj, "roof", "hip", pitch_deg=30, exclude_rooms=["r_garage"], overhang=0.6
        )
    )
    ok(
        edit.add_house_roof(
            pj, "roof_garage", "flat", only_rooms=["r_garage"], overhang=0.2
        )
    )

    def f(room, kind, desc, size, mat, pos, rot, sec=None):
        d = {
            "room_id": room,
            "kind": kind,
            "description": desc,
            "size": size,
            "material_id": mat,
            "position": pos,
            "rotation_deg": rot,
        }
        if sec:
            d["secondary_material_id"] = sec
        return d

    oak, white, grey, linen = (
        "floor_oak",
        "laminate_white_matt",
        "fabric_grey",
        "fabric_grey",
    )
    ok(
        plan_build.add_furniture_list(
            pj,
            [
                f(
                    "r_living",
                    "sofa",
                    "grey three-seat sofa",
                    [2.4, 0.95, 0.85],
                    grey,
                    [10.5, 4.3],
                    180,
                ),
                f(
                    "r_living",
                    "table",
                    "low oak coffee table",
                    [1.2, 0.6, 0.42],
                    oak,
                    [10.5, 5.6],
                    0,
                ),
                f(
                    "r_living",
                    "chair",
                    "grey armchair",
                    [0.85, 0.85, 0.8],
                    grey,
                    [8.4, 5.6],
                    90,
                ),
                f(
                    "r_living",
                    "table",
                    "oak dining table",
                    [1.8, 0.9, 0.75],
                    oak,
                    [12.4, 6.6],
                    0,
                ),
                f(
                    "r_living",
                    "chair",
                    "dining chair",
                    [0.45, 0.5, 0.9],
                    oak,
                    [11.9, 7.3],
                    180,
                ),
                f(
                    "r_living",
                    "chair",
                    "dining chair",
                    [0.45, 0.5, 0.9],
                    oak,
                    [12.9, 7.3],
                    180,
                ),
                f(
                    "r_living",
                    "chair",
                    "dining chair",
                    [0.45, 0.5, 0.9],
                    oak,
                    [11.9, 5.9],
                    0,
                ),
                f(
                    "r_living",
                    "chair",
                    "dining chair",
                    [0.45, 0.5, 0.9],
                    oak,
                    [12.9, 5.9],
                    0,
                ),
                f(
                    "r_living",
                    "shelf",
                    "oak bookshelf",
                    [1.8, 0.35, 2.0],
                    oak,
                    [13.65, 5.0],
                    270,
                ),
                f(
                    "r_kitchen",
                    "cabinet",
                    "kitchen units with worktop",
                    [3.0, 0.6, 0.9],
                    white,
                    [5.25, 7.6],
                    180,
                ),
                f(
                    "r_kitchen",
                    "cabinet",
                    "kitchen units",
                    [1.8, 0.6, 0.9],
                    white,
                    [3.85, 5.3],
                    90,
                ),
                f(
                    "r_kitchen",
                    "table",
                    "small kitchen table",
                    [0.8, 0.8, 0.75],
                    oak,
                    [5.6, 5.0],
                    0,
                ),
                f(
                    "r_bed",
                    "bed",
                    "double bed",
                    [1.8, 2.05, 0.9],
                    oak,
                    [2.4, 1.15],
                    0,
                    linen,
                ),
                f(
                    "r_bed",
                    "wardrobe",
                    "white wardrobe",
                    [2.2, 0.6, 2.2],
                    white,
                    [2.4, 3.05],
                    180,
                ),
                f(
                    "r_office",
                    "desk",
                    "oak desk under the window",
                    [1.6, 0.75, 0.75],
                    oak,
                    [11.2, 0.6],
                    0,
                ),
                f(
                    "r_office",
                    "chair",
                    "office chair",
                    [0.6, 0.6, 1.0],
                    grey,
                    [11.2, 1.3],
                    180,
                ),
                f(
                    "r_office",
                    "shelf",
                    "white shelf",
                    [1.6, 0.35, 2.0],
                    white,
                    [13.6, 2.0],
                    270,
                ),
                f(
                    "r_guest",
                    "bed",
                    "single bed",
                    [0.9, 2.0, 0.8],
                    oak,
                    [1.0, 11.0],
                    0,
                    linen,
                ),
                f(
                    "r_kids",
                    "bed",
                    "single bed",
                    [0.9, 2.0, 0.8],
                    oak,
                    [6.3, 11.0],
                    0,
                    linen,
                ),
                f(
                    "r_kids",
                    "desk",
                    "white desk",
                    [1.2, 0.6, 0.75],
                    white,
                    [5.25, 13.5],
                    0,
                ),
                f(
                    "r_hall",
                    "cabinet",
                    "shoe cabinet",
                    [1.2, 0.4, 0.9],
                    white,
                    [0.4, 4.5],
                    90,
                ),
                f(
                    "r_terrace",
                    "table",
                    "garden table",
                    [1.6, 0.9, 0.74],
                    oak,
                    [10.5, 10.5],
                    0,
                ),
                f(
                    "r_terrace",
                    "chair",
                    "garden chair",
                    [0.55, 0.55, 0.85],
                    grey,
                    [9.6, 10.5],
                    90,
                ),
                f(
                    "r_terrace",
                    "chair",
                    "garden chair",
                    [0.55, 0.55, 0.85],
                    grey,
                    [11.4, 10.5],
                    270,
                ),
            ],
        )
    )
    house = json.loads((out / "house.json").read_text())
    dest = ROOT / "examples" / "showcase.json"
    dest.write_text(json.dumps(house, indent=1) + "\n")
    # the app's "Try the sample house" (shipped inside the core package)
    (
        ROOT
        / "packages"
        / "core"
        / "src"
        / "torins_core"
        / "data"
        / "sample_house.json"
    ).write_text(json.dumps(house, indent=1) + "\n")
    print(f"{out} and {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
