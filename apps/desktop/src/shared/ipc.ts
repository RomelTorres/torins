// The IPC contract between the renderer and the main process (the renderer has no Node access).

/** Sidecar JSON-RPC methods and their params / results (see packages/core/src/torins_core/sidecar.py). */
export interface BuildInfo {
  version: number;
  glb: string;
  ms: number;
  message: string;
  /** ids of elements added or changed by this change */
  changed?: string[];
}

export interface ProjectInfo extends BuildInfo {
  root: string;
  name: string;
  model: import("@torins/schema").House;
}

export interface EditResult {
  text: string;
  is_error: boolean;
  build?: BuildInfo;
}

export interface HistoryLog {
  entries: { sha: string; message: string; time: number }[];
  can_undo: boolean;
  can_redo: boolean;
}

export interface Selection {
  kind: string;
  id: string;
  level?: string | null;
  point?: [number, number, number];
  normal?: [number, number, number];
  room?: string;
  room_name?: string;
  face_room?: string;
}

export interface AgentInfo {
  id: string;
  name: string;
  command: string | null;
  ready: boolean;
  note: string;
  can_resume: boolean;
}

export interface AgentSettings {
  default_agent: string;
  preapprove_tools: boolean;
}

export interface TermEvent {
  id: number;
  data?: string;
  exit?: number;
}

export interface RpcMethods {
  ping: [Record<string, never>, { core: string; python: string }];
  "project.open": [{ path: string }, ProjectInfo];
  "project.create": [{ path: string; name?: string }, ProjectInfo];
  "project.import": [{ model_path: string; path: string }, ProjectInfo];
  "project.close": [Record<string, never>, null];
  "model.get": [Record<string, never>, import("@torins/schema").House];
  "model.build": [Record<string, never>, BuildInfo];
  "model.preview": [{ element_id: string; fields: Record<string, unknown> }, { glb: string; model: import("@torins/schema").House; ms: number }];
  "edit.run": [{ tool: string; args?: Record<string, unknown> }, EditResult];
  "history.undo": [Record<string, never>, EditResult];
  "history.redo": [Record<string, never>, EditResult];
  "history.log": [{ limit?: number }, HistoryLog];
  "select.enrich": [{ selection: Selection }, Selection];
  "select.clear": [Record<string, never>, null];
  "agents.list": [Record<string, never>, AgentInfo[]];
  "markup.save": [
    { png_base64: string; marks: (Selection & { shape: string })[]; note?: string },
    { number: number; image: string; elements: { kind: string; id: string; room?: string; face_room?: string; hits: number }[] },
  ];
  "stair.checks": [{ stair_id: string }, { code: string; ok: boolean; message: string }[]];
  "settings.get": [Record<string, never>, AgentSettings];
  "settings.set": [{ changes: Partial<AgentSettings> }, AgentSettings];
  "agents.prepare": [{ agent: string; resume?: boolean }, { command: string; args: string[]; cwd: string; env: Record<string, string> }];
  "sources.list": [Record<string, never>, SourcesInfo];
  "sources.add": [{ paths: string[] }, { text: string }];
  "photo.project": [{ photo: string; opacity?: number }, { image: string }];
}

export interface PageInfo {
  id: string;
  image: string;
  level: string | null;
  note: string;
  px_per_m_x: number | null;
  px_per_m_y: number | null;
  origin_px: [number, number] | null;
  normalized: boolean;
}

export interface PhotoCamera {
  f: number;
  width: number;
  height: number;
  position: [number, number, number];
  forward: [number, number, number];
  up: [number, number, number];
  vfov_deg: number;
  hfov_deg: number;
  rms_px: number;
}

export interface PhotoInfo {
  id: string;
  image: string;
  size: [number, number];
  note: string;
  camera: PhotoCamera | null;
  points: { px: [number, number]; xyz: [number, number, number]; label: string; error_px: number }[];
}

export interface SourcesInfo {
  pages: PageInfo[];
  photos: PhotoInfo[];
}

export type RpcMethod = keyof RpcMethods;

export interface SidecarNote {
  method: "model.changed" | "model.invalid" | "build.failed" | "sidecar.exited" | "app.show" | "app.say" | "sources.changed";
  params: Record<string, unknown>;
}

/** What the preload script exposes as window.torins. */
export interface TorinsApi {
  rpc<M extends RpcMethod>(method: M, params: RpcMethods[M][0]): Promise<RpcMethods[M][1]>;
  readFile(path: string): Promise<ArrayBuffer>;
  openProjectDialog(): Promise<string | null>;
  newProjectDialog(): Promise<string | null>;
  importModelDialog(): Promise<{ model: string; project: string } | null>;
  addSourcesDialog(): Promise<string[] | null>;
  onNote(cb: (note: SidecarNote) => void): () => void;
  initialProject(): Promise<string | null>;
  startAgent(agent: string, cols: number, rows: number, resume: boolean): Promise<number>;
  termWrite(id: number, data: string): void;
  termResize(id: number, cols: number, rows: number): void;
  termKill(id: number): void;
  onTerm(cb: (ev: TermEvent) => void): () => void;
}
