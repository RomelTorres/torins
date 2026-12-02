// What the app remembers between runs, per machine: where the houses are, the last one, the
// default assistant, the look. A JSON file in Electron's userData (TORINS_USER_DATA overrides the
// folder, so tests never touch the real one).
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { AppState } from "../shared/ipc.js";

export function defaults(documents: string): AppState {
  return {
    library_dir: process.env.TORINS_LIBRARY || join(documents, "Torins"), // the variable is for tests
    houses: [],
    last_house: null,
    default_agent: "",
    theme: "system",
    language: "system",
    details: false,
    panels: { side: 320, dock: 320, sideOpen: true },
    window: null,
  };
}

export class AppStore {
  private file: string;
  state: AppState;

  constructor(userData: string, documents: string) {
    this.file = join(userData, "app.json");
    const base = defaults(documents);
    let saved: Partial<AppState> = {};
    try {
      saved = JSON.parse(readFileSync(this.file, "utf8")) as Partial<AppState>;
    } catch {
      /* first run, or an unreadable file: start fresh */
    }
    this.state = { ...base, ...saved, panels: { ...base.panels, ...saved.panels } };
    mkdirSync(userData, { recursive: true });
  }

  set(changes: Partial<AppState>): AppState {
    this.state = { ...this.state, ...changes };
    const tmp = this.file + ".tmp";
    writeFileSync(tmp, JSON.stringify(this.state, null, 1));
    renameSync(tmp, this.file);
    return this.state;
  }

  /** A house was opened: it becomes the last one and moves to the front of the known houses. */
  opened(path: string): void {
    const houses = [{ path, opened: Date.now() }, ...this.state.houses.filter((h) => h.path !== path)].slice(0, 200);
    this.set({ houses, last_house: path });
  }

  forget(path: string): void {
    this.set({ houses: this.state.houses.filter((h) => h.path !== path), last_house: this.state.last_house === path ? null : this.state.last_house });
  }

  /** The last house, if it still exists. */
  lastHouse(): string | null {
    const p = this.state.last_house;
    return p && existsSync(join(p, "house.json")) ? p : null;
  }
}
