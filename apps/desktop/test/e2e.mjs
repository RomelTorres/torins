// End-to-end: launch the real app, drive the UI, assert, and save screenshots.
//   node test/e2e.mjs [project.house] [out-dir]
// Without a project, one is created from examples/simple_house.json (so CI needs no private data).
import { _electron as electron } from "playwright";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve("../..");
let [project, outDir = "test-results"] = process.argv.slice(2);
mkdirSync(outDir, { recursive: true });
if (!project) {
  project = join(mkdtempSync(join(tmpdir(), "torins-e2e-")), "Example.house");
  const uv = process.platform === "win32" ? "uv.exe" : "uv";
  execFileSync(uv, ["run", "--quiet", "--project", join(root, "packages/core"), "torins-core", "new-project", project, "--from", join(root, "examples/simple_house.json")], { stdio: "inherit" });
}

const fail = (msg) => { throw new Error(`e2e: ${msg}`); };
// A hang (seen on macOS CI) fails with where it got to, instead of running for hours.
let lastStep = "start";
const _log = console.log.bind(console);
console.log = (...a) => { lastStep = a.join(" ").slice(0, 120); _log(...a); };
const watchdog = setTimeout(() => {
  console.error(`e2e: timed out after ${process.env.E2E_TIMEOUT_MIN || 15} min; last step: ${lastStep}`);
  process.exit(1);
}, Number(process.env.E2E_TIMEOUT_MIN || 15) * 60000);
watchdog.unref();
// On a virtual display (CI) Chromium may restart its GPU process just after the window opens;
// a screenshot taken in that moment fails, so try again a few times.
const snap = async (page, path) => {
  for (let i = 0; ; i++) {
    try {
      return await page.screenshot({ path });
    } catch (e) {
      if (i >= 4 || !/capture screenshot/i.test(String(e))) throw e;
      await page.waitForTimeout(1000);
    }
  }
};
const shot = (page, name) => snap(page, join(outDir, `${name}.png`));

const agent = process.env.TORINS_E2E_AGENT; // e.g. claude: also drive a real agent (installed, logged in)
const tid = (id) => `[data-testid="${id}"]`;
const ready = (page) => page.waitForSelector(`${tid("status")}[data-tone="ok"]`, { timeout: 90000 });
// A profile and a library of our own: the test never touches the user's houses or settings.
const profile = mkdtempSync(join(tmpdir(), "torins-e2e-profile-"));
const libraryDir = join(profile, "Houses");
// The look to test: TORINS_E2E_LOOK=small-dark runs at the minimum window size in the dark theme.
const small = process.env.TORINS_E2E_LOOK === "small-dark";
mkdirSync(join(profile, "data"), { recursive: true });
writeFileSync(join(profile, "data", "app.json"), JSON.stringify({ theme: small ? "dark" : "light", window: { width: small ? 900 : 1280, height: small ? 600 : 800, maximized: false } }));
const launch = async (args = []) => {
  const a = await electron.launch({
    args: [resolve("out/main/index.js"), ...args],
    env: { ...process.env, TORINS_AGENTS: agent ?? "none", TORINS_USER_DATA: join(profile, "data"), TORINS_LIBRARY: libraryDir, TORINS_OFFLINE: "1" }, // no downloads; never start the user's agents unless asked
  });
  a.process().stderr.on("data", (d) => process.stderr.write(d));
  return a;
};

// ---------------------------------------------------------------- Home: the library of houses
{
  const home = await launch();
  try {
    const page = await home.firstWindow();
    await page.waitForSelector(tid("home-empty"), { timeout: 90000 });
    await shot(page, "0-home-empty");
    // First run: a drop goes to the first step and the name follows the file; nothing is created yet
    const firstFile = join(profile, "Our house.png");
    await snap(page, firstFile);
    await page.evaluate((p) => window.__torinsDrop([p]), firstFile);
    await page.waitForSelector(`${tid("first-files")} .first-files li`, { timeout: 10000 });
    if ((await page.locator(tid("first-name")).inputValue()) !== "Our house") fail("the first-run name should come from the file");
    if (!(await page.locator(tid("first-agent-option")).count())) fail("the first run should list the assistants");
    await shot(page, "0-first-run");
    const create = async (name) => {
      await page.locator(tid("new-house")).click();
      await page.locator(tid("prompt-input")).fill(name);
      await page.locator(tid("prompt-ok")).click();
      await ready(page);
      if ((await page.locator(tid("house-name")).innerText()) !== name) fail(`new house should be called ${name}`);
    };
    await create("First");
    if (!existsSync(join(libraryDir, "First.house", "house.json"))) fail("the new house is not in the library folder");
    await page.locator(tid("go-home")).click();
    await page.waitForSelector(`${tid("house-card")}[data-name="First"]`, { timeout: 10000 });
    await create("Second");
    await page.locator(tid("go-home")).click();
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="house-card"]').length === 2, null, { timeout: 10000 });
    mkdirSync(join(libraryDir, "Broken.house")); // a folder that is not a house: a card with its problem, not a crash
    await page.locator(`${tid("house-card")}[data-name="First"] .card-open`).click(); // switch houses without a restart
    await ready(page);
    if ((await page.locator(tid("house-name")).innerText()) !== "First") fail("opening a card should show that house");
  } finally {
    await home.close();
  }
  const again = await launch(); // the last house reopens
  try {
    const page = await again.firstWindow();
    await ready(page);
    if ((await page.locator(tid("house-name")).innerText()) !== "First") fail("the last house should reopen on start");
    await page.locator(tid("go-home")).click();
    await page.waitForSelector(tid("card-problem"), { timeout: 10000 });
    if ((await page.locator(tid("house-card")).count()) !== 3) fail("expected First, Second and the broken folder");
    await page.waitForTimeout(300);
    await shot(page, "0-home");
    // drag and drop: files dragged over the window show the overlay ...
    await page.evaluate(() => {
      const dt = new DataTransfer();
      dt.items.add(new File(["x"], "plan.png", { type: "image/png" }));
      window.dispatchEvent(new DragEvent("dragenter", { dataTransfer: dt, bubbles: true }));
    });
    await page.waitForSelector(tid("drop-overlay"), { timeout: 20000 });
    await shot(page, "0-drop");
    await page.evaluate(() => window.dispatchEvent(new DragEvent("drop", { dataTransfer: new DataTransfer(), bubbles: true, cancelable: true })));
    await page.waitForSelector(tid("drop-overlay"), { state: "detached", timeout: 20000 });
    // ... and a photo dropped on Home becomes a new house named after it, shown in Sources
    // (through the test hook: synthetic File objects carry no path)
    const dropped = join(profile, "Garden side.png");
    await snap(page, dropped);
    await page.evaluate((p) => window.__torinsDrop([p]), dropped);
    await ready(page);
    if ((await page.locator(tid("house-name")).innerText()) !== "Garden side") fail("a drop on Home should make a house named after the file");
    await page.waitForSelector(".source-item", { timeout: 20000 });
    await page.evaluate((p) => window.__torinsDrop([p]), dropped); // the same file again adds nothing
    await page.waitForTimeout(500);
    if ((await page.locator(".source-item").count()) !== 1) fail("dropping the same file twice should add it once");
    // a screenshot of a plan taken for a photo: say what it is, then take it out
    const kindOf = async () => (await page.locator(tid("source-item")).first().getAttribute("data-id")) ?? "";
    const before = await kindOf();
    await page.locator(tid("source-menu")).first().click();
    await page.locator(tid(before.startsWith("ph") ? "source-as-plan" : "source-as-photo")).click();
    await page.waitForFunction((b) => document.querySelector('[data-testid="source-item"]')?.getAttribute("data-id") !== b, before, { timeout: 10000 });
    if ((await kindOf()).startsWith("ph") === before.startsWith("ph")) fail(`switching the kind should give a new id, still ${await kindOf()}`);
    await page.locator(tid("source-menu")).first().click();
    await page.locator(tid("source-remove")).click();
    await page.locator(tid("confirm-ok")).click();
    await page.waitForSelector(tid("sources-empty"), { timeout: 10000 });
  } finally {
    await again.close();
  }
  console.log("home: ok");
}

// ---------------------------------------------------------------- one house
const app = await launch(["--project", resolve(project)]);
try {
  const page = await app.firstWindow();
  const errors = [];
  // Virtual-GPU environments (CI runners) log shader *validation* noise with an empty
  // Program Info Log; the programs still work. Real compile errors carry a non-empty log.
  const glNoise = (t) => /VALIDATE_STATUS false/.test(t) && /Program Info Log:\s*$/.test(t);
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && !glNoise(m.text()) && errors.push(m.text()));
  await ready(page);
  await page.waitForFunction(() => { let n = 0; window.__viewer?.scene.traverse((o) => { if (o.isMesh) n++; }); return n > 10; }, null, { timeout: 30000 });
  await page.waitForTimeout(800);
  await shot(page, "1-overview");

  // Click a visible wall: project wall bounding-box centres to the screen and try them until one selects a wall.
  const targets = await page.evaluate(() => {
    const v = window.__viewer, out = [];
    v.scene.traverse((o) => {
      if (!o.isMesh) return;
      let n = o; while (n && !n.userData?.hg_kind) n = n.parent;
      if (n?.userData.hg_kind !== "wall") return;
      o.geometry.computeBoundingBox();
      const bb = o.geometry.boundingBox;
      const c = bb.min.clone().add(bb.max).multiplyScalar(0.5).applyMatrix4(o.matrixWorld).project(v.camera);
      if (Math.abs(c.x) < 0.9 && Math.abs(c.y) < 0.9 && c.z < 1) out.push([c.x, c.y]);
    });
    return out;
  });
  const box = await page.locator(".viewport").boundingBox();
  // only points where the viewer itself sees a wall first (not the roof or a window in front of it)
  const onWall = await page.evaluate(([pts, w, h]) => pts.filter(([x, y]) => window.__viewer.pickScreen(((x + 1) / 2) * w, ((1 - y) / 2) * h)?.kind === "wall"), [targets, box.width, box.height]);
  let selected = "";
  // The view may still move (camera framing, late geometry) after the targets were found, so each
  // try looks again right before clicking: the wall targets first, then a grid over the view.
  const wallNow = () => page.evaluate(([pts, w, h]) => {
    const v = window.__viewer, isWall = ([x, y]) => v.pickScreen(((x + 1) / 2) * w, ((1 - y) / 2) * h)?.kind === "wall";
    const hit = pts.find(isWall);
    if (hit) return hit;
    for (let gy = -0.8; gy <= 0.8; gy += 0.1) for (let gx = -0.8; gx <= 0.8; gx += 0.1) if (isWall([gx, gy])) return [gx, gy];
    return null;
  }, [targets, box.width, box.height]);
  // seen from above, a house can be all roof: take the roof off, as a user would, and look again
  if (!(await wallNow()) && (await page.locator(tid("tool-roof")).count())) {
    await page.locator(tid("tool-roof")).click();
    await page.waitForTimeout(500);
  }
  // record what each click did, for the failure message
  await page.evaluate(() => {
    const v = window.__viewer, log = (window.__clicks = []);
    const sel = v.select.bind(v), clr = v.clearSelection.bind(v);
    v.select = (node, hit) => { log.push(`pick:${node?.userData?.hg_kind}/${node?.userData?.hg_id}`); return sel(node, hit); };
    v.clearSelection = () => { log.push("clear"); return clr(); };
    v.canvas.addEventListener("pointerup", (e) => log.push(`up@${Math.round(e.clientX)},${Math.round(e.clientY)}`), true);
    document.addEventListener("pointerup", (e) => { if (e.target !== v.canvas) log.push(`up-on:${e.target?.className || e.target?.tagName}`); }, true);
  });
  for (let attempt = 0; attempt < 8 && selected !== "wall"; attempt++) {
    const pt = (await wallNow()) ?? (onWall.length ? onWall : targets)[attempt % Math.max(1, targets.length)];
    if (!pt) break;
    const [x, y] = pt;
    await page.mouse.click(box.x + ((x + 1) / 2) * box.width, box.y + ((1 - y) / 2) * box.height);
    // a slow machine (CI's software GL) can take seconds to pick and show the inspector
    // the first one waits longest: the core may still be busy with what opening the house queued
    await page.waitForFunction(() => document.querySelector('[data-testid="inspector"]')?.getAttribute("data-kind") === "wall", null, { timeout: attempt === 0 ? 20000 : 3000 }).catch(() => {});
    selected = await page.locator(tid("inspector")).getAttribute("data-kind", { timeout: 500 }).catch(() => "");
    if (selected === "wall") break;
  }
  if (selected !== "wall") {
    const seen = await page.evaluate(([pts, w, h]) => pts.slice(0, 6).map(([x, y]) => window.__viewer.pickScreen(((x + 1) / 2) * w, ((1 - y) / 2) * h)?.kind ?? "-"), [targets, box.width, box.height]);
    const t = Date.now();
    const rpc = await page.evaluate(() => window.torins.rpc("select.enrich", { selection: { kind: "wall", id: "x" } }).then(() => "ok", (e) => String(e)));
    const clicks = await page.evaluate(() => (window.__clicks || []).slice(0, 12).join(" "));
    const timings = await page.evaluate(() => window.torins.rpc("debug.timings", {}).then((r) => JSON.stringify(r), (e) => String(e)));
    console.log("core timings [ran ms, waited ms, what]:", timings);
    await shot(page, "1-no-wall");
    fail(`could not select a wall by clicking (clicks: ${clicks}; got: ${selected || "nothing"}; ${targets.length} targets, ${onWall.length} on a wall; under the first: ${seen.join(",")}; view ${Math.round(box.width)}x${Math.round(box.height)}; software GL: ${await page.evaluate(() => window.__viewer.software)}; select.enrich now: ${rpc} in ${Date.now() - t} ms)`);
  }
  const label = await page.locator(".inspector-name").innerText();
  if (!/wall/i.test(label) || /\bw\d/.test(label)) fail(`the selection should be named in plain words, got "${label}"`);
  console.log("selected:", label);
  await shot(page, "2-selected");

  // Change the wall height with the slider (keyboard), then undo with Ctrl/Cmd+Z.
  await page.locator(tid("tab-history")).click();
  const before = await page.locator(".history li").count();
  const slider = page.locator(tid("slider-height"));
  await slider.focus();
  for (let i = 0; i < 6; i++) await slider.press("ArrowRight");
  await page.waitForFunction((n) => document.querySelectorAll(".history li").length > n, before, { timeout: 15000 });
  await page.waitForTimeout(1200);
  const top = page.locator(".history li").first();
  if (!/^update /.test(await top.getAttribute("data-detail"))) fail(`expected an update in the history, got "${await top.innerText()}"`);
  const said = await top.locator("button > span").first().innerText();
  if (!/wall of .+: height [\d.]+ → [\d.]+ m$/.test(said)) fail(`the history should read like a sentence, got "${said}"`);
  const added = (await page.locator(".history li").count()) - before;
  if (added !== 1) fail(`one slider adjustment should be one history entry, got ${added}`);
  await shot(page, "3-taller");
  await page.locator(tid("house-name")).click(); // focus away from the slider (keeps the selection)
  await page.keyboard.press(process.platform === "darwin" ? "Meta+z" : "Control+z");
  await page.waitForFunction(() => document.querySelector(".history li")?.textContent?.startsWith("Undo:"), null, { timeout: 15000 });

  // The agent dock lists the known agents.
  await page.locator(tid("agent-settings")).click();
  const known = await page.locator(tid("default-agent")).innerText();
  if (!["Claude Code", "OpenCode", "Codex", "Gemini CLI"].every((n) => known.includes(n))) fail(`agents missing: ${known}`);
  await page.locator(tid("agent-settings")).click();

  // What's next: the sample house is built from no plans, so the plan steps are done; the room list selects.
  const wallSel = await page.locator(tid("inspector")).getAttribute("data-id");
  await page.locator(tid("tab-next")).click();
  const steps = await page.locator(tid("next-step")).evaluateAll((els) => els.map((e) => [e.dataset.key, e.dataset.done]));
  if (steps.length !== 7 || steps.slice(0, 4).some(([, d]) => d !== "true")) fail(`unexpected next steps: ${JSON.stringify(steps)}`);
  if (!(await page.locator("li.current").count())) fail("no current step");
  await shot(page, "4a-next");
  await page.locator(tid("tab-rooms")).click();
  const room = page.locator(tid("room-item")).first();
  const roomId = await room.getAttribute("data-id");
  await room.click();
  await page.waitForFunction((id) => document.querySelector('[data-testid="inspector"]')?.getAttribute("data-id") === id, roomId, { timeout: 20000 });
  await page.locator(tid("tab-history")).click();
  await page.evaluate((id) => window.__viewer.focus(id), wallSel); // back to the wall for what follows
  await page.waitForFunction((id) => document.querySelector('[data-testid="inspector"]')?.getAttribute("data-id") === id, wallSel, { timeout: 20000 });

  // Agent context without an agent: what the MCP tools `show` / `say` write to .torins/requests.
  const wallId = await page.locator(tid("inspector")).getAttribute("data-id");
  let requests = 0;
  const request = (obj) => {
    const dir = join(resolve(project), ".torins", "requests");
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, `${Date.now()}-${++requests}-e2e.json`), JSON.stringify(obj));
  };
  await page.locator(tid("house-name")).click();
  await page.keyboard.press("Escape"); // clear the selection; show must bring it back
  request({ kind: "show", id: wallId });
  request({ kind: "say", text: "The test wall is now sage green." });
  await page.waitForSelector(".said", { timeout: 20000 });
  if (!(await page.locator(".said").innerText()).includes("sage green")) fail("say text not shown");
  await page.locator(".said").click(); // dismiss
  await page.waitForFunction((id) => document.querySelector('[data-testid="inspector"]')?.getAttribute("data-id") === id, wallId, { timeout: 20000 });
  if (!(await page.locator(tid("send-selection")).isVisible())) fail("no Send to assistant button");
  const topIs = (re) => page.waitForFunction((src) => new RegExp(src).test(document.querySelector(".history li")?.dataset.detail ?? ""), re.source, { timeout: 15000 });
  await shot(page, "4b-show-say");
  // a change outlines what changed
  const r = await page.evaluate(() => window.torins.rpc("history.redo", {})); // re-applies the slider change undone above
  if (!r.build?.changed?.includes(wallId)) fail(`redo didn't report ${wallId} as changed: ${JSON.stringify(r.build?.changed)}`);
  await page.waitForFunction(() => window.__viewer.flashes?.length > 0, null, { timeout: 20000 });
  await page.evaluate(() => window.torins.rpc("history.undo", {}));
  // ask_user: the assistant's questions, answered with clicks (the suggested answer is chosen already)
  request({ kind: "ask", id: "e2eask", questions: [
    { question: "How many storeys?", options: ["One", "Two"], recommended: 0 },
    { question: "Roof shape?", options: ["Gable", "Hip"], recommended: 1 },
  ] });
  await page.waitForSelector(tid("ask"), { timeout: 20000 });
  await page.locator(tid("ask-0-1")).click();
  await shot(page, "4c-ask");
  await page.locator(tid("ask-send")).click();
  const answerFile = join(resolve(project), ".torins", "answers", "e2eask.json");
  for (let i = 0; i < 50 && !existsSync(answerFile); i++) await page.waitForTimeout(100);
  const answered = existsSync(answerFile) ? JSON.parse(readFileSync(answerFile, "utf8")) : null;
  if (JSON.stringify(answered?.answers) !== JSON.stringify(["Two", "Hip"])) fail(`ask answers: ${JSON.stringify(answered)}`);
  // a parameter: one slider in the Adjust tab
  const addedParam = await page.evaluate(() => window.torins.rpc("edit.run", { tool: "add_parameter", args: {
    name: "Sofa width", min: 1.6, max: 3, targets: [{ element: "sofa", field: "size.0" }] } }));
  if (addedParam.is_error) fail(`add_parameter: ${addedParam.text}`);
  await page.locator(tid("tab-adjust")).click();
  await page.locator(tid("number-param_sofa_width")).fill("2.6");
  await page.locator(tid("number-param_sofa_width")).press("Enter");
  const sofaWidth = () => page.evaluate(() => window.torins.rpc("model.get", {}).then((m) => m.levels.flatMap((l) => l.furniture).find((f) => f.id === "sofa").size[0]));
  let sofa = 0;
  for (let i = 0; i < 60 && Math.abs((sofa = await sofaWidth()) - 2.6) > 1e-6; i++) await page.waitForTimeout(250);
  if (Math.abs(sofa - 2.6) > 1e-6) fail(`the sofa slider set width ${sofa}`);
  await page.locator(tid("tab-history")).click();
  await topIs(/set parameter param_sofa_width/);
  await shot(page, "4d-adjust");

  // The inspector: a typed number and a paint swatch, each announced with an Undo toast.
  await page.locator(tid("number-thickness")).fill("0.25");
  await page.locator(tid("number-thickness")).press("Enter");
  await topIs(/thickness/);
  await page.locator(".toast button", { hasText: "Undo" }).first().click();
  await page.waitForFunction(() => document.querySelector(".history li")?.textContent?.startsWith("Undo:"), null, { timeout: 15000 });
  await page.locator(`${tid("swatch")}[data-material="paint_ochre"]`).click();
  await topIs(/paint_ochre/);
  await shot(page, "4b-swatch");
  await page.evaluate(async () => { await window.torins.rpc("history.undo", {}); await window.torins.rpc("history.undo", {}); });
  // a real floor from the built-in set (only where the set is: it is not in git, so not in CI)
  if (await page.evaluate(async () => !!(await window.torins.rpc("assets.local", { ids: ["polyhaven:herringbone_parquet"], fetch: false }))["polyhaven:herringbone_parquet"])) {
    await page.locator(tid("tab-rooms")).click();
    await page.locator(`${tid("room-item")}[data-id="${roomId}"]`).click();
    await page.waitForFunction((id) => document.querySelector('[data-testid="inspector"]')?.getAttribute("data-id") === id, roomId, { timeout: 20000 });
    await page.locator(`${tid("floor-swatches")} [data-asset="polyhaven:herringbone_parquet"]`).click();
    await page.waitForFunction(async (id) => {
      const m = await window.torins.rpc("model.get", {});
      const r = m.levels.flatMap((l) => l.rooms ?? []).find((x) => x.id === id);
      return r?.floor_material === "herringbone_parquet" && m.materials.herringbone_parquet?.texture === "polyhaven:herringbone_parquet";
    }, roomId, { timeout: 15000 });
    await page.waitForFunction(() => window.__viewer.texReady.has("polyhaven:herringbone_parquet"), null, { timeout: 15000 });
    await page.screenshot({ path: join(outDir, "real-floor.png") });
    await page.evaluate(async () => { await window.torins.rpc("history.undo", {}); await window.torins.rpc("history.undo", {}); });
    await page.locator(tid("tab-history")).click();
    await page.evaluate((id) => window.__viewer.focus(id), wallSel);
    await page.waitForFunction((id) => document.querySelector('[data-testid="inspector"]')?.getAttribute("data-id") === id, wallSel, { timeout: 20000 });
    console.log("real floor: ok");
  }
  // photo mode: a few path-traced passes, then back (not on CI: software GL there)
  if (!process.env.CI) {
    await page.locator(tid("tool-photo")).click();
    await page.waitForFunction(() => Number(document.querySelector('[data-testid="photo-bar"]')?.dataset.samples) >= 4, null, { timeout: 60000 });
    await page.locator(tid("tool-photo")).click();
    await page.waitForSelector(tid("photo-bar"), { state: "detached", timeout: 20000 });
    console.log("photo: ok");
  }

  // Mark-up: box around the middle of the view (show centred the wall there), send it. Without an
  // agent the mark-up is still stored; the dock says no agent is installed.
  await page.waitForTimeout(900); // the camera glide
  const markup = async () => {
    await page.locator(tid("tool-markup")).click();
    await page.locator(tid("markup-box")).click();
    const box = await page.locator(".markup-canvas").boundingBox();
    const [cx, cy] = [box.x + box.width / 2, box.y + box.height / 2];
    await page.mouse.move(cx - 60, cy - 50);
    await page.mouse.down();
    await page.mouse.move(cx + 60, cy + 50, { steps: 5 });
    await page.mouse.up();
    await shot(page, "4c-markup");
    await page.locator(tid("markup-send")).click();
    await page.waitForSelector(".markup", { state: "detached", timeout: 60000 });
  };
  const mk = () => JSON.parse(readFileSync(join(resolve(project), ".torins", "markups", "1.json"), "utf8"));
  if (!agent) {
    await markup();
    if (!mk().elements.some((e) => e.id === wallId)) fail(`mark-up missed ${wallId}: ${JSON.stringify(mk().elements)}`);
    if (!(await page.locator(tid("dock-error")).innerText()).includes("No assistant")) fail("expected 'no assistant installed'");

    // Drawings: a floor plan made from the model; a click on a wall selects it; keep a copy
    await page.locator(tid("view-drawings")).click();
    await page.waitForSelector(`${tid("drawing-canvas")} svg.torins-drawing`, { timeout: 15000 });
    const otherWall = await page.evaluate((id) => [...document.querySelectorAll('svg.torins-drawing [data-kind="wall"]')].map((e) => e.getAttribute("data-id")).find((x) => x !== id), wallId);
    if (!otherWall) fail("the plan should show the walls");
    const box = await page.locator(`svg.torins-drawing [data-id="${otherWall}"]`).first().boundingBox();
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await page.waitForFunction((id) => document.querySelector('[data-testid="inspector"]')?.getAttribute("data-id") === id, otherWall, { timeout: 20000 });
    await shot(page, "4c-drawing");
    await page.locator(`${tid("drawing-item")}[data-id="elev-S"]`).click(); // an elevation: the facade, seen from outside
    await page.waitForSelector('svg.torins-drawing[data-drawing="elev-S"] [data-kind="wall"]', { timeout: 15000 });
    await shot(page, "4c-elevation");
    await page.locator(`${tid("drawing-item")}[data-id="sect-A"]`).click(); // a section through the house
    await page.waitForSelector('svg.torins-drawing[data-drawing="sect-A"] path.cut', { timeout: 15000 });
    await page.locator(tid("drawing-keep")).click();
    await page.waitForFunction(() => [...document.querySelectorAll('[data-testid="drawing-item"]')].some((e) => e.getAttribute("data-id")?.startsWith("kept-")), null, { timeout: 10000 });
    await page.locator(tid("view-3d")).click();

    // Sources: add a picture as a plan page; it is listed and shown (no overlay without a scale)
    await page.locator(tid("view-sources")).click();
    await page.waitForSelector(tid("sources-empty"), { timeout: 10000 });
    await page.waitForSelector(".sources-list", { timeout: 10000 });
    const scan = join(resolve(outDir), "scan.png");
    await snap(page, scan);
    await page.evaluate((p) => window.torins.rpc("sources.add", { paths: [p], kind: "plan" }), scan);
    await page.waitForSelector(".source-item:has-text('d0p1')", { timeout: 10000 });
    await page.locator(".source-item", { hasText: "d0p1" }).click();
    await page.waitForSelector(".zoom-box svg image", { timeout: 10000 });
    if ((await page.locator(tid("source-hint")).getAttribute("data-state")) !== "needs-scale") fail("expected the 'needs a scale' hint");
    await shot(page, "4d-sources");
    await page.locator(tid("view-3d")).click();
    await page.waitForSelector(".sources", { state: "detached", timeout: 20000 });
  }

  // A real agent: Send to agent (selection), a mark-up, then the request typed in its terminal.
  if (agent) {
    const termText = () => page.locator(".term:visible .xterm-rows").innerText().catch(() => "");
    await page.locator(tid("agent-settings")).click();
    await page.locator(tid("default-agent")).selectOption(agent);
    await page.locator(tid("agent-settings")).click();
    const n0 = await page.locator(".history li").count();
    await page.locator(tid("send-selection")).click(); // starts the agent, waits for its prompt, inserts [Selected: ...]
    await page.waitForSelector(".term .xterm-rows", { timeout: 30000 });
    // first run in a new folder: Claude Code asks whether to trust it (a test project we made: yes)
    for (let i = 0; i < 40 && (await page.locator(".dock-busy").count()); i++) {
      await page.waitForTimeout(1000);
      if (/trust this folder/i.test(await termText())) {
        await page.locator(".term:visible .xterm-helper-textarea").focus();
        await page.keyboard.press("ArrowDown");
        await page.keyboard.press("Enter");
        await page.waitForTimeout(2000);
      }
    }
    await markup();
    if (!mk().elements.some((e) => e.id === wallId)) fail(`mark-up missed ${wallId}`);
    await page.locator(".term:visible .xterm-helper-textarea").focus();
    await page.keyboard.type("paint what I marked terracotta");
    await page.waitForTimeout(400);
    await page.keyboard.press("Enter");
    await page.waitForTimeout(1500);
    await shot(page, `5-${agent}-asked`);
    try {
      // done when a wall finish change lands (the agent may or may not create a new material first)
      await page.waitForFunction((n) => [...document.querySelectorAll(".history li")].slice(0, document.querySelectorAll(".history li").length - n).some((li) => li.dataset.detail?.startsWith("wall ")), n0, { timeout: 300000 });
    } catch (e) {
      await shot(page, `6-${agent}-timeout`);
      console.error("terminal:\n" + (await termText()));
      throw e;
    }
    await page.waitForTimeout(6000); // let it finish (say)
    const hist = await page.locator(".history li").allInnerTexts();
    console.log(`${agent} edits:`, JSON.stringify(hist.slice(0, 3)));
    console.log(`${agent} said:`, await page.locator(".said").innerText().catch(() => "(nothing)"));
    console.log(`${agent} terminal:`, (await termText()).replace(/\s+/g, " ").slice(0, 600));
    await shot(page, `6-${agent}-done`);
  }

  // Timing of the build loop, core + IPC.
  const t = await page.evaluate(async () => {
    const api = window.torins, m = await api.rpc("model.get", {});
    const lv = m.levels[0], w = lv.walls[0];
    const t0 = performance.now();
    const r = await api.rpc("model.preview", { element_id: w.id, fields: { height: (w.height ?? lv.wall_height) + 0.5 } });
    return { core_ms: r.ms, round_trip_ms: Math.round(performance.now() - t0) };
  });
  console.log("preview timing:", JSON.stringify(t));
  if (t.round_trip_ms > 1500) fail(`preview too slow: ${t.round_trip_ms} ms`);

  // Level cut-away.
  await page.locator(tid("level")).first().click();
  await page.waitForTimeout(500);
  await shot(page, "4-cut");
  await page.locator(tid("level-all")).click();

  // Views, measuring, and an earlier version from the history.
  await page.locator(tid("tool-views")).click();
  await page.locator(tid("view-top")).click();
  await page.keyboard.press("m");
  await page.waitForSelector(tid("measure"), { timeout: 5000 });
  await page.keyboard.press("Escape");
  await page.waitForSelector(tid("measure"), { state: "detached", timeout: 5000 });
  await page.locator(tid("tab-history")).click();
  await page.locator(".history li button").nth(1).click();
  await page.waitForSelector(tid("past"), { timeout: 20000 });
  await page.locator(tid("past-now")).click();
  await page.waitForSelector(tid("past"), { state: "detached", timeout: 20000 });
  await shot(page, "7-views-history");

  // Languages: the whole window switches, the house stays open.
  for (const [lang, word] of [["de", "Exportieren"], ["es", "Exportar"], ["en", "Export"]]) {
    await page.locator(tid("settings")).click();
    await page.locator(tid(`lang-${lang}`)).click();
    await page.waitForFunction(([w]) => document.querySelector('[data-testid="export"]')?.textContent?.trim() === w, [word], { timeout: 10000 });
    if (lang !== "en") await shot(page, `8-language-${lang}`);
  }
  await page.waitForSelector(tid("house"));
  if (errors.length) fail(`renderer errors:\n${errors.join("\n")}`);
  console.log("e2e: ok");
} finally {
  await app.close();
}
