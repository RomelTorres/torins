// Guidance: "what's next" for a house (worked out by the core from its state), suggestion chips
// that write a complete request into the agent's input, and a list of levels and rooms.
import { Check, ChevronRight, Circle, ImagePlus } from "lucide-react";
import { useEffect, useState } from "react";
import type { House } from "@torins/schema";
import type { NextStep, NextSteps, Selection } from "../../shared/ipc";
import { t, type StringKey } from "./strings";
import { Button } from "./ui";

const api = window.torins;

/** A request to put into the agent's input once the house opens (first run: "Build my house"). */
export const pending: { ask: string | null } = { ask: null };

export function useNext(bump: number): NextSteps | null {
  const [next, setNext] = useState<NextSteps | null>(null);
  useEffect(() => {
    void api.rpc("house.next", {}).then(setNext, () => setNext(null));
  }, [bump]);
  return next;
}

const list = (ids: string[] | undefined) => (ids ?? []).join(", ");

/** The request a step puts into the agent's input: complete, so the user only presses Enter. */
export function stepRequest(s: NextStep, next: NextSteps): string | null {
  switch (s.key) {
    case "plans":
      return null;
    case "sort":
      return t("ask.sort", { ids: list(s.ids) || t("ask.allPages") });
    case "scale":
      return t("ask.scale", { ids: list(s.ids) });
    case "walls":
      return next.built ? t("ask.walls", { levels: list(s.ids) }) : t("ask.build");
    case "roof":
      return t(s.needs_stairs ? "ask.roofStairs" : "ask.roof");
    case "photos":
      return next.photos ? t("ask.photos", { ids: list(s.ids) }) : null;
    case "furnish":
      return t("ask.furnish");
  }
}

/** What a step needs the user to do in the app rather than ask for: add files. */
const needsFiles = (s: NextStep, next: NextSteps) => s.key === "plans" || (s.key === "photos" && !next.photos);

function progress(s: NextStep): string {
  if (s.of === undefined || s.of === 0) return "";
  return t("next.of", { have: s.have, of: s.of });
}

export function NextStepsList(props: { next: NextSteps; onAsk: (text: string) => void; onAdd: () => void }) {
  const { next } = props;
  return (
    <ol className="next-steps" data-testid="next-steps">
      {next.steps.map((s) => {
        const cur = s.key === next.current;
        const ask = stepRequest(s, next);
        return (
          <li key={s.key} className={s.done ? "done" : cur ? "current" : ""} data-testid="next-step" data-key={s.key} data-done={s.done}>
            <span className="mark" aria-hidden>{s.done ? <Check /> : cur ? <ChevronRight /> : <Circle />}</span>
            <span className="what">
              <span>{t(`next.${s.key}` as StringKey)}</span>
              {!s.done && progress(s) && <small className="muted"> · {progress(s)}</small>}
              {cur && <small className="muted why">{t(`next.${s.key}.why` as StringKey)}</small>}
            </span>
            {cur && (needsFiles(s, next) ? (
              <Button size="small" icon={ImagePlus} onClick={props.onAdd} testid="next-add">{t(s.key === "plans" ? "next.addPlans" : "next.addPhotos")}</Button>
            ) : ask && (
              <Button size="small" onClick={() => props.onAsk(ask)} tip={ask} testid="next-ask">{t("next.ask")}</Button>
            ))}
          </li>
        );
      })}
    </ol>
  );
}

export interface Chip {
  id: string;
  label: string;
  text: string;
}

/** Suggestions for the agent, from what is selected and what is open. */
export function suggestions(ctx: {
  next: NextSteps | null;
  sel: Selection | null;
  selRef: string | null;
  view: string;
  drawing: string | null;
  source: { kind: "page" | "photo"; id: string } | null;
}): Chip[] {
  const out: Chip[] = [];
  const { next, sel, selRef } = ctx;
  if (next && !next.built && next.pages) out.push({ id: "build", label: t("chip.build"), text: t("ask.build") });
  if (sel && selRef) {
    const at = `[Selected: ${selRef}] `;
    if (sel.kind === "room" || sel.face_room || sel.kind === "wall")
      out.push({ id: "paint", label: t(sel.kind === "room" ? "chip.paintRoom" : "chip.paintWall"), text: at + t(sel.kind === "room" ? "ask.paintRoom" : "ask.paintWall") });
    out.push({ id: "explain", label: t("chip.explain"), text: at + t("ask.explain") });
  }
  if (ctx.view === "sources" && ctx.source?.kind === "photo")
    out.push({ id: "photo", label: t("chip.checkPhoto"), text: t("ask.checkPhoto", { id: ctx.source.id }) });
  if (ctx.view === "sources" && ctx.source?.kind === "page")
    out.push({ id: "page", label: t("chip.checkPage"), text: t("ask.checkPage", { id: ctx.source.id }) });
  if (ctx.view === "drawings" && ctx.drawing)
    out.push({ id: "drawing", label: t("chip.checkDrawing"), text: t("ask.checkDrawing", { id: ctx.drawing }) });
  if (next?.built) {
    const cur = next.steps.find((s) => s.key === next.current);
    const ask = cur && stepRequest(cur, next);
    if (cur && ask && !needsFiles(cur, next)) out.push({ id: `next-${cur.key}`, label: t(`next.${cur.key}` as StringKey), text: ask });
    out.push({ id: "unsure", label: t("chip.unsure"), text: t("ask.unsure") });
  }
  return out;
}

/** Levels and their rooms; a click selects the room and shows it. */
export function RoomList(props: { house: House; selected: string | null; onPick: (id: string) => void }) {
  const levels = (props.house.levels ?? []).filter((l) => (l.rooms ?? []).length);
  if (!levels.length) return <p className="muted">{t("rooms.none")}</p>;
  return (
    <div className="room-list" data-testid="room-list">
      {levels.map((l) => (
        <div key={l.id}>
          <h3>{l.name || l.id}</h3>
          {(l.rooms ?? []).map((r) => (
            <button key={r.id} type="button" className={`room-item ${props.selected === r.id ? "on" : ""}`} onClick={() => props.onPick(r.id)} data-testid="room-item" data-id={r.id}>
              {r.name || r.id}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}
