// Compressing materials to KTX2 away from the app's main process (it takes seconds per material).
// Started by the app with utilityProcess.fork: it receives [material folder, output folder] pairs
// and answers "done". Or, by hand, for every material under a folder (next to their JPGs):
//   node out/main/ktx2.js <assets folder>
import { compressMaterial, materialDirs } from "./ktx2.js";

interface ParentPort {
  on(event: "message", fn: (e: { data: unknown }) => void): void;
  postMessage(message: unknown): void;
}
const port = (process as unknown as { parentPort?: ParentPort }).parentPort;

if (port) {
  port.on("message", (e) => {
    void (async () => {
      for (const [dir, out] of e.data as [string, string][]) {
        try {
          await compressMaterial(dir, out);
        } catch (err) {
          console.error(`ktx2: ${dir}: ${String(err)}`);
        }
      }
      port.postMessage("done");
    })();
  });
} else {
  const roots = process.argv.slice(2);
  if (!roots.length) {
    console.error("usage: node out/main/ktx2.js <assets folder>...");
    process.exit(2);
  }
  const dirs = roots.flatMap((r) => materialDirs(r));
  let n = 0;
  for (const dir of dirs) {
    const t0 = Date.now();
    if (await compressMaterial(dir)) console.log(`ktx2: ${dir} (${((Date.now() - t0) / 1000).toFixed(1)} s)`);
    n += 1;
  }
  console.log(`ktx2: ${n} materials up to date`);
}
