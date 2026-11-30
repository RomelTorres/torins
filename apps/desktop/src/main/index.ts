// Electron main process: window, the core sidecar, dialogs, and the IPC the renderer may use.
import { app, BrowserWindow, dialog, ipcMain, shell } from "electron";
import { readFile } from "node:fs/promises";
import { basename, dirname, join, relative, resolve, isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";
import type { RpcMethod } from "../shared/ipc.js";
import { Sidecar, sidecarCommand } from "./sidecar.js";
import { Terminals } from "./terminals.js";

const here = dirname(fileURLToPath(import.meta.url));
let sidecar: Sidecar | null = null;
let win: BrowserWindow | null = null;
let projectRoot: string | null = null;
const terminals = new Terminals(() => win?.webContents);

function argProject(): string | null {
  const i = process.argv.indexOf("--project");
  const p = i >= 0 ? process.argv[i + 1] : process.env.TORINS_PROJECT;
  return p ? resolve(p) : null;
}

function startSidecar(): Sidecar {
  const sc = new Sidecar(sidecarCommand(app.getAppPath()));
  sc.on("note", (note) => win?.webContents.send("torins:note", note));
  sc.on("stderr", (s) => process.stderr.write(`[core] ${s}`));
  return sc;
}

function createWindow(): void {
  win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 900,
    minHeight: 600,
    title: "Torins",
    backgroundColor: "#16181b",
    webPreferences: {
      preload: join(here, "../preload/index.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("https://")) void shell.openExternal(url);
    return { action: "deny" };
  });
  if (process.env.ELECTRON_RENDERER_URL) void win.loadURL(process.env.ELECTRON_RENDERER_URL);
  else void win.loadFile(join(here, "../renderer/index.html"));
}

function inside(child: string, parent: string): boolean {
  const r = relative(parent, child);
  return !!r && !r.startsWith("..") && !isAbsolute(r);
}

ipcMain.handle("torins:rpc", async (_e, method: RpcMethod, params: unknown) => {
  const result = await sidecar!.call(method, params as never);
  if (method.startsWith("project.") && result && typeof result === "object" && "root" in result) {
    projectRoot = (result as { root: string }).root;
    win?.setTitle(`${(result as { name: string }).name} · Torins`);
  }
  return result;
});

ipcMain.handle("torins:readFile", async (_e, path: string) => {
  if (!projectRoot || !inside(resolve(path), projectRoot)) throw new Error("only files of the open project can be read");
  const buf = await readFile(path);
  return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
});

ipcMain.handle("torins:openProjectDialog", async () => {
  const r = await dialog.showOpenDialog(win!, { title: "Open house", properties: ["openDirectory"] });
  return r.canceled ? null : (r.filePaths[0] ?? null);
});

ipcMain.handle("torins:newProjectDialog", async () => {
  const r = await dialog.showSaveDialog(win!, { title: "New house", defaultPath: "My House.house", buttonLabel: "Create" });
  return r.canceled || !r.filePath ? null : r.filePath;
});

ipcMain.handle("torins:importModelDialog", async () => {
  const m = await dialog.showOpenDialog(win!, { title: "Import house.json", properties: ["openFile"], filters: [{ name: "House model", extensions: ["json"] }] });
  if (m.canceled || !m.filePaths[0]) return null;
  const model = m.filePaths[0];
  const name = basename(dirname(model)) || "House";
  const p = await dialog.showSaveDialog(win!, { title: "Save the new house as", defaultPath: `${name}.house`, buttonLabel: "Create" });
  return p.canceled || !p.filePath ? null : { model, project: p.filePath };
});

ipcMain.handle("torins:addSourcesDialog", async () => {
  const r = await dialog.showOpenDialog(win!, {
    title: "Add plans and photos of the house",
    properties: ["openFile", "multiSelections"],
    filters: [{ name: "Plans and photos", extensions: ["pdf", "png", "jpg", "jpeg", "tif", "tiff", "webp"] }],
  });
  return r.canceled ? null : r.filePaths;
});

ipcMain.handle("torins:initialProject", () => argProject());

ipcMain.handle("torins:startAgent", async (_e, agent: string, cols: number, rows: number, resume: boolean) => {
  if (!projectRoot) throw new Error("open a house first");
  const spec = await sidecar!.call("agents.prepare", { agent, resume: !!resume }); // writes the agent's config for this project
  return terminals.start(spec, cols, rows);
});
ipcMain.on("torins:termWrite", (_e, id: number, data: string) => terminals.write(id, data));
ipcMain.on("torins:termResize", (_e, id: number, cols: number, rows: number) => terminals.resize(id, cols, rows));
ipcMain.on("torins:termKill", (_e, id: number) => terminals.kill(id));

app.whenReady().then(() => {
  sidecar = startSidecar();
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
