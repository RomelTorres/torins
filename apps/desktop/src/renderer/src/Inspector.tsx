// The selection panel: what is selected, in plain words, and the few things that can be changed
// directly. Everything else goes to the assistant.
import { Send } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { House } from "@torins/schema";
import type { Selection } from "../../shared/ipc";
import { useApp } from "./App";
import { FIELDS, findElement, type FieldSpec } from "./model";
import { MOD, t } from "./strings";
import { Button } from "./ui";

const api = window.torins;

/** "wall w3, face in Living room": the selection as an assistant needs it (ids, not labels). */
export function selectionRef(sel: Selection | null): string | null {
  if (!sel) return null;
  const where = sel.face_room ? `, face in ${sel.room_name || sel.face_room}` : sel.room ? `, in ${sel.room_name || sel.room}` : "";
  return `${sel.kind.replace("_", " ")} ${sel.id}${where}`;
}

export function Inspector(props: {
  house: House;
  sel: Selection;
  onPreview: (id: string, f: Record<string, unknown>) => void;
  onCommit: (id: string, f: Record<string, unknown>) => void;
  onSend: () => void;
}) {
  const { app } = useApp();
  const { house, sel } = props;
  const found = findElement(house, sel.id);
  const level = house.levels.find((l) => l.id === sel.level);
  const fields = (FIELDS[sel.kind] ?? []).filter((f) => !f.ifPresent || found?.el?.[f.key] != null);
  const el = found?.el;
  const value = (f: FieldSpec): number => {
    const v = el?.[f.key];
    if (typeof v === "number") return v;
    if (sel.kind === "wall" && f.key === "height") return level?.wall_height ?? 2.7;
    return f.key === "open_angle_deg" ? 90 : f.min;
  };
  const kind = sel.kind.replace("_", " ");
  return (
    <div className="inspector" data-testid="inspector" data-id={sel.id} data-kind={sel.kind}>
      <div className="inspector-name">{sel.label || `${kind} ${sel.id}`}</div>
      <div className="inspector-where muted">
        <span className="kind">{kind}</span>
        {level && <span> · {level.name || level.id}</span>}
        {app.details && <code className="id"> · {sel.id}</code>}
      </div>
      {typeof el?.description === "string" && sel.kind !== "furniture" && <p className="muted">{el.description}</p>}
      {fields.map((f) => (
        <Slider key={`${sel.id}:${f.key}:${value(f)}`} spec={f} initial={value(f)}
          onInput={(v) => props.onPreview(sel.id, { [f.key]: v })}
          onCommit={(v) => props.onCommit(sel.id, { [f.key]: v })} />
      ))}
      {sel.kind === "stair" && <StairChecks id={sel.id} house={house} />}
      {!fields.length && el && <p className="muted">{t("panel.agentOnly")}</p>}
      <Button variant="primary" block icon={Send} onClick={props.onSend} tip={t("panel.send.tip")} keys={`${MOD}+Enter`} testid="send-selection" className="send">
        {t("panel.send")}
      </Button>
    </div>
  );
}

function StairChecks(props: { id: string; house: House }) {
  const [checks, setChecks] = useState<{ code: string; ok: boolean; message: string }[] | null>(null);
  useEffect(() => {
    void api.rpc("stair.checks", { stair_id: props.id }).then(setChecks, () => setChecks(null));
  }, [props.id, props.house]);
  if (!checks) return null;
  return (
    <ul className="checks" title={t("panel.checks")}>
      {checks.map((c) => (
        <li key={c.code} className={c.ok ? "ok" : "bad"}>{c.ok ? "✓" : "✗"} {c.message}</li>
      ))}
    </ul>
  );
}

function Slider(props: { spec: FieldSpec; initial: number; onInput: (v: number) => void; onCommit: (v: number) => void }) {
  const { spec } = props;
  const [v, setV] = useState(props.initial);
  const latest = useRef(props.initial);
  const dirty = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // One adjustment = one history entry: commit on release, or 600 ms after the last key press.
  const done = () => {
    clearTimeout(timer.current);
    if (dirty.current) {
      dirty.current = false;
      props.onCommit(latest.current);
    }
  };
  const soon = () => {
    clearTimeout(timer.current);
    timer.current = setTimeout(done, 600);
  };
  useEffect(() => () => clearTimeout(timer.current), []);
  return (
    <label className="slider">
      <span>{spec.label}</span>
      <input type="range" min={spec.min} max={spec.max} step={spec.step} value={v} data-testid={`slider-${spec.key}`}
        onChange={(e) => { const n = +e.target.value; setV(n); latest.current = n; dirty.current = true; props.onInput(n); }}
        onPointerUp={done} onKeyUp={soon} onBlur={done} />
      <output>{v.toFixed(spec.step < 1 ? 2 : 0)} {spec.unit}</output>
    </label>
  );
}
