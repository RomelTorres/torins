// The component set: small wrappers so every screen uses the same buttons, menus and dialogs.
import * as RDialog from "@radix-ui/react-dialog";
import * as RMenu from "@radix-ui/react-dropdown-menu";
import * as RTip from "@radix-ui/react-tooltip";
import { Check, CircleAlert, CircleCheck, Info, X, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore, type ButtonHTMLAttributes, type ReactNode } from "react";
import { t as tr } from "../strings";

const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");

// ------------------------------------------------------------------------------ tooltip

export const TipProvider = (p: { children: ReactNode }) => <RTip.Provider delayDuration={350} skipDelayDuration={200}>{p.children}</RTip.Provider>;

export function Tip(p: { text?: ReactNode; keys?: string; children: ReactNode; side?: "top" | "bottom" | "left" | "right" }) {
  if (!p.text) return <>{p.children}</>;
  return (
    <RTip.Root>
      <RTip.Trigger asChild>{p.children}</RTip.Trigger>
      <RTip.Portal>
        <RTip.Content className="tip" side={p.side ?? "bottom"} sideOffset={6} collisionPadding={8}>
          {p.text}
          {p.keys && <kbd>{p.keys}</kbd>}
        </RTip.Content>
      </RTip.Portal>
    </RTip.Root>
  );
}

// ------------------------------------------------------------------------------ buttons

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "ghost" | "danger";
  size?: "small" | "large";
  icon?: LucideIcon;
  /** a toggle that is on (tinted; the filled accent is kept for the primary action) */
  selected?: boolean;
  block?: boolean;
  tip?: ReactNode;
  keys?: string;
  testid?: string;
};

export function Button({ variant, size, icon: Icon, selected, block, tip, keys, testid, className, children, ...rest }: BtnProps) {
  const b = (
    <button type="button" data-testid={testid} aria-pressed={selected === undefined ? undefined : selected} {...rest}
      className={cx("btn", variant && variant !== "default" && variant, size, selected && "selected", block && "block", !children && "icon", className)}>
      {Icon && <Icon aria-hidden />}
      {children}
    </button>
  );
  return tip ? <Tip text={tip} keys={keys}>{b}</Tip> : b;
}

/** An icon-only button; `label` is its tooltip and its name for screen readers. */
export function IconButton({ label, ...rest }: Omit<BtnProps, "children" | "tip"> & { label: string; icon: LucideIcon }) {
  return <Button variant="ghost" aria-label={label} tip={label} {...rest} />;
}

export function Segmented<T extends string>(p: { value: T; onChange: (v: T) => void; options: { value: T; label: string; icon?: LucideIcon; tip?: string; keys?: string; testid?: string }[]; label?: string }) {
  return (
    <div className="seg" role="group" aria-label={p.label}>
      {p.options.map((o) => (
        <Tip key={o.value} text={o.tip} keys={o.keys}>
          <button type="button" aria-pressed={p.value === o.value} data-testid={o.testid} onClick={() => p.onChange(o.value)}>
            {o.icon && <o.icon aria-hidden />}
            {o.label}
          </button>
        </Tip>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------------------ menu

export type MenuItem = { label: string; icon?: LucideIcon; onSelect: () => void; danger?: boolean; disabled?: boolean; checked?: boolean; testid?: string } | "sep" | { heading: string };

export function Menu(p: { trigger: ReactNode; items: MenuItem[]; align?: "start" | "end" }) {
  return (
    <RMenu.Root>
      <RMenu.Trigger asChild>{p.trigger}</RMenu.Trigger>
      <RMenu.Portal>
        <RMenu.Content className="menu" align={p.align ?? "end"} sideOffset={6} collisionPadding={8}>
          {p.items.map((it, i) =>
            it === "sep" ? <RMenu.Separator key={i} className="menu-sep" />
            : "heading" in it ? <RMenu.Label key={i} className="menu-label">{it.heading}</RMenu.Label>
            : (
              <RMenu.Item key={i} className={cx("menu-item", it.danger && "danger")} disabled={it.disabled} onSelect={it.onSelect} data-testid={it.testid}>
                {it.checked !== undefined ? (it.checked ? <Check aria-hidden /> : <span style={{ width: 15 }} />) : it.icon && <it.icon aria-hidden />}
                {it.label}
              </RMenu.Item>
            ),
          )}
        </RMenu.Content>
      </RMenu.Portal>
    </RMenu.Root>
  );
}

// ------------------------------------------------------------------------------ dialog

export function Dialog(p: { open: boolean; onClose: () => void; title: string; text?: ReactNode; wide?: boolean; children?: ReactNode; actions?: ReactNode; testid?: string }) {
  return (
    <RDialog.Root open={p.open} onOpenChange={(o) => !o && p.onClose()}>
      <RDialog.Portal>
        <RDialog.Overlay className="dialog-overlay" />
        <RDialog.Content className={cx("dialog", p.wide && "wide")} data-testid={p.testid} aria-describedby={undefined}>
          <RDialog.Title asChild><h2>{p.title}</h2></RDialog.Title>
          {p.text && <p className="dialog-text">{p.text}</p>}
          {p.children && <div className="dialog-body">{p.children}</div>}
          {p.actions && <div className="dialog-actions">{p.actions}</div>}
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}

/** Ask for one line of text (a house name, a new name). */
export function Prompt(p: { open: boolean; title: string; text?: string; label: string; initial?: string; ok: string; onClose: () => void; onOk: (value: string) => void | Promise<void>; testid?: string }) {
  const [v, setV] = useState(p.initial ?? "");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (p.open) setV(p.initial ?? ""); }, [p.open, p.initial]);
  const go = async () => {
    if (!v.trim() || busy) return;
    setBusy(true);
    try {
      await p.onOk(v.trim());
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={p.open} onClose={p.onClose} title={p.title} text={p.text} testid={p.testid}
      actions={<><Button onClick={p.onClose}>{tr("cancel")}</Button><Button variant="primary" disabled={!v.trim() || busy} onClick={() => void go()} testid="prompt-ok">{p.ok}</Button></>}>
      <label className="field">
        <span>{p.label}</span>
        <input className="input" autoFocus value={v} data-testid="prompt-input" onChange={(e) => setV(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void go()} />
      </label>
    </Dialog>
  );
}

/** Ask before something that cannot be taken back with Undo. */
export function Confirm(p: { open: boolean; title: string; text: ReactNode; ok: string; danger?: boolean; onClose: () => void; onOk: () => void }) {
  return (
    <Dialog open={p.open} onClose={p.onClose} title={p.title} text={p.text}
      actions={<><Button onClick={p.onClose}>{tr("cancel")}</Button><Button variant={p.danger ? "danger" : "primary"} onClick={() => { p.onOk(); p.onClose(); }} testid="confirm-ok">{p.ok}</Button></>} />
  );
}

// ------------------------------------------------------------------------------ toasts

export interface ToastSpec { text: string; tone?: "ok" | "err" | "info"; action?: { label: string; run: () => void }; ms?: number }
type Live = ToastSpec & { id: number };
let live: Live[] = [];
let nextId = 1;
const subs = new Set<() => void>();
const emit = () => subs.forEach((f) => f());

const timers = new Map<number, ReturnType<typeof setTimeout>>();
const remove = (id: number) => {
  clearTimeout(timers.get(id));
  timers.delete(id);
  live = live.filter((x) => x.id !== id);
  emit();
};
const life = (t: Live) => t.ms ?? (t.tone === "err" ? 9000 : t.action ? 10000 : 4500);

/** Show a short message bottom right; errors and ones with a button (Undo) stay longer, and none
 *  goes while the pointer is on it. Returns a function that removes it. */
export function toast(spec: ToastSpec | string): () => void {
  const t: Live = { id: nextId++, ...(typeof spec === "string" ? { text: spec } : spec) };
  for (const old of live.slice(0, -3)) clearTimeout(timers.get(old.id));
  live = [...live.slice(-3), t];
  emit();
  timers.set(t.id, setTimeout(() => remove(t.id), life(t)));
  return () => remove(t.id);
}

const hold = (id: number) => clearTimeout(timers.get(id));
const release = (id: number) => {
  if (!live.some((x) => x.id === id)) return;
  clearTimeout(timers.get(id));
  timers.set(id, setTimeout(() => remove(id), 2500));
};

export function Toasts() {
  const list = useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => live);
  return (
    <div className="toasts" role="status" aria-live="polite">
      {list.map((t) => (
        <div key={t.id} className={cx("toast", t.tone ?? "info")} data-testid={`toast-${t.tone ?? "info"}`} onMouseEnter={() => hold(t.id)} onMouseLeave={() => release(t.id)}>
          {t.tone === "ok" ? <CircleCheck aria-hidden /> : t.tone === "err" ? <CircleAlert aria-hidden /> : <Info aria-hidden />}
          <span className="toast-text">{t.text}</span>
          {t.action && <Button size="small" onClick={() => { t.action!.run(); remove(t.id); }}>{t.action.label}</Button>}
          <Button size="small" variant="ghost" icon={X} aria-label={tr("ui.dismiss")} onClick={() => remove(t.id)} />
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------------------ misc

export function EmptyState(p: { icon?: LucideIcon; title: string; text?: ReactNode; children?: ReactNode; testid?: string }) {
  return (
    <div className="empty" data-testid={p.testid}>
      {p.icon && <p.icon aria-hidden />}
      <h3>{p.title}</h3>
      {p.text && <p>{p.text}</p>}
      {p.children && <div className="empty-actions">{p.children}</div>}
    </div>
  );
}

export const Badge = (p: { tone?: "accent" | "ok" | "warn"; children: ReactNode; title?: string }) => <span className={cx("badge", p.tone)} title={p.title}>{p.children}</span>;

export const Progress = (p: { value: number }) => <div className="progress" role="progressbar" aria-valuenow={Math.round(p.value * 100)}><i style={{ width: `${Math.max(0, Math.min(1, p.value)) * 100}%` }} /></div>;

/** A draggable divider. `value` is the size in px of the panel after it (or before it, with `before`). */
export function Splitter(p: { axis: "v" | "h"; value: number; min: number; max: number; before?: boolean; onChange: (v: number) => void; onDone?: (v: number) => void }) {
  const start = useRef<{ at: number; v: number } | null>(null);
  const last = useRef(p.value);
  const [dragging, setDragging] = useState(false);
  const pos = (e: React.PointerEvent) => (p.axis === "v" ? e.clientX : e.clientY);
  return (
    <div className={cx("splitter", p.axis, dragging && "dragging")} role="separator" aria-orientation={p.axis === "v" ? "vertical" : "horizontal"}
      onPointerDown={(e) => { (e.target as HTMLElement).setPointerCapture(e.pointerId); start.current = { at: pos(e), v: p.value }; setDragging(true); }}
      onPointerMove={(e) => {
        if (!start.current) return;
        const d = (pos(e) - start.current.at) * (p.before ? 1 : -1);
        last.current = Math.round(Math.max(p.min, Math.min(p.max, start.current.v + d)));
        p.onChange(last.current);
      }}
      onPointerUp={() => { if (start.current) p.onDone?.(last.current); start.current = null; setDragging(false); }} />
  );
}

export { cx };
