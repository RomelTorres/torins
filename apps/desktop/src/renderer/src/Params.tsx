// The Adjust tab: sliders for the sizes the assistant made adjustable (house.json "parameters").
// Dragging rebuilds the model live; letting go saves one change, so undo and history work as usual.
import { SlidersHorizontal } from "lucide-react";
import type { House } from "@torins/schema";
import { Slider } from "./Inspector";
import { t } from "./strings";
import { Button } from "./ui";

const UNIT: Record<string, string> = { m: "m", deg: "°", "": "" };

export function ParamList(props: { house: House | null; onPreview: (id: string, v: number) => void; onCommit: (id: string, v: number) => void; onAsk: (text: string) => void }) {
  const ps = props.house?.parameters ?? [];
  if (!ps.length)
    return (
      <div className="params-empty" data-testid="params-empty">
        <SlidersHorizontal size={22} aria-hidden />
        <p>{t("adjust.empty")}</p>
        <p className="muted">{t("adjust.example")}</p>
        <Button size="small" onClick={() => props.onAsk(t("adjust.ask"))} testid="params-ask">{t("adjust.askButton")}</Button>
      </div>
    );
  return (
    <div className="params" data-testid="params">
      {ps.map((p) => (
        <Slider key={`${p.id}:${p.value}`} title={p.name} initial={p.value}
          spec={{ key: p.id, label: "field.width", min: p.min, max: p.max, step: p.step ?? 0.01, unit: UNIT[p.unit ?? "m"] ?? "" }}
          onInput={(v) => props.onPreview(p.id, v)} onCommit={(v) => props.onCommit(p.id, v)} />
      ))}
      <p className="muted small">{t("adjust.more")}</p>
    </div>
  );
}
