// End-to-end: launch the real app, drive the UI, assert, and save screenshots.
//   node test/e2e.mjs [project.house] [out-dir]
// Without a project, one is created from examples/simple_house.json (so CI needs no private data).
import { _electron as electron } from "playwright";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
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
const shot = (page, name) => page.screenshot({ path: join(outDir, `${name}.png`) });

const agent = process.env.TORINS_E2E_AGENT; // e.g. claude: also drive a real agent (installed, logged in)
const app = await electron.launch({
  args: [resolve("out/main/index.js"), "--project", resolve(project)],
  env: { ...process.env, TORINS_AGENTS: agent ?? "none" }, // never start the user's agents unless asked
});
app.process().stderr.on("data", (d) => process.stderr.write(d));
try {
  const page = await app.firstWindow();
  const errors = [];
  // Virtual-GPU environments (CI runners) log shader *validation* noise with an empty
  // Program Info Log; the programs still work. Real compile errors carry a non-empty log.
  const glNoise = (t) => /VALIDATE_STATUS false/.test(t) && /Program Info Log:\s*$/.test(t);
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && !glNoise(m.text()) && errors.push(m.text()));
  await page.waitForSelector(".chip.ok", { timeout: 90000 });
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
  let selected = "";
  for (const [x, y] of targets) {
    await page.mouse.click(box.x + ((x + 1) / 2) * box.width, box.y + ((1 - y) / 2) * box.height);
    await page.waitForTimeout(300);
    selected = await page.locator(".inspector").innerText().catch(() => "");
    if (/^wall/i.test(selected)) break;
  }
  if (!/^wall/i.test(selected)) fail(`could not select a wall by clicking (got: ${selected || "nothing"})`);
  console.log("selected:", selected.replace(/\n/g, " | "));
  await shot(page, "2-selected");

  // Change the wall height with the slider (keyboard), then undo with Ctrl/Cmd+Z.
  const before = await page.locator(".history li").count();
  const slider = page.locator(".slider input").first();
  await slider.focus();
  for (let i = 0; i < 6; i++) await slider.press("ArrowRight");
  await page.waitForFunction((n) => document.querySelectorAll(".history li").length > n, before, { timeout: 15000 });
  await page.waitForTimeout(1200);
  const top = await page.locator(".history li").first().innerText();
  if (!/^update /.test(top)) fail(`expected an update in the history, got "${top}"`);
  const added = (await page.locator(".history li").count()) - before;
  if (added !== 1) fail(`one slider adjustment should be one history entry, got ${added}`);
  await shot(page, "3-taller");
  await page.locator(".bar .title").click(); // focus away from the slider (keeps the selection)
  await page.keyboard.press(process.platform === "darwin" ? "Meta+z" : "Control+z");
  await page.waitForFunction(() => document.querySelector(".history li")?.textContent?.startsWith("Undo:"), null, { timeout: 15000 });

  // The agent dock lists the known agents.
  await page.locator(".gear").click();
  const known = await page.locator(".dock-settings select").innerText();
  if (!["Claude Code", "OpenCode", "Codex", "Gemini CLI"].every((n) => known.includes(n))) fail(`agents missing: ${known}`);
  await page.locator(".gear").click();

  // Agent context without an agent: what the MCP tools `show` / `say` write to .torins/requests.
  const wallId = (await page.locator(".inspector b").innerText()).trim();
  let requests = 0;
  const request = (obj) => {
    const dir = join(resolve(project), ".torins", "requests");
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, `${Date.now()}-${++requests}-e2e.json`), JSON.stringify(obj));
  };
  await page.locator(".bar .title").click();
  await page.keyboard.press("Escape"); // clear the selection; show must bring it back
  request({ kind: "show", id: wallId });
  request({ kind: "say", text: "The test wall is now sage green." });
  await page.waitForSelector(".said", { timeout: 5000 });
  if (!(await page.locator(".said").innerText()).includes("sage green")) fail("say text not shown");
  await page.locator(".said").click(); // dismiss
  await page.waitForFunction((id) => document.querySelector(".inspector b")?.textContent === id, wallId, { timeout: 5000 });
  if (!(await page.locator(".send").isVisible())) fail("no Send to agent button");
  await shot(page, "4b-show-say");
  // a change outlines what changed
  const r = await page.evaluate(() => window.torins.rpc("history.redo", {})); // re-applies the slider change undone above
  if (!r.build?.changed?.includes(wallId)) fail(`redo didn't report ${wallId} as changed: ${JSON.stringify(r.build?.changed)}`);
  await page.waitForFunction(() => window.__viewer.flashes?.length > 0, null, { timeout: 5000 });
  await page.evaluate(() => window.torins.rpc("history.undo", {}));

  // Mark-up: box around the middle of the view (show centred the wall there), send it. Without an
  // agent the mark-up is still stored; the dock says no agent is installed.
  await page.waitForTimeout(900); // the camera glide
  const markup = async () => {
    await page.locator(".bar button", { hasText: "Mark up" }).click();
    await page.locator(".markup-bar button", { hasText: "Box" }).click();
    const box = await page.locator(".markup-canvas").boundingBox();
    const [cx, cy] = [box.x + box.width / 2, box.y + box.height / 2];
    await page.mouse.move(cx - 60, cy - 50);
    await page.mouse.down();
    await page.mouse.move(cx + 60, cy + 50, { steps: 5 });
    await page.mouse.up();
    await shot(page, "4c-markup");
    await page.locator(".markup-bar button", { hasText: "Send to agent" }).click();
    await page.waitForSelector(".markup", { state: "detached", timeout: 60000 });
  };
  const mk = () => JSON.parse(readFileSync(join(resolve(project), ".torins", "markups", "1.json"), "utf8"));
  if (!agent) {
    await markup();
    if (!mk().elements.some((e) => e.id === wallId)) fail(`mark-up missed ${wallId}: ${JSON.stringify(mk().elements)}`);
    if (!(await page.locator(".dock-error").innerText()).includes("No agent")) fail("expected 'no agent installed'");

    // Sources: add a picture as a plan page; it is listed and shown (no overlay without a scale)
    await page.locator(".bar button", { hasText: "Sources" }).click();
    await page.waitForSelector(".sources-list", { timeout: 10000 });
    const scan = join(resolve(outDir), "scan.png");
    await page.screenshot({ path: scan });
    await page.evaluate((p) => window.torins.rpc("sources.add", { paths: [p] }), scan);
    await page.waitForSelector(".source-item:has-text('d0p1')", { timeout: 10000 });
    await page.locator(".source-item", { hasText: "d0p1" }).click();
    await page.waitForSelector(".zoom-box svg image", { timeout: 10000 });
    if (!(await page.locator(".source-hint").innerText()).includes("needs a scale")) fail("expected the 'needs a scale' hint");
    await shot(page, "4d-sources");
    await page.locator(".bar button", { hasText: "3D" }).click();
    await page.waitForSelector(".sources", { state: "detached", timeout: 5000 });
  }

  // A real agent: Send to agent (selection), a mark-up, then the request typed in its terminal.
  if (agent) {
    const termText = () => page.locator(".term:visible .xterm-rows").innerText().catch(() => "");
    await page.locator(".gear").click();
    await page.locator(".dock-settings select").selectOption(agent);
    await page.locator(".gear").click();
    const n0 = await page.locator(".history li").count();
    await page.locator(".send").click(); // starts the agent, waits for its prompt, inserts [Selected: ...]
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
      await page.waitForFunction((n) => [...document.querySelectorAll(".history li")].slice(0, document.querySelectorAll(".history li").length - n).some((li) => li.textContent?.startsWith("wall ")), n0, { timeout: 300000 });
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
  await page.selectOption(".bar select", { index: 1 });
  await page.waitForTimeout(500);
  await shot(page, "4-cut");
  if (errors.length) fail(`renderer errors:\n${errors.join("\n")}`);
  console.log("e2e: ok");
} finally {
  await app.close();
}
