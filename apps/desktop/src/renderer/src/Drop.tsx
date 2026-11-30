// Drag and drop from the desktop: one router for the whole window. The core says what each
// dropped path is (import.plan); Home turns plans and photos into a new house, a house folder,
// house.json or zip into an opened house; an open house takes plans and photos as sources.
import { useEffect, useRef, useState } from "react";
import type { DropItem, ProjectInfo } from "../../shared/ipc";
import { t } from "./strings";
import { Confirm, toast } from "./ui";
import { clean } from "./util";

const api = window.torins;
const HOUSE_KINDS = new Set(["house", "model", "archive"]);

/** Ask House to show Sources (after an import). */
export const SHOW_SOURCES = "torins:show-sources";

const stem = (path: string) => (path.split(/[\\/]/).filter(Boolean).pop() ?? path).replace(/\.[^.]*$/, "");

/** Add plans and photos to the open house, with progress in a toast. */
/** While the first-run steps are shown, dropped plans and photos go to them instead of a new house. */
let firstRunDrop: ((paths: string[]) => void) | null = null;
export const setFirstRunDrop = (f: ((paths: string[]) => void) | null) => void (firstRunDrop = f);

export async function addSources(paths: string[]): Promise<string> {
  let close = toast({ text: t("sources.adding"), tone: "info", ms: 600000 });
  const off = api.onNote((n) => {
    if (n.method !== "sources.progress") return;
    close();
    close = toast({ text: t("drop.progress", n.params as Record<string, string | number>), tone: "info", ms: 600000 });
  });
  try {
    return (await api.rpc("sources.add", { paths })).text;
  } finally {
    off();
    close();
  }
}

/** Run what a drop asks for. Exported for the e2e test hook (synthetic File objects have no path). */
export async function routeDrop(
  paths: string[],
  project: ProjectInfo | null,
  open: (p: ProjectInfo) => void,
  askOther: (item: DropItem) => void,
): Promise<void> {
  const items = await api.rpc("import.plan", { paths });
  const bad = items.filter((i) => i.as === "unsupported");
  const houses = items.filter((i) => HOUSE_KINDS.has(i.as));
  const sources = items.flatMap((i) => (i.as === "folder" ? i.files ?? [] : i.as === "plan" || i.as === "photo" ? [i.path] : []));
  if (bad.length) toast({ text: t(houses.length || sources.length ? "drop.skipped" : "drop.nothing", { n: bad.length, why: bad.map((b) => `${stem(b.path)}: ${b.why}`).join("; ") }), tone: "err" });
  if (houses.length) {
    if (project) askOther(houses[0]!);
    else open(await openHouse(houses[0]!));
    return;
  }
  if (!sources.length) return;
  if (!project && firstRunDrop) return firstRunDrop(sources);
  if (!project) {
    const first = items.find((i) => i.as !== "unsupported")!;
    open(await api.library.create(stem(first.path)));
  }
  const text = await addSources(sources);
  toast({ text: text.split("\n")[0] ?? text, tone: "ok" });
  window.dispatchEvent(new Event(SHOW_SOURCES));
}

async function openHouse(item: DropItem): Promise<ProjectInfo> {
  if (item.as === "house") return api.library.open(item.path);
  if (item.as === "model") return api.library.create("", { model: item.path });
  return api.library.importZip(item.path);
}

/** The whole-window drop zone; shows an overlay while files are dragged over the app. */
export function DropZone(p: { project: ProjectInfo | null; onOpen: (p: ProjectInfo | null) => void; onHome: () => Promise<void> }) {
  const [over, setOver] = useState(false);
  const [other, setOther] = useState<DropItem | null>(null);
  const depth = useRef(0);
  const props = useRef(p);
  props.current = p;

  useEffect(() => {
    const isFiles = (e: DragEvent) => !!e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files");
    const enter = (e: DragEvent) => {
      if (!isFiles(e)) return;
      depth.current += 1;
      setOver(true);
    };
    const leave = (e: DragEvent) => {
      if (!isFiles(e)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (!depth.current) setOver(false);
    };
    const overFn = (e: DragEvent) => {
      if (!isFiles(e)) return;
      e.preventDefault();
      e.dataTransfer!.dropEffect = "copy";
    };
    const drop = (e: DragEvent) => {
      depth.current = 0; // whatever was dropped, the drag is over
      setOver(false);
      if (!isFiles(e)) return;
      e.preventDefault();
      const paths = api.pathsOf(Array.from(e.dataTransfer!.files));
      if (!paths.length) return;
      const { project, onOpen } = props.current;
      routeDrop(paths, project, onOpen, setOther).catch((err) => toast({ text: clean(err), tone: "err" }));
    };
    window.addEventListener("dragenter", enter);
    window.addEventListener("dragleave", leave);
    window.addEventListener("dragover", overFn);
    window.addEventListener("drop", drop);
    // e2e: the import itself runs with real paths, since synthetic File objects have none
    (window as unknown as { __torinsDrop?: (paths: string[]) => Promise<void> }).__torinsDrop = (paths) =>
      routeDrop(paths, props.current.project, props.current.onOpen, setOther);
    return () => {
      window.removeEventListener("dragenter", enter);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("dragover", overFn);
      window.removeEventListener("drop", drop);
    };
  }, []);

  return (
    <>
      {over && (
        <div className="drop-overlay" data-testid="drop-overlay">
          <div className="drop-card">
            <h2>{t("drop.title")}</h2>
            <p>{t(p.project ? "drop.house" : "drop.home")}</p>
          </div>
        </div>
      )}
      <Confirm
        open={!!other}
        title={t("drop.otherHouse.title")}
        text={t("drop.otherHouse.text", { name: other ? stem(other.path) : "" })}
        ok={t("drop.otherHouse.ok")}
        onClose={() => setOther(null)}
        onOk={() => {
          const item = other!;
          setOther(null);
          void (async () => {
            try {
              await p.onHome();
              p.onOpen(await openHouse(item));
            } catch (e) {
              toast({ text: clean(e), tone: "err" });
            }
          })();
        }}
      />
    </>
  );
}
