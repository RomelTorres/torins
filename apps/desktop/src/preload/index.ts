// The only bridge between the sandboxed renderer and the main process.
import { contextBridge, ipcRenderer, type IpcRendererEvent } from "electron";
import type { SidecarNote, TermEvent, TorinsApi } from "../shared/ipc.js";

const api: TorinsApi = {
  rpc: (method, params) => ipcRenderer.invoke("torins:rpc", method, params),
  readFile: (path) => ipcRenderer.invoke("torins:readFile", path),
  openProjectDialog: () => ipcRenderer.invoke("torins:openProjectDialog"),
  newProjectDialog: () => ipcRenderer.invoke("torins:newProjectDialog"),
  importModelDialog: () => ipcRenderer.invoke("torins:importModelDialog"),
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
