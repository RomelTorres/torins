/* Generated from generated/house.schema.json by scripts/gen-types.mjs. Do not edit. */

export interface House {
  cameras?: Camera[];
  /**
   * Material of every outside wall face with no finish of its own (set_facade); unset: the exterior render
   */
  facade?: string | null;
  /**
   * Terrain height; levels below it are basements
   */
  ground_elevation?: number;
  /**
   * @minItems 1
   */
  levels: [Level, ...Level[]];
  materials?: {
    [k: string]: Material;
  };
  meta?: Meta;
  name?: string;
  panels?: Panel[];
  /**
   * Sliders the user can drag (add_parameter)
   */
  parameters?: Parameter[];
  roofs?: Roof[];
  schema_version?: 2;
}
/**
 * A named viewpoint, e.g. matching a photo of the real house.
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Camera".
 */
export interface Camera {
  id: string;
  /**
   * Focal length on a 36 mm sensor (phone main camera ~ 26)
   */
  lens_mm?: number;
  /**
   * @minItems 3
   * @maxItems 3
   */
  position: [number, number, number];
  /**
   * @minItems 3
   * @maxItems 3
   */
  target: [number, number, number];
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Level".
 */
export interface Level {
  elevation?: number;
  /**
   * Holes in this level's floors (stair wells); also cut from the ceilings below
   */
  floor_openings?: [number, number][][];
  furniture?: FurnitureItem[];
  id: string;
  name?: string;
  openings?: Opening[];
  rooms?: Room[];
  stairs?: Stair[];
  wall_height?: number;
  walls?: Wall[];
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "FurnitureItem".
 */
export interface FurnitureItem {
  /**
   * Asset reference (e.g. polyhaven:<id>); None = placeholder box
   */
  asset?: string | null;
  /**
   * Free text, e.g. 'beautiful oak desk'
   */
  description: string;
  id: string;
  /**
   * Parametric shape built to `size`
   */
  kind?: "box" | "desk" | "table" | "chair" | "bed" | "sofa" | "wardrobe" | "shelf" | "cabinet";
  material?: string | null;
  /**
   * Centre of the footprint (x, y) and height above the floor (z)
   *
   * @minItems 3
   * @maxItems 3
   */
  position: [number, number, number];
  room_id?: string | null;
  /**
   * 0 = front faces -y (south); 90 = front faces +x (east)
   */
  rotation_deg?: number;
  /**
   * Upholstery, mattress, handles ...
   */
  secondary_material?: string | null;
  /**
   * Bounding box w, d, h in metres
   *
   * @minItems 3
   * @maxItems 3
   */
  size: [number, number, number];
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
}
/**
 * Where an element came from, so the UI can show it and people can check it.
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Provenance".
 */
export interface Provenance {
  confidence?: number | null;
  kind: "plan" | "photo" | "assumed" | "user" | "agent";
  note?: string | null;
  /**
   * e.g. 'd0p10 px[1062,1623]' or 'photo 0' or a chat message id
   */
  ref?: string | null;
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Opening".
 */
export interface Opening {
  frame_material?: string;
  height: number;
  hinge?: "start" | "end";
  id: string;
  leaf_material?: string;
  /**
   * Distance from wall start to the opening's centre
   */
  offset: number;
  /**
   * Unset: 90, or 0 (shut) for doors wider than 2 m
   */
  open_angle_deg?: number | null;
  /**
   * 0 for doors
   */
  sill_height?: number;
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
  /**
   * Side the leaf opens to, seen from the wall's start; unset: into the room
   */
  swing?: ("left" | "right") | null;
  type: "door" | "window" | "opening";
  wall_id: string;
  width: number;
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Room".
 */
export interface Room {
  ceiling_material?: string;
  floor_material?: string;
  id: string;
  name: string;
  /**
   * Balcony/terrace: floor only, no ceiling or lamp
   */
  outdoor?: boolean;
  /**
   * @minItems 3
   */
  polygon: [[number, number], [number, number], [number, number], ...[number, number][]];
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
}
/**
 * A stair from a level's floor up by ``rise``, along its walking line ``path`` (centre line,
 * bottom to top). The path covers one going per riser and ends one going onto the upper floor.
 * At path corners the treads turn as winders or with a landing (``turn``). See stairs.py.
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Stair".
 */
export interface Stair {
  id: string;
  /**
   * Walking line (centre), bottom to top, plan metres; ends one going onto the upper floor
   *
   * @minItems 2
   */
  path: [[number, number], [number, number], ...[number, number][]];
  railing?: "none" | "left" | "right" | "both";
  /**
   * Height from this level's floor to the top floor
   */
  rise: number;
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
  /**
   * Number of risers
   */
  steps: number;
  /**
   * Side stringers (open stairs)
   */
  stringers?: boolean;
  /**
   * open = floating treads; solid = blocks to the floor
   */
  style?: "solid" | "open";
  tread_material?: string;
  tread_thickness?: number;
  /**
   * At path corners: winders (treads fan around the corner) or a square landing
   */
  turn?: "winders" | "landing";
  width?: number;
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Wall".
 */
export interface Wall {
  /**
   * Bottom of the wall above the level floor (gable infill over a recess)
   */
  base?: number;
  /**
   * @minItems 2
   * @maxItems 2
   */
  end: [number, number];
  finish?: WallFinish;
  /**
   * Top of the wall above the level floor; defaults to wall_height
   */
  height?: number | null;
  id: string;
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
  /**
   * @minItems 2
   * @maxItems 2
   */
  start: [number, number];
  thickness?: number;
  /**
   * False for things that go through the roof (chimneys, dormer fronts)
   */
  trim_to_roof?: boolean;
}
export interface WallFinish {
  /**
   * Material of the face left of start→end; unset: the facade render outside, white paint inside
   */
  left?: string | null;
  /**
   * Material of the face right of start→end; unset: as left
   */
  right?: string | null;
}
/**
 * This interface was referenced by `undefined`'s JSON-Schema definition
 * via the `patternProperty` "^[A-Za-z0-9_\-]+$".
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Material".
 */
export interface Material {
  base_color?: string;
  /**
   * Scale the texture so its average colour is base_color (keeps the scanned surface, takes the colour: plaster, render, lawn)
   */
  match_color?: boolean;
  metallic?: number;
  mortar_color?: string;
  /**
   * Joint width in m
   */
  mortar_m?: number;
  name?: string | null;
  /**
   * Procedural pattern in world metres (no image files needed)
   */
  pattern?: "none" | "brick" | "tile" | "planks";
  /**
   * Unit width, height in m (brick 0.24 x 0.0715 = NF)
   *
   * @minItems 2
   * @maxItems 2
   */
  pattern_size?: [number, number];
  roughness?: number;
  /**
   * Second colour that units vary towards
   */
  secondary_color?: string | null;
  /**
   * A scanned PBR material, 'polyhaven:<id>' or 'ambientcg:<id>' (search_materials finds them). base_color stays the flat colour (drawings, and the fallback while the texture is missing); tint multiplies the texture
   */
  texture?: string | null;
  /**
   * Width in metres one repeat of the texture covers; None = its real size
   */
  texture_scale_m?: number | null;
  /**
   * Multiplies the texture: #ffffff = as scanned
   */
  tint?: string;
  /**
   * 1 = glass
   */
  transmission?: number;
}
export interface Meta {
  notes?: string[];
  /**
   * Plan scale used during extraction
   */
  px_per_m?: number | null;
  /**
   * Where this model came from (pdf path, page, ...)
   */
  source?: string | null;
}
/**
 * A planar solid in any orientation: dormer cheeks, canopies, fascia, anything walls can't express.
 *
 * ``points`` is one face; the solid extends ``thickness`` behind it (against the face normal,
 * which follows the right-hand rule on the point order).
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Panel".
 */
export interface Panel {
  back_material?: string | null;
  edge_material?: string;
  id: string;
  material?: string;
  /**
   * @minItems 3
   */
  points: [[number, number, number], [number, number, number], [number, number, number], ...[number, number, number][]];
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
  /**
   * Depth behind the face (a pillar or a step block: its height)
   */
  thickness?: number;
}
/**
 * A size the user can change with a slider: it sets each target's field to offset + scale *
 * value, so one slider can resize a table and move its chairs along.
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Parameter".
 */
export interface Parameter {
  id: string;
  max: number;
  min: number;
  name: string;
  step?: number;
  /**
   * @minItems 1
   */
  targets: [ParamTarget, ...ParamTarget[]];
  unit?: "m" | "deg" | "";
  value: number;
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "ParamTarget".
 */
export interface ParamTarget {
  element: string;
  /**
   * Field path, e.g. 'width', 'size.0', 'position.1', 'polygon.2.0'
   */
  field: string;
  /**
   * field = offset + scale * value
   */
  offset?: number;
  scale?: number;
}
/**
 * A roof: parametric (gable, hip, shed, flat over a rectangular ``outline``) or one
 * hand-made planar face (``kind = "face"``, its top surface as 3D ``points``).
 *
 * Walls and ceilings that reach above a roof's underside are trimmed to it, so gable walls can
 * simply be modelled taller than the roof. See roofs.py for the parameters.
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Roof".
 */
export interface Roof {
  /**
   * Set when this roof is a dormer's (add_dormer)
   */
  dormer?: Dormer | null;
  /**
   * Height of the top surface at the eaves along outline[0]-outline[1]
   */
  eave_z?: number | null;
  /**
   * gable/shed: eave height along outline[2]-outline[3]
   */
  eave_z2?: number | null;
  edge_material?: string;
  /**
   * gable over any outline: outline edges (i = outline[i]->outline[i+1]) that are gable ends; default: the wings' ends
   */
  gable_edges?: number[] | null;
  /**
   * Plan-view polygons cut out of this face (dormers, chimneys); what rises through them is not trimmed
   */
  holes?: [number, number][][];
  id: string;
  kind?: "face" | "gable" | "hip" | "shed" | "flat";
  material?: string;
  /**
   * parametric: plan rectangle the roof covers, overhangs included (hip/flat: any right-angled outline)
   */
  outline?: [[number, number], [number, number], [number, number], [number, number], ...[number, number][]] | null;
  /**
   * gable: pitch of the other side
   */
  pitch2_deg?: number | null;
  pitch_deg?: number | null;
  /**
   * face: top surface polygon (absolute z)
   */
  points?:
    | [[number, number, number], [number, number, number], [number, number, number], ...[number, number, number][]]
    | null;
  /**
   * gable with ridge_z: ridge distance from outline[0]-outline[1]
   */
  ridge_at?: number | null;
  /**
   * gable/hip: ridge height (instead of pitch_deg)
   */
  ridge_z?: number | null;
  /**
   * shed over any outline: the low edge
   */
  shed_edge?: number | null;
  /**
   * Plan-view polygons of roof windows: cut out of the roof, with glass in the roof's plane; ceilings below are still trimmed
   */
  skylights?: [number, number][][];
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
  thickness?: number;
  /**
   * Cut walls and ceilings that poke above the underside
   */
  trims?: boolean;
  underside_material?: string;
}
/**
 * How a dormer was made (add_dormer): kept on the dormer's roof, so the dormer is rebuilt when
 * its main roof changes and removed as one.
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Dormer".
 */
export interface Dormer {
  cheek_material_id?: string | null;
  /**
   * Outside face of the front, left to right from outside
   *
   * @minItems 2
   * @maxItems 2
   */
  front: [[number, number], [number, number]];
  /**
   * Top of the front above the level floor
   */
  front_height: number;
  /**
   * The hole it cuts in the main roof
   */
  hole?: [number, number][];
  kind?: "shed" | "gable";
  level_id: string;
  /**
   * The main roof it sits in
   */
  on: string;
  pitch_deg?: number | null;
  sill_height?: number | null;
  /**
   * Its front and cheek walls
   */
  walls?: string[];
  window_height?: number;
  window_width?: number;
  windows?: number;
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Meta".
 */
export interface Meta1 {
  notes?: string[];
  /**
   * Plan scale used during extraction
   */
  px_per_m?: number | null;
  /**
   * Where this model came from (pdf path, page, ...)
   */
  source?: string | null;
}
/**
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "WallFinish".
 */
export interface WallFinish1 {
  /**
   * Material of the face left of start→end; unset: the facade render outside, white paint inside
   */
  left?: string | null;
  /**
   * Material of the face right of start→end; unset: as left
   */
  right?: string | null;
}
