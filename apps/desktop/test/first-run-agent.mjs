// The S4 acceptance run, scripted: from a plan PDF on the desktop to walking through a first
// model, through the first-run steps on Home and a real agent, without typing a tool name or an id.
//   TORINS_E2E_AGENT=opencode node test/first-run-agent.mjs [outDir] [minutes]
// The plan is the sample house's own floor plan (Torins drawing, with dimensions and a scale bar),
// so the result can be compared with the house it was drawn from.
import { _electron as electron } from "playwright";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const agent = process.env.TORINS_E2E_AGENT || "opencode";
const outDir = resolve(process.argv[2] || "test-results");
const minutes = Number(process.argv[3] || 45);
const fail = (msg) => { throw new Error(`first-run: ${msg}`); };
const tid = (id) => `[data-testid="${id}"]`;
mkdirSync(outDir, { recursive: true });

const profile = mkdtempSync(join(tmpdir(), "torins-first-run-"));
const libraryDir = join(profile, "Houses");
const desktop = join(profile, "Desktop");
mkdirSync(join(profile, "data"), { recursive: true });
mkdirSync(desktop, { recursive: true });
writeFileSync(join(profile, "data", "app.json"), JSON.stringify({ theme: "light", window: { width: 1400, height: 900, maximized: false } }));

// the plan PDF "on the desktop"
const core = resolve("../../packages/core");
const pdf = join(desktop, "Bungalow plans.pdf");
execFileSync("uv", ["run", "--project", core, "python", "-c", `
import json, sys, tempfile
from pathlib import Path
from torins_core.project import Project
from torins_core import drawings as D
m = json.loads(Path("${resolve("../../examples/simple_house.json")}").read_text())
for lv in m["levels"]: lv["furniture"] = []
pj = Project.create(Path(tempfile.mkdtemp()) / "src.house", m)
svg, _ = D.render_id(pj, D.definitions(pj)[0]["id"])
Path(sys.argv[1]).write_bytes(D.to_pdf([svg]))
`, pdf], { stdio: "inherit" });
const reference = JSON.parse(execFileSync("node", ["-e", `const m=require("${resolve("../../examples/simple_house.json")}");console.log(JSON.stringify({walls:m.levels.reduce((n,l)=>n+(l.walls||[]).length,0),rooms:m.levels.reduce((n,l)=>n+(l.rooms||[]).length,0),openings:m.levels.reduce((n,l)=>n+(l.openings||[]).length,0)}))`]).toString());

const app = await electron.launch({
  args: [resolve("out/main/index.js")],
  env: { ...process.env, TORINS_AGENTS: agent, TORINS_USER_DATA: join(profile, "data"), TORINS_LIBRARY: libraryDir },
});
app.process().stderr.on("data", (d) => process.stderr.write(d));
const t0 = Date.now();
try {
  const page = await app.firstWindow();
  const shot = (name) => page.screenshot({ path: join(outDir, `fr-${name}.png`) }).catch(() => {});
  const termText = () => page.locator(".term:visible .xterm-rows").innerText().catch(() => "");

  // 1 the plans: dropped on the window (the test hook stands in for a real drag: synthetic files have no path)
  await page.waitForSelector(tid("first-run"), { timeout: 90000 });
  await page.evaluate((p) => window.__torinsDrop([p]), pdf);
  await page.waitForSelector(`${tid("first-files")} .first-files li`, { timeout: 10000 });
  // 2 the assistant
  const opt = page.locator(`${tid("first-agent-option")}[data-agent="${agent}"] input`);
  if (await opt.isDisabled()) fail(`${agent} is not installed`);
  await opt.check();
  await shot("1-steps");
  // 3 build
  await page.locator(tid("first-build")).click();
  await page.waitForSelector(tid("house"), { timeout: 120000 });
  const name = await page.locator(tid("house-name")).innerText();
  if (name !== "Bungalow plans") fail(`the house should be named after the file, got "${name}"`);
  // the agent starts by itself and gets the request in its input; the user only presses Enter
  await page.waitForSelector(".term .xterm-rows", { timeout: 60000 });
  let asked = false;
  for (let i = 0; i < 90 && !asked; i++) {
    await page.waitForTimeout(1000);
    const txt = (await termText()).replace(/\s+/g, " ");
    if (/trust (this|the) folder|do you trust/i.test(txt)) {
      await page.locator(".term:visible .xterm-helper-textarea").focus();
      await page.keyboard.press("Enter");
    }
    asked = /Build my house from these plans/.test(txt);
  }
  if (!asked) { await shot("2-not-asked"); fail(`the build request never reached ${agent}'s input:\n${await termText()}`); }
  await shot("2-asked");
  await page.locator(".term:visible .xterm-helper-textarea").focus();
  await page.keyboard.press("Enter");
  console.log(`asked ${agent} after ${Math.round((Date.now() - t0) / 1000)} s`);

  // done when the model has walls and rooms and the agent has gone quiet for a while
  const state = () => page.evaluate(async () => {
    const m = await window.torins.rpc("model.get", {});
    const n = (k) => m.levels.reduce((s, l) => s + (l[k] ?? []).length, 0);
    return { walls: n("walls"), rooms: n("rooms"), openings: n("openings"), roofs: (m.roofs ?? []).length, levels: m.levels.length };
  });
  let last = "", quietSince = Date.now(), s = await state();
  const deadline = t0 + minutes * 60000;
  for (let tick = 0; Date.now() < deadline; tick++) {
    await page.waitForTimeout(10000);
    s = await state();
    const screen = await termText();
    if (screen !== last) { last = screen; quietSince = Date.now(); }
    if (tick % 6 === 0) console.log(`${Math.round((Date.now() - t0) / 60000)} min`, JSON.stringify(s));
    if (s.walls >= 3 && s.rooms >= 1 && Date.now() - quietSince > 90000) break;
  }
  await shot("3-built");
  console.log("model:", JSON.stringify(s), "sample:", JSON.stringify(reference));
  console.log("history:", JSON.stringify(await page.evaluate(async () => (await window.torins.rpc("history.log", { limit: 60 })).entries.map((e) => e.message))));
  console.log("terminal:", (await termText()).replace(/\s+/g, " ").slice(-800));
  if (s.walls < 3 || s.rooms < 1) fail(`no model after ${minutes} min: ${JSON.stringify(s)}`);

  // walk through it
  await page.locator(tid("tool-walk")).click();
  await page.waitForTimeout(2500);
  await shot("4-walk");
  console.log(`first-run: ok in ${Math.round((Date.now() - t0) / 60000)} min`);
} finally {
  await app.close();
}
