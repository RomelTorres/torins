// A real agent builds a house from real plans and photos through the first-run flow, filmed: a
// screenshot of the whole window every few seconds (3D view and the agent's terminal), then a slow
// orbit of the result. The frames make a GIF later (see the end of the log for the command).
//   TORINS_E2E_AGENT=claude node test/build-my-house.mjs OUT_DIR MINUTES plan.pdf [photo.jpg ...]
//   RESUME="what to do next" node test/build-my-house.mjs OUT_DIR MINUTES   (the house in OUT_DIR,
//   the agent's last conversation continued; frames continue the numbering, for one GIF)
// OZONE=x11 starts Electron on X11 (Wayland may drop a busy window).
// OUT_DIR gets frames/, the library with the house, and run.log. While it runs, a line written to
// OUT_DIR/keys is typed into the agent's terminal ("ENTER", "ESC", "UP", "DOWN" or text), for
// answering a question the agent asks.
import { _electron as electron } from "playwright";
import { execFileSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

const agent = process.env.TORINS_E2E_AGENT || "claude";
const [outArg, minArg, ...files] = process.argv.slice(2);
const resumeMsg = process.env.RESUME || "";
if (!outArg || (!files.length && !resumeMsg)) throw new Error("usage: build-my-house.mjs OUT_DIR MINUTES plan.pdf [photos ...]");
const out = resolve(outArg);
const minutes = Number(minArg || 90);
const every = Number(process.env.EVERY_S || 4) * 1000;
const tid = (id) => `[data-testid="${id}"]`;
const frames = join(out, "frames");
mkdirSync(frames, { recursive: true });
mkdirSync(join(out, "data"), { recursive: true });
const win = { width: 1400, height: 900, maximized: false };
if (!resumeMsg) writeFileSync(join(out, "data", "app.json"), JSON.stringify({ theme: "light", window: win }));
else if (existsSync(join(out, "data", "app.json"))) {
  // the same window size as the first part, whatever a window manager did to it since
  const a = JSON.parse(readFileSync(join(out, "data", "app.json"), "utf8"));
  writeFileSync(join(out, "data", "app.json"), JSON.stringify({ ...a, window: win, panels: { ...(a.panels ?? {}), sideOpen: false } }));
}
const logf = join(out, "run.log");
const t0 = Date.now();
const log = (...a) => {
  const line = `[${((Date.now() - t0) / 60000).toFixed(1)} min] ${a.join(" ")}`;
  console.log(line);
  appendFileSync(logf, line + "\n");
};

const house = resumeMsg ? join(out, "Houses", readdirSync(join(out, "Houses")).find((d) => d.endsWith(".house"))) : "";
const app = await electron.launch({
  args: [...(process.env.OZONE ? [`--ozone-platform=${process.env.OZONE}`] : []), resolve("out/main/index.js"), ...(house ? ["--project", house] : [])],
  env: { ...process.env, TORINS_AGENTS: agent, TORINS_USER_DATA: join(out, "data"), TORINS_LIBRARY: join(out, "Houses") },
});
// everything the app prints, and how its process ended (a crash leaves a signal here)
const appLog = join(out, "app.log");
app.process().stdout.on("data", (d) => appendFileSync(appLog, d));
app.process().stderr.on("data", (d) => appendFileSync(appLog, d));
app.process().on("exit", (code, signal) => log("APP EXIT", `code ${code} signal ${signal}`));
let n = readdirSync(frames).filter((f) => f.endsWith(".jpg")).length; // a resumed run continues the film
let page;
const frame = async () => {
  if (!page) return;
  await page.screenshot({ path: join(frames, `${String(n++).padStart(5, "0")}.jpg`), type: "jpeg", quality: 80 }).catch(() => {});
};
const termText = () => page.locator(".term:visible .xterm-rows").innerText().catch(() => "");
const term = async (key) => {
  await page.locator(".term:visible .xterm-helper-textarea").focus();
  const named = { ENTER: "Enter", ESC: "Escape", UP: "ArrowUp", DOWN: "ArrowDown", TAB: "Tab" }[key.trim()];
  if (named) await page.keyboard.press(named);
  else await page.keyboard.type(key);
};
const camera = setInterval(frame, every);
// the agent's own record of the run (its reasoning, tool calls and answers), next to the film
const exportSession = () => {
  const dir = house || (existsSync(join(out, "Houses")) ? join(out, "Houses", readdirSync(join(out, "Houses")).find((d) => d.endsWith(".house")) ?? "") : "");
  try {
    if (agent === "opencode") {
      const list = execFileSync("opencode", ["session", "list", "--format", "json"], { cwd: dir, encoding: "utf8", timeout: 60000 });
      const id = JSON.parse(list)[0]?.id;
      if (id) writeFileSync(join(out, "agent-session.json"), execFileSync("opencode", ["session", "export", id], { cwd: dir, encoding: "utf8", timeout: 60000, maxBuffer: 1 << 28 }));
    } else if (agent === "claude") {
      const proj = join(process.env.HOME, ".claude", "projects", resolve(dir).replace(/[^A-Za-z0-9]/g, "-"));
      const f = readdirSync(proj).filter((x) => x.endsWith(".jsonl")).map((x) => join(proj, x));
      for (const x of f) writeFileSync(join(out, `agent-session-${x.split("/").pop()}`), readFileSync(x));
    }
    log("agent session saved");
  } catch (e) {
    log("agent session not saved:", String(e).slice(0, 200));
  }
};
try {
  page = await app.firstWindow();
  // one size for every frame: a window resized mid-run makes the film jump
  const lockSize = () =>
    app.evaluate(({ BrowserWindow }) => {
      const w = BrowserWindow.getAllWindows()[0];
      w.unmaximize();
      w.setResizable(true);
      w.setMinimumSize(1400, 900); // a tiling window manager respects a minimum where it overrides a size
      w.setBounds({ x: 0, y: 0, width: 1400, height: 900 });
      w.setResizable(false);
    });
  await lockSize();
  // a tiling window manager may squeeze the window afterwards (the terminal then wraps every word)
  for (let i = 0; i < 10; i++) {
    await page.waitForTimeout(1000);
    const w = await page.evaluate(() => window.innerWidth);
    if (w >= 1300) break;
    log(`window is ${w} px wide: resizing`);
    await lockSize();
    // sway (and Regolith on it) tiles every window and ignores the size an app asks for: float it
    if (process.env.SWAYSOCK)
      try {
        execFileSync("swaymsg", [`[pid=${app.process().pid}] floating enable, resize set 1400 900, move position 0 0`], { stdio: "ignore" });
      } catch {}
  }
  if (resumeMsg) {
    await page.waitForSelector(tid("house"), { timeout: 120000 });
    log("house open (resume):", await page.locator(tid("house-name")).innerText());
    await page.locator(tid(`resume-${agent}`)).waitFor({ timeout: 60000 });
    await page.locator(tid(`resume-${agent}`)).dispatchEvent("click"); // a window manager may have squeezed the window under the side panel
    await page.waitForSelector(".term .xterm-rows", { timeout: 60000 });
    let ready = false;
    for (let i = 0; i < 90 && !ready; i++) {
      await page.waitForTimeout(1000);
      ready = /auto mode|shift\+tab|for shortcuts|❯|>\s*$/i.test((await termText()).replace(/\s+/g, " ").slice(-300));
    }
    await page.waitForTimeout(3000);
    await term(resumeMsg);
    await page.waitForTimeout(500);
    await term("ENTER");
    log(`resumed ${agent}:`, resumeMsg);
  } else {
  await page.waitForSelector(tid("first-run"), { timeout: 90000 });
  await frame();
  await page.evaluate((p) => window.__torinsDrop(p), files.map((f) => resolve(f)));
  await page.waitForSelector(`${tid("first-files")} .first-files li`, { timeout: 20000 });
  const opt = page.locator(`${tid("first-agent-option")}[data-agent="${agent}"] input`);
  if (await opt.isDisabled()) throw new Error(`${agent} is not installed`);
  await opt.check();
  await page.waitForTimeout(1500);
  await page.locator(tid("first-build")).click();
  await page.waitForSelector(tid("house"), { timeout: 300000 });
  log("house open:", await page.locator(tid("house-name")).innerText());
  await page.waitForSelector(".term .xterm-rows", { timeout: 60000 });
  let asked = false;
  for (let i = 0; i < 120 && !asked; i++) {
    await page.waitForTimeout(1000);
    const txt = (await termText()).replace(/\s+/g, " ");
    // the folder is the house this run just made: trust it ("Yes" may not be the highlighted choice)
    // compared without any spaces: a narrow terminal breaks words over lines
    const bare = txt.replace(/\s+/g, "");
    if (/trust(this|the)folder|doyoutrust/i.test(bare) && /Entertoconfirm/.test(bare)) {
      if (/❯(\d\.)?No/.test(bare)) await term("DOWN");
      await page.waitForTimeout(300);
      if (/❯(\d\.)?Yes/.test((await termText()).replace(/\s+/g, ""))) await term("ENTER");
      await page.waitForTimeout(1500);
    }
    asked = /Build my house from these plans|what you were unsure about/.test(txt); // a long request scrolls in the input box
  }
  if (!asked) throw new Error(`the request never reached ${agent}:\n${await termText()}`);
  await term("ENTER");
  log(`asked ${agent}`);
  }

  const state = () =>
    page.evaluate(async () => {
      const m = await window.torins.rpc("model.get", {});
      const c = (k) => m.levels.reduce((s, l) => s + (l[k] ?? []).length, 0);
      return { levels: m.levels.length, walls: c("walls"), rooms: c("rooms"), openings: c("openings"), stairs: c("stairs"), roofs: (m.roofs ?? []).length };
    }).catch(() => null);
  let last = "", quietSince = Date.now(), prompted = "", s = null;
  const keys = join(out, "keys");
  for (let tick = 0; Date.now() < t0 + minutes * 60000; tick++) {
    await page.waitForTimeout(5000);
    if (existsSync(keys)) {
      for (const k of readFileSync(keys, "utf8").split("\n").filter(Boolean)) {
        log("typing", JSON.stringify(k));
        await term(k);
        await page.waitForTimeout(400);
      }
      rmSync(keys);
    }
    // the assistant's questions (ask_user): log them, look like a person reading, accept the suggestions
    const askCard = page.locator(tid("ask"));
    if (await askCard.isVisible().catch(() => false)) {
      log("ASK CARD:", JSON.stringify(await askCard.innerText().catch(() => "")));
      await page.waitForTimeout(Number(process.env.ASK_WAIT_S || 15) * 1000);
      await page.locator(tid("ask-send")).click().catch(() => {});
      log("answered with the suggestions");
    }
    const screen = await termText();
    if (screen !== last) { last = screen; quietSince = Date.now(); }
    const flat = screen.replace(/\s+/g, " ");
    const q = flat.match(/(Do you want to [^?]{0,120}\?)/)?.[1] ?? "";
    if (q && q !== prompted) { prompted = q; log("AGENT ASKS:", flat.slice(-600)); }
    if (/usage limit|limit reached|resets at/i.test(flat.slice(-400))) { log("LIMIT:", flat.slice(-300)); break; }
    if (/\[(OpenCode|Claude Code|Codex)[^\]]* ended \(/.test(flat.slice(-300))) { log("AGENT EXITED:", flat.slice(-300)); break; }
    if (tick % 12 === 0) { s = await state(); log("model", JSON.stringify(s)); }
    if (s && s.walls >= 10 && Date.now() - quietSince > 240000) { log("agent quiet for 4 min: done"); break; }
  }
  s = await state();
  log("final model", JSON.stringify(s));
  log("parameters", JSON.stringify(await page.evaluate(async () => ((await window.torins.rpc("model.get", {})).parameters ?? []).map((p) => `${p.name} ${p.value}`)).catch(() => [])));
  log("history", JSON.stringify(await page.evaluate(async () => (await window.torins.rpc("history.log", { limit: 200 })).entries.map((e) => e.message)).catch(() => [])));
  log("terminal", (await termText()).replace(/\s+/g, " ").slice(-1500));
  exportSession();

  // the finale: the overview, slowly turning, filmed densely
  clearInterval(camera);
  await page.locator(tid("tool-overview")).click().catch(() => {});
  await page.waitForTimeout(2500);
  for (let i = 0; i < 90; i++) {
    await page.evaluate(() => window.__viewer?.orbit?.rotateLeft?.((2 * Math.PI) / 90)).catch(() => {});
    await page.waitForTimeout(120);
    await frame();
  }
  log(`frames: ${n} in ${frames}`);
  log(`gif: ffmpeg -framerate 12 -i ${frames}/%05d.jpg -vf "scale=960:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse" ${out}/build.gif`);
} catch (e) {
  log("ERROR", String(e?.stack || e));
  await frame();
} finally {
  clearInterval(camera);
  await app.close();
}
