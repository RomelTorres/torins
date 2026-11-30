// Pictures of the whole house from a few angles: node test/look-roof.mjs PROJECT OUTDIR PREFIX
import { _electron as electron } from "playwright";
import { resolve, join } from "node:path";
const [project, out, prefix] = process.argv.slice(2);
const app = await electron.launch({ args: [resolve("out/main/index.js"), "--project", resolve(project)], env: { ...process.env, TORINS_AGENTS: "none" } });
try {
  const page = await app.firstWindow();
  await page.setViewportSize({ width: 1300, height: 900 });
  await page.waitForSelector('[data-testid="status"][data-tone="ok"]', { timeout: 90000 });
  await page.waitForFunction(() => { let n = 0; window.__viewer?.scene.traverse((o) => { if (o.isMesh) n++; }); return n > 10; }, null, { timeout: 30000 });
  const views = { sw: [-9, -11, 9], ne: [16, 22, 11], w: [-14, 6, 5] };
  for (const [k, pos] of Object.entries(views)) {
    await page.evaluate((pos) => { const v = window.__viewer; v.camera.position.set(pos[0], pos[2], -pos[1]); v.orbit.target.set(3, 4.5, -6); v.camera.fov = 45; v.camera.updateProjectionMatrix(); v.orbit.update(); }, pos);
    await page.waitForTimeout(500);
    await page.locator(".viewport").screenshot({ path: join(out, `${prefix}-${k}.png`) });
  }
} finally { await app.close(); }
