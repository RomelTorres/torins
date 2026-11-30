// Roof faces from parameters: the same rules as torins_core/roofs.py (keep them in step).
import type { Roof } from "./house.js";

type P2 = [number, number];
type P3 = [number, number, number];

export class RoofError extends Error {}

const rad = (d: number) => (d * Math.PI) / 180;
const add = (a: P2, b: P2): P2 => [a[0] + b[0], a[1] + b[1]];
const mul = (a: P2, k: number): P2 => [a[0] * k, a[1] * k];
const sub = (a: P2, b: P2): P2 => [a[0] - b[0], a[1] - b[1]];
const len = (a: P2) => Math.hypot(a[0], a[1]);
const p3 = (p: P2, z: number): P3 => [p[0], p[1], z];

function rect(outline: P2[] | null | undefined) {
  if (!outline || outline.length !== 4) throw new RoofError("outline needs 4 corners (a rectangle)");
  const [a, b, c, d] = outline as [P2, P2, P2, P2];
  const ab = sub(b, a), ad = sub(d, a);
  const la = len(ab), ls = len(ad);
  if (la < 0.1 || ls < 0.1) throw new RoofError("outline is too small");
  const u = mul(ab, 1 / la), v = mul(ad, 1 / ls);
  if (Math.abs(u[0] * v[0] + u[1] * v[1]) > 0.02 || len(sub(add(add(a, ab), ad), c)) > 0.02)
    throw new RoofError("outline must be a rectangle (corners in order)");
  return { a, u, v, length: la, span: ls };
}

/** Top-surface faces of any roof (throws RoofError when the parameters don't make a roof). */
export function roofFaces(rf: Roof): P3[][] {
  const kind = rf.kind ?? "face";
  if (kind === "face") {
    if (!rf.points || rf.points.length < 3) throw new RoofError("a face roof needs at least 3 points");
    return [rf.points as P3[]];
  }
  let { a, u, v, length, span } = rect(rf.outline as P2[] | undefined);
  const e1 = rf.eave_z;
  if (e1 == null) throw new RoofError(`a ${kind} roof needs eave_z`);
  const pitch = rf.pitch_deg, pitch2 = rf.pitch2_deg;
  let [A, B, C, D] = [a, add(a, mul(u, length)), add(add(a, mul(u, length)), mul(v, span)), add(a, mul(v, span))];
  if (kind === "flat") return [[A, B, C, D].map((q) => p3(q, e1))];
  if (kind === "shed") {
    let e2 = rf.eave_z2;
    if (e2 == null) {
      if (pitch == null) throw new RoofError("a shed roof needs pitch_deg or eave_z2");
      e2 = e1 + span * Math.tan(rad(pitch));
    }
    return [[p3(A, e1), p3(B, e1), p3(C, e2), p3(D, e2)]];
  }
  if (kind === "gable") {
    const e2 = rf.eave_z2 ?? e1;
    let x: number, rz: number;
    if (pitch != null) {
      const t1 = Math.tan(rad(pitch)), t2 = Math.tan(rad(pitch2 ?? pitch));
      x = (e2 - e1 + span * t2) / (t1 + t2);
      rz = e1 + x * t1;
    } else if (rf.ridge_z != null) {
      rz = rf.ridge_z;
      x = rf.ridge_at ?? span / 2;
    } else throw new RoofError("a gable roof needs pitch_deg or ridge_z");
    if (!(x > 0.05 && x < span - 0.05)) throw new RoofError(`the ridge must lie inside the outline (at ${x.toFixed(2)} m of ${span.toFixed(2)} m)`);
    if (rz <= Math.max(e1, e2) + 0.05) throw new RoofError(`the ridge (${rz.toFixed(2)} m) must be above the eaves (${e1.toFixed(2)} / ${e2.toFixed(2)} m)`);
    const RA = add(A, mul(v, x)), RB = add(B, mul(v, x));
    return [
      [p3(A, e1), p3(B, e1), p3(RB, rz), p3(RA, rz)],
      [p3(RA, rz), p3(RB, rz), p3(C, e2), p3(D, e2)],
    ];
  }
  // hip
  if (span > length) {
    [A, B, C, D] = [B, C, D, A];
    [length, span] = [span, length];
    u = mul(sub(B, A), 1 / length);
    v = mul(sub(D, A), 1 / span);
  }
  let rz: number;
  if (pitch != null) rz = e1 + (span / 2) * Math.tan(rad(pitch));
  else if (rf.ridge_z != null) rz = rf.ridge_z;
  else throw new RoofError("a hip roof needs pitch_deg or ridge_z");
  if (rz <= e1 + 0.05) throw new RoofError("the ridge must be above the eaves");
  const R1 = add(add(A, mul(u, span / 2)), mul(v, span / 2));
  const R2 = add(add(A, mul(u, length - span / 2)), mul(v, span / 2));
  if (length - span < 0.01) {
    const top = p3(mul(add(A, C), 0.5), rz);
    return ([[A, B], [B, C], [C, D], [D, A]] as [P2, P2][]).map(([p, q]) => [p3(p, e1), p3(q, e1), top]);
  }
  return [
    [p3(A, e1), p3(B, e1), p3(R2, rz), p3(R1, rz)],
    [p3(B, e1), p3(C, e1), p3(R2, rz)],
    [p3(C, e1), p3(D, e1), p3(R1, rz), p3(R2, rz)],
    [p3(D, e1), p3(A, e1), p3(R1, rz)],
  ];
}
