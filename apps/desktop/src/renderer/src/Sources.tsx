// Sources: the house's plans and photos. A plan page shows the current model on top (walls,
// openings, rooms) and its wall corners can be dragged to fix the model; a calibrated photo shows
// the model drawn into it. The agent does the reading (extraction tools); this is where the user
// sees and corrects it.
import { useEffect, useMemo, useRef, useState } from "react";
import type { House } from "@torins/schema";
import type { PageInfo, PhotoInfo, SourcesInfo } from "../../shared/ipc";

const api = window.torins;
type P2 = [number, number];
type Current = { kind: "page" | "photo"; id: string };

const clean = (e: unknown) => String((e as Error)?.message ?? e).replace(/^Error invoking remote method '[^']+': (Error: )?/, "");

/** A blob URL for a project file; revoked when it changes. */
function useFileUrl(path: string | null, bump = 0): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return setUrl(null);
    let u: string | null = null;
    let live = true;
    void api.readFile(path).then((buf) => {
      if (!live) return;
      u = URL.createObjectURL(new Blob([buf]));
      setUrl(u);
    }, () => live && setUrl(null));
    return () => {
      live = false;
      if (u) URL.revokeObjectURL(u);
    };
  }, [path, bump]);
  return url;
}

/** Pan (drag the background) and zoom (wheel, around the cursor) over a w x h image. */
function useZoomPan(w: number, h: number, box: React.RefObject<HTMLDivElement | null>) {
  const [t, setT] = useState({ k: 1, x: 0, y: 0 });
  const fit = () => {
    const el = box.current;
    if (!el || !w || !h) return;
    const k = Math.min(el.clientWidth / w, el.clientHeight / h) * 0.96;
    setT({ k, x: (el.clientWidth - w * k) / 2, y: (el.clientHeight - h * k) / 2 });
  };
  useEffect(fit, [w, h]); // eslint-disable-line react-hooks/exhaustive-deps
  const drag = useRef<{ x: number; y: number; t: typeof t } | null>(null);
  return {
    t,
    fit,
    toImage: (cx: number, cy: number): P2 => {
      const r = box.current!.getBoundingClientRect();
      return [(cx - r.left - t.x) / t.k, (cy - r.top - t.y) / t.k];
    },
    handlers: {
      onWheel: (e: React.WheelEvent) => {
        const r = box.current!.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        const k = Math.min(20, Math.max(0.05, t.k * Math.exp(-e.deltaY * 0.0015)));
        setT({ k, x: mx - ((mx - t.x) * k) / t.k, y: my - ((my - t.y) * k) / t.k });
      },
      onPointerDown: (e: React.PointerEvent) => {
        if ((e.target as Element).closest("[data-handle]")) return;
        (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
        drag.current = { x: e.clientX, y: e.clientY, t };
      },
      onPointerMove: (e: React.PointerEvent) => {
        const d = drag.current;
        if (d) setT({ ...d.t, x: d.t.x + e.clientX - d.x, y: d.t.y + e.clientY - d.y });
      },
      onPointerUp: () => (drag.current = null),
    },
  };
}

export function Sources(props: {
  house: House | null;
  bump: number; // changes when the model or the sources change
  onSend: (text: string) => void;
  onViewFrom: (photo: PhotoInfo) => void;
  onStatus: (text: string, tone: "ok" | "err" | "busy") => void;
}) {
  const [info, setInfo] = useState<SourcesInfo | null>(null);
  const [cur, setCur] = useState<Current | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api.rpc("sources.list", {}).then((s) => {
      setInfo(s);
      setCur((c) => c ?? (s.pages.find((p) => p.level) ? { kind: "page", id: s.pages.find((p) => p.level)!.id } : s.photos[0] ? { kind: "photo", id: s.photos[0].id } : null));
    }, (e) => setError(clean(e)));
  }, [props.bump]);

  async function add() {
    const paths = await api.addSourcesDialog();
    if (!paths?.length) return;
    props.onStatus("Adding sources…", "busy");
    try {
      const r = await api.rpc("sources.add", { paths });
      props.onStatus(r.text.split("\n")[0] ?? "Added", "ok");
      setInfo(await api.rpc("sources.list", {}));
    } catch (e) {
      props.onStatus(clean(e), "err");
    }
  }

  const page = cur?.kind === "page" ? info?.pages.find((p) => p.id === cur.id) : undefined;
  const photo = cur?.kind === "photo" ? info?.photos.find((p) => p.id === cur.id) : undefined;
  const floorPlans = info?.pages.filter((p) => p.level) ?? [];
  const otherPages = info?.pages.filter((p) => !p.level) ?? [];

  return (
    <div className="sources">
      <nav className="sources-list">
        <button className="primary" onClick={() => void add()}>+ Add plans / photos…</button>
        {error && <p className="err">{error}</p>}
        {info && !info.pages.length && !info.photos.length && (
          <p className="muted">No plans or photos yet. Add the plan PDFs and photos of the house, then ask your agent to extract it (it calls <code>extraction_guide</code>).</p>
        )}
        {!!floorPlans.length && <h3>Floor plans</h3>}
        {floorPlans.map((p) => <Item key={p.id} on={cur?.id === p.id} onClick={() => setCur({ kind: "page", id: p.id })} title={p.id} badge={p.level ?? ""} note={p.note} />)}
        {!!info?.photos.length && <h3>Photos</h3>}
        {info?.photos.map((p) => (
          <Item key={p.id} on={cur?.id === p.id} onClick={() => setCur({ kind: "photo", id: p.id })} title={p.id}
            badge={p.camera ? `±${p.camera.rms_px.toFixed(0)} px` : ""} note={p.note} />
        ))}
        {!!otherPages.length && <h3>Other pages</h3>}
        {otherPages.map((p) => <Item key={p.id} on={cur?.id === p.id} onClick={() => setCur({ kind: "page", id: p.id })} title={p.id} badge="" note={p.note} />)}
      </nav>
      <div className="sources-main">
        {page && <PageView key={page.id} page={page} house={props.house} onSend={props.onSend} onStatus={props.onStatus} />}
        {photo && <PhotoView key={photo.id} photo={photo} bump={props.bump} onSend={props.onSend} onViewFrom={props.onViewFrom} />}
        {!page && !photo && <p className="muted center">Pick a plan page or a photo.</p>}
      </div>
    </div>
  );
}

function Item(p: { on: boolean; onClick: () => void; title: string; badge: string; note: string }) {
  return (
    <button className={`source-item ${p.on ? "on" : ""}`} onClick={p.onClick} title={p.note || p.title}>
      <span>{p.title}</span>
      {p.badge && <small className="badge">{p.badge}</small>}
      {p.note && <small className="note">{p.note}</small>}
    </button>
  );
}

// ------------------------------------------------------------------------------ plan page

function PageView(props: { page: PageInfo; house: House | null; onSend: (t: string) => void; onStatus: (t: string, tone: "ok" | "err" | "busy") => void }) {
  const { page } = props;
  const url = useFileUrl(page.image);
  const [size, setSize] = useState<P2>([0, 0]);
  const box = useRef<HTMLDivElement>(null);
  const zp = useZoomPan(size[0], size[1], box);
  const [overlay, setOverlay] = useState(true);
  const [dragging, setDragging] = useState<{ from: P2; to: P2 } | null>(null);

  useEffect(() => {
    if (!url) return;
    const img = new Image();
    img.onload = () => setSize([img.naturalWidth, img.naturalHeight]);
    img.src = url;
  }, [url]);

  const level = props.house?.levels.find((l) => l.id === page.level);
  const tf = page.px_per_m_x && page.px_per_m_y && page.origin_px ? { sx: page.px_per_m_x, sy: page.px_per_m_y, o: page.origin_px } : null;
  const P = (q: number[]): P2 => (tf ? [tf.o[0] + q[0]! * tf.sx, tf.o[1] - q[1]! * tf.sy] : [0, 0]);
  const M = (q: P2): P2 => (tf ? [(q[0] - tf.o[0]) / tf.sx, -(q[1] - tf.o[1]) / tf.sy] : [0, 0]);
  const near = (a: number[], b: number[]) => Math.hypot(a[0]! - b[0]!, a[1]! - b[1]!) < 0.01;
  // a corner being dragged moves every wall end / room corner on it (as move_wall_point will)
  const moved = (q: number[]): number[] => (dragging && near(q, dragging.from) ? dragging.to : q);

  const corners = useMemo(() => {
    const out: P2[] = [];
    for (const w of level?.walls ?? []) for (const q of [w.start, w.end] as P2[]) if (!out.some((o) => near(o, q))) out.push(q);
    return out;
  }, [level]);

  async function drop(from: P2, to: P2) {
    setDragging(null);
    if (Math.hypot(to[0] - from[0], to[1] - from[1]) < 0.005 || !level) return;
    props.onStatus("Moving the corner…", "busy");
    try {
      const r = await api.rpc("edit.run", { tool: "move_wall_point", args: { level_id: level.id, from_xy: from, to_xy: [Number(to[0].toFixed(3)), Number(to[1].toFixed(3))] } });
      props.onStatus(r.is_error ? r.text : `Moved ${r.text.replace(/^moved /, "")}`, r.is_error ? "err" : "ok");
    } catch (e) {
      props.onStatus(clean(e), "err");
    }
  }

  const k = zp.t.k;
  return (
    <div className="page-view">
      <div className="source-bar">
        <strong>{page.id}</strong>
        {page.level ? <span className="badge">{level?.name || page.level}</span> : null}
        {page.note && <span className="muted">{page.note}</span>}
        <span className="spacer" />
        {tf && level && <label><input type="checkbox" checked={overlay} onChange={(e) => setOverlay(e.target.checked)} /> Model</label>}
        <button onClick={zp.fit}>Fit</button>
        <button onClick={() => props.onSend(`[Plan page ${page.id}${page.level ? ` (level ${page.level})` : ""}; overlay_plan / view_page show it]`)}>Send to agent</button>
      </div>
      {!tf || !level ? (
        <p className="source-hint">
          {page.level ? "" : "This page is not tied to a level yet. "}
          No model overlay: the page needs a scale and an origin. Ask your agent, e.g. <i>“calibrate page {page.id} as the {props.house?.levels[1]?.id ?? "EG"} floor plan and check the walls”</i>.
        </p>
      ) : (
        <p className="source-hint">Drag a red corner to move it (joined walls and rooms follow). Wheel to zoom, drag to pan.</p>
      )}
      <div className="zoom-box" ref={box} {...zp.handlers}>
        {url && size[0] > 0 && (
          <svg width="100%" height="100%">
            <g transform={`translate(${zp.t.x} ${zp.t.y}) scale(${k})`}>
              <image href={url} width={size[0]} height={size[1]} />
              {overlay && tf && level && (
                <g className="plan-overlay">
                  {(level.rooms ?? []).map((r) => {
                    const pts = r.polygon.map((q) => P(moved(q)));
                    const c = pts.reduce((a, q) => [a[0] + q[0] / pts.length, a[1] + q[1] / pts.length], [0, 0]);
                    return (
                      <g key={r.id}>
                        <polygon points={pts.map((q) => q.join(",")).join(" ")} className="room" style={{ strokeWidth: 1.5 / k }} />
                        <text x={c[0]} y={c[1]} style={{ fontSize: 13 / k }} className="room-label">{r.name || r.id}</text>
                      </g>
                    );
                  })}
                  {(level.walls ?? []).map((w) => {
                    const a = P(moved(w.start)), b = P(moved(w.end));
                    return <line key={w.id} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} className="wall" style={{ strokeWidth: (w.thickness ?? 0.24) * tf.sx }}><title>{w.id}</title></line>;
                  })}
                  {(level.openings ?? []).map((o) => {
                    const w = (level.walls ?? []).find((x) => x.id === o.wall_id);
                    if (!w) return null;
                    const s = moved(w.start), e = moved(w.end);
                    const L = Math.hypot(e[0]! - s[0]!, e[1]! - s[1]!) || 1;
                    const d = [(e[0]! - s[0]!) / L, (e[1]! - s[1]!) / L];
                    const a = P([s[0]! + d[0]! * (o.offset - o.width / 2), s[1]! + d[1]! * (o.offset - o.width / 2)]);
                    const b = P([s[0]! + d[0]! * (o.offset + o.width / 2), s[1]! + d[1]! * (o.offset + o.width / 2)]);
                    return <line key={o.id} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} className={`opening ${o.type ?? "window"}`} style={{ strokeWidth: (w.thickness ?? 0.24) * tf.sx * 0.7 }}><title>{o.id}</title></line>;
                  })}
                  {corners.map((q) => {
                    const at = P(moved(q));
                    return (
                      <circle key={q.join(",")} data-handle cx={at[0]} cy={at[1]} r={7 / k} className={`corner ${dragging && near(q, dragging.from) ? "on" : ""}`} style={{ strokeWidth: 2 / k }}
                        onPointerDown={(e) => { e.stopPropagation(); (e.target as Element).setPointerCapture(e.pointerId); setDragging({ from: q, to: q }); }}
                        onPointerMove={(e) => { if (dragging && near(q, dragging.from)) setDragging({ from: dragging.from, to: M(zp.toImage(e.clientX, e.clientY)) }); }}
                        onPointerUp={() => { if (dragging) void drop(dragging.from, dragging.to); }}>
                        <title>{`corner ${q[0].toFixed(2)}, ${q[1].toFixed(2)} m`}</title>
                      </circle>
                    );
                  })}
                  {page.origin_px && <path d={`M${page.origin_px[0] - 14 / k},${page.origin_px[1]} h${28 / k} M${page.origin_px[0]},${page.origin_px[1] - 14 / k} v${28 / k}`} className="origin" style={{ strokeWidth: 2 / k }} />}
                </g>
              )}
            </g>
          </svg>
        )}
      </div>
      {dragging && <div className="drag-readout">{dragging.to[0].toFixed(2)}, {dragging.to[1].toFixed(2)} m</div>}
    </div>
  );
}

// ------------------------------------------------------------------------------ photo

function PhotoView(props: { photo: PhotoInfo; bump: number; onSend: (t: string) => void; onViewFrom: (p: PhotoInfo) => void }) {
  const { photo } = props;
  const [lines, setLines] = useState(true);
  const [fill, setFill] = useState(false);
  const [projected, setProjected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!photo.camera || !lines) return setProjected(null);
    setBusy(true);
    void api.rpc("photo.project", { photo: photo.id, opacity: fill ? 0.35 : 0 }).then(
      (r) => { setProjected(r.image); setError(null); setBusy(false); },
      (e) => { setError(clean(e)); setBusy(false); },
    );
  }, [photo.id, photo.camera, lines, fill, props.bump]);
  const url = useFileUrl(projected ?? photo.image);
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<P2>([0, 0]);
  useEffect(() => {
    if (!url) return;
    const img = new Image();
    img.onload = () => setSize([img.naturalWidth, img.naturalHeight]);
    img.src = url;
  }, [url]);
  const zp = useZoomPan(size[0], size[1], box);
  const cam = photo.camera;
  return (
    <div className="page-view">
      <div className="source-bar">
        <strong>{photo.id}</strong>
        {photo.note && <span className="muted">{photo.note}</span>}
        <span className="spacer" />
        {cam && <label><input type="checkbox" checked={lines} onChange={(e) => setLines(e.target.checked)} /> Model</label>}
        {cam && lines && <label><input type="checkbox" checked={fill} onChange={(e) => setFill(e.target.checked)} /> Fill</label>}
        {cam && <button onClick={() => props.onViewFrom(photo)} title="Look at the 3D model from where this photo was taken">View from here in 3D</button>}
        <button onClick={zp.fit}>Fit</button>
        <button onClick={() => props.onSend(`[Photo ${photo.id}${cam ? "; project_model shows the model on it" : "; not calibrated yet"}]`)}>Send to agent</button>
      </div>
      <p className="source-hint">
        {cam
          ? <>Camera {cam.position.map((v) => v.toFixed(1)).join(", ")} m, {cam.hfov_deg.toFixed(0)}° wide, fit error {cam.rms_px.toFixed(1)} px from {photo.points.length} points.
            {" "}Orange = roofs, cyan = walls, green = openings; green circles are the points it was calibrated on. Where lines miss the photo's edges, the model is off.</>
          : <>Not calibrated. Ask your agent, e.g. <i>“calibrate photo {photo.id} and check the roof against it”</i>.</>}
        {busy && " Drawing…"}
        {error && <span className="err"> {error}</span>}
      </p>
      <div className="zoom-box" ref={box} {...zp.handlers}>
        {url && size[0] > 0 && (
          <svg width="100%" height="100%">
            <g transform={`translate(${zp.t.x} ${zp.t.y}) scale(${zp.t.k})`}>
              <image href={url} width={size[0]} height={size[1]} />
            </g>
          </svg>
        )}
      </div>
    </div>
  );
}
