// Agent terminals: the user's own CLI agents (Claude Code, OpenCode ...) in a real pty, in the
// project folder, connected to the torins MCP server. Output streams to the renderer (xterm.js).
import { log } from "./log.js";
import { createRequire } from "node:module";
import type { IPty } from "node-pty";
import type { WebContents } from "electron";

const require = createRequire(import.meta.url);
const pty: typeof import("node-pty") = require("node-pty");

export interface LaunchSpec {
  command: string;
  args: string[];
  cwd: string;
  env?: Record<string, string>;
}

/**
 * Variables that tie a process to *another* running agent session (e.g. when Torins itself was
 * started from inside Claude Code). An agent started by Torins is a fresh session, so these must
 * not leak into it; some are credentials for the parent's messaging channel. Configuration
 * variables (CLAUDE_CODE_USE_BEDROCK, ANTHROPIC_*, ...) are kept.
 */
const SESSION_VARS = [
  "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_SESSION_ID",
  "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_MESSAGING_SOCKET",
  "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SSE_PORT",
];

export function agentEnv(base: NodeJS.ProcessEnv, extra: Record<string, string> = {}): Record<string, string> {
  const env: Record<string, string> = {};
  for (const [k, v] of Object.entries(base)) if (v !== undefined && !SESSION_VARS.includes(k)) env[k] = v;
  return { ...env, ...extra, TERM: "xterm-256color", COLORTERM: "truecolor" };
}

export class Terminals {
  private next = 1;
  private live = new Map<number, IPty>();

  constructor(private target: () => WebContents | undefined) {}

  start(spec: LaunchSpec, cols: number, rows: number): number {
    const id = this.next++;
    const p = pty.spawn(spec.command, spec.args, {
      name: "xterm-256color",
      cols: Math.max(20, cols),
      rows: Math.max(5, rows),
      cwd: spec.cwd,
      env: agentEnv(process.env, spec.env),
    });
    this.live.set(id, p);
    p.onData((data) => this.target()?.send("torins:term", { id, data }));
    p.onExit(({ exitCode, signal }) => {
      log("terminal-exit", `${id} code ${exitCode}${signal ? ` signal ${signal}` : ""}`);
      this.live.delete(id);
      this.target()?.send("torins:term", { id, exit: exitCode });
    });
    return id;
  }

  write(id: number, data: string): void {
    this.live.get(id)?.write(data);
  }

  resize(id: number, cols: number, rows: number): void {
    try {
      this.live.get(id)?.resize(Math.max(20, cols), Math.max(5, rows));
    } catch {
      /* the process may have just exited */
    }
  }

  kill(id: number): void {
    this.live.get(id)?.kill();
  }

  killAll(): void {
    for (const p of this.live.values()) p.kill();
    this.live.clear();
  }
}
