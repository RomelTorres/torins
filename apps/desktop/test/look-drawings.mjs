// Screenshots of the Drawings view (read only): node test/look-drawings.mjs PROJECT OUTDIR [drawing]
import { _electron as electron } from "playwright";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
const [project, out, drawing = "plan-EG"] = process.argv.slice(2);
const data = mkdtempSync(join(tmpdir(), "torins-look-")); // never touch the user's app state
const app = await electron.launch({ args: [resolve("out/main/index.js"), "--project", resolve(project)], env: { ...process.env, TORINS_AGENTS: "none", TORINS_USER_DATA: data } });
try {
  const win = await app.firstWindow();
  await win.setViewportSize({ width: 1400, height: 900 });
  await win.waitForSelector('[data-testid="status"][data-tone="ok"]', { timeout: 90000 });
  await win.click('[data-testid="view-drawings"]');
  await win.click(`[data-testid="drawing-item"][data-id="${drawing}"]`);
  await win.waitForSelector("svg.torins-drawing", { timeout: 20000 });
  await win.waitForTimeout(800);
  await win.screenshot({ path: join(out, "drawing.png") });
  if (await win.locator('[data-testid="drawing-scan"]').count()) {
    await win.click('[data-testid="drawing-scan"]');
    await win.waitForTimeout(1500);
    await win.screenshot({ path: join(out, "drawing-scan.png") });
  }
} finally {
  await app.close();
}
