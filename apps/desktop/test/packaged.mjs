// Smoke test of a packaged app (electron-builder --dir or an installed copy): it opens a house
// with only its bundled Python (no uv, no TORINS_PYTHON) and draws it.
//   node test/packaged.mjs PATH_TO_EXECUTABLE [HOUSE_DIR] [SCREENSHOT]
import { _electron as electron } from "playwright";
import { cpSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { execFileSync } from "node:child_process";

const [exe, houseArg, shotArg] = process.argv.slice(2);
if (!exe) throw new Error("usage: packaged.mjs EXECUTABLE [HOUSE_DIR] [SCREENSHOT]");
const data = mkdtempSync(join(tmpdir(), "torins-pkg-"));
writeFileSync(join(data, "app.json"), JSON.stringify({ theme: "light", window: { width: 1280, height: 800, maximized: false } }));
let house = houseArg && resolve(houseArg);
if (!house) {
  // a fresh house from the example, made by the packaged Python itself
  house = join(data, "Example.house");
  const py = process.platform === "win32" ? join(resolve(exe, ".."), "resources", "python", "python.exe")
    : process.platform === "darwin" ? join(resolve(exe, "../.."), "Resources", "python", "bin", "python3")
    : join(resolve(exe, ".."), "resources", "python", "bin", "python3");
  execFileSync(py, ["-m", "torins_core.cli", "new-project", house, "--from", resolve("../../examples/simple_house.json")], { stdio: "inherit" });
}
const env = { ...process.env, TORINS_USER_DATA: data, TORINS_AGENTS: "none" };
delete env.TORINS_PYTHON;
env.PATH = process.platform === "win32" ? env.PATH : "/usr/bin:/bin"; // no uv: the bundled Python must do
const app = await electron.launch({ executablePath: resolve(exe), args: ["--project", house], env });
// what the app says (main process and the core's stderr), for a failure
let said = "";
app.process().stdout?.on("data", (d) => (said += d));
app.process().stderr?.on("data", (d) => (said += d));
let page;
try {
  page = await app.firstWindow();
  page.on("console", (m) => (said += `[page ${m.type()}] ${m.text()}\n`));
  page.on("pageerror", (e) => (said += `[page error] ${e}\n`));
  await page.waitForSelector('[data-testid="house"]', { timeout: 120000 });
  await page.waitForFunction(() => { let k = 0; window.__viewer?.scene.traverse((o) => { if (o.isMesh) k++; }); return k > 10; }, null, { timeout: 60000 });
  await page.waitForTimeout(3000);
  if (shotArg) await page.screenshot({ path: shotArg });
  console.log("packaged: ok");
} catch (e) {
  const text = await page?.evaluate(() => document.body.innerText.slice(0, 1500)).catch(() => "(no page)");
  if (shotArg) await page?.screenshot({ path: shotArg }).catch(() => {});
  console.log("--- the window shows:\n" + text + "\n--- the app said (last 4000 chars):\n" + said.slice(-4000));
  throw e;
} finally {
  await app.close();
}
