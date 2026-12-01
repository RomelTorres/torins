// The Python core as a child process: JSON-RPC 2.0 over stdio, one message per line.
import { log } from "./log.js";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { EventEmitter } from "node:events";
import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import type { RpcMethod, RpcMethods, SidecarNote } from "../shared/ipc.js";

export interface SidecarCommand {
  command: string;
  args: string[];
  cwd?: string;
}

/** Find the core package by walking up from `start` (dev checkouts). */
export function findCoreDir(start: string): string | null {
  let dir = resolve(start);
  for (;;) {
    const core = join(dir, "packages", "core", "pyproject.toml");
    if (existsSync(core)) return dirname(core);
    const up = dirname(dir);
    if (up === dir) return null;
    dir = up;
  }
}

/**
 * How to start the core, per platform:
 * 1. TORINS_PYTHON: a Python that has torins_core installed (packaged builds set this).
 * 2. A dev checkout: `uv run --project packages/core python -m torins_core.sidecar`.
 */
export function sidecarCommand(start: string, env = process.env): SidecarCommand {
  const mod = ["-m", "torins_core.sidecar"];
  if (env.TORINS_PYTHON) return { command: env.TORINS_PYTHON, args: mod };
  const core = findCoreDir(start);
  if (!core) throw new Error("Torins core not found: set TORINS_PYTHON to a Python with torins_core installed");
  const uv = env.TORINS_UV || (process.platform === "win32" ? "uv.exe" : "uv");
  return { command: uv, args: ["run", "--quiet", "--project", core, "python", ...mod], cwd: core };
}

type Pending = { resolve: (v: unknown) => void; reject: (e: Error) => void; method: string };

export class Sidecar extends EventEmitter<{ note: [SidecarNote]; stderr: [string] }> {
  private proc: ChildProcessWithoutNullStreams;
  private nextId = 1;
  private pending = new Map<number, Pending>();
  private buffer = "";

  constructor(cmd: SidecarCommand) {
    super();
    this.proc = spawn(cmd.command, cmd.args, {
      cwd: cmd.cwd,
      env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8" },
      windowsHide: true,
    });
    this.proc.stdout.setEncoding("utf8");
    this.proc.stdout.on("data", (chunk: string) => this.onData(chunk));
    this.proc.stderr.setEncoding("utf8");
    this.proc.stderr.on("data", (s: string) => this.emit("stderr", s));
    this.proc.on("exit", (code, signal) => {
      log("core-exit", `code ${code}${signal ? ` signal ${signal}` : ""}`);
      for (const p of this.pending.values()) p.reject(new Error(`core exited (${code}) during ${p.method}`));
      this.pending.clear();
      this.emit("note", { method: "sidecar.exited", params: { code } });
    });
    this.proc.on("error", (e) => this.emit("stderr", `failed to start core: ${e.message}\n`));
  }

  private onData(chunk: string): void {
    this.buffer += chunk;
    let nl: number;
    while ((nl = this.buffer.indexOf("\n")) >= 0) {
      const line = this.buffer.slice(0, nl).trim();
      this.buffer = this.buffer.slice(nl + 1);
      if (!line) continue;
      let msg: { id?: number; result?: unknown; error?: { message: string }; method?: string; params?: Record<string, unknown> };
      try {
        msg = JSON.parse(line);
      } catch {
        this.emit("stderr", `bad line from core: ${line}\n`);
        continue;
      }
      if (msg.id != null && this.pending.has(msg.id)) {
        const p = this.pending.get(msg.id)!;
        this.pending.delete(msg.id);
        if (msg.error) p.reject(new Error(msg.error.message));
        else p.resolve(msg.result);
      } else if (msg.method) {
        this.emit("note", { method: msg.method as SidecarNote["method"], params: msg.params ?? {} });
      }
    }
  }

  call<M extends RpcMethod>(method: M, params: RpcMethods[M][0]): Promise<RpcMethods[M][1]> {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, method });
      this.proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
    });
  }

  close(): void {
    this.proc.stdin.end();
    setTimeout(() => this.proc.kill(), 2000).unref();
  }
}
