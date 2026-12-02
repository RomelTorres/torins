// Agents under the 3D view: the user's own CLI agents (Claude Code, OpenCode ...) in real
// terminals in the house's folder, one tab each. The app puts references into the active
// terminal ("Send to agent": the selection, a mark-up) and the user finishes the request there.
import { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import { Bot, ChevronDown, Copy, Plug, Plus, RotateCcw, Settings, X } from "lucide-react";
import type { AgentInfo, AgentSettings } from "../../shared/ipc";
import { useApp } from "./App";
import { t } from "./strings";
import { Button, Dialog, IconButton, Splitter, toast } from "./ui";
import { clean } from "./util";

const api = window.torins;

interface Session {
  id: number;
  agent: AgentInfo;
  term: Terminal;
  fit: FitAddon;
  exited?: number;
  lastOutput: number; // ms timestamp of the last output
  screen: string; // recent output, for "is it waiting for the user?" checks
}

const THEME = { background: "#16181b", foreground: "#e8e6e3", cursor: "#d0704e", selectionBackground: "#3a2b24" };
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
// eslint-disable-next-line no-control-regex
const stripAnsi = (s: string) => s.replace(/\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)|\x1b[@-Z\\-_]/g, "");

/** What the app can do with the dock: put text into the active agent's input (no Enter). */
export interface DockControl {
  /** Returns the agent's name, or null if no agent could be started. */
  insert(text: string): Promise<string | null>;
}

/** Wait until a freshly started agent has drawn its prompt and gone quiet (or give up). */
async function settled(s: Session, maxMs = 25000) {
  const t0 = Date.now();
  while (Date.now() - t0 < maxMs) {
    await sleep(300);
    if (s.exited !== undefined) return false;
    if (/trust (this|the) folder|do you trust/i.test(s.screen)) {
      s.screen = ""; // the user must answer first; keep waiting after they do
      continue;
    }
    if (s.screen.length > 40 && Date.now() - s.lastOutput > 1500) return true;
  }
  return true;
}

export function AgentDock(props: {
  project: string;
  control: { current: DockControl | null };
  /** height of the open dock in px, and how to change it (the divider above the dock) */
  height: number;
  onHeight: (px: number) => void;
  onHeightDone: (px: number) => void;
  /** suggestions: a click writes the request into the agent's input */
  chips?: { id: string; label: string; text: string }[];
  /** put this into the default agent's input as soon as the agents are known (once) */
  autoAsk?: string | null;
}) {
  const { app, setApp } = useApp();
  const [collapsed, setCollapsed] = useState(false);
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [settings, setSettings] = useState<AgentSettings | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [active, setActive] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const holder = useRef<HTMLDivElement>(null);
  const byId = useRef(new Map<number, Session>());

  const refresh = () => api.rpc("agents.list", {}).then(setAgents, (e) => setError(clean(e)));
  useEffect(() => {
    void refresh();
    void api.rpc("settings.get", {}).then(setSettings, () => {});
  }, [props.project]);

  // pty output -> terminals
  useEffect(
    () =>
      api.onTerm((ev) => {
        const s = byId.current.get(ev.id);
        if (!s) return;
        if (ev.data) {
          s.term.write(ev.data);
          s.lastOutput = Date.now();
          s.screen = (s.screen + stripAnsi(ev.data)).slice(-4000);
        }
        if (ev.exit !== undefined) {
          s.exited = ev.exit;
          s.term.write(`\r\n\x1b[2m[${t("dock.exited", { name: s.agent.name, code: ev.exit })}]\x1b[0m\r\n`);
          setSessions((x) => [...x]);
        }
      }),
    [],
  );

  // show the active terminal, keep it fitted to the dock
  useEffect(() => {
    const el = holder.current;
    if (!el) return;
    for (const s of sessions) {
      const node = s.term.element?.parentElement;
      if (node) node.style.display = s.id === active ? "block" : "none";
    }
    const s = sessions.find((x) => x.id === active);
    if (!s) return;
    const refit = () => {
      try {
        s.fit.fit();
        api.termResize(s.id, s.term.cols, s.term.rows);
      } catch {
        /* not visible yet */
      }
    };
    refit();
    const ro = new ResizeObserver(refit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [active, sessions, collapsed, props.height]);

  // kill everything when the project closes
  useEffect(
    () => () => {
      for (const s of byId.current.values()) {
        api.termKill(s.id);
        s.term.dispose();
      }
      byId.current.clear();
    },
    [props.project],
  );

  async function start(agent: AgentInfo, resume: boolean): Promise<Session | null> {
    setError(null);
    setCollapsed(false);
    const host = document.createElement("div");
    host.className = "term";
    holder.current!.appendChild(host);
    const term = new Terminal({ fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", fontSize: 13, theme: THEME, cursorBlink: true });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(host);
    try {
      fit.fit();
    } catch {
      /* ignore */
    }
    try {
      const id = await api.startAgent(agent.id, term.cols, term.rows, resume);
      const s: Session = { id, agent, term, fit, lastOutput: Date.now(), screen: "" };
      byId.current.set(id, s);
      term.onData((d) => api.termWrite(id, d));
      setSessions((x) => [...x, s]);
      setActive(id);
      term.focus();
      void refresh(); // can_resume changes after a first start
      return s;
    } catch (e) {
      term.dispose();
      host.remove();
      setError(clean(e));
      return null;
    }
  }

  function close(s: Session) {
    api.termKill(s.id);
    s.term.element?.parentElement?.remove();
    s.term.dispose();
    byId.current.delete(s.id);
    setSessions((x) => {
      const rest = x.filter((y) => y.id !== s.id);
      if (active === s.id) setActive(rest.at(-1)?.id ?? null);
      return rest;
    });
  }

  /** "Send to agent": into the active agent's input; with none running, start the default one first. */
  async function insert(text: string): Promise<string | null> {
    if (busy) return null;
    setBusy(true);
    try {
      let s = sessions.find((x) => x.id === active && x.exited === undefined) ?? sessions.findLast((x) => x.exited === undefined);
      const fresh = !s;
      if (!s) {
        // this house's own choice, else the app-wide default, else the first one installed
        const want = [settings?.default_agent, app.default_agent].map((id) => agents.find((a) => a.id === id && a.ready)).find(Boolean) ?? agents.find((a) => a.ready);
        if (!want) throw new Error(t("dock.none"));
        s = (await start(want, want.can_resume)) ?? undefined;
        if (!s || !(await settled(s))) return null;
      }
      setActive(s.id);
      setCollapsed(false);
      const typed = text.replace(/\s*\n\s*/g, " ") + " ";
      api.termWrite(s.id, typed);
      if (fresh) {
        // an agent that just started may still drop what is typed (Claude Code while it loads):
        // look for the start of the request on its screen, and type it again if it is not there
        const probe = typed.replace(/\s+/g, "").slice(0, 16);
        for (let k = 0; k < 3; k++) {
          const t0 = Date.now();
          while (Date.now() - t0 < 4000 && !s.screen.replace(/\s+/g, "").includes(probe)) await sleep(250);
          if (s.screen.replace(/\s+/g, "").includes(probe) || s.exited !== undefined) break;
          api.termWrite(s.id, typed);
        }
      }
      s.term.scrollToBottom();
      s.term.focus();
      return s.agent.name;
    } catch (e) {
      setError(clean(e));
      return null;
    } finally {
      setBusy(false);
    }
  }
  props.control.current = { insert };
  const asked = useRef(false);
  useEffect(() => {
    if (!props.autoAsk || asked.current || !agents.length || !settings) return;
    asked.current = true;
    if (agents.some((a) => a.ready)) void insert(props.autoAsk);
  }, [agents, settings]); // eslint-disable-line react-hooks/exhaustive-deps

  async function change(changes: Partial<AgentSettings>) {
    try {
      setSettings(await api.rpc("settings.set", { changes }));
    } catch (e) {
      setError(clean(e));
    }
  }

  const ready = agents.filter((a) => a.ready);
  const [connect, setConnect] = useState<{ config: string; folder: string } | null>(null);
  const copy = (text: string) => void navigator.clipboard.writeText(text).then(() => toast({ text: t("connect.copied"), tone: "ok" }));
  const open = sessions.length > 0 && !collapsed;
  return (
    <>
      {open && <Splitter axis="h" value={props.height} min={160} max={640} onChange={props.onHeight} onDone={props.onHeightDone} />}
      <div className={`dock ${open ? "open" : ""}`} style={open ? { height: props.height } : undefined} data-testid="dock">
        <div className="dock-bar">
          <span className="dock-title"><Bot aria-hidden />{t("dock.title")}</span>
          {sessions.map((s) => (
            <span key={s.id} className={`tab ${s.id === active ? "on" : ""} ${s.exited !== undefined ? "exited" : ""}`} onClick={() => { setActive(s.id); setCollapsed(false); }} data-testid="agent-tab">
              {s.agent.name}
              <button className="x" aria-label={t("dock.close")} title={t("dock.close")} onClick={(e) => { e.stopPropagation(); close(s); }}><X aria-hidden /></button>
            </span>
          ))}
          {!sessions.length && !error && !busy && <span className="dock-hint muted">{ready.length ? t("dock.empty") : t("dock.none")}</span>}
          <span className="spacer" />
          {ready.map((a) => (
            <span key={a.id} className="agent-start">
              {a.can_resume && (
                <Button size="small" icon={RotateCcw} tip={t("dock.resume.tip", { name: a.name })} onClick={() => void start(a, true)} testid={`resume-${a.id}`}>{a.name}</Button>
              )}
              <Button size="small" icon={Plus} tip={t("dock.start.tip", { name: a.name }) + (a.note ? ` (${t("dock.untested")})` : "")} onClick={() => void start(a, false)} testid={`start-${a.id}`}>
                {a.can_resume ? t("dock.new") : a.name}
              </Button>
            </span>
          ))}
          {sessions.length > 0 && (
            <IconButton size="small" icon={ChevronDown} label={collapsed ? t("dock.expand") : t("dock.collapse")} className={collapsed ? "flip" : ""} onClick={() => setCollapsed(!collapsed)} />
          )}
          <IconButton size="small" icon={Settings} label={t("dock.settings")} selected={showSettings} onClick={() => setShowSettings(!showSettings)} testid="agent-settings" />
        </div>
        {!!props.chips?.length && ready.length > 0 && (
          <div className="chips" role="group" aria-label={t("chips.label")} data-testid="chips">
            {props.chips.map((c) => (
              <button key={c.id} type="button" className="chip" title={c.text} data-testid="chip" data-chip={c.id} onClick={() => void insert(c.text)}>{c.label}</button>
            ))}
          </div>
        )}
        {showSettings && settings && (
          <div className="dock-settings" data-testid="agent-settings-panel">
            <label>
              {t("dock.default")}
              <select className="select" value={app.default_agent} data-testid="default-agent" onChange={(e) => setApp({ default_agent: e.target.value })}>
                <option value="">{t("dock.default.first")}</option>
                {agents.map((a) => <option key={a.id} value={a.id} disabled={!a.ready}>{a.name}{a.ready ? (a.note ? ` (${t("dock.untested")})` : "") : ` (${t("dock.notInstalled")})`}</option>)}
              </select>
            </label>
            <label>
              <input type="checkbox" checked={settings.preapprove_tools} onChange={(e) => void change({ preapprove_tools: e.target.checked })} />
              {t("dock.preapprove")}
            </label>
            <Button size="small" icon={Plug} testid="connect-other"
              onClick={() => void api.rpc("agents.connect", {}).then(setConnect, (e) => setError(clean(e)))}>{t("connect.open")}</Button>
          </div>
        )}
        {error && <div className="dock-error" data-testid="dock-error">{error}</div>}
        {busy && <div className="dock-busy">{t("dock.starting")}</div>}
        <div className="terms" ref={holder} />
      </div>
      <Dialog open={!!connect} onClose={() => setConnect(null)} title={t("connect.title")} wide testid="connect-dialog"
        actions={<Button variant="primary" onClick={() => setConnect(null)}>{t("close")}</Button>}>
        {connect && (
          <div className="connect">
            <p>{t("connect.text")}</p>
            <div className="connect-code">
              <pre data-testid="connect-config">{connect.config}</pre>
              <Button size="small" icon={Copy} onClick={() => copy(connect.config)}>{t("connect.copy")}</Button>
            </div>
            <p className="muted">{t("connect.where")}</p>
            <p>{t("connect.folder")}</p>
            <div className="connect-code">
              <pre>{connect.folder}</pre>
              <Button size="small" icon={Copy} onClick={() => copy(connect.folder)}>{t("connect.copy")}</Button>
            </div>
            <p className="muted">{t("connect.live")}</p>
          </div>
        )}
      </Dialog>
    </>
  );
}
