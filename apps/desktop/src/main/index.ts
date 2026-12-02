// Electron main process: window, the core sidecar, the library of houses, dialogs, the menu,
// and the IPC the renderer may use.
import { app, BrowserWindow, crashReporter, dialog, ipcMain, Menu, shell, utilityProcess, type MenuItemConstructorOptions, type UtilityProcess } from "electron";
import { existsSync } from "node:fs";
import { copyFile, readFile } from "node:fs/promises";
import { basename, dirname, join, relative, resolve, isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";
import type { AppState, MenuCommand, ProjectInfo, RpcMethod } from "../shared/ipc.js";
import { mt, setTextLanguage } from "./text.js";
import { AppStore } from "./appState.js";
import { Sidecar, sidecarCommand } from "./sidecar.js";
import { caller, initLog, log } from "./log.js";
import { Terminals } from "./terminals.js";

const here = dirname(fileURLToPath(import.meta.url));
if (process.env.TORINS_USER_DATA) app.setPath("userData", resolve(process.env.TORINS_USER_DATA));
initLog();
crashReporter.start({ uploadToServer: false }); // minidumps in userData/Crashpad, never sent
process.on("uncaughtException", (e) => log("main-error", e));
process.on("unhandledRejection", (e) => log("main-rejection", e instanceof Error ? e : String(e)));
app.on("child-process-gone", (_e, d) => log("process-gone", d)); // GPU, utility ... with reason and exit code
app.on("render-process-gone", (_e, _wc, d) => log("page-gone", d));
app.on("before-quit", () => log("quit", caller()));
process.on("exit", (code) => log("exit", `code ${code}`));

let sidecar: Sidecar | null = null;
let win: BrowserWindow | null = null;
let store: AppStore;
let projectRoot: string | null = null;
const terminals = new Terminals(() => (win && !win.isDestroyed() && !win.webContents.isDestroyed() ? win.webContents : undefined)); // none once the window is gone

function argProject(): string | null {
  const i = process.argv.indexOf("--project");
  const p = i >= 0 ? process.argv[i + 1] : process.env.TORINS_PROJECT;
  return p ? resolve(p) : null;
}

/** Real materials and skies: the built-in starter set and the cache shared by all houses. The core,
 * and the agents' MCP servers (started from terminals with this environment), use the same folders. */
/** The app's resources folder: next to the app (packaged), or in apps/desktop when started from out/main. */
function resourcesDir(): string {
  if (app.isPackaged) return process.resourcesPath; // icon, starter assets and Python (electron-builder extraResources)
  let d = app.getAppPath();
  for (let i = 0; i < 4; i++, d = dirname(d)) if (existsSync(join(d, "resources", "icon.png"))) return join(d, "resources");
  return join(app.getAppPath(), "resources");
}

function assetDirs(): string[] {
  process.env.TORINS_STARTER ||= join(resourcesDir(), "assets");
  process.env.TORINS_ASSETS ||= join(app.getPath("userData"), "assets");
  return [resolve(process.env.TORINS_STARTER), resolve(process.env.TORINS_ASSETS)];
}

/** The installers carry their own Python with the core installed (scripts/bundle_python.py). */
function bundledPython(): void {
  if (!app.isPackaged || process.env.TORINS_PYTHON) return;
  const py = join(process.resourcesPath, "python", process.platform === "win32" ? "python.exe" : "bin/python3");
  if (existsSync(py)) process.env.TORINS_PYTHON = py;
}

function startSidecar(): Sidecar {
  bundledPython();
  assetDirs();
  const sc = new Sidecar(sidecarCommand(app.getAppPath()));
  sc.on("note", (note) => win?.webContents.send("torins:note", note));
  sc.on("stderr", (s) => {
    process.stderr.write(`[core] ${s}`);
    log("core-stderr", String(s).trimEnd());
  });
  return sc;
}

function inside(child: string, parent: string): boolean {
  const r = relative(parent, child);
  return !!r && !r.startsWith("..") && !isAbsolute(r);
}

function createWindow(): void {
  const w = store.state.window;
  const icon = join(resourcesDir(), "icon.png");
  win = new BrowserWindow({
    width: Math.max(900, w?.width ?? 1440), // a tiling window manager may have saved a sliver
    height: Math.max(600, w?.height ?? 900),
    x: w?.x,
    y: w?.y,
    minWidth: 900,
    minHeight: 600,
    title: "Torins",
    backgroundColor: "#16181b",
    icon: existsSync(icon) ? icon : undefined,
    webPreferences: {
      preload: join(here, "../preload/index.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  if (w?.maximized) win.maximize();
  win.on("unresponsive", () => log("window", "not responding"));
  win.on("responsive", () => log("window", "responding again"));
  let asked = false; // a close nobody asked for: the display server dropped the window (on Wayland:
  // "Fatal Wayland communication error" on stderr, when the app was too slow to answer it)
  win.on("close", () => { asked = true; log("window", "closing", caller()); });
  win.on("closed", () => log("window", asked ? "closed" : "LOST: closed without a close request (display server connection lost?)"));
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("https://")) void shell.openExternal(url);
    return { action: "deny" };
  });
  // The window only ever shows the app: a dropped file or a stray link must not replace it.
  win.webContents.on("will-navigate", (e, url) => {
    if (url !== win?.webContents.getURL()) e.preventDefault(); // a reload is fine
  });
  win.on("close", () => {
    if (!win) return;
    const maximized = win.isMaximized();
    store.set({ window: { ...(maximized ? (store.state.window ?? win.getBounds()) : win.getBounds()), maximized } });
  });
  if (process.env.ELECTRON_RENDERER_URL) void win.loadURL(process.env.ELECTRON_RENDERER_URL);
  else void win.loadFile(join(here, "../renderer/index.html"));
}

// ---------------------------------------------------------------------------- houses

function opened(info: ProjectInfo): ProjectInfo {
  projectRoot = info.root;
  store.opened(info.root);
  win?.setTitle(`${info.name} · Torins`);
  return info;
}

/** Houses the app knows that are not in the library folder (those are found by scanning it). */
function outside(): string[] {
  return store.state.houses.map((h) => h.path).filter((p) => !inside(p, store.state.library_dir));
}

const library = {
  list: () => sidecar!.call("library.list", { folder: store.state.library_dir, paths: outside() }),
  create: async (name: string, from?: { sample?: boolean; model?: string }) =>
    opened(await sidecar!.call("library.create", { folder: store.state.library_dir, name, model_path: from?.model ?? null, sample: !!from?.sample })),
  open: async (path: string) => opened(await sidecar!.call("project.open", { path })),
  addExisting: async () => {
    const r = await dialog.showOpenDialog(win!, { title: mt("addHouseFolder"), properties: ["openDirectory"] });
    return r.canceled || !r.filePaths[0] ? null : library.open(r.filePaths[0]);
  },
  importModel: async () => {
    const r = await dialog.showOpenDialog(win!, { title: mt("fromModel"), properties: ["openFile"], filters: [{ name: mt("houseModel"), extensions: ["json"] }] });
    return r.canceled || !r.filePaths[0] ? null : library.create("", { model: r.filePaths[0] });
  },
  close: async () => {
    terminals.killAll();
    await sidecar!.call("project.close", {});
    projectRoot = null;
    store.set({ last_house: null });
    win?.setTitle("Torins");
  },
  importZip: async (path: string) => opened(await sidecar!.call("library.import_zip", { zip_path: path, folder: store.state.library_dir })),
  /** Write the open house as one zip file, where the user chooses. */
  share: async (): Promise<string | null> => {
    if (!projectRoot) throw new Error("open a house first");
    const r = await dialog.showSaveDialog(win!, {
      title: mt("shareTitle"),
      defaultPath: join(app.getPath("documents"), `${basename(projectRoot).replace(/\.house$/, "")}.house.zip`),
      filters: [{ name: mt("house"), extensions: ["zip"] }],
    });
    if (r.canceled || !r.filePath) return null;
    return (await sidecar!.call("project.export", { dest: r.filePath })).path;
  },
  exportDrawings: async (ids: string[], format: "pdf" | "svg"): Promise<string[] | null> => {
    if (!projectRoot) throw new Error("open a house first");
    const name = basename(projectRoot).replace(/\.house$/, "");
    let dest: string | undefined;
    if (format === "pdf") {
      const r = await dialog.showSaveDialog(win!, { title: mt("drawingsPdf"), defaultPath: join(app.getPath("documents"), `${name} ${mt("drawingsFile")}.pdf`), filters: [{ name: "PDF", extensions: ["pdf"] }] });
      dest = r.canceled ? undefined : r.filePath;
    } else {
      const r = await dialog.showOpenDialog(win!, { title: mt("svgFolder"), defaultPath: app.getPath("documents"), properties: ["openDirectory", "createDirectory"] });
      dest = r.canceled ? undefined : r.filePaths[0];
    }
    if (!dest) return null;
    return (await sidecar!.call("drawings.export", { ids, dest, format })).paths;
  },
  exportModel: async (format: "glb" | "json"): Promise<string | null> => {
    if (!projectRoot) throw new Error("open a house first");
    const name = basename(projectRoot).replace(/\.house$/, "");
    const r = await dialog.showSaveDialog(win!, {
      title: format === "glb" ? mt("export3d") : mt("exportModel"),
      defaultPath: join(app.getPath("documents"), format === "glb" ? `${name}.glb` : `${name}.house.json`),
      filters: format === "glb" ? [{ name: "glTF binary", extensions: ["glb"] }] : [{ name: mt("houseModel"), extensions: ["json"] }],
    });
    if (r.canceled || !r.filePath) return null;
    const src = format === "glb" ? (await sidecar!.call("model.build", {})).glb : join(projectRoot, "house.json");
    await copyFile(src, r.filePath);
    return r.filePath;
  },
  rename: async (path: string, name: string) => void (await sidecar!.call("library.rename", { path, name })),
  duplicate: async (path: string) => void (await sidecar!.call("library.duplicate", { path })),
  forget: async (path: string) => store.forget(path),
  trash: async (path: string) => {
    if (path === projectRoot) throw new Error("close the house first");
    await shell.trashItem(path);
    store.forget(path);
  },
  reveal: async (path: string) => shell.showItemInFolder(path),
  chooseFolder: async (): Promise<AppState | null> => {
    const r = await dialog.showOpenDialog(win!, { title: mt("libraryFolder"), defaultPath: store.state.library_dir, properties: ["openDirectory", "createDirectory"] });
    return r.canceled || !r.filePaths[0] ? null : store.set({ library_dir: r.filePaths[0] });
  },
};

ipcMain.handle("torins:library", (_e, action: keyof typeof library, ...args: unknown[]) => {
  const fn = library[action] as ((...a: unknown[]) => unknown) | undefined;
  if (!fn) throw new Error(`unknown library action ${String(action)}`);
  return fn(...args);
});

ipcMain.handle("torins:app.get", () => store.state);
ipcMain.handle("torins:app.set", (_e, changes: Partial<AppState>) => {
  const allowed = ["default_agent", "theme", "language", "details", "panels"] as const;
  const state = store.set(Object.fromEntries(Object.entries(changes).filter(([k]) => (allowed as readonly string[]).includes(k))));
  if ("language" in changes) {
    setTextLanguage(state.language);
    buildMenu();
  }
  return state;
});

// ---------------------------------------------------------------------------- core and files

ipcMain.handle("torins:rpc", async (_e, method: RpcMethod, params: unknown) => {
  const result = await sidecar!.call(method, params as never);
  if (method.startsWith("project.") && result && typeof result === "object" && "root" in result) opened(result as ProjectInfo);
  return result;
});

ipcMain.handle("torins:readFile", async (_e, path: string) => {
  const p = resolve(path);
  if (!(projectRoot && inside(p, projectRoot)) && !assetDirs().some((d) => inside(p, d))) throw new Error("only files of the open house and of the material library can be read");
  const buf = await readFile(path);
  return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
});

// Materials are GPU-compressed (KTX2) after their first use, one at a time in a utility process:
// downloaded ones next to their JPGs, built-in ones (the app's folder may be read-only) into
// <cache>/gpu/<the same path>, where the core looks for them too.
const compressing = { queue: [] as [string, string][], busy: false, proc: null as UtilityProcess | null };
function compressNext(): void {
  if (compressing.busy || !compressing.queue.length) return;
  compressing.busy = true;
  const job = compressing.queue[0]!;
  if (!compressing.proc) {
    compressing.proc = utilityProcess.fork(join(here, "ktx2.js"), [], { serviceName: "Torins textures", stdio: "ignore" });
    compressing.proc.on("message", () => {
      compressing.queue.shift();
      compressing.busy = false;
      compressNext();
    });
    compressing.proc.on("exit", () => {
      compressing.proc = null;
      if (compressing.busy) compressing.queue.shift(); // it died on this one: skip it
      compressing.busy = false;
      compressNext();
    });
  }
  compressing.proc.postMessage([job]);
}
ipcMain.on("torins:compressMaterial", (_e, dir: string) => {
  const p = resolve(String(dir));
  const [starter, cache] = assetDirs() as [string, string];
  const out = inside(p, cache) ? p : inside(p, starter) ? join(cache, "gpu", relative(starter, p)) : null;
  if (!out || compressing.queue.some(([d]) => d === p)) return;
  compressing.queue.push([p, out]);
  compressNext();
});
app.on("will-quit", () => compressing.proc?.kill());

ipcMain.handle("torins:addSourcesDialog", async () => {
  const r = await dialog.showOpenDialog(win!, {
    title: mt("addSources"),
    properties: ["openFile", "multiSelections"],
    filters: [{ name: mt("plansPhotos"), extensions: ["pdf", "png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp", "avif", "heic", "heif"] }],
  });
  return r.canceled ? null : r.filePaths;
});

/** The house to show at start: the one asked for, else the one that was open last time. */
ipcMain.handle("torins:initialProject", () => argProject() ?? store.lastHouse());

ipcMain.handle("torins:startAgent", async (_e, agent: string, cols: number, rows: number, resume: boolean) => {
  if (!projectRoot) throw new Error("open a house first");
  const spec = await sidecar!.call("agents.prepare", { agent, resume: !!resume }); // writes the agent's config for this house
  return terminals.start(spec, cols, rows);
});
ipcMain.on("torins:termWrite", (_e, id: number, data: string) => terminals.write(id, data));
ipcMain.on("torins:termResize", (_e, id: number, cols: number, rows: number) => terminals.resize(id, cols, rows));
ipcMain.on("torins:termKill", (_e, id: number) => terminals.kill(id));

// ---------------------------------------------------------------------------- menu

function buildMenu(): void {
  const send = (cmd: MenuCommand) => () => win?.webContents.send("torins:menu", cmd);
  const mac = process.platform === "darwin";
  // Undo / Redo show their shortcut but leave the keys to the page, so text fields and the
  // terminal keep their own undo.
  const template: MenuItemConstructorOptions[] = [
    ...(mac ? [{ role: "appMenu" } as MenuItemConstructorOptions] : []),
    {
      label: mt("file"),
      submenu: [
        { label: mt("newHouse"), accelerator: "CmdOrCtrl+N", click: send("new") },
        { label: mt("addExisting"), accelerator: "CmdOrCtrl+O", click: send("open") },
        { type: "separator" },
        { label: mt("allHouses"), accelerator: "CmdOrCtrl+Shift+H", click: send("home") },
        { label: mt("share"), click: send("share") },
        { type: "separator" },
        mac ? { role: "close" } : { role: "quit" },
      ],
    },
    {
      label: mt("edit"),
      submenu: [
        { label: mt("undo"), accelerator: "CmdOrCtrl+Z", registerAccelerator: false, click: send("undo") },
        { label: mt("redo"), accelerator: "CmdOrCtrl+Shift+Z", registerAccelerator: false, click: send("redo") },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "selectAll" },
      ],
    },
    {
      label: mt("view"),
      submenu: [
        { label: "3D", accelerator: "CmdOrCtrl+1", click: send("view:3d") },
        { label: mt("drawings"), accelerator: "CmdOrCtrl+2", click: send("view:drawings") },
        { label: mt("sources"), accelerator: "CmdOrCtrl+3", click: send("view:sources") },
        { type: "separator" },
        { label: mt("sidePanel"), accelerator: "CmdOrCtrl+\\", click: send("panel") },
        { label: mt("details"), click: send("details") },
        { type: "separator" },
        { role: "togglefullscreen" },
        { role: "toggleDevTools" },
      ],
    },
    { label: mt("help"), submenu: [{ label: mt("howItWorks"), accelerator: "F1", click: send("help") }] },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// Chromium blocklists some graphics drivers for WebGL 2 (software Mesa on older Ubuntu, some
// virtual machines) although they draw Torins fine; without WebGL there is no 3D view at all.
app.commandLine.appendSwitch("ignore-gpu-blocklist");

app.whenReady().then(() => {
  store = new AppStore(app.getPath("userData"), app.getPath("documents"));
  sidecar = startSidecar();
  setTextLanguage(store.state.language);
  buildMenu();
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

app.on("will-quit", () => {
  terminals.killAll();
  sidecar?.close();
});
