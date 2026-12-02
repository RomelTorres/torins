// The selection panel: what is selected, in plain words, and the few things that can be changed
// directly. Everything else goes to the assistant.
import { ArrowLeftRight, FlipHorizontal2, Send, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { House } from "@torins/schema";
import type { Selection } from "../../shared/ipc";
import { useApp } from "./App";
import { FIELDS, findElement, type FieldSpec } from "./model";
import { kindName, MOD, t, type StringKey } from "./strings";
import { Button, Confirm } from "./ui";

/** Paint colours offered in the inspector: [material id, name, colour]. */
export const PAINTS: [string, StringKey, string][] = [
  ["paint_white", "paint.white", "#f4f2ee"],
  ["paint_warm_grey", "paint.warmGrey", "#c9c2b8"],
  ["paint_sage", "paint.sage", "#a9b8a0"],
  ["paint_sky", "paint.sky", "#a9c3d6"],
  ["paint_sand", "paint.sand", "#e2cfa8"],
  ["paint_terracotta", "paint.terracotta", "#c46a4a"],
  ["paint_ochre", "paint.ochre", "#cf9f45"],
  ["paint_charcoal", "paint.charcoal", "#4a4a4a"],
];

/** Real (scanned) finishes offered in the inspector: [asset id, name]; all in the built-in set. */
export const REAL_FLOORS: [string, StringKey][] = [
  ["polyhaven:wood_floor", "mat.oak"],
  ["polyhaven:herringbone_parquet", "mat.herringbone"],
  ["polyhaven:rectangular_parquet", "mat.parquet"],
  ["polyhaven:laminate_floor", "mat.laminate"],
  ["polyhaven:floor_tiles_06", "mat.greyTiles"],
  ["polyhaven:long_white_tiles", "mat.whiteTiles"],
  ["polyhaven:marble_01", "mat.marble"],
];
export const REAL_WALLS: [string, StringKey][] = [
  ["polyhaven:white_plaster_02", "mat.whitePlaster"],
  ["polyhaven:beige_wall_001", "mat.beigeRender"],
  ["polyhaven:grey_plaster", "mat.greyPlaster"],
  ["polyhaven:concrete_wall_008", "mat.concrete"],
  ["polyhaven:red_brick_03", "mat.redBrick"],
  ["polyhaven:yellow_brick", "mat.yellowBrick"],
  ["polyhaven:brick_wall_02", "mat.oldBrick"],
];

const thumbUrls = new Map<string, Promise<string | null>>();
/** A picture of a scanned material (its colour map), once per app run. */
function thumb(assetId: string): Promise<string | null> {
  let p = thumbUrls.get(assetId);
  if (!p) {
    p = api.rpc("assets.local", { ids: [assetId], fetch: false })
      .then(async (r) => {
        const f = r[assetId]?.files.color;
        return f ? URL.createObjectURL(new Blob([await api.readFile(f)], { type: "image/jpeg" })) : null;
      })
      .catch(() => null);
    thumbUrls.set(assetId, p);
  }
  return p;
}

function RealSwatch(props: { id: string; name: string; onPick: () => void }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => { let live = true; void thumb(props.id).then((u) => live && setUrl(u)); return () => { live = false; }; }, [props.id]);
  return (
    <button type="button" className="swatch real" title={props.name} aria-label={props.name} data-testid="real-swatch" data-asset={props.id}
      style={url ? { backgroundImage: `url(${url})` } : undefined} onClick={props.onPick} />
  );
}

/** A change made from the inspector: one edit tool with its arguments. */
export type EditCall = { tool: string; args: Record<string, unknown> };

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
  /** run edit tools in order (one user action); the last result is announced with Undo */
  onEdit: (calls: EditCall[]) => Promise<void>;
}) {
  const [deleting, setDeleting] = useState(false);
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
  const kind = kindName(sel.kind);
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
      {found?.coll === "rooms" && el && <RoomName key={sel.id} name={String(el.name ?? "")} onCommit={(name) => void props.onEdit([{ tool: "update_element", args: { element_id: sel.id, fields: { name } } }])} />}
      {(sel.kind === "door" || sel.kind === "door_leaf") && el && found?.coll === "openings" && (
        <div className="inspector-row">
          <Button size="small" icon={ArrowLeftRight} testid="flip-hinge" tip={t("panel.flipHinge.tip")}
            onClick={() => void props.onEdit([{ tool: "update_element", args: { element_id: sel.id, fields: { hinge: el.hinge === "end" ? "start" : "end" } } }])}>{t("panel.flipHinge")}</Button>
          <Button size="small" icon={FlipHorizontal2} testid="flip-swing" tip={t("panel.flipSwing.tip")}
            onClick={() => void props.onEdit([{ tool: "update_element", args: { element_id: sel.id, fields: { swing: el.swing === "right" ? "left" : "right" } } }])}>{t("panel.flipSwing")}</Button>
        </div>
      )}
      {(sel.kind === "wall" || found?.coll === "rooms") && el && <Swatches house={house} sel={sel} isRoom={found?.coll === "rooms"} onEdit={props.onEdit} />}
      {!fields.length && el && <p className="muted">{t("panel.agentOnly")}</p>}
      <Button variant="primary" block icon={Send} onClick={props.onSend} tip={t("panel.send.tip")} keys={`${MOD}+Enter`} testid="send-selection" className="send">
        {t("panel.send")}
      </Button>
      {el && found && !["levels", "cameras"].includes(found.coll) && (
        <Button variant="ghost" size="small" icon={Trash2} className="danger-text" testid="delete-element" onClick={() => setDeleting(true)}>{t("panel.delete")}</Button>
      )}
      <Confirm open={deleting} danger title={t("panel.delete.title", { name: sel.label || kind })} text={t("panel.delete.text")} ok={t("panel.delete")}
        onClose={() => setDeleting(false)} onOk={() => { setDeleting(false); void props.onEdit([{ tool: "remove_element", args: { element_id: sel.id } }]); }} />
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

export function Slider(props: { spec: FieldSpec; title?: string; initial: number; onInput: (v: number) => void; onCommit: (v: number) => void }) {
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
      <span>{props.title ?? t(spec.label)}</span>
      <input type="range" min={spec.min} max={spec.max} step={spec.step} value={v} data-testid={`slider-${spec.key}`}
        onChange={(e) => { const n = +e.target.value; setV(n); latest.current = n; dirty.current = true; props.onInput(n); }}
        onPointerUp={done} onKeyUp={soon} onBlur={done} />
      <span className="num">
        <input type="number" className="input" min={spec.min} max={spec.max} step={spec.step} value={Number(v.toFixed(spec.step < 1 ? 2 : 0))} data-testid={`number-${spec.key}`}
          onChange={(e) => { const n = +e.target.value; if (Number.isFinite(n)) { setV(n); latest.current = n; dirty.current = true; } }}
          onKeyDown={(e) => { if (e.key === "Enter") done(); }} onBlur={done} />
        <span className="unit">{spec.unit}</span>
      </span>
    </label>
  );
}

function RoomName(props: { name: string; onCommit: (name: string) => void }) {
  const [v, setV] = useState(props.name);
  const done = () => { const n = v.trim(); if (n && n !== props.name) props.onCommit(n); else setV(props.name); };
  return (
    <label className="field inline">
      <span>{t("panel.roomName")}</span>
      <input className="input" value={v} data-testid="room-name" onChange={(e) => setV(e.target.value)} onBlur={done}
        onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") setV(props.name); }} />
    </label>
  );
}

/** Paint the wall face that was clicked (or both sides) or a room's walls; the house's own materials too. */
function Swatches(props: { house: House; sel: Selection; isRoom: boolean; onEdit: (calls: EditCall[]) => Promise<void> }) {
  const { sel, isRoom } = props;
  const mats = Object.entries((props.house.materials ?? {}) as Record<string, { name?: string | null; base_color?: string; transmission?: number }>)
    .filter(([id, m]) => !PAINTS.some(([p]) => p === id) && !(m.transmission && m.transmission > 0.5));
  const apply = (id: string, paint?: [string, StringKey, string]) => {
    const calls: EditCall[] = paint && !props.house.materials?.[id] ? [{ tool: "upsert_material", args: { material_id: id, base_color: paint[2], name: t(paint[1]), roughness: 0.85 } }] : [];
    calls.push(isRoom
      ? { tool: "paint_room", args: { room_id: sel.id, material_id: id, surface: "walls" } }
      : { tool: "set_wall_finish", args: { wall_id: sel.id, side: sel.face_room || "both", material_id: id } });
    void props.onEdit(calls);
  };
  /** use a scanned material: the house's own one with that texture, or add it first */
  const real = (asset: string, name: string, surface: "walls" | "floor") => {
    const have = Object.entries(props.house.materials ?? {}).find(([, m]) => (m as { texture?: string | null }).texture === asset && !(m as { match_color?: boolean }).match_color)?.[0];
    const id = have ?? asset.split(":")[1]!;
    const calls: EditCall[] = have ? [] : [{ tool: "use_material", args: { texture: asset, material_id: id, name } }];
    calls.push(isRoom
      ? { tool: "paint_room", args: { room_id: sel.id, material_id: id, surface } }
      : { tool: "set_wall_finish", args: { wall_id: sel.id, side: sel.face_room || "both", material_id: id } });
    void props.onEdit(calls);
  };
  const where = isRoom ? t("panel.paint.room") : sel.face_room ? t("panel.paint.face", { room: sel.room_name || sel.face_room }) : t("panel.paint.both");
  return (
    <div className="swatches" data-testid="swatches">
      <span className="muted small">{where}</span>
      <div className="swatch-row">
        {PAINTS.map((p) => (
          <button key={p[0]} type="button" className="swatch" style={{ background: p[2] }} title={t(p[1])} aria-label={t(p[1])} data-testid="swatch" data-material={p[0]} onClick={() => apply(p[0], p)} />
        ))}
      </div>
      <span className="muted small">{t("panel.real.walls")}</span>
      <div className="swatch-row">
        {REAL_WALLS.map(([a, n]) => <RealSwatch key={a} id={a} name={t(n)} onPick={() => real(a, t(n), "walls")} />)}
      </div>
      {isRoom && (
        <>
          <span className="muted small">{t("panel.real.floor")}</span>
          <div className="swatch-row" data-testid="floor-swatches">
            {REAL_FLOORS.map(([a, n]) => <RealSwatch key={a} id={a} name={t(n)} onPick={() => real(a, t(n), "floor")} />)}
          </div>
        </>
      )}
      {mats.length > 0 && (
        <div className="swatch-row">
          {mats.slice(0, 16).map(([id, m]) => (
            <button key={id} type="button" className="swatch" style={{ background: m.base_color ?? "#ccc" }} title={m.name || id} aria-label={m.name || id} data-material={id} onClick={() => apply(id)} />
          ))}
        </div>
      )}
    </div>
  );
}
