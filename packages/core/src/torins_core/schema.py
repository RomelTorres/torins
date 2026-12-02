"""The Torins house model (schema v2): the single source of truth.

Everything else reads or writes this model. The plan-extraction agent produces
it, the geometry builder and renderers consume it, and chat agents edit it,
always through validated edits. The JSON Schema and the TypeScript types in
``packages/schema`` are generated from this file (``torins-core dump-schema``).

Conventions
-----------
* Units are metres. Plan coordinates are (x, y) on the ground plane, z is up.
* Walls are centre-line segments. A wall's *left* side is to the left when
  walking from ``start`` to ``end``. If the exterior walls go counter-clockwise,
  the left side of each exterior wall faces inwards.
* Walls should be split wherever another wall meets them and the finish
  changes. For example, a wall between a bathroom and a bedroom on one side
  becomes two walls.
* Every element has a stable ``id``. Builders name 3D objects after it (``wall:<id>``),
  so "this wall" in the viewer maps straight back to the model.
"""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Point = tuple[float, float]
Point3 = tuple[float, float, float]
HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9_\-]+$", min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Provenance(_Model):
    """Where an element came from, so the UI can show it and people can check it."""

    kind: Literal["plan", "photo", "assumed", "user", "agent"]
    ref: str | None = Field(None, description="e.g. 'd0p10 px[1062,1623]' or 'photo 0' or a chat message id")
    confidence: float | None = Field(None, ge=0, le=1)
    note: str | None = None


class Material(_Model):
    name: str | None = None
    base_color: HexColor = "#ffffff"
    roughness: float = Field(0.5, ge=0, le=1)
    metallic: float = Field(0.0, ge=0, le=1)
    transmission: float = Field(0.0, ge=0, le=1, description="1 = glass")
    texture: str | None = Field(
        None,
        description="A scanned PBR material, 'polyhaven:<id>' or 'ambientcg:<id>' (search_materials finds them). base_color stays the flat colour (drawings, and the fallback while the texture is missing); tint multiplies the texture",
        pattern=r"^(polyhaven|ambientcg):[A-Za-z0-9_\-]+$",
    )
    texture_scale_m: float | None = Field(None, gt=0, description="Width in metres one repeat of the texture covers; None = its real size")
    tint: HexColor = Field("#ffffff", description="Multiplies the texture: #ffffff = as scanned")
    match_color: bool = Field(
        False,
        description="Scale the texture so its average colour is base_color (keeps the scanned surface, takes the colour: plaster, render, lawn)",
    )
    pattern: Literal["none", "brick", "tile", "planks"] = Field(
        "none", description="Procedural pattern in world metres (no image files needed)"
    )
    pattern_size: tuple[float, float] = Field((0.24, 0.0715), description="Unit width, height in m (brick 0.24 x 0.0715 = NF)")
    secondary_color: HexColor | None = Field(None, description="Second colour that units vary towards")
    mortar_color: HexColor = "#b8b2a6"
    mortar_m: float = Field(0.01, ge=0, description="Joint width in m")


class WallFinish(_Model):
    left: Id | None = Field(
        None, description="Material of the face left of start→end; unset: the facade render outside, white paint inside"
    )
    right: Id | None = Field(None, description="Material of the face right of start→end; unset: as left")


class Wall(_Model):
    id: Id
    source: Provenance | None = Field(None, description="Provenance of this element")
    start: Point
    end: Point
    thickness: float = Field(0.15, gt=0, le=1.5)
    height: float | None = Field(None, gt=0, description="Top of the wall above the level floor; defaults to wall_height")
    base: float = Field(0.0, ge=0, description="Bottom of the wall above the level floor (gable infill over a recess)")
    trim_to_roof: bool = Field(True, description="False for things that go through the roof (chimneys, dormer fronts)")
    finish: WallFinish = WallFinish()

    @property
    def length(self) -> float:
        return math.dist(self.start, self.end)


class Opening(_Model):
    id: Id
    source: Provenance | None = Field(None, description="Provenance of this element")
    wall_id: Id
    type: Literal["door", "window", "opening"]
    offset: float = Field(..., description="Distance from wall start to the opening's centre")
    width: float = Field(..., gt=0)
    height: float = Field(..., gt=0)
    sill_height: float = Field(0.0, ge=0, description="0 for doors")
    # Doors only
    hinge: Literal["start", "end"] = "start"
    swing: Literal["left", "right"] | None = Field(
        None, description="Side the leaf opens to, seen from the wall's start; unset: into the room"
    )
    open_angle_deg: float | None = Field(None, ge=0, le=180, description="Unset: 90, or 0 (shut) for doors wider than 2 m")
    frame_material: Id = "frame_white"
    leaf_material: Id = "door_wood"


class Room(_Model):
    id: Id
    source: Provenance | None = Field(None, description="Provenance of this element")
    name: str
    polygon: list[Point] = Field(..., min_length=3)
    floor_material: Id = "floor_oak"
    ceiling_material: Id = "paint_white"
    outdoor: bool = Field(False, description="Balcony/terrace: floor only, no ceiling or lamp")


class FurnitureItem(_Model):
    id: Id
    source: Provenance | None = Field(None, description="Provenance of this element")
    room_id: Id | None = None
    kind: Literal["box", "desk", "table", "chair", "bed", "sofa", "wardrobe", "shelf", "cabinet"] = Field(
        "box", description="Parametric shape built to `size`"
    )
    description: str = Field(..., description="Free text, e.g. 'beautiful oak desk'")
    position: tuple[float, float, float] = Field(..., description="Centre of the footprint (x, y) and height above the floor (z)")
    rotation_deg: float = Field(0.0, description="0 = front faces -y (south); 90 = front faces +x (east)")
    size: tuple[float, float, float] = Field(..., description="Bounding box w, d, h in metres")
    material: Id | None = None
    secondary_material: Id | None = Field(None, description="Upholstery, mattress, handles ...")
    asset: str | None = Field(None, description="Asset reference (e.g. polyhaven:<id>); None = placeholder box")


class Level(_Model):
    id: Id
    name: str = ""
    elevation: float = 0.0
    wall_height: float = Field(2.7, gt=0)
    walls: list[Wall] = []
    openings: list[Opening] = []
    rooms: list[Room] = []
    furniture: list[FurnitureItem] = []
    stairs: list[Stair] = []
    floor_openings: list[list[Point]] = Field(
        [], description="Holes in this level's floors (stair wells); also cut from the ceilings below"
    )


class Dormer(_Model):
    """How a dormer was made (add_dormer): kept on the dormer's roof, so the dormer is rebuilt when
    its main roof changes and removed as one."""

    on: Id = Field(..., description="The main roof it sits in")
    level_id: Id
    front: list[Point] = Field(..., min_length=2, max_length=2, description="Outside face of the front, left to right from outside")
    front_height: float = Field(..., gt=0, description="Top of the front above the level floor")
    kind: Literal["shed", "gable"] = "shed"
    pitch_deg: float | None = Field(None, gt=0, lt=80)
    windows: int = Field(1, ge=0, le=8)
    window_width: float = Field(1.0, gt=0)
    window_height: float = Field(1.2, gt=0)
    sill_height: float | None = None
    cheek_material_id: Id | None = None
    walls: list[Id] = Field([], description="Its front and cheek walls")
    hole: list[Point] = Field([], description="The hole it cuts in the main roof")


class Roof(_Model):
    """A roof: parametric (gable, hip, shed, flat over a rectangular ``outline``) or one
    hand-made planar face (``kind = "face"``, its top surface as 3D ``points``).

    Walls and ceilings that reach above a roof's underside are trimmed to it, so gable walls can
    simply be modelled taller than the roof. See roofs.py for the parameters.
    """

    id: Id
    source: Provenance | None = Field(None, description="Provenance of this element")
    kind: Literal["face", "gable", "hip", "shed", "flat"] = "face"
    points: list[Point3] | None = Field(None, min_length=3, description="face: top surface polygon (absolute z)")
    outline: list[Point] | None = Field(
        None,
        min_length=4,
        description="parametric: plan rectangle the roof covers, overhangs included (hip/flat: any right-angled outline)",
    )
    eave_z: float | None = Field(None, description="Height of the top surface at the eaves along outline[0]-outline[1]")
    eave_z2: float | None = Field(None, description="gable/shed: eave height along outline[2]-outline[3]")
    pitch_deg: float | None = Field(None, gt=0, lt=80)
    pitch2_deg: float | None = Field(None, gt=0, lt=80, description="gable: pitch of the other side")
    ridge_z: float | None = Field(None, description="gable/hip: ridge height (instead of pitch_deg)")
    ridge_at: float | None = Field(None, gt=0, description="gable with ridge_z: ridge distance from outline[0]-outline[1]")
    gable_edges: list[int] | None = Field(
        None,
        description="gable over any outline: outline edges (i = outline[i]->outline[i+1]) that are gable ends; default: the wings' ends",
    )
    shed_edge: int | None = Field(None, ge=0, description="shed over any outline: the low edge")
    thickness: float = Field(0.3, gt=0, le=1.0)
    material: Id = "roof_tile"
    underside_material: Id = "wood_panel"
    edge_material: Id = "frame_white"
    trims: bool = Field(True, description="Cut walls and ceilings that poke above the underside")
    holes: list[list[Point]] = Field(
        [], description="Plan-view polygons cut out of this face (dormers, chimneys); what rises through them is not trimmed"
    )
    skylights: list[list[Point]] = Field(
        [],
        description="Plan-view polygons of roof windows: cut out of the roof, with glass in the roof's plane; ceilings below are still trimmed",
    )
    dormer: Dormer | None = Field(None, description="Set when this roof is a dormer's (add_dormer)")

    @property
    def normal(self) -> tuple[float, float, float]:
        p = self.points or [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        nx = ny = nz = 0.0
        for i in range(len(p)):  # Newell's method: robust for any planar polygon
            a, b = p[i], p[(i + 1) % len(p)]
            nx += (a[1] - b[1]) * (a[2] + b[2])
            ny += (a[2] - b[2]) * (a[0] + b[0])
            nz += (a[0] - b[0]) * (a[1] + b[1])
        ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        n = (nx / ln, ny / ln, nz / ln)
        return n if n[2] >= 0 else (-n[0], -n[1], -n[2])


class Panel(_Model):
    """A planar solid in any orientation: dormer cheeks, canopies, fascia, anything walls can't express.

    ``points`` is one face; the solid extends ``thickness`` behind it (against the face normal,
    which follows the right-hand rule on the point order)."""

    id: Id
    source: Provenance | None = Field(None, description="Provenance of this element")
    points: list[Point3] = Field(..., min_length=3)
    thickness: float = Field(0.1, gt=0, le=12.0, description="Depth behind the face (a pillar or a step block: its height)")
    material: Id = "brick_red"
    back_material: Id | None = None
    edge_material: Id = "wall_edge"


class Stair(_Model):
    """A stair from a level's floor up by ``rise``, along its walking line ``path`` (centre line,
    bottom to top). The path covers one going per riser and ends one going onto the upper floor.
    At path corners the treads turn as winders or with a landing (``turn``). See stairs.py."""

    id: Id
    source: Provenance | None = Field(None, description="Provenance of this element")
    path: list[Point] = Field(
        ..., min_length=2, description="Walking line (centre), bottom to top, plan metres; ends one going onto the upper floor"
    )
    width: float = Field(0.9, gt=0.3, le=3.0)
    rise: float = Field(..., gt=0, description="Height from this level's floor to the top floor")
    steps: int = Field(..., ge=2, le=40, description="Number of risers")
    tread_material: Id = "floor_oak"
    style: Literal["solid", "open"] = Field("open", description="open = floating treads; solid = blocks to the floor")
    railing: Literal["none", "left", "right", "both"] = "right"
    turn: Literal["winders", "landing"] = Field(
        "winders", description="At path corners: winders (treads fan around the corner) or a square landing"
    )
    stringers: bool = Field(True, description="Side stringers (open stairs)")
    tread_thickness: float = Field(0.05, gt=0.01, le=0.3)


class Camera(_Model):
    """A named viewpoint, e.g. matching a photo of the real house."""

    id: Id
    position: Point3
    target: Point3
    lens_mm: float = Field(24.0, gt=1, description="Focal length on a 36 mm sensor (phone main camera ~ 26)")


class Meta(_Model):
    source: str | None = Field(None, description="Where this model came from (pdf path, page, ...)")
    px_per_m: float | None = Field(None, description="Plan scale used during extraction")
    notes: list[str] = []


DEFAULT_MATERIALS: dict[str, Material] = {
    "paint_white": Material(name="White paint", base_color="#f2f0eb", roughness=0.6),
    "plaster_exterior": Material(
        name="Exterior render", base_color="#e6e1d6", roughness=0.85, texture="polyhaven:white_plaster_02", match_color=True
    ),
    "wall_edge": Material(name="Wall reveal", base_color="#ebe8e1", roughness=0.7),
    "floor_oak": Material(name="Oak floor", base_color="#a8794e", roughness=0.45, texture="polyhaven:wood_floor"),
    "frame_white": Material(name="White frame", base_color="#f5f5f5", roughness=0.4),
    "door_wood": Material(name="Door wood", base_color="#8a6240", roughness=0.5, texture="polyhaven:oak_veneer_01"),
    "glass": Material(name="Glass", base_color="#ffffff", roughness=0.0, transmission=1.0),
    "concrete_grey": Material(name="Grey concrete", base_color="#9a9890", roughness=0.85),
    "ground_grass": Material(name="Grass", base_color="#55702f", roughness=0.95, texture="polyhaven:grass_ground", match_color=True),
    "placeholder": Material(name="Placeholder", base_color="#9aa4b2", roughness=0.6),
    "steel": Material(name="Brushed steel", base_color="#9a9da1", roughness=0.35, metallic=0.85),
    "brick_red": Material(
        name="Red clinker brick",
        base_color="#7a3326",
        secondary_color="#4e2620",
        roughness=0.85,
        pattern="brick",
        pattern_size=(0.24, 0.0715),
        mortar_color="#3a3532",
        texture="polyhaven:red_brick_03",
    ),
    "roof_tile": Material(
        name="Red clay roof tile",
        base_color="#a5462e",
        secondary_color="#7e3424",
        roughness=0.7,
        pattern="brick",
        pattern_size=(0.3, 0.33),
        mortar_color="#5a2a1e",
        mortar_m=0.015,
        texture="polyhaven:clay_roof_tiles",
    ),
    "roof_flat": Material(name="Bitumen flat roof", base_color="#3d3d3b", roughness=0.9),
    "wood_panel": Material(
        name="Pine panelling",
        base_color="#c0864c",
        secondary_color="#a86f3c",
        roughness=0.5,
        pattern="planks",
        pattern_size=(2.4, 0.1),
        mortar_color="#6b4526",
        mortar_m=0.004,
    ),
    "laminate_light": Material(
        name="Light laminate",
        base_color="#c9a676",
        secondary_color="#b48e5e",
        roughness=0.4,
        pattern="planks",
        pattern_size=(1.28, 0.19),
        mortar_color="#8c6c48",
        mortar_m=0.002,
    ),
    "tile_white": Material(
        name="White tile",
        base_color="#f4f4f2",
        roughness=0.2,
        pattern="tile",
        pattern_size=(0.15, 0.15),
        mortar_color="#d8d6d0",
        mortar_m=0.003,
    ),
}


class ParamTarget(_Model):
    element: Id
    field: str = Field(..., description="Field path, e.g. 'width', 'size.0', 'position.1', 'polygon.2.0'")
    scale: float = 1.0
    offset: float = Field(0.0, description="field = offset + scale * value")


class Parameter(_Model):
    """A size the user can change with a slider: it sets each target's field to offset + scale *
    value, so one slider can resize a table and move its chairs along."""

    id: Id
    name: str
    value: float
    min: float
    max: float
    step: float = Field(0.01, gt=0)
    unit: Literal["m", "deg", ""] = "m"
    targets: list[ParamTarget] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _range(self) -> Parameter:
        if not self.min < self.max:
            raise ValueError(f"parameter {self.id}: min must be below max")
        return self


class House(_Model):
    schema_version: Literal[2] = 2
    name: str = "House"
    meta: Meta = Meta()
    ground_elevation: float = Field(0.0, description="Terrain height; levels below it are basements")
    facade: Id | None = Field(
        None, description="Material of every outside wall face with no finish of its own (set_facade); unset: the exterior render"
    )
    materials: dict[Id, Material] = Field(default_factory=lambda: dict(DEFAULT_MATERIALS))
    levels: list[Level] = Field(..., min_length=1)
    roofs: list[Roof] = []
    panels: list[Panel] = []
    cameras: list[Camera] = []
    parameters: list[Parameter] = Field([], description="Sliders the user can drag (add_parameter)")

    @model_validator(mode="after")
    def _check_references(self) -> House:
        errors: list[str] = []
        # Defaults are always available; the model can override or add more.
        mats = {**DEFAULT_MATERIALS, **self.materials}
        self.materials = mats

        ids: dict[str, str] = {}

        def claim(i: str, what: str) -> None:
            if i in ids:
                errors.append(f"[duplicate_id] duplicate id {i!r} ({what} and {ids[i]})")
            ids[i] = what

        def mat(ref: str | None, where: str) -> None:
            if ref is not None and ref not in mats:
                errors.append(f"[unknown_material] {where}: unknown material {ref!r}")

        mat(self.facade, "facade")
        for lv in self.levels:
            claim(lv.id, "level")
            walls = {}
            for w in lv.walls:
                claim(w.id, "wall")
                walls[w.id] = w
                if w.length < 1e-3:
                    errors.append(f"[zero_length] wall {w.id}: zero length")
                mat(w.finish.left, f"wall {w.id}")
                mat(w.finish.right, f"wall {w.id}")
            for o in lv.openings:
                claim(o.id, "opening")
                w = walls.get(o.wall_id)
                if w is None:
                    errors.append(f"[unknown_wall] opening {o.id}: unknown wall {o.wall_id!r}")
                    continue
                lo, hi = o.offset - o.width / 2, o.offset + o.width / 2
                if lo < -1e-6 or hi > w.length + 1e-6:
                    errors.append(
                        f"[opening_outside_wall] opening {o.id}: spans {lo:.2f}..{hi:.2f} m but wall {w.id} is {w.length:.2f} m long"
                    )
                wh = w.height or lv.wall_height
                if o.sill_height + o.height > wh + 1e-6:
                    errors.append(f"[opening_above_wall] opening {o.id}: top {o.sill_height + o.height:.2f} m above wall height {wh:.2f} m")
                mat(o.frame_material, f"opening {o.id}")
                mat(o.leaf_material, f"opening {o.id}")
            for r in lv.rooms:
                claim(r.id, "room")
                mat(r.floor_material, f"room {r.id}")
                mat(r.ceiling_material, f"room {r.id}")
            room_ids = {r.id for r in lv.rooms}
            for f in lv.furniture:
                claim(f.id, "furniture")
                mat(f.material, f"furniture {f.id}")
                mat(f.secondary_material, f"furniture {f.id}")
                if f.room_id and f.room_id not in room_ids:
                    errors.append(f"[unknown_room] furniture {f.id}: unknown room {f.room_id!r}")
        for lv in self.levels:
            for st in lv.stairs:
                claim(st.id, "stair")
                mat(st.tread_material, f"stair {st.id}")
        for pn in self.panels:
            claim(pn.id, "panel")
            for m_ in (pn.material, pn.back_material, pn.edge_material):
                mat(m_, f"panel {pn.id}")
        for cam in self.cameras:
            claim(cam.id, "camera")
        for rf in self.roofs:
            claim(rf.id, "roof")
            for m_ in (rf.material, rf.underside_material, rf.edge_material):
                mat(m_, f"roof {rf.id}")
            if rf.kind != "face":
                try:
                    from torins_core.roofs import faces

                    faces(rf.model_dump())
                except ValueError as e:
                    errors.append(f"[roof_params] roof {rf.id}: {e}")
                continue
            if not rf.points:
                errors.append(f"[roof_params] roof {rf.id}: a face roof needs points")
                continue
            n = rf.normal
            if abs(n[2]) < 0.05:
                errors.append(f"[roof_vertical] roof {rf.id}: face is vertical (use a wall)")
            p0 = rf.points[0]
            for q in rf.points[1:]:
                dist = abs(sum(n[k] * (q[k] - p0[k]) for k in range(3)))
                if dist > 0.02:
                    errors.append(f"[roof_not_planar] roof {rf.id}: points are not planar ({dist:.3f} m off); split it into faces")
                    break
        if errors:
            raise ValueError("invalid house model:\n  - " + "\n  - ".join(errors))
        return self


SCHEMA_VERSION = 2


def migrate(data: dict) -> dict:
    """Bring an older model dict up to the current schema version (in place, returned)."""
    v = data.get("schema_version", 1)
    if v > SCHEMA_VERSION:
        raise ValueError(f"model is schema v{v}; this Torins understands up to v{SCHEMA_VERSION}")
    if v == 1:  # housegen prototype: v2 only adds optional fields
        data["schema_version"] = 2
    return data


def validate(data: dict) -> House:
    return House.model_validate(migrate(data))


def load(path: str) -> House:
    import json

    with open(path, encoding="utf-8") as fh:
        return validate(json.load(fh))
