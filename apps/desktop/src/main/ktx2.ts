// Scanned materials' maps GPU-compressed: KTX2 files (Basis Universal) next to the JPGs. The
// viewer transcodes them to the graphics card's own format (BC7 / BC1 / ETC / ASTC), so they stay
// compressed in video memory (4 times less than the decoded JPGs) and load without decoding.
// On disk a little bigger than the JPGs, so they are made on the user's machine, after a
// material's first use, not shipped. Blender and the core keep reading the JPGs.
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import jpeg from "jpeg-js";
import { encodeToKTX2 } from "ktx2-encoder";

// Colour and normal maps in UASTC: ETC1S shares one codebook across the mip levels, and the small
// levels a roof or floor shows from a distance lose the joints between tiles (normals the most).
// Roughness keeps them in ETC1S, a quarter of the size.
const UASTC = { isUASTC: true, enableRDO: true, rdoQualityLevel: 1, needSupercompression: true };
const MAPS = {
  color: { ...UASTC, isSetKTX2SRGBTransferFunc: true },
  normal: { ...UASTC, isSetKTX2SRGBTransferFunc: false },
  rough: { isUASTC: false, qualityLevel: 230, compressionLevel: 2, isSetKTX2SRGBTransferFunc: false },
} as const;

const decode = async (b: Uint8Array) => {
  const r = jpeg.decode(b, { useTArray: true, formatAsRGBA: true, maxMemoryUsageInMB: 1024 });
  return { width: r.width, height: r.height, data: r.data };
};

/** The Basis encoder reports every mip level on the console, whatever its debug setting. */
async function quietly<T>(fn: () => Promise<T>): Promise<T> {
  const log = console.log;
  console.log = () => {};
  try {
    return await fn();
  } finally {
    console.log = log;
  }
}

/** Compress one material folder's maps that have no KTX2 yet (or an older one), into `out` (the
 * folder itself, or a folder in the cache for the read-only built-in set). True if it wrote any. */
export async function compressMaterial(dir: string, out = dir): Promise<boolean> {
  let wrote = false;
  for (const [map, opts] of Object.entries(MAPS)) {
    const src = join(dir, `${map}.jpg`);
    const dest = join(out, `${map}.ktx2`);
    if (!existsSync(src)) return wrote;
    if (existsSync(dest) && statSync(dest).mtimeMs >= statSync(src).mtimeMs) continue;
    const data = await quietly(() => encodeToKTX2(new Uint8Array(readFileSync(src)), {
      generateMipmap: true,
      isYFlip: true, // three uploads JPGs flipped and compressed textures as they are: same UVs for both
      imageDecoder: decode,
      enableDebug: false,
      ...opts,
    }));
    mkdirSync(out, { recursive: true });
    writeFileSync(`${dest}.tmp`, data);
    renameSync(`${dest}.tmp`, dest);
    wrote = true;
  }
  return wrote;
}

/** Material folders (those with a color.jpg) under a root such as resources/assets. */
export function materialDirs(root: string, depth = 4): string[] {
  if (!existsSync(root)) return [];
  if (existsSync(join(root, "color.jpg"))) return [root];
  if (depth === 0) return [];
  return readdirSync(root, { withFileTypes: true })
    .filter((e) => e.isDirectory())
    .flatMap((e) => materialDirs(join(root, e.name), depth - 1));
}
