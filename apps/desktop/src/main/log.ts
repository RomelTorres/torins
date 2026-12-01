// The app's own log: userData/logs/torins.log, one line per event, kept to ~5 MB (one old file).
// For "why did it close?": crashes of any process, the window hanging, who quit, the core's errors.
// Local only; nothing is sent anywhere.
import { app } from "electron";
import { appendFileSync, mkdirSync, renameSync, statSync } from "node:fs";
import { join } from "node:path";

let file = "";

export function logPath(): string {
  return file;
}

export function initLog(): void {
  const dir = join(app.getPath("userData"), "logs");
  mkdirSync(dir, { recursive: true });
  file = join(dir, "torins.log");
  try {
    if (statSync(file).size > 5_000_000) renameSync(file, `${file}.1`);
  } catch {
    // no log yet
  }
  log("start", `Torins ${app.getVersion()}, Electron ${process.versions.electron}, ${process.platform}, pid ${process.pid}`);
}

export function log(kind: string, ...parts: unknown[]): void {
  const text = parts.map((p) => (typeof p === "string" ? p : p instanceof Error ? (p.stack ?? p.message) : JSON.stringify(p))).join(" ");
  const line = `${new Date().toISOString()} ${kind} ${text}\n`;
  if (process.env.TORINS_LOG_STDERR) process.stderr.write(line);
  try {
    if (file) appendFileSync(file, line);
  } catch {
    // a full disk must not take the app down
  }
}

/** Where a call came from (for closes and quits that nobody admits to). */
export function caller(): string {
  return (new Error().stack ?? "").split("\n").slice(2, 7).map((s) => s.trim()).join(" < ");
}
