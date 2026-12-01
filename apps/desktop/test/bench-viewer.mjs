// Viewer benchmark (not part of the suite): load times, frame times, photo-mode passes.
//   node test/bench-viewer.mjs PROJECT
import { _electron as electron } from "playwright";
import { resolve, join } from "node:path";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
const [project] = process.argv.slice(2);
const profile = mkdtempSync(join(tmpdir(), "torins-bench-"));
const t0 = Date.now();
const app = await electron.launch({ args: [resolve("out/main/index.js"), "--project", resolve(project)], env: { ...process.env, TORINS_AGENTS: "none", TORINS_USER_DATA: profile } });
try {
  const page = await app.firstWindow();
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.waitForSelector('[data-testid="status"][data-tone="ok"]', { timeout: 90000 });
  const tModel = Date.now() - t0;
  await page.waitForFunction(() => window.__viewer?.skyId, null, { timeout: 120000 });
  const tReal = Date.now() - t0;
  const info = await page.evaluate(() => { const r = window.__viewer.renderer.info; let tris = 0, meshes = 0; window.__viewer.scene.traverse((o) => { if (o.isMesh && o.geometry?.index == null && o.geometry?.attributes?.position) { meshes++; tris += o.geometry.attributes.position.count / 3; } }); return { meshes, tris: Math.round(tris), textures: r.memory.textures, calls: r.render.calls }; });
  // frame times: orbit slowly for 3 s, read rAF intervals
  const frames = (label) => page.evaluate(async (label) => {
    const v = window.__viewer, ts = [];
    const start = performance.now();
    await new Promise((done) => { const step = (t) => { ts.push(t); v.orbit.rotateLeft?.(0.004); if (t - start < 3000) requestAnimationFrame(step); else done(); }; requestAnimationFrame(step); });
    const d = ts.slice(1).map((t, i) => t - ts[i]).sort((a, b) => a - b);
    return `${label}: ${(d.length / 3).toFixed(0)} fps, median ${d[d.length >> 1].toFixed(1)} ms, p95 ${d[Math.floor(d.length * 0.95)].toFixed(1)} ms`;
  }, label);
  console.log(`model shown ${tModel} ms, sky+textures ${tReal} ms after launch;`, JSON.stringify(info));
  console.log(await frames("outside, GTAO on"));
  await page.evaluate(() => { window.__viewer.gtao.enabled = false; });
  console.log(await frames("outside, GTAO off"));
  await page.evaluate(() => { window.__viewer.gtao.enabled = true; });
  await page.locator('[data-testid="tool-walk"]').click();
  await page.waitForTimeout(1500);
  console.log(await frames("walking inside"));
  await page.keyboard.press("Escape");
  await page.locator('[data-testid="tool-overview"]').click();
  await page.waitForTimeout(1200);
  await page.locator('[data-testid="tool-photo"]').click();
  const p0 = Date.now();
  await page.waitForFunction(() => window.__viewer.photoSamples >= 1, null, { timeout: 120000 });
  const firstPass = Date.now() - p0;
  await page.waitForFunction(() => window.__viewer.photoSamples >= 50, null, { timeout: 300000, polling: 250 });
  console.log(`photo: first pass after ${firstPass} ms, 50 passes after ${Date.now() - p0} ms`);
} finally { await app.close(); }
