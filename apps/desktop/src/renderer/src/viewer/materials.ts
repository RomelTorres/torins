// house.json material specs -> three.js materials. Patterns (brick, tile, planks) are drawn on a
// canvas once per spec; the GLB's UVs are in metres, so a texture repeats at its real size.
import * as THREE from "three";
import type { Material } from "@torins/schema";

const cache = new Map<string, THREE.CanvasTexture>();

function rng(seed: number) {
  let s = seed >>> 0;
  return () => (s = (s * 1664525 + 1013904223) >>> 0) / 4294967296;
}

export function patternTexture(id: string, spec: Material): THREE.CanvasTexture {
  const key = id + JSON.stringify(spec);
  const hit = cache.get(key);
  if (hit) return hit;
  const [w, h] = (spec.pattern_size as [number, number] | undefined) ?? [0.24, 0.0715];
  const kind = spec.pattern;
  const offsets = kind === "brick" ? [0, 0.5] : kind === "tile" ? [0] : [0, 0.37, 0.74, 0.11];
  const cols = Math.max(1, Math.min(8, Math.round(1.2 / w)));
  const baseRows = offsets.length;
  const rows = baseRows * Math.max(1, Math.min(12, Math.round(1.2 / (baseRows * h))));
  const pW = cols * w, pH = rows * h; // period in metres
  const pxPerM = Math.min(1024 / pW, 2048 / pH);
  const cw = Math.round(pW * pxPerM), ch = Math.round(pH * pxPerM);
  const c = document.createElement("canvas");
  c.width = cw;
  c.height = ch;
  const g = c.getContext("2d")!;
  g.fillStyle = spec.mortar_color ?? "#b8b2a6";
  g.fillRect(0, 0, cw, ch);
  const a = new THREE.Color(spec.base_color ?? "#cccccc");
  const b = new THREE.Color(spec.secondary_color ?? spec.base_color ?? "#cccccc");
  const m = Math.max(1, (spec.mortar_m ?? 0.01) * pxPerM);
  const uw = w * pxPerM, uh = h * pxPerM;
  const rand = rng(id.length * 7919 + cw);
  for (let r = 0; r < rows; r++) {
    const off = offsets[r % baseRows]! * uw;
    for (let k = -1; k <= cols; k++) {
      const col = a.clone().lerp(b, rand()).offsetHSL(0, 0, (rand() - 0.5) * 0.04);
      g.fillStyle = "#" + col.getHexString();
      g.fillRect(off + k * uw + m / 2, r * uh + m / 2, uw - m, uh - m);
    }
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(1 / pW, 1 / pH);
  t.anisotropy = 8;
  cache.set(key, t);
  return t;
}

/** A scanned material's maps (colour in sRGB, OpenGL normal, roughness) and its real size in metres. */
export interface TexSet {
  color: THREE.Texture;
  normal: THREE.Texture;
  rough: THREE.Texture;
  size: [number, number];
  /** the colour map's average (sRGB hex): match_color scales the texture to the material's colour */
  avg?: string;
}

const perMaterial = new Map<string, THREE.Texture>();
/** The set's texture, repeating every `size` metres (the GLB's UVs are metres); one clone per use. */
function tiled(key: string, t: THREE.Texture, size: [number, number]): THREE.Texture {
  const k = `${key}|${t.uuid}|${size.join("x")}`;
  let c = perMaterial.get(k);
  if (!c) {
    c = t.clone();
    c.wrapS = c.wrapT = THREE.RepeatWrapping;
    c.repeat.set(1 / size[0], 1 / size[1]);
    c.needsUpdate = true;
    perMaterial.set(k, c);
  }
  return c;
}

/** Paints: a colour over a shared, subtle plaster surface (its bumps and roughness, not its colour). */
const isPaint = (id: string, spec: Material) => id.startsWith("paint") || /\bpaint\b/i.test(spec.name ?? "");

export function applyMaterial(
  mat: THREE.MeshStandardMaterial,
  specs: Record<string, Material>,
  tex: (assetId: string) => TexSet | null = () => null,
  paintBase: TexSet | null = null,
): void {
  const id = (mat.name || "").replace(/^hg:/, "");
  const spec = specs[id];
  if (!spec) return;
  const set = spec.texture ? tex(spec.texture) : null;
  const patterned = !set && !!spec.pattern && spec.pattern !== "none";
  mat.normalMap = mat.roughnessMap = null;
  mat.roughness = spec.roughness ?? 0.5;
  if (set) {
    const s = (spec.texture_scale_m ? [spec.texture_scale_m, spec.texture_scale_m * (set.size[1] / set.size[0])] : set.size) as [number, number];
    mat.map = tiled(id + ":c", set.color, s);
    mat.normalMap = tiled(id + ":n", set.normal, s);
    mat.roughnessMap = tiled(id + ":r", set.rough, s);
    mat.roughness = 1; // the map carries it
    mat.color = new THREE.Color(spec.tint ?? "#ffffff");
    if (spec.match_color && set.avg) {
      // texture / its average * the wanted colour (linear): the scanned surface in this colour
      const want = new THREE.Color(spec.base_color ?? "#cccccc"), avg = new THREE.Color(set.avg);
      mat.color.setRGB(want.r / Math.max(avg.r, 0.02), want.g / Math.max(avg.g, 0.02), want.b / Math.max(avg.b, 0.02));
    }
  } else {
    mat.map = patterned ? patternTexture(id, spec) : null;
    mat.color = new THREE.Color(patterned ? "#ffffff" : (spec.base_color ?? "#cccccc")); // a pattern carries the colour
    if (paintBase && isPaint(id, spec) && !(spec.transmission ?? 0)) {
      mat.normalMap = tiled("paint:n", paintBase.normal, paintBase.size);
      mat.normalScale.set(0.35, 0.35);
    }
  }
  if (set) mat.normalScale.set(1, 1);
  mat.metalness = spec.metallic ?? 0;
  if ((spec.transmission ?? 0) > 0.5) Object.assign(mat, { transparent: true, opacity: 0.18, depthWrite: false, roughness: 0.05 });
  mat.needsUpdate = true;
}
