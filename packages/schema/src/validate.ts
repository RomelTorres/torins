// Validator that matches torins-core (Python) exactly: same structure rules (JSON Schema) and the same
// reference/geometry checks with the same error codes. spec/fixtures keeps the two in agreement.
import { Ajv2020, type ErrorObject } from "ajv/dist/2020.js";
import { readFileSync } from "node:fs";
import type { House, Material } from "./house.js";
import { RoofError, roofFaces } from "./roofs.js";

const gen = (f: string) => JSON.parse(readFileSync(new URL(`../generated/${f}`, import.meta.url), "utf8"));

export const houseSchema = gen("house.schema.json");
export const DEFAULT_MATERIALS: Record<string, Material> = gen("default-materials.json");
export const SCHEMA_VERSION = 2;

export type ErrorCode =
  | "structure"
  | "duplicate_id"
  | "unknown_material"
  | "zero_length"
  | "unknown_wall"
  | "opening_outside_wall"
  | "opening_above_wall"
  | "unknown_room"
  | "roof_vertical"
  | "roof_not_planar"
  | "roof_params";

export interface ValidationIssue {
  code: ErrorCode;
  message: string;
  path?: string;
}

export type ValidationResult = { ok: true; house: House; issues: [] } | { ok: false; issues: ValidationIssue[] };

const ajv = new Ajv2020({ allErrors: true, useDefaults: true, strict: false });
ajv.addFormat("color", true);
const checkStructure = ajv.compile(houseSchema);

/** Bring an older model up to the current schema version (returns a copy). */
export function migrate(data: unknown): unknown {
  if (!data || typeof data !== "object" || Array.isArray(data)) return data;
  const d = structuredClone(data) as Record<string, unknown>;
  const v = (d.schema_version as number | undefined) ?? 1;
  if (v === 1) d.schema_version = 2; // housegen prototype: v2 only adds optional fields
  return d;
}

/** Validate a parsed house model. On success `house` has all defaults filled in, like the Python model. */
export function validate(data: unknown): ValidationResult {
  const v = (data as { schema_version?: number } | null)?.schema_version;
  if (typeof v === "number" && v > SCHEMA_VERSION) {
    return { ok: false, issues: [{ code: "structure", message: `model is schema v${v}; this Torins understands up to v${SCHEMA_VERSION}` }] };
  }
  const d = migrate(data);
  if (!checkStructure(d)) {
    return { ok: false, issues: (checkStructure.errors ?? []).map(structureIssue) };
  }
  const house = d as House;
  const issues = checkReferences(house);
  return issues.length ? { ok: false, issues } : { ok: true, house, issues: [] };
}

function structureIssue(e: ErrorObject): ValidationIssue {
  return { code: "structure", message: `${e.instancePath || "/"} ${e.message ?? "is invalid"}`, path: e.instancePath };
}

type P2 = [number, number];
type P3 = [number, number, number];

const dist = (a: P2, b: P2) => Math.hypot(a[0] - b[0], a[1] - b[1]);

/** Upward unit normal by Newell's method (same as Roof.normal in Python). */
export function roofNormal(p: P3[]): P3 {
  let nx = 0, ny = 0, nz = 0;
  for (let i = 0; i < p.length; i++) {
    const a = p[i]!, b = p[(i + 1) % p.length]!;
    nx += (a[1] - b[1]) * (a[2] + b[2]);
    ny += (a[2] - b[2]) * (a[0] + b[0]);
    nz += (a[0] - b[0]) * (a[1] + b[1]);
  }
  const ln = Math.hypot(nx, ny, nz) || 1;
  const n: P3 = [nx / ln, ny / ln, nz / ln];
  return n[2] >= 0 ? n : [-n[0], -n[1], -n[2]];
}

function checkReferences(h: House): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  const err = (code: ErrorCode, message: string) => issues.push({ code, message });
  const mats = { ...DEFAULT_MATERIALS, ...(h.materials ?? {}) };
  const ids = new Map<string, string>();
  const claim = (id: string, what: string) => {
    if (ids.has(id)) err("duplicate_id", `duplicate id '${id}' (${what} and ${ids.get(id)})`);
    ids.set(id, what);
  };
  const mat = (ref: string | null | undefined, where: string) => {
    if (ref != null && !(ref in mats)) err("unknown_material", `${where}: unknown material '${ref}'`);
  };

  for (const lv of h.levels) {
    claim(lv.id, "level");
    const walls = new Map<string, NonNullable<typeof lv.walls>[number]>();
    for (const w of lv.walls ?? []) {
      claim(w.id, "wall");
      walls.set(w.id, w);
      if (dist(w.start, w.end) < 1e-3) err("zero_length", `wall ${w.id}: zero length`);
      mat(w.finish?.left, `wall ${w.id}`);
      mat(w.finish?.right, `wall ${w.id}`);
    }
    for (const o of lv.openings ?? []) {
      claim(o.id, "opening");
      const w = walls.get(o.wall_id);
      if (!w) {
        err("unknown_wall", `opening ${o.id}: unknown wall '${o.wall_id}'`);
        continue;
      }
      const len = dist(w.start, w.end);
      const lo = o.offset - o.width / 2, hi = o.offset + o.width / 2;
      if (lo < -1e-6 || hi > len + 1e-6) {
        err("opening_outside_wall", `opening ${o.id}: spans ${lo.toFixed(2)}..${hi.toFixed(2)} m but wall ${w.id} is ${len.toFixed(2)} m long`);
      }
      const wh = w.height || lv.wall_height!;
      const top = (o.sill_height ?? 0) + o.height;
      if (top > wh + 1e-6) err("opening_above_wall", `opening ${o.id}: top ${top.toFixed(2)} m above wall height ${wh.toFixed(2)} m`);
      mat(o.frame_material, `opening ${o.id}`);
      mat(o.leaf_material, `opening ${o.id}`);
    }
    for (const r of lv.rooms ?? []) {
      claim(r.id, "room");
      mat(r.floor_material, `room ${r.id}`);
      mat(r.ceiling_material, `room ${r.id}`);
    }
    const roomIds = new Set((lv.rooms ?? []).map((r) => r.id));
    for (const f of lv.furniture ?? []) {
      claim(f.id, "furniture");
      mat(f.material, `furniture ${f.id}`);
      mat(f.secondary_material, `furniture ${f.id}`);
      if (f.room_id && !roomIds.has(f.room_id)) err("unknown_room", `furniture ${f.id}: unknown room '${f.room_id}'`);
    }
  }
  for (const lv of h.levels) {
    for (const st of lv.stairs ?? []) {
      claim(st.id, "stair");
      mat(st.tread_material, `stair ${st.id}`);
    }
  }
  for (const pn of h.panels ?? []) {
    claim(pn.id, "panel");
    for (const m of [pn.material, pn.back_material, pn.edge_material]) mat(m, `panel ${pn.id}`);
  }
  for (const cam of h.cameras ?? []) claim(cam.id, "camera");
  for (const rf of h.roofs ?? []) {
    claim(rf.id, "roof");
    for (const m of [rf.material, rf.underside_material, rf.edge_material]) mat(m, `roof ${rf.id}`);
    if ((rf.kind ?? "face") !== "face") {
      try {
        roofFaces(rf);
      } catch (e) {
        if (!(e instanceof RoofError)) throw e;
        err("roof_params", `roof ${rf.id}: ${e.message}`);
      }
      continue;
    }
    if (!rf.points) {
      err("roof_params", `roof ${rf.id}: a face roof needs points`);
      continue;
    }
    const pts = rf.points as P3[];
    const n = roofNormal(pts);
    if (Math.abs(n[2]) < 0.05) err("roof_vertical", `roof ${rf.id}: face is vertical (use a wall)`);
    const p0 = pts[0]!;
    for (const q of pts.slice(1)) {
      const off = Math.abs(n[0] * (q[0] - p0[0]) + n[1] * (q[1] - p0[1]) + n[2] * (q[2] - p0[2]));
      if (off > 0.02) {
        err("roof_not_planar", `roof ${rf.id}: points are not planar (${off.toFixed(3)} m off); split it into faces`);
        break;
      }
    }
  }
  return issues;
}
