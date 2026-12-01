// Pictures of a house from given viewpoints (for checking one spot closely).
//   node test/views.mjs HOUSE_DIR OUT_DIR '[["name", [x, y, z], [tx, ty, tz]], ...]'
import { _electron as electron } from "playwright";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const [houseArg, outArg, viewsArg] = process.argv.slice(2);
if (!houseArg || !outArg || !viewsArg) throw new Error("usage: views.mjs HOUSE_DIR OUT_DIR VIEWS_JSON");
const out = resolve(outArg);
mkdirSync(out, { recursive: true });
const data = mkdtempSync(join(tmpdir(), "torins-views-"));
writeFileSync(join(data, "app.json"), JSON.stringify({ theme: "light", window: { width: 1400, height: 900, maximized: false } }));
const app = await electron.launch({ args: [resolve("out/main/index.js"), "--project", resolve(houseArg)], env: { ...process.env, TORINS_USER_DATA: data, TORINS_AGENTS: "none" } });
try {
  const page = await app.firstWindow();
  await page.waitForSelector('[data-testid="house"]', { timeout: 120000 });
  await page.waitForFunction(() => { let k = 0; window.__viewer?.scene.traverse((o) => { if (o.isMesh) k++; }); return k > 10; }, null, { timeout: 60000 });
  await page.waitForTimeout(4000);
  for (const [name, eye, target] of JSON.parse(viewsArg)) {
    await page.evaluate(([a, b]) => { window.__viewer.setCut(""); window.__viewer.setRoof(true); window.__viewer.setView(a, b); }, [eye, target]);
    await page.waitForTimeout(900);
    await page.locator(".viewport").screenshot({ path: join(out, `${name}.jpg`), type: "jpeg", quality: 85 });
  }
  console.log(`${JSON.parse(viewsArg).length} views in ${out}`);
} finally {
  await app.close();
}
