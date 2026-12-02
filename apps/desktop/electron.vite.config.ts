import react from "@vitejs/plugin-react";
import { defineConfig } from "electron-vite";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import type { Plugin } from "vite";

// three's Basis transcoder for KTX2 textures, next to the page in basis/. KTX2Loader would run it
// in a worker made from a blob, which inherits the page's Content-Security-Policy, and the
// transcoder's Emscripten glue needs eval; a worker loaded from its own file does not inherit it.
// So the worker's source (what KTX2Loader puts in the blob) is written out as basis/ktx2-worker.js.
const basisDir = join(dirname(createRequire(import.meta.url).resolve("three")), "../examples/jsm/libs/basis");

async function basisFiles(): Promise<Record<string, string | Uint8Array>> {
  const { KTX2Loader } = await import("three/examples/jsm/loaders/KTX2Loader.js");
  const K = KTX2Loader as unknown as Record<string, unknown> & { BasisWorker: () => void };
  const fn = K.BasisWorker.toString();
  const worker = [
    "/* constants */",
    `let _EngineFormat = ${JSON.stringify(K.EngineFormat)}`,
    `let _EngineType = ${JSON.stringify(K.EngineType)}`,
    `let _TranscoderFormat = ${JSON.stringify(K.TranscoderFormat)}`,
    `let _BasisFormat = ${JSON.stringify(K.BasisFormat)}`,
    "/* basis_transcoder.js */",
    readFileSync(join(basisDir, "basis_transcoder.js"), "utf8"),
    "/* worker */",
    fn.substring(fn.indexOf("{") + 1, fn.lastIndexOf("}")),
  ].join("\n");
  return { "ktx2-worker.js": worker, "basis_transcoder.wasm": new Uint8Array(readFileSync(join(basisDir, "basis_transcoder.wasm"))) };
}

function basisTranscoder(): Plugin {
  return {
    name: "torins-basis-transcoder",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const name = req.url?.match(/\/basis\/([\w.-]+)$/)?.[1];
        if (!name) return next();
        void basisFiles().then((files) => {
          if (!(name in files)) return next();
          res.setHeader("Content-Type", name.endsWith(".wasm") ? "application/wasm" : "text/javascript");
          res.end(files[name]);
        }, next);
      });
    },
    async generateBundle() {
      for (const [name, source] of Object.entries(await basisFiles())) this.emitFile({ type: "asset", fileName: `basis/${name}`, source });
    },
  };
}

export default defineConfig({
  main: {
    build: {
      externalizeDeps: true,
      // ktx2: the material compressor, run as a utility process (and by the installers' build)
      rollupOptions: { input: { index: resolve("src/main/index.ts"), ktx2: resolve("src/main/ktx2Process.ts") } },
    },
  },
  preload: { build: { externalizeDeps: true, rollupOptions: { output: { format: "cjs", entryFileNames: "[name].cjs" } } } },
  renderer: {
    root: resolve("src/renderer"),
    build: { rollupOptions: { input: resolve("src/renderer/index.html") } },
    plugins: [react(), basisTranscoder()],
  },
});
