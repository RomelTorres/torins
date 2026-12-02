// The only bridge between the sandboxed renderer and the main process.
import { contextBridge, ipcRenderer, webUtils, type IpcRendererEvent } from "electron";
import type { MenuCommand, SidecarNote, TermEvent, TorinsApi } from "../shared/ipc.js";

const api: TorinsApi = {
  rpc: (method, params) => ipcRenderer.invoke("torins:rpc", method, params),
  readFile: (path) => ipcRenderer.invoke("torins:readFile", path),
  compressMaterial: (dir) => ipcRenderer.send("torins:compressMaterial", dir),
  app: {
    get: () => ipcRenderer.invoke("torins:app.get"),
    set: (changes) => ipcRenderer.invoke("torins:app.set", changes),
  },
  library: {
    list: () => ipcRenderer.invoke("torins:library", "list"),
    create: (name, from) => ipcRenderer.invoke("torins:library", "create", name, from),
    open: (path) => ipcRenderer.invoke("torins:library", "open", path),
    addExisting: () => ipcRenderer.invoke("torins:library", "addExisting"),
    importModel: () => ipcRenderer.invoke("torins:library", "importModel"),
    close: () => ipcRenderer.invoke("torins:library", "close"),
    importZip: (path) => ipcRenderer.invoke("torins:library", "importZip", path),
    share: () => ipcRenderer.invoke("torins:library", "share"),
    exportDrawings: (ids, format) => ipcRenderer.invoke("torins:library", "exportDrawings", ids, format),
    exportModel: (format) => ipcRenderer.invoke("torins:library", "exportModel", format),
    rename: (path, name) => ipcRenderer.invoke("torins:library", "rename", path, name),
    duplicate: (path) => ipcRenderer.invoke("torins:library", "duplicate", path),
    forget: (path) => ipcRenderer.invoke("torins:library", "forget", path),
    trash: (path) => ipcRenderer.invoke("torins:library", "trash", path),
    reveal: (path) => ipcRenderer.invoke("torins:library", "reveal", path),
    chooseFolder: () => ipcRenderer.invoke("torins:library", "chooseFolder"),
  },
  pathsOf: (files) => files.map((f) => webUtils.getPathForFile(f)).filter(Boolean),
  onMenu: (cb) => {
    const h = (_e: IpcRendererEvent, cmd: MenuCommand) => cb(cmd);
    ipcRenderer.on("torins:menu", h);
    return () => ipcRenderer.removeListener("torins:menu", h);
  },
  addSourcesDialog: () => ipcRenderer.invoke("torins:addSourcesDialog"),
  initialProject: () => ipcRenderer.invoke("torins:initialProject"),
  startAgent: (agent, cols, rows, resume) => ipcRenderer.invoke("torins:startAgent", agent, cols, rows, resume),
  termWrite: (id, data) => ipcRenderer.send("torins:termWrite", id, data),
  termResize: (id, cols, rows) => ipcRenderer.send("torins:termResize", id, cols, rows),
  termKill: (id) => ipcRenderer.send("torins:termKill", id),
  onTerm: (cb) => {
    const h = (_e: IpcRendererEvent, ev: TermEvent) => cb(ev);
    ipcRenderer.on("torins:term", h);
    return () => ipcRenderer.removeListener("torins:term", h);
  },
  onNote: (cb) => {
    const h = (_e: IpcRendererEvent, note: SidecarNote) => cb(note);
    ipcRenderer.on("torins:note", h);
    return () => ipcRenderer.removeListener("torins:note", h);
  },
};

contextBridge.exposeInMainWorld("torins", api);
