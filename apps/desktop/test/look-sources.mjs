// Screenshots of the Sources view: node test/look-sources.mjs PROJECT OUTDIR [page] [photo]
import { _electron as electron } from "playwright";
import { resolve, join } from "node:path";
const [project, out, page = "d0p10", photo = "ph0"] = process.argv.slice(2);
const app = await electron.launch({ args: [resolve("out/main/index.js"), "--project", resolve(project)], env: { ...process.env, TORINS_AGENTS: "none" } });
try {
  const win = await app.firstWindow();
  await win.setViewportSize({ width: 1400, height: 900 });
  await win.waitForSelector('[data-testid="status"][data-tone="ok"]', { timeout: 90000 });
  await win.click("button:has-text('Sources')");
  await win.waitForSelector(".sources-list .source-item", { timeout: 20000 });
  await win.click(`.source-item:has-text('${page}')`);
  await win.waitForTimeout(1500);
  await win.screenshot({ path: join(out, "sources-page.png") });
  // drag a corner a little and back via undo, to check the edit path
  const c = win.locator(".plan-overlay .corner").first();
  if (await c.count()) {
    const b = await c.boundingBox();
    await win.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await win.mouse.down();
    await win.mouse.move(b.x + 30, b.y + 10, { steps: 5 });
    await win.mouse.up();
    await win.waitForSelector('[data-testid="toast-ok"]:has-text("Moved")', { timeout: 20000 });
    console.log("drag:", await win.locator('[data-testid="toast-ok"]').last().innerText());
    await win.screenshot({ path: join(out, "sources-dragged.png") });
    await win.click("button:has-text('Undo')");
    await win.waitForTimeout(1500);
  }
  await win.click(`.source-item:has-text('${photo}')`);
  await win.waitForTimeout(6000);
  await win.screenshot({ path: join(out, "sources-photo.png") });
  const view = win.locator("button:has-text('View from here in 3D')");
  if (await view.count()) {
    await view.click();
    await win.waitForTimeout(1500);
    await win.locator(".viewport").screenshot({ path: join(out, "photo-3d.png") });
  }
} finally { await app.close(); }
