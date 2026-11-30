// Generate src/house.ts from generated/house.schema.json (which torins-core dump-schema writes).
import { readFile, writeFile } from "node:fs/promises";
import { compile } from "json-schema-to-typescript";

const here = new URL("..", import.meta.url);
const schema = JSON.parse(await readFile(new URL("generated/house.schema.json", here), "utf8"));
delete schema.$id;

// json-schema-to-typescript speaks draft-07: turn 2020-12 tuples (prefixItems) into `items` arrays,
// and drop per-field titles so fields don't become aliases like `Id1`. Only $defs keep their names.
function prep(node, isDef = false) {
  if (Array.isArray(node)) return node.forEach((n) => prep(n));
  if (!node || typeof node !== "object") return;
  if (node.prefixItems) {
    node.items = node.prefixItems;
    delete node.prefixItems;
  }
  if (!isDef) delete node.title;
  for (const [k, v] of Object.entries(node)) {
    if (k === "$defs") for (const d of Object.values(v)) prep(d, true);
    else if (k === "properties") for (const f of Object.values(v)) prep(f);
    else prep(v);
  }
}
prep(schema, true);
const ts = await compile(schema, "House", {
  bannerComment: "/* Generated from generated/house.schema.json by scripts/gen-types.mjs. Do not edit. */",
  additionalProperties: false,
  unreachableDefinitions: true,
  style: { singleQuote: false, printWidth: 120 },
});
await writeFile(new URL("src/house.ts", here), ts);
console.log("wrote src/house.ts");
