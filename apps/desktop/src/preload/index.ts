// The only bridge between the sandboxed renderer and the main process.
import { contextBridge, ipcRenderer, type IpcRendererEvent } from "electron";
import type { SidecarNote, TorinsApi } from "../shared/ipc.js";

const api: TorinsApi = {
  rpc: (method, params) => ipcRenderer.invoke("torins:rpc", method, params),
  readFile: (path) => ipcRenderer.invoke("torins:readFile", path),
  openProjectDialog: () => ipcRenderer.invoke("torins:openProjectDialog"),
  newProjectDialog: () => ipcRenderer.invoke("torins:newProjectDialog"),
  importModelDialog: () => ipcRenderer.invoke("torins:importModelDialog"),
  initialProject: () => ipcRenderer.invoke("torins:initialProject"),
  onNote: (cb) => {
    const h = (_e: IpcRendererEvent, note: SidecarNote) => cb(note);
    ipcRenderer.on("torins:note", h);
    return () => ipcRenderer.removeListener("torins:note", h);
  },
};

contextBridge.exposeInMainWorld("torins", api);
