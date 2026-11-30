// Realism check: pictures of a house once its sky and real materials have loaded.
//   node test/look-real.mjs PROJECT OUTDIR [PREFIX]
// Uses a throwaway profile (never the user's app state); the material cache is the profile's.
import { _electron as electron } from "playwright";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const [project, out = "test-results", prefix = "real"] = process.argv.slice(2);
const profile = mkdtempSync(join(tmpdir(), "torins-look-"));
const app = await electron.launch({
  args: [resolve("out/main/index.js"), "--project", resolve(project)],
  env: { ...process.env, TORINS_AGENTS: "none", TORINS_USER_DATA: profile, TORINS_ASSETS: process.env.TORINS_ASSETS || join(profile, "assets") },
});
app.process().stderr.on("data", (d) => /error|Error/.test(String(d)) && !/ozone|gles|vaapi|GPU|dbus/i.test(String(d)) && process.stderr.write(d));
try {
  const page = await app.firstWindow();
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.waitForSelector('[data-testid="status"][data-tone="ok"]', { timeout: 90000 });
  const t0 = Date.now();
  await page.waitForFunction(() => window.__viewer?.skyId && window.__viewer.texReady.size > 0, null, { timeout: 120000 });
  // and the furniture models, where the house has them
  await page.waitForFunction(() => {
    const v = window.__viewer;
    const want = v.house.levels.flatMap((l) => (l.furniture ?? []).filter((f) => f.asset));
    return want.every((f) => v.nodeOf(f.id)?.userData.hg_model === f.asset);
  }, null, { timeout: 120000 });
  await page.waitForTimeout(1500);
  console.log("sky and textures in", Date.now() - t0, "ms;", await page.evaluate(() => JSON.stringify({ sky: window.__viewer.skyId, textures: [...window.__viewer.texReady.keys()] })));
  // outside: from the south-west, then the north-east, looking at the middle of the house
  const box = await page.evaluate(() => {
    let min = [1e9, 1e9, 1e9], max = [-1e9, -1e9, -1e9];
    window.__viewer.root.traverse((o) => {
      if (!o.isMesh || o.parent?.userData?.hg_kind === "ground" || o.userData?.hg_kind === "ground") return;
      o.geometry.computeBoundingBox();
      const bb = o.geometry.boundingBox.clone().applyMatrix4(o.matrixWorld);
      min = min.map((v, i) => Math.min(v, bb.min.getComponent(i)));
      max = max.map((v, i) => Math.max(v, bb.max.getComponent(i)));
    });
    return { min, max };
  });
  const c = box.min.map((v, i) => (v + box.max[i]) / 2);
  const r = Math.max(box.max[0] - box.min[0], box.max[2] - box.min[2]);
  const views = { sw: [-0.9, 0.55, 0.9], ne: [0.9, 0.45, -0.9] };
  for (const [k, d] of Object.entries(views)) {
    await page.evaluate(({ c, r, d }) => {
      const v = window.__viewer;
      v.camera.position.set(c[0] + d[0] * r, c[1] + d[1] * r, c[2] + d[2] * r);
      v.orbit.target.set(c[0], c[1] * 0.7, c[2]);
      v.camera.fov = 45;
      v.camera.updateProjectionMatrix();
      v.orbit.update();
    }, { c, r, d });
    await page.waitForTimeout(800);
    await page.locator(".viewport").screenshot({ path: join(out, `${prefix}-${k}.png`) });
  }
  // photo mode from the last outside view: wait for enough passes, time it
  if (process.env.PHOTO !== "0") {
    await page.locator('[data-testid="tool-photo"]').click();
    const p0 = Date.now();
    await page.waitForFunction((n) => (window.__viewer.photoSamples ?? 0) >= n, Number(process.env.PHOTO || 64), { timeout: 600000, polling: 1000 });
    console.log("photo:", await page.evaluate(() => window.__viewer.photoSamples), "passes in", Date.now() - p0, "ms");
    await page.locator(".viewport").screenshot({ path: join(out, `${prefix}-photo.png`) });
    // a final render in Blender of the same view, where Blender is installed
    if (process.env.FINAL === "1" && (await page.locator('[data-testid="final-render"]').count())) {
      const f0 = Date.now();
      await page.locator('[data-testid="final-render"]').click();
      await page.waitForSelector(".toast", { hasText: "renders folder", timeout: 900000 }).catch(() => {});
      await page.waitForFunction(() => /renders folder/.test(document.body.innerText) || /could not render/.test(document.body.innerText), null, { timeout: 900000 });
      console.log("final render in", Date.now() - f0, "ms:", (await page.locator(".toast").allInnerTexts()).join(" | ").slice(0, 300));
    }
    await page.locator('[data-testid="tool-photo"]').click();
  }
  // inside: the largest room on the lowest level with rooms, eye height, looking across it
  const inside = await page.evaluate(() => {
    const h = window.__viewer.house;
    const lv = h.levels.find((l) => (l.rooms ?? []).length);
    const area = (p) => Math.abs(p.reduce((s, a, i) => s + a[0] * p[(i + 1) % p.length][1] - p[(i + 1) % p.length][0] * a[1], 0)) / 2;
    const room = [...lv.rooms].sort((a, b) => area(b.polygon) - area(a.polygon))[0];
    const xs = room.polygon.map((p) => p[0]), ys = room.polygon.map((p) => p[1]);
    return { lv: lv.elevation ?? 0, x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
  });
  await page.evaluate((q) => {
    const v = window.__viewer;
    v.setCut?.("");
    v.setRoof?.(true);
    const e = q.lv + 1.6;
    v.camera.position.set(q.x0 + 0.5, e, -(q.y0 + 0.5));
    v.orbit.target.set(q.x1 - 0.3, e - 0.3, -(q.y1 - 0.3));
    v.camera.fov = 70;
    v.camera.updateProjectionMatrix();
    v.orbit.update();
  }, inside);
  await page.waitForTimeout(800);
  await page.locator(".viewport").screenshot({ path: join(out, `${prefix}-inside.png`) });
} finally {
  await app.close();
}
