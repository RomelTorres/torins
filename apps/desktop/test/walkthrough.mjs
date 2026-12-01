// Walk through a finished house and photograph it, for looking for faults: the outside from four
// corners, every room from its middle at eye height (towards its farthest corner and back), a cut
// through each level from above, each calibrated photo next to the model seen from its camera,
// and (BAKE=1) the rooms again with daylight baked in. OUTSIDE=1: the outside and cuts only.
//   node test/walkthrough.mjs HOUSE_DIR OUT_DIR
// OUT_DIR gets the pictures (numbered, named after what they show) and index.json.
import { _electron as electron } from "playwright";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const [houseArg, outArg] = process.argv.slice(2);
if (!houseArg || !outArg) throw new Error("usage: walkthrough.mjs HOUSE_DIR OUT_DIR");
const out = resolve(outArg);
mkdirSync(out, { recursive: true });
const data = mkdtempSync(join(tmpdir(), "torins-walk-"));
writeFileSync(join(data, "app.json"), JSON.stringify({ theme: "light", window: { width: 1400, height: 900, maximized: false } }));
const app = await electron.launch({
  args: [resolve("out/main/index.js"), "--project", resolve(houseArg)],
  env: { ...process.env, TORINS_USER_DATA: data, TORINS_AGENTS: "none" },
});
const tid = (id) => `[data-testid="${id}"]`;
const shots = [];
let n = 0;
try {
  const page = await app.firstWindow();
  await app.evaluate(({ BrowserWindow }) => { const w = BrowserWindow.getAllWindows()[0]; w.unmaximize(); w.setSize(1400, 900); });
  await page.waitForSelector(tid("house"), { timeout: 120000 });
  await page.waitForFunction(() => { let k = 0; window.__viewer?.scene.traverse((o) => { if (o.isMesh) k++; }); return k > 10; }, null, { timeout: 60000 });
  await page.waitForTimeout(4000); // textures
  const view = page.locator(".viewport");
  const shot = async (name, what) => {
    await page.waitForTimeout(900);
    const file = `${String(n++).padStart(3, "0")}-${name.replace(/[^\w.-]+/g, "_")}.jpg`;
    await view.screenshot({ path: join(out, file), type: "jpeg", quality: 85 });
    shots.push({ file, what });
  };
  const v = (fn, arg) => page.evaluate(fn, arg);
  const model = await page.evaluate(() => window.torins.rpc("model.get", {}));

  // outside
  await v(() => { window.__viewer.setCut(""); window.__viewer.setRoof(true); window.__viewer.frameAll(); });
  await shot("outside-overview", "whole house from the north-west");
  const pts = model.levels.flatMap((l) => (l.walls ?? []).flatMap((w) => [w.start, w.end]));
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, r = Math.max(x1 - x0, y1 - y0);
  for (const [name, dx, dy] of [["south-west", -1, -1], ["south-east", 1, -1], ["north-east", 1, 1], ["north-west", -1, 1]]) {
    await v(([a, b]) => window.__viewer.setView(a, b), [[cx + dx * r * 0.85, cy + dy * r * 0.85, 1.7], [cx, cy, 1.5]]);
    await shot(`outside-${name}`, `from the ${name} at eye height`);
  }

  // each level cut from above
  for (const l of model.levels) {
    await v((id) => window.__viewer.setCut(id), l.id);
    await v(([a, b]) => window.__viewer.setView(a, b), [[cx, cy - 0.01, (l.elevation ?? 0) + r * 1.4], [cx, cy, l.elevation ?? 0]]);
    await shot(`cut-${l.id}`, `level ${l.name ?? l.id} from above, cut`);
  }
  await v(() => { window.__viewer.setCut(""); window.__viewer.setRoof(true); });

  if (!process.env.OUTSIDE) { // OUTSIDE=1: outside views and cuts only

  // rooms from inside
  const rooms = model.levels.flatMap((l) => (l.rooms ?? []).map((rm) => ({ ...rm, z: (l.elevation ?? 0) + 1.6 })));
  const inside = async (tag) => {
    for (const rm of rooms) {
      const poly = rm.polygon ?? [];
      if (poly.length < 3) continue;
      const mx = poly.reduce((s, p) => s + p[0], 0) / poly.length, my = poly.reduce((s, p) => s + p[1], 0) / poly.length;
      const far = poly.reduce((a, p) => (Math.hypot(p[0] - mx, p[1] - my) > Math.hypot(a[0] - mx, a[1] - my) ? p : a), poly[0]);
      for (const [k, t] of [["a", far], ["b", [2 * mx - far[0], 2 * my - far[1]]]]) {
        await v(([a, b]) => window.__viewer.setView(a, b), [[mx, my, rm.z], [t[0], t[1], rm.z - 0.3]]);
        await shot(`${tag}room-${rm.name ?? rm.id}-${k}`, `${rm.name ?? rm.id}: from the middle ${k === "a" ? "towards the farthest corner" : "the other way"}`);
      }
    }
  };
  await inside("");

  // photos next to the model from their cameras
  const src = await page.evaluate(() => window.torins.rpc("sources.list", {}));
  for (const ph of src.photos.filter((p) => p.camera)) {
    await v((c) => window.__viewer.viewFromPhoto(c), ph.camera);
    await shot(`photo-${ph.id}-model`, `the model from photo ${ph.id}'s camera (compare with ${ph.image})`);
    shots[shots.length - 1].photo = ph.image;
  }

  if (process.env.BAKE) {
    await v(() => window.__viewer.frameAll());
    await page.locator(tid("tool-bake")).click();
    await page.waitForSelector(`text=Daylight is baked into the view.`, { timeout: 600000 });
    await inside("baked-");
  }
  }
} finally {
  writeFileSync(join(out, "index.json"), JSON.stringify(shots, null, 1));
  console.log(`${shots.length} pictures in ${out}`);
  await app.close();
}
