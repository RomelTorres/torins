// Drawings: technical sheets made from the model (a floor plan per level), drawn by the core as
// SVG. They are made again whenever the model changes, so they are never out of date; "Keep a
// copy" freezes one. The scan of the same level can be laid underneath to compare.
import { useEffect, useMemo, useRef, useState } from "react";
import { Archive, Download, Layers, Maximize, ScanLine } from "lucide-react";
import type { DrawingDef, DrawingInfo, KeptDrawing } from "../../shared/ipc";
import { useFileUrl, useZoomPan } from "./Sources";
import { t } from "./strings";
import { Badge, Button, EmptyState, IconButton, Menu } from "./ui";
import { clean } from "./util";

const api = window.torins;
const PX_PER_MM = 4; // the sheet's size on screen at zoom 1
const LAYERS = ["dims", "labels", "furniture", "roof", "stairs", "sections"] as const;
type Layer = (typeof LAYERS)[number];

export function Drawings(props: {
  bump: number; // changes when the model changes
  selected: string | null;
  onPick: (id: string) => void;
  onStatus: (text: string, tone: "ok" | "err" | "busy") => void;
  onCurrent?: (id: string | null) => void;
}) {
  const [list, setList] = useState<{ drawings: DrawingDef[]; saved: KeptDrawing[] } | null>(null);
  const [cur, setCur] = useState<string | null>(null);
  useEffect(() => props.onCurrent?.(cur), [cur]); // eslint-disable-line react-hooks/exhaustive-deps
  const [sheet, setSheet] = useState<{ svg: string; info: DrawingInfo | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hidden, setHidden] = useState<Set<Layer>>(new Set());
  const [scan, setScan] = useState(false);
  const [scanOpacity, setScanOpacity] = useState(0.6);
  const [listBump, setListBump] = useState(0);

  useEffect(() => {
    void api.rpc("drawings.list", {}).then((l) => {
      setList(l);
      setCur((c) => (c && [...l.drawings, ...l.saved].some((d) => d.id === c) ? c : l.drawings[0]?.id ?? null));
    }, (e) => setError(clean(e)));
  }, [props.bump, listBump]);

  useEffect(() => {
    if (!cur) return setSheet(null);
    let live = true;
    void api.rpc("drawings.render", { drawing_id: cur }).then((s) => live && (setSheet(s), setError(null)), (e) => live && setError(clean(e)));
    return () => {
      live = false;
    };
  }, [cur, props.bump]);

  const kept = cur?.startsWith("kept-") ?? false;

  async function keep() {
    if (!cur || kept) return;
    try {
      const k = await api.rpc("drawings.keep", { drawing_id: cur });
      props.onStatus(t("drawings.kept", { title: k.title }), "ok");
      setListBump((b) => b + 1);
    } catch (e) {
      props.onStatus(clean(e), "err");
    }
  }

  async function exportAs(format: "pdf" | "svg", all: boolean) {
    const ids = all ? (list?.drawings.map((d) => d.id) ?? []) : cur ? [cur] : [];
    if (!ids.length) return;
    try {
      const paths = await api.library.exportDrawings(ids, format);
      if (paths?.length) props.onStatus(t("drawings.exported", { path: paths[0]! + (paths.length > 1 ? ` (+${paths.length - 1})` : "") }), "ok");
    } catch (e) {
      props.onStatus(clean(e), "err");
    }
  }

  return (
    <div className="drawings" data-testid="drawings">
      <nav className="sources-list">
        {error && <p className="err">{error}</p>}
        {(["plan", "elevation", "section"] as const).map((type) => {
          const ds = list?.drawings.filter((d) => d.type === type) ?? [];
          return ds.length ? [<h3 key={type}>{t(type === "plan" ? "drawings.plans" : type === "elevation" ? "drawings.elevations" : "drawings.sections")}</h3>, ...ds.map((d) => (
          <button key={d.id} className={`source-item ${cur === d.id ? "on" : ""}`} onClick={() => setCur(d.id)} data-testid="drawing-item" data-id={d.id}>
            <span>{d.title}</span>
            <Badge>{d.scale === "auto" ? t("drawings.auto") : `1:${d.scale}`}</Badge>
          </button>
        ))] : null;
        })}
        {!!list?.saved.length && <h3>{t("drawings.keptCopies")}</h3>}
        {list?.saved.map((d) => (
          <button key={d.id} className={`source-item ${cur === d.id ? "on" : ""}`} onClick={() => setCur(d.id)} data-testid="drawing-item" data-id={d.id}>
            <span>{d.title}</span>
          </button>
        ))}
      </nav>
      <div className="sources-main">
        {list && !list.drawings.length && !list.saved.length ? (
          <EmptyState icon={Layers} title={t("drawings.empty.title")} text={t("drawings.empty.text")} testid="drawings-empty" />
        ) : sheet ? (
          <SheetView key={cur} svg={sheet.svg} info={sheet.info} hidden={hidden} scan={scan} scanOpacity={scanOpacity} selected={props.selected} onPick={props.onPick} onOpen={setCur}
            tools={
              <>
                <Menu trigger={<Button icon={Layers} testid="drawing-layers">{t("drawings.layers")}</Button>}
                  items={LAYERS.map((l) => ({
                    label: t(`drawings.layer.${l}`),
                    checked: !hidden.has(l),
                    onSelect: () => setHidden((h) => { const n = new Set(h); if (n.has(l)) n.delete(l); else n.add(l); return n; }),
                  }))} />
                {sheet.info?.underlay && (
                  <>
                    <Button icon={ScanLine} selected={scan} onClick={() => setScan(!scan)} tip={t("drawings.scan.tip")} testid="drawing-scan">{t("drawings.scan")}</Button>
                    {scan && <input type="range" min={0.1} max={1} step={0.05} value={scanOpacity} onChange={(e) => setScanOpacity(+e.target.value)} aria-label={t("drawings.scanOpacity")} />}
                  </>
                )}
                <span className="spacer" />
                {!kept && <Button icon={Archive} onClick={() => void keep()} tip={t("drawings.keep.tip")} testid="drawing-keep">{t("drawings.keep")}</Button>}
                <Menu trigger={<Button icon={Download} testid="drawing-export">{t("drawings.export")}</Button>} align="end"
                  items={[
                    { label: t("drawings.export.pdf"), onSelect: () => void exportAs("pdf", false) },
                    { label: t("drawings.export.svg"), onSelect: () => void exportAs("svg", false) },
                    "sep",
                    { label: t("drawings.export.all"), onSelect: () => void exportAs("pdf", true) },
                  ]} />
              </>
            } />
        ) : (
          <p className="muted center">{t("sources.drawing")}</p>
        )}
      </div>
    </div>
  );
}

function SheetView(p: {
  svg: string;
  info: DrawingInfo | null;
  hidden: Set<Layer>;
  scan: boolean;
  scanOpacity: number;
  selected: string | null;
  onPick: (id: string) => void;
  onOpen: (drawingId: string) => void;
  tools: React.ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const size = useMemo(() => {
    const m = /viewBox="0 0 ([\d.]+) ([\d.]+)"/.exec(p.svg);
    return m ? [+m[1]! * PX_PER_MM, +m[2]! * PX_PER_MM] : [1188, 840];
  }, [p.svg]);
  const zp = useZoomPan(size[0]!, size[1]!, box);
  const under = p.info?.underlay ?? null;
  const scanUrl = useFileUrl(p.scan && under ? under.image : null);
  const down = useRef<{ x: number; y: number; target: Element } | null>(null);

  const classes = ["drawing-host", ...[...p.hidden].map((l) => `hide-${l}`), p.scan && scanUrl ? "with-scan" : ""].join(" ");
  const selCss = p.selected ? `.drawing-host [data-id="${CSS.escape(p.selected)}"] { stroke: var(--accent) !important; stroke-width: 0.6px; fill: var(--accent-soft); }` : "";

  return (
    <div className="page-view">
      <div className="source-bar">
        {p.tools}
        <IconButton icon={Maximize} onClick={zp.fit} label={t("sources.fit")} />
      </div>
      <div ref={box} className="zoom-box" {...zp.handlers}
        onPointerDown={(e) => { down.current = { x: e.clientX, y: e.clientY, target: e.target as Element }; zp.handlers.onPointerDown(e); }}
        onPointerUp={(e) => {
          zp.handlers.onPointerUp();
          const d = down.current;
          down.current = null;
          if (!d || Math.hypot(e.clientX - d.x, e.clientY - d.y) > 4) return;
          const el = d.target.closest("[data-id]");
          const id = el?.getAttribute("data-id");
          if (!id) return;
          if (el!.getAttribute("data-kind") === "section") p.onOpen(id); // a cut line: open that section
          else p.onPick(id);
        }}
        data-testid="drawing-canvas">
        <style>{selCss}</style>
        <div className={classes} style={{ width: size[0], height: size[1], transform: `translate(${zp.t.x}px, ${zp.t.y}px) scale(${zp.t.k})` }}>
          {p.scan && scanUrl && under && p.info && (
            <img className="drawing-scan" src={scanUrl} alt="" draggable={false}
              style={{ left: `${(under.x / p.info.width_mm) * 100}%`, top: `${(under.y / p.info.height_mm) * 100}%`, width: `${(under.width / p.info.width_mm) * 100}%`, height: `${(under.height / p.info.height_mm) * 100}%`, opacity: p.scanOpacity }} />
          )}
          {/* the SVG comes from our own core; element texts are escaped there */}
          <div className="drawing-svg" dangerouslySetInnerHTML={{ __html: p.svg }} />
        </div>
      </div>
    </div>
  );
}
