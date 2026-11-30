// The main process's sidecar client against the real Python core.
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, describe, expect, it } from "vitest";
import { findCoreDir, Sidecar, sidecarCommand } from "../src/main/sidecar";

const here = fileURLToPath(new URL(".", import.meta.url));
const example = join(here, "../../../examples/simple_house.json");

describe("sidecarCommand", () => {
  it("finds the core in a checkout and prefers TORINS_PYTHON", () => {
    expect(findCoreDir(here)).toMatch(/packages[\\/]core$/);
    expect(sidecarCommand(here, { TORINS_PYTHON: "/opt/py" }).command).toBe("/opt/py");
    expect(sidecarCommand(here, {}).args).toContain("torins_core.sidecar");
  });
});

describe("agentEnv", () => {
  it("drops another session's markers but keeps configuration", async () => {
    const { agentEnv } = await import("../src/main/terminals");
    const env = agentEnv({ PATH: "/bin", CLAUDECODE: "1", CLAUDE_CODE_MESSAGING_TOKEN: "secret", CLAUDE_CODE_USE_BEDROCK: "1" });
    expect(env.PATH).toBe("/bin");
    expect(env.CLAUDE_CODE_USE_BEDROCK).toBe("1");
    expect(env.CLAUDECODE).toBeUndefined();
    expect(env.CLAUDE_CODE_MESSAGING_TOKEN).toBeUndefined();
    expect(env.TERM).toBe("xterm-256color");
  });
});

describe("Sidecar", () => {
  const sc = new Sidecar(sidecarCommand(here));
  afterAll(() => sc.close());

  it("answers, opens a project, edits and notifies", async () => {
    expect((await sc.call("ping", {})).core).toBeTruthy();
    const path = join(mkdtempSync(join(tmpdir(), "torins-")), "T.house");
    const info = await sc.call("project.import", { model_path: example, path });
    expect(info.version).toBe(1);
    const changed = new Promise<Record<string, unknown>>((r) => sc.on("note", (n) => n.method === "model.changed" && r(n.params)));
    const wall = info.model.levels[0].walls![0]!.id;
    const res = await sc.call("edit.run", { tool: "update_element", args: { element_id: wall, fields: { height: 3 } } });
    expect(res.is_error).toBe(false);
    expect((await changed).version).toBe(2);
    await expect(sc.call("project.open", { path: tmpdir() })).rejects.toThrow(/not a Torins project/);
  }, 60000);
});
