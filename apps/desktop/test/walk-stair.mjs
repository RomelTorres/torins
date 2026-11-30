// Walk up a stair along its walking line with the real walk physics; fails unless you arrive on
// the upper floor without dropping back.   node test/walk-stair.mjs PROJECT STAIR_ID OUTDIR

import { _electron as electron } from "playwright";
import { resolve, join } from "node:path";
const [project, stairId, out] = process.argv.slice(2);
const app = await electron.launch({ args: [resolve("out/main/index.js"), "--project", resolve(project)], env: { ...process.env, TORINS_AGENTS: "none" } });
try {
  const page = await app.firstWindow();
  await page.setViewportSize({ width: 1100, height: 800 });
  await page.waitForSelector('[data-testid="status"][data-tone="ok"]', { timeout: 90000 });
  await page.waitForFunction(() => { let n = 0; window.__viewer?.scene.traverse((o) => { if (o.isMesh) n++; }); return n > 10; }, null, { timeout: 30000 });
  const res = await page.evaluate(async (stairId) => {
    const v = window.__viewer, THREE = v.camera.position.constructor;
    let st, lv;
    for (const l of v.house.levels) for (const s of l.stairs ?? []) if (s.id === stairId) { st = s; lv = l; }
    const P = st.path.map((p) => [p[0], p[1]]);
    const d0 = [P[1][0] - P[0][0], P[1][1] - P[0][1]], n0 = Math.hypot(...d0);
    const start = [P[0][0] - (d0[0] / n0) * 0.5, P[0][1] - (d0[1] / n0) * 0.5];
    v.startWalk(new THREE(start[0], lv.elevation ?? 0, -start[1]));
    const route = [start, ...P.slice(1)];
    const last = P[P.length - 1], prev = P[P.length - 2], dl = [last[0] - prev[0], last[1] - prev[1]], nl = Math.hypot(...dl);
    route.push([last[0] + (dl[0] / nl) * 0.6, last[1] + (dl[1] / nl) * 0.6]);
    const log = [], frames = [];
    v.keys.add("KeyW");
    for (let k = 1; k < route.length; k++) {
      const [tx, ty] = route[k];
      for (let i = 0; i < 2000; i++) {
        const cx = v.camera.position.x, cy = -v.camera.position.z;
        const dx = tx - cx, dy = ty - cy;
        if (Math.hypot(dx, dy) < 0.06) break;
        v.camera.rotation.set(0, Math.atan2(-dx, dy), 0, "YXZ"); // face the next point
        v.walkStep(1 / 60);
        log.push([+cx.toFixed(2), +cy.toFixed(2), +v.feetY.toFixed(3), +v.camera.position.y.toFixed(3)]);
      }
      frames.push(log.length);
    }
    v.keys.delete("KeyW");
    return { log, frames, rise: st.rise, z0: lv.elevation ?? 0 };
  }, stairId);
  const ys = res.log.map((r) => r[2]);
  const end = ys[ys.length - 1];
  const drops = ys.slice(1).filter((y, i) => y < ys[i] - 0.01).length;
  const jumps = Math.max(...ys.slice(1).map((y, i) => y - ys[i]));
  const eye = res.log.map((r) => r[3]);
  const eyeJump = Math.max(...eye.slice(1).map((y, i) => y - eye[i]));
  console.log(JSON.stringify({ frames: res.log.length, reached: end, expected: res.z0 + res.rise, drops, biggestFeetStep: +jumps.toFixed(3), biggestEyeStepPerFrame: +eyeJump.toFixed(3), last: res.log[res.log.length - 1], segEnds: res.frames }));
  if (Math.abs(end - (res.z0 + res.rise)) > 0.02 || drops) process.exitCode = 1;
  await page.waitForTimeout(300);
  await page.locator(".viewport").screenshot({ path: join(out, `walk-${stairId}-top.png`) });
} finally { await app.close(); }
