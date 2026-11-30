// Mark-up: draw on a frozen 3D view (pen, box, arrow), then send the picture plus the elements
// under the marks to the agent. The view stays still while the overlay is up (it eats the pointer).
import { useEffect, useRef, useState } from "react";
import { MoveUpRight, PenLine, Send, Square } from "lucide-react";
import { t } from "./strings";
import { Button } from "./ui";
import type { Pick, Viewer } from "./viewer/Viewer";

type Tool = "pen" | "box" | "arrow";
type Pt = [number, number];
interface Shape {
  tool: Tool;
  pts: Pt[];
}
export interface MarkPick extends Pick {
  shape: Tool;
}

const COLOR = "#ff3b30";

function draw(g: CanvasRenderingContext2D, s: Shape, scale = 1) {
  const p = s.pts.map(([x, y]) => [x * scale, y * scale] as Pt);
  g.strokeStyle = COLOR;
  g.fillStyle = COLOR;
  g.lineWidth = 4 * scale;
  g.lineCap = g.lineJoin = "round";
  if (p.length < 2) return;
  const [a, b] = [p[0]!, p[p.length - 1]!];
  g.beginPath();
  if (s.tool === "pen") p.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
  else if (s.tool === "box") g.rect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
  else {
    g.moveTo(a[0], a[1]);
    g.lineTo(b[0], b[1]);
  }
  g.stroke();
  if (s.tool === "arrow") {
    const ang = Math.atan2(b[1] - a[1], b[0] - a[0]), L = 18 * scale;
    g.beginPath();
    g.moveTo(b[0], b[1]);
    g.lineTo(b[0] - L * Math.cos(ang - 0.45), b[1] - L * Math.sin(ang - 0.45));
    g.lineTo(b[0] - L * Math.cos(ang + 0.45), b[1] - L * Math.sin(ang + 0.45));
    g.closePath();
    g.fill();
  }
}

function inside([x, y]: Pt, poly: Pt[]) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i]!, [xj, yj] = poly[j]!;
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c;
  }
  return c;
}

/** Where to look under a shape: inside a box or a closed loop (what was circled), along an open
 * stroke, and at the tip of an arrow. */
export function samples(s: Shape): Pt[] {
  const p = s.pts;
  if (p.length < 2) return p;
  const [a, b] = [p[0]!, p[p.length - 1]!];
  const grid = (poly: Pt[]) => {
    const xs = poly.map((q) => q[0]), ys = poly.map((q) => q[1]);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const out: Pt[] = [];
    for (let i = 0; i < 7; i++) for (let j = 0; j < 7; j++) {
      const q: Pt = [x0 + ((i + 0.5) / 7) * (x1 - x0), y0 + ((j + 0.5) / 7) * (y1 - y0)];
      if (inside(q, poly)) out.push(q);
    }
    return out;
  };
  if (s.tool === "box") return grid([a, [b[0], a[1]], b, [a[0], b[1]]]);
  if (s.tool === "arrow") return [b, b, b, [b[0] + (a[0] - b[0]) * 0.08, b[1] + (a[1] - b[1]) * 0.08]]; // the tip counts most
  const len = p.reduce((sum, q, i) => sum + (i ? Math.hypot(q[0] - p[i - 1]![0], q[1] - p[i - 1]![1]) : 0), 0);
  const closed = len > 80 && Math.hypot(a[0] - b[0], a[1] - b[1]) < Math.max(40, len * 0.2);
  const inner = closed ? grid(p) : [];
  return inner.length ? inner : p.filter((_, i) => i % 3 === 0);
}

export function Markup(props: { viewer: Viewer; onSend: (png: string, marks: MarkPick[]) => Promise<void>; onClose: () => void }) {
  const cv = useRef<HTMLCanvasElement>(null);
  const [shapes, setShapes] = useState<Shape[]>([]);
  const [tool, setTool] = useState<Tool>("pen");
  const [busy, setBusy] = useState(false);
  const cur = useRef<Shape | null>(null);

  const redraw = () => {
    const c = cv.current;
    if (!c) return;
    const g = c.getContext("2d")!;
    g.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    g.clearRect(0, 0, c.width, c.height);
    for (const s of [...shapes, ...(cur.current ? [cur.current] : [])]) draw(g, s);
  };
  useEffect(() => {
    const c = cv.current!;
    const fit = () => {
      c.width = c.clientWidth * devicePixelRatio;
      c.height = c.clientHeight * devicePixelRatio;
      redraw();
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(c);
    return () => ro.disconnect();
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") props.onClose();
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        e.stopPropagation();
        setShapes((s) => s.slice(0, -1));
      }
    };
    addEventListener("keydown", onKey, true);
    return () => removeEventListener("keydown", onKey, true);
  }, [props.onClose]);

  const at = (e: React.PointerEvent): Pt => {
    const r = cv.current!.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };

  async function send() {
    setBusy(true);
    try {
      const marks: MarkPick[] = [];
      for (const s of shapes) for (const [x, y] of samples(s)) {
        const p = props.viewer.pickScreen(x, y);
        if (p) marks.push({ ...p, shape: s.tool });
      }
      // the picture: the view plus the marks, at most 1600 px wide
      const src = props.viewer.canvas;
      const w = cv.current!.clientWidth, h = cv.current!.clientHeight;
      const k = Math.min(1, 1600 / w) * Math.min(devicePixelRatio, 2);
      const out = document.createElement("canvas");
      out.width = Math.round(w * k);
      out.height = Math.round(h * k);
      const g = out.getContext("2d")!;
      g.drawImage(src, 0, 0, out.width, out.height);
      for (const s of shapes) draw(g, s, k);
      await props.onSend(out.toDataURL("image/png").split(",")[1]!, marks);
      props.onClose();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="markup" data-testid="markup">
      <canvas ref={cv} className={`markup-canvas ${tool}`}
        onPointerDown={(e) => { (e.target as HTMLElement).setPointerCapture(e.pointerId); cur.current = { tool, pts: [at(e)] }; redraw(); }}
        onPointerMove={(e) => {
          const s = cur.current;
          if (!s) return;
          if (s.tool === "pen") s.pts.push(at(e));
          else s.pts = [s.pts[0]!, at(e)];
          redraw();
        }}
        onPointerUp={() => {
          const s = cur.current;
          cur.current = null;
          if (s && (s.pts.length > 1)) setShapes((x) => [...x, s]);
          else redraw();
        }} />
      <div className="markup-bar" onPointerDown={(e) => e.stopPropagation()}>
        {(["pen", "box", "arrow"] as Tool[]).map((k) => (
          <Button key={k} variant="ghost" icon={{ pen: PenLine, box: Square, arrow: MoveUpRight }[k]} selected={tool === k} onClick={() => setTool(k)} testid={`markup-${k}`}>{t(`markup.${k}`)}</Button>
        ))}
        <span className="sep" />
        <Button variant="ghost" onClick={() => setShapes((s) => s.slice(0, -1))} disabled={!shapes.length}>{t("markup.undo")}</Button>
        <Button variant="ghost" onClick={() => setShapes([])} disabled={!shapes.length}>{t("markup.clear")}</Button>
        <span className="sep" />
        <Button variant="ghost" onClick={props.onClose}>{t("markup.cancel")}</Button>
        <Button variant="primary" icon={Send} disabled={!shapes.length || busy} onClick={() => void send()} testid="markup-send">{busy ? t("markup.sending") : t("markup.send")}</Button>
      </div>
      {!shapes.length && <div className="markup-hint">{t("markup.hint")}</div>}
    </div>
  );
}
