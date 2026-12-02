// Copy the logo and the README's media into the site, so they live in one place in the repo.
import { cpSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const repo = join(site, "..");
mkdirSync(join(site, "public/media"), { recursive: true });
mkdirSync(join(site, "src/assets"), { recursive: true });
cpSync(join(repo, "docs/media"), join(site, "public/media"), { recursive: true });
for (const f of ["torins-mark.png", "torins-lockup.png"]) cpSync(join(repo, "logo", f), join(site, "src/assets", f));
cpSync(join(repo, "logo/torins-mark.png"), join(site, "public/favicon.png"));
console.log("assets copied");
