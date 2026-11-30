// The same fixtures torins-core runs (packages/core/tests/test_schema.py): both validators must agree.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { validate } from "../src/index.js";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const fix = join(root, "spec", "fixtures");
const read = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const codes = (data: unknown) => {
  const r = validate(data);
  return r.ok ? [] : [...new Set(r.issues.map((i) => i.code))].sort();
};
const files = (dir: string) => readdirSync(join(fix, dir)).filter((f) => f.endsWith(".json")).sort();

describe("valid fixtures", () => {
  it.each(files("valid"))("%s", (f) => expect(codes(read(join(fix, "valid", f)))).toEqual([]));
});

describe("invalid fixtures", () => {
  it.each(files("invalid"))("%s", (f) => {
    const c = read(join(fix, "invalid", f));
    expect(codes(c.model)).toEqual([...c.expect].sort());
  });
});

describe("examples", () => {
  it("simple_house is valid and gets defaults filled in", () => {
    const r = validate(read(join(root, "examples", "simple_house.json")));
    expect(r.ok).toBe(true);
    if (r.ok) expect(r.house.schema_version).toBe(2);
  });
  // Real private houses: checked when present in the git-ignored private/ folder (or TORINS_PRIVATE_MODELS).
  const priv = process.env.TORINS_PRIVATE_MODELS ?? join(root, "private");
  const models = existsSync(priv)
    ? readdirSync(priv, { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith("house.json"))
    : [];
  it.skipIf(!models.length).each(models.length ? models : ["-"])("private model %s", (f) => {
    expect(codes(read(join(priv, f)))).toEqual([]);
  });
});
