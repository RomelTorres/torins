// Helpers over the house model in the renderer.
import type { House } from "@torins/schema";
import type { StringKey } from "./strings";

export type Element = Record<string, unknown> & { id: string };

/** Find any element by id, like torins_core.edit._find. */
export function findElement(house: House, id: string): { coll: string; el: Element } | null {
  for (const lv of house.levels) {
    if (lv.id === id) return { coll: "levels", el: lv as unknown as Element };
    for (const coll of ["walls", "openings", "rooms", "furniture", "stairs"] as const) {
      const el = (lv[coll] as Element[] | undefined)?.find((e) => e.id === id);
      if (el) return { coll, el };
    }
  }
  for (const coll of ["roofs", "panels", "cameras"] as const) {
    const el = (house[coll] as Element[] | undefined)?.find((e) => e.id === id);
    if (el) return { coll, el };
  }
  return null;
}

export interface FieldSpec {
  key: string;
  label: StringKey;
  min: number;
  max: number;
  step: number;
  unit: string;
  /** only offer it when the element has this field (e.g. a roof's pitch or ridge height) */
  ifPresent?: boolean;
}

/** Fields the inspector offers per element kind (the selection kind from the viewer). */
export const FIELDS: Record<string, FieldSpec[]> = {
  stair: [
    { key: "width", label: "field.width", min: 0.6, max: 1.6, step: 0.05, unit: "m" },
    { key: "steps", label: "field.risers", min: 6, max: 24, step: 1, unit: "" },
    { key: "tread_thickness", label: "field.tread", min: 0.03, max: 0.12, step: 0.01, unit: "m" },
  ],
  wall: [
    { key: "height", label: "field.height", min: 0.5, max: 9, step: 0.05, unit: "m" },
    { key: "thickness", label: "field.thickness", min: 0.05, max: 0.6, step: 0.01, unit: "m" },
  ],
  window: [
    { key: "width", label: "field.width", min: 0.3, max: 4, step: 0.05, unit: "m" },
    { key: "height", label: "field.height", min: 0.3, max: 3, step: 0.05, unit: "m" },
    { key: "sill_height", label: "field.sill", min: 0, max: 2, step: 0.05, unit: "m" },
  ],
  door: [
    { key: "width", label: "field.width", min: 0.6, max: 3, step: 0.05, unit: "m" },
    { key: "height", label: "field.height", min: 1.8, max: 3, step: 0.05, unit: "m" },
  ],
  door_leaf: [{ key: "open_angle_deg", label: "field.opening", min: 0, max: 120, step: 5, unit: "°" }],
  furniture: [{ key: "rotation_deg", label: "field.rotation", min: 0, max: 359, step: 1, unit: "°" }],
  roof: [
    { key: "pitch_deg", label: "field.pitch", min: 5, max: 65, step: 0.5, unit: "°", ifPresent: true },
    { key: "pitch2_deg", label: "field.pitch2", min: 5, max: 65, step: 0.5, unit: "°", ifPresent: true },
    { key: "ridge_z", label: "field.ridge", min: 2, max: 15, step: 0.05, unit: "m", ifPresent: true },
    { key: "eave_z", label: "field.eaves", min: 0, max: 12, step: 0.05, unit: "m", ifPresent: true },
    { key: "eave_z2", label: "field.eaves2", min: 0, max: 12, step: 0.05, unit: "m", ifPresent: true },
    { key: "thickness", label: "field.thickness", min: 0.1, max: 0.6, step: 0.01, unit: "m" },
  ],
};
