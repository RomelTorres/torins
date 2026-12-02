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
  /** message: a sentence for the user; detail: the exact change (shown under "Details") */
  entries: { sha: string; message: string; detail: string; time: number }[];
  can_undo: boolean;
  can_redo: boolean;
}

export interface Selection {
  kind: string;
  id: string;
  /** what a person would call it: "North wall of Living room" */
  label?: string;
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

/** What the app remembers between runs (main process, userData/app.json). */
/** A real material that is here: its map files, real size, and credit line. */
export interface AssetLocal {
  id: string;
  dir: string;
  files: { color: string; normal: string; rough: string };
  size_m: [number, number];
  name?: string;
  credit: string;
}

/** One step of "what's next", as facts; the app words it. */
export interface NextStep {
  key: "plans" | "sort" | "scale" | "walls" | "roof" | "photos" | "furnish";
  done: boolean;
  have: number;
  of?: number;
  /** pages, levels, photos or rooms still to do */
  ids?: string[];
  stairs?: number;
  needs_stairs?: boolean;
}
export interface NextSteps {
  steps: NextStep[];
  current: NextStep["key"] | null;
  built: boolean;
  pages: number;
  photos: number;
}

export interface AppState {
  library_dir: string;
  /** houses the app knows, most recently opened first (also those outside the library folder) */
  houses: { path: string; opened: number }[];
  last_house: string | null;
  /** agent id that "Send to agent" starts; "" = the first installed one */
  default_agent: string;
  theme: "system" | "light" | "dark";
  /** "system" follows the system language when Torins speaks it */
  language: "system" | "en" | "de" | "es";
  /** show ids, exact changes and timings */
  details: boolean;
  panels: { side: number; dock: number; sideOpen: boolean };
  window: { x: number; y: number; width: number; height: number; maximized: boolean } | null;
}

/** A technical drawing made from the model (a floor plan per level by default). */
export interface DrawingDef {
  id: string;
  type: "plan" | "elevation" | "section";
  level?: string;
  /** the side an elevation shows */
  facing?: "N" | "E" | "S" | "W";
  /** a section: the way it looks, and where the cut plane is (x = at looking E/W, y = at looking N/S) */
  look?: "N" | "E" | "S" | "W";
  at?: number;
  name?: string;
  scale: number | "auto";
  paper: "A4" | "A3";
  title: string;
}
/** A frozen copy of a drawing; it does not follow the model. */
export interface KeptDrawing {
  id: string;
  of: string;
  title: string;
  file: string;
  at: string;
}
export interface DrawingInfo {
  id: string;
  scale: number;
  paper: string;
  width_mm: number;
  height_mm: number;
  mm_per_m: number;
  origin_mm: [number, number];
  /** the standard sheet of this level's scan, placed on the paper (mm), for comparing */
  underlay?: { page: string; image: string; x: number; y: number; width: number; height: number } | null;
}

/** What a dropped or chosen path is, from the core's import router. */
export interface DropItem {
  path: string;
  as: "house" | "model" | "archive" | "plan" | "photo" | "folder" | "unsupported";
  why: string;
  files?: string[];
}

/** A house on the home screen. */
export interface HouseCard {
  path: string;
  name: string;
  problem: string | null;
  modified?: number;
  levels?: number;
  rooms?: number;
  area_m2?: number;
  pages?: number;
  photos?: number;
  thumb?: string;
}

export interface AgentSettings {
  /** "" = follow the app-wide default */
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
  "project.thumbnail": [{ jpeg_base64: string }, null];
  "library.list": [{ folder: string | null; paths: string[] }, HouseCard[]];
  "library.create": [{ folder: string; name: string; model_path?: string | null; sample?: boolean }, ProjectInfo];
  "library.rename": [{ path: string; name: string }, { name: string }];
  "library.duplicate": [{ path: string }, { path: string }];
  "model.get": [Record<string, never>, import("@torins/schema").House];
  "model.build": [Record<string, never>, BuildInfo];
  "model.preview": [{ element_id: string; fields: Record<string, unknown> }, { glb: string; model: import("@torins/schema").House; ms: number }];
  "ask.answer": [{ ask_id: string; answers: (string | null)[]; dismissed?: boolean }, null];
  "model.preview_param": [{ parameter_id: string; value: number }, { glb: string; model: import("@torins/schema").House; ms: number }];
  "edit.run": [{ tool: string; args?: Record<string, unknown>; group?: string }, EditResult];
  "history.undo": [Record<string, never>, EditResult];
  "history.redo": [Record<string, never>, EditResult];
  "history.log": [{ limit?: number }, HistoryLog];
  "history.show": [{ sha: string }, { glb: string; model: import("@torins/schema").House }];
  "history.restore": [{ sha: string }, EditResult];
  "select.enrich": [{ selection: Selection }, Selection];
  "select.clear": [Record<string, never>, null];
  "agents.list": [Record<string, never>, AgentInfo[]];
  "agents.connect": [Record<string, never>, { config: string; folder: string }];
  "markup.save": [
    { png_base64: string; marks: (Selection & { shape: string })[]; note?: string },
    { number: number; image: string; elements: { kind: string; id: string; room?: string; face_room?: string; hits: number }[] },
  ];
  "stair.checks": [{ stair_id: string }, { code: string; ok: boolean; message: string }[]];
  "settings.get": [Record<string, never>, AgentSettings];
  "settings.set": [{ changes: Partial<AgentSettings> }, AgentSettings];
  "agents.prepare": [{ agent: string; resume?: boolean }, { command: string; args: string[]; cwd: string; env: Record<string, string> }];
  "sources.list": [Record<string, never>, SourcesInfo];
  "sources.add": [{ paths: string[]; kind?: "auto" | "plan" | "photo" }, { text: string }];
  "photo.project": [{ photo: string; opacity?: number }, { image: string }];
  "house.next": [Record<string, never>, NextSteps];
  "assets.local": [{ ids: string[]; fetch?: boolean }, Record<string, AssetLocal | null>];
  "assets.sky": [{ sky_id?: string; fetch?: boolean }, { id: string; file: string | null; paint_base: AssetLocal | null; skies: string[] }];
  "assets.models": [{ ids: string[]; fetch?: boolean }, Record<string, { id: string; gltf: string; files: Record<string, string>; size_m: number[] | null; credit: string } | null>];
  "render.blender": [{ refresh?: boolean }, { path: string; version: string } | null];
  "render.still": [{ camera: { position: number[]; target: number[]; fov_deg: number }; width?: number; height?: number; samples?: number }, { started: boolean }];
  "render.bake": [{ size?: number; samples?: number }, { started: boolean }];
  "bake.current": [Record<string, never>, { glb: string; lightmap: string; hash: string } | null];
  "assets.dirs": [Record<string, never>, { starter: string | null; cache: string }];
  "drawings.list": [Record<string, never>, { drawings: DrawingDef[]; saved: KeptDrawing[] }];
  "drawings.render": [{ drawing_id: string }, { svg: string; info: DrawingInfo | null }];
  "drawings.keep": [{ drawing_id: string; title?: string }, KeptDrawing];
  "drawings.export": [{ ids: string[]; dest: string; format: "pdf" | "svg" }, { paths: string[] }];
  "sources.set_kind": [{ source_id: string; kind: "plan" | "photo" }, { text: string }];
  "sources.remove": [{ source_id: string; delete_file?: boolean }, { text: string }];
  "import.plan": [{ paths: string[] }, DropItem[]];
  "project.export": [{ dest: string }, { path: string }];
  "library.import_zip": [{ zip_path: string; folder: string }, ProjectInfo];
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
  method: "model.changed" | "model.invalid" | "sources.progress" | "build.failed" | "sidecar.exited" | "app.show" | "app.say" | "app.ask" | "app.askDone" | "sources.changed" | "assets.ready" | "render.progress" | "render.done" | "bake.done";
  params: Record<string, unknown>;
}

/** Commands from the native menu to the window. */
export type MenuCommand = "new" | "open" | "home" | "share" | "undo" | "redo" | "view:3d" | "view:drawings" | "view:sources" | "panel" | "details" | "help";

/** Houses: the main process keeps the list and tells the core. */
export interface LibraryApi {
  list(): Promise<HouseCard[]>;
  /** A new house in the library folder: empty, the sample, or from a house.json. */
  create(name: string, from?: { sample?: boolean; model?: string }): Promise<ProjectInfo>;
  open(path: string): Promise<ProjectInfo>;
  /** Pick a house folder that lives somewhere else. */
  addExisting(): Promise<ProjectInfo | null>;
  /** Pick a house.json and make a house from it. */
  importModel(): Promise<ProjectInfo | null>;
  close(): Promise<void>;
  /** A house packed as a zip: unpack it into the library folder and open it. */
  importZip(path: string): Promise<ProjectInfo>;
  /** Save the open house as one zip file (asks where); null when cancelled. */
  share(): Promise<string | null>;
  /** Export drawings (asks where): one PDF, or a folder of SVG files. Paths written, or null. */
  exportDrawings(ids: string[], format: "pdf" | "svg"): Promise<string[] | null>;
  /** The 3D model as GLB (Blender, other 3D programs) or the house model itself (house.json). */
  exportModel(format: "glb" | "json"): Promise<string | null>;
  rename(path: string, name: string): Promise<void>;
  duplicate(path: string): Promise<void>;
  /** Take it off the list; the folder stays. */
  forget(path: string): Promise<void>;
  /** Move the folder to the system bin. */
  trash(path: string): Promise<void>;
  reveal(path: string): Promise<void>;
  chooseFolder(): Promise<AppState | null>;
}

/** What the preload script exposes as window.torins. */
export interface TorinsApi {
  rpc<M extends RpcMethod>(method: M, params: RpcMethods[M][0]): Promise<RpcMethods[M][1]>;
  readFile(path: string): Promise<ArrayBuffer>;
  /** GPU-compress a downloaded material's maps in the background (KTX2), for its next use. */
  compressMaterial(dir: string): void;
  app: { get(): Promise<AppState>; set(changes: Partial<AppState>): Promise<AppState> };
  library: LibraryApi;
  /** File-system paths of dropped files (the sandboxed page cannot read File.path). */
  pathsOf(files: File[]): string[];
  onMenu(cb: (cmd: MenuCommand) => void): () => void;
  addSourcesDialog(): Promise<string[] | null>;
  onNote(cb: (note: SidecarNote) => void): () => void;
  initialProject(): Promise<string | null>;
  startAgent(agent: string, cols: number, rows: number, resume: boolean): Promise<number>;
  termWrite(id: number, data: string): void;
  termResize(id: number, cols: number, rows: number): void;
  termKill(id: number): void;
  onTerm(cb: (ev: TermEvent) => void): () => void;
}
