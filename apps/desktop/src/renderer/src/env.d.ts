import type { TorinsApi } from "../../shared/ipc";

declare global {
  interface Window {
    torins: TorinsApi;
    __viewer?: import("./viewer/Viewer").Viewer;
  }
}
