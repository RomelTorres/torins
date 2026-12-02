// Record the README's animations from the real app: numbered frames per scene, turned into GIFs by
// scripts/make_gifs.py.
//   node test/record.mjs HOUSE_JSON|HOUSE_FOLDER OUT_DIR [scene ...]
// Scenes: orbit, walk, photo, adjust, ask, plans (a house folder with a plan page: the page, the
// model over it, then the 3D view tilting up from above), agent (agent drives the installed Claude Code: logged in, and it
// spends a little of your usage). The house is copied into a fresh temporary folder first.
import { _electron as electron } from "playwright";
import { execFileSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const [houseJson, outArg, ...want] = process.argv.slice(2);
if (!houseJson || !outArg) throw new Error("usage: record.mjs HOUSE_JSON OUT_DIR [orbit walk photo agent]");
const scenes = want.length ? want : ["orbit", "walk", "photo"];
const out = resolve(outArg);
const data = mkdtempSync(join(tmpdir(), "torins-rec-"));
const house = join(data, "Sunny bungalow.house");
const venv = resolve("../../packages/core/.venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
if (statSync(houseJson).isDirectory()) cpSync(resolve(houseJson), house, { recursive: true }); // a whole house, sources and all
else execFileSync(existsSync(venv) ? venv : "python3", ["-m", "torins_core.cli", "new-project", house, "--from", resolve(houseJson)], { stdio: "inherit" });
const W = 1280, H = 800;
writeFileSync(join(data, "app.json"), JSON.stringify({ theme: "light", window: { width: W, height: H, maximized: false } }));
const app = await electron.launch({
  args: [resolve("out/main/index.js"), "--project", house],
  env: { ...process.env, TORINS_USER_DATA: data, TORINS_AGENTS: scenes.includes("agent") ? "claude" : "none" },
});
const tid = (id) => `[data-testid="${id}"]`;
const page = await app.firstWindow();
const lock = () =>
  app.evaluate(({ BrowserWindow }, [w, h]) => {
    const b = BrowserWindow.getAllWindows()[0];
    b.unmaximize();
    b.setResizable(true);
    b.setContentSize(w, h);
    b.setResizable(false);
  }, [W, H]);
await lock();
await page.waitForSelector(tid("house"), { timeout: 120000 });
await page.waitForFunction(() => { let k = 0; window.__viewer?.scene.traverse((o) => { if (o.isMesh) k++; }); return k > 10; }, null, { timeout: 60000 });
await page.waitForTimeout(Number(process.env.REC_SETTLE_S || 5) * 1000); // textures and sky (longer when they still download)
const v = (fn, arg) => page.evaluate(fn, arg);
const view = (at, look) => v(([a, b]) => window.__viewer.setView(a, b), [at, look]);
const frames = (name) => {
  const dir = join(out, name);
  mkdirSync(dir, { recursive: true });
  let k = 0;
  return async (wait = 60) => {
    await page.waitForTimeout(wait);
    const [w, h] = await page.evaluate(() => [window.innerWidth, window.innerHeight]);
    if (w !== W || h !== H) {
      await lock(); // a window manager may grow it
      await page.waitForTimeout(500);
    }
    await page.screenshot({ path: join(dir, `${String(k++).padStart(4, "0")}.png`) });
  };
};
const lerp = (a, b, t) => a.map((x, i) => x + (b[i] - x) * t);
const ease = (t) => t * t * (3 - 2 * t);

try {
  const model = await v(() => window.torins.rpc("model.get", {}));
  const pts = model.levels.flatMap((l) => (l.walls ?? []).flatMap((w) => [w.start, w.end]));
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  const c = [(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2];
  const r = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));

  if (scenes.includes("orbit")) {
    const shot = frames("orbit");
    const n = 120;
    for (let i = 0; i < n; i++) {
      const a = -2.2 + (i / n) * Math.PI * 2;
      await view([c[0] + Math.cos(a) * r * 1.05, c[1] + Math.sin(a) * r * 1.05, r * 0.45], [c[0], c[1], 0.5]);
      await shot(i === 0 ? 1500 : 40);
    }
  }

  if (scenes.includes("plans")) {
    const shot = frames("plans");
    await page.locator(tid("view-sources")).click();
    await page.locator(tid("source-item")).first().click();
    await page.waitForTimeout(2500);
    { // zoom into the drawing: the sheet around it is mostly paper
      const b = await page.locator(".zoom-box svg, .zoom-box img").first().boundingBox();
      await page.mouse.move(b.x + b.width * 0.47, b.y + b.height * 0.46);
      for (let i = 0; i < 3; i++) { await page.mouse.wheel(0, -120); await page.waitForTimeout(80); }
      await page.waitForTimeout(800);
    }
    const model = page.getByRole("button", { name: "Model", exact: true });
    await model.click(); // the plan alone
    for (let i = 0; i < 14; i++) await shot(i ? 100 : 1500);
    await model.click(); // the model over it
    for (let i = 0; i < 20; i++) await shot(i ? 100 : 800);
    await page.locator(tid("view-3d")).click();
    await v(() => window.__viewer.setRoof(false));
    const top = [c[0], c[1] - 0.01, r * 1.35], lookAt = [c[0], c[1], 0];
    await view(top, lookAt);
    for (let i = 0; i < 10; i++) await shot(i ? 100 : 2500);
    const end = [c[0] - r * 0.62, c[1] - r * 0.88, r * 0.36]; // from the south-west: the windows and the front
    const n = 50;
    for (let i = 0; i <= n; i++) {
      if (i === Math.round(n * 0.6)) await v(() => window.__viewer.setRoof(true));
      await view(lerp(top, end, ease(i / n)), lerp(lookAt, [c[0], c[1], 0.8], ease(i / n)));
      await shot(40);
    }
    for (let i = 0; i < 12; i++) await shot(100);
  }

  if (scenes.includes("shots")) {
    // stills for the website's guides: out/shots/<name>.png
    const dir = join(out, "shots");
    mkdirSync(dir, { recursive: true });
    const still = async (name, wait = 800) => { await page.waitForTimeout(wait); await page.screenshot({ path: join(dir, `${name}.png`) }); };
    const esc = () => page.keyboard.press("Escape");
    await page.locator(tid("view-sources")).click();
    await page.locator(tid("source-item")).first().click();
    await page.waitForTimeout(2500);
    {
      const b = await page.locator(".zoom-box svg, .zoom-box img").first().boundingBox();
      await page.mouse.move(b.x + b.width * 0.47, b.y + b.height * 0.46);
      for (let i = 0; i < 3; i++) { await page.mouse.wheel(0, -120); await page.waitForTimeout(80); }
    }
    await still("sources", 1200);
    await page.locator(tid("view-3d")).click();
    await view([c[0] - r * 0.62, c[1] - r * 0.88, r * 0.36], [c[0], c[1], 0.8]);
    await page.locator(tid("tab-history")).click();
    await still("history", 2500);
    await page.locator(tid("export")).click();
    await still("export");
    await esc();
    await page.locator(tid("settings")).click();
    await page.locator(tid("open-help")).click();
    await still("help");
    await esc();
    await page.locator(tid("agent-settings")).click();
    await page.locator(tid("connect-other")).click();
    await page.locator(tid("connect-dialog")).waitFor({ timeout: 15000 });
    // no home folder (a user name) or temporary folder in a published picture
    await page.evaluate(() => {
      const w = document.createTreeWalker(document.querySelector('[data-testid="connect-dialog"]'), NodeFilter.SHOW_TEXT);
      for (let n = w.nextNode(); n; n = w.nextNode())
        n.nodeValue = n.nodeValue.replace(/(\/home|\/Users)\/[^"\s]*\/(bin\/python[\d.]*)/g, "~/…/$2").replace(/\/home\/[^/"\s]+|\/Users\/[^/"\s]+|C:\\Users\\[^\\"\s]+/g, "~").replace(/\/tmp\/torins-rec-[^/"\s]+/g, "~/Torins");
    });
    await still("connect");
    await esc();
  }

  if (scenes.includes("walk")) {
    // in through the front door, the hall, the kitchen, the living room, out onto the terrace
    const path = [
      [[-4, 5.75, 1.3], [3, 5.75, 1.3]],
      [[-0.6, 5.75, 1.6], [3, 5.75, 1.5]],
      [[1.8, 5.75, 1.6], [6, 5.8, 1.4]],
      [[5.2, 5.6, 1.6], [12, 5.6, 1.3]],
      [[8.3, 5.3, 1.6], [13, 7.5, 1.2]],
      [[10.4, 6.6, 1.6], [10.5, 11, 1.1]],
      [[10.4, 10.0, 1.6], [10.4, 14, 1.2]],
      [[10.4, 13.5, 2.4], [9, 4, 1.4]],
    ];
    await v(() => window.__viewer.setRoof(true));
    const shot = frames("walk");
    for (let s = 0; s < path.length - 1; s++) {
      const steps = 28;
      for (let i = 0; i < steps; i++) {
        const t = ease(i / steps);
        await view(lerp(path[s][0], path[s + 1][0], t), lerp(path[s][1], path[s + 1][1], t));
        await shot(s === 0 && i === 0 ? 1200 : 40);
      }
    }
    for (let i = 0; i < 12; i++) await shot(60);
  }

  if (scenes.includes("photo")) {
    await view([15.5, 15.5, 2.0], [9.5, 8.5, 1.4]); // the terrace in the sun: a photo converges fast outdoors
    await page.waitForTimeout(1500);
    const shot = frames("photo");
    await shot(100);
    await page.locator(tid("tool-photo")).click();
    for (let i = 0; i < 60; i++) await shot(400);
    await page.locator(tid("tool-photo")).click().catch(() => {});
  }

  if (scenes.includes("adjust")) {
    // a slider made by the assistant: the dining table grows and its chairs move along
    const t4 = "table_r_living_4";
    const add = (args) => v((a) => window.torins.rpc("edit.run", { tool: "add_parameter", args: a }), args);
    await add({ name: "Dining table length", min: 1.2, max: 2.8, targets: [
      { element: t4, field: "size.0" },
      { element: "chair_r_living_5", field: "position.0", scale: -0.3 }, { element: "chair_r_living_7", field: "position.0", scale: -0.3 },
      { element: "chair_r_living_6", field: "position.0", scale: 0.3 }, { element: "chair_r_living_8", field: "position.0", scale: 0.3 },
    ] });
    await add({ name: "Terrace door width", min: 1.6, max: 3.2, targets: [{ element: "terrace_door", field: "width" }] });
    await add({ name: "Roof pitch", unit: "deg", min: 15, max: 45, step: 1, targets: [{ element: "roof", field: "pitch_deg" }] });
    await page.locator(tid("tab-adjust")).click();
    await v(() => window.__viewer.setCut("L0"));
    await view([12.4, 1.2, 7.5], [12.4, 6.8, 0.2]);
    const shot = frames("adjust");
    const slide = async (value) =>
      page.locator(`${tid("slider-param_dining_table_length")}`).evaluate((el, x) => {
        const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
        set.call(el, String(x));
        el.dispatchEvent(new Event("input", { bubbles: true }));
      }, value);
    await shot(2500);
    for (let i = 0; i <= 48; i++) {
      const tt = i / 48;
      await slide(+(1.8 + Math.sin(tt * Math.PI * 2) * 0.8 * (tt < 0.5 ? 1 : 0.6)).toFixed(2));
      await shot(140);
    }
    for (let i = 0; i < 6; i++) await shot(200);
  }

  if (scenes.includes("ask")) {
    // the assistant's questions before a build, answers to click
    await view([c[0] + r * 0.75, c[1] - r * 0.85, r * 0.5], [c[0], c[1], 0.8]);
    const dir = join(house, ".torins", "requests");
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, `${Date.now()}-rec.json`), JSON.stringify({ kind: "ask", id: "rec", questions: [
      { question: "The plans show one floor. Is there an attic room under the roof?", options: ["No, just storage", "Yes, one room", "Yes, two rooms"], recommended: 0 },
      { question: "No elevation shows the roof. Which shape is it?", options: ["Hip", "Gable", "Flat"], recommended: 0 },
      { question: "The kitchen is drawn 4.2 m wide but labelled 3.9 m. Which is right?", options: ["The drawing", "The label"], recommended: 1 },
    ] }));
    await page.waitForSelector(tid("ask"), { timeout: 20000 });
    const shot = frames("ask");
    await shot(1500);
    await page.locator(tid("ask-0-1")).click();
    await shot(400);
  }

  if (scenes.includes("agent")) {
    // click a wall in the living room, send it to the agent, ask, and film until the change lands
    await view([13.3, 4.1, 1.6], [7.2, 7.6, 1.3]);
    await page.waitForTimeout(1500);
    const shot = frames("agent");
    const box = await page.locator(".viewport").boundingBox();
    for (const [fx, fy] of [[0.3, 0.4], [0.25, 0.35], [0.35, 0.45], [0.2, 0.4]]) {
      await page.mouse.click(box.x + box.width * fx, box.y + box.height * fy);
      await page.waitForTimeout(500);
      const kind = await page.locator(tid("inspector")).getAttribute("data-kind").catch(() => "");
      if (kind === "wall") break;
    }
    await shot(400);
    const termText = () => page.locator(".term:visible .xterm-rows").innerText().catch(() => "");
    const n0 = await page.locator(".history li").count();
    await page.locator(tid("send-selection")).click();
    await page.waitForSelector(".term .xterm-rows", { timeout: 30000 });
    for (let i = 0; i < 40 && (await page.locator(".dock-busy").count()); i++) {
      await shot(800);
      if (/trust this folder/i.test(await termText())) {
        await page.locator(".term:visible .xterm-helper-textarea").focus();
        await page.keyboard.press("ArrowDown");
        await page.keyboard.press("Enter");
        await page.waitForTimeout(2000);
      }
    }
    await page.locator(".term:visible .xterm-helper-textarea").focus();
    for (const ch of "paint this wall sage green") {
      await page.keyboard.type(ch);
      await shot(30);
    }
    await page.keyboard.press("Enter");
    const t0 = Date.now();
    let done = 0;
    while (Date.now() - t0 < 240000) {
      await shot(700);
      const changed = await page.evaluate((n) => document.querySelectorAll(".history li").length > n, n0);
      if (changed && !done) done = Date.now();
      if (done && Date.now() - done > 9000) break;
    }
    for (let i = 0; i < 6; i++) await shot(400);
  }
} finally {
  console.log(`frames in ${out}`);
  await app.close();
}
