/* Generated from generated/house.schema.json by scripts/gen-types.mjs. Do not edit. */

export interface House {
  cameras?: Camera[];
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
  open_angle_deg?: number;
  /**
   * 0 for doors
   */
  sill_height?: number;
  /**
   * Provenance of this element
   */
  source?: Provenance | null;
  swing?: "left" | "right";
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
  left?: string;
  right?: string;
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
  texture?: string | null;
  texture_scale_m?: number;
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
  thickness?: number;
}
/**
 * One planar roof face, given by its top surface as a 3D polygon (absolute z).
 *
 * A gable roof is two faces and a valley is two faces that meet. Walls and
 * ceilings that reach above the roof's underside are trimmed to it, so gable
 * walls can simply be modelled taller than the roof.
 *
 * This interface was referenced by `House`'s JSON-Schema
 * via the `definition` "Roof".
 */
export interface Roof {
  edge_material?: string;
  /**
   * Plan-view polygons cut out of this face (dormers, skylights, chimneys)
   */
  holes?: [number, number][][];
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
  thickness?: number;
  /**
   * Cut walls and ceilings that poke above the underside
   */
  trims?: boolean;
  underside_material?: string;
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
  left?: string;
  right?: string;
}
