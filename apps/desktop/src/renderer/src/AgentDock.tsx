// Agents under the 3D view: the user's own CLI agents (Claude Code, OpenCode ...) in real
// terminals in the house's folder, one tab each, plus an Ask box that types a request into the
// active agent with the current selection attached.
import { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import type { AgentInfo, AgentSettings } from "../../shared/ipc";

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
const clean = (e: unknown) => String((e as Error)?.message ?? e).replace(/^Error invoking remote method '[^']+': (Error: )?/, "");
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
// eslint-disable-next-line no-control-regex
const stripAnsi = (s: string) => s.replace(/\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)|\x1b[@-Z\\-_]/g, "");

/** Type a request into an agent's terminal like a user would: text first, then Enter. */
async function typeInto(s: Session, text: string) {
  api.termWrite(s.id, text.replace(/\s*\n\s*/g, " "));
  await sleep(250); // TUIs treat a burst ending in \r as a paste; send Enter on its own
  api.termWrite(s.id, "\r");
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

export function AgentDock(props: { project: string; selection: string | null }) {
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [settings, setSettings] = useState<AgentSettings | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [active, setActive] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ask, setAsk] = useState("");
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
          s.term.write(`\r\n\x1b[2m[${s.agent.name} exited (${ev.exit}). Close the tab or start it again.]\x1b[0m\r\n`);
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
  }, [active, sessions]);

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

  /** Ask box: send to the active agent; with none running, start the default one first. */
  async function send() {
    const text = ask.trim();
    if (!text || busy) return;
    setBusy(true);
    try {
      let s = sessions.find((x) => x.id === active && x.exited === undefined);
      if (!s) {
        const want = agents.find((a) => a.id === settings?.default_agent && a.ready) ?? agents.find((a) => a.ready);
        if (!want) throw new Error("No agent is installed. Install Claude Code or OpenCode, then restart Torins.");
        s = (await start(want, want.can_resume)) ?? undefined;
        if (!s || !(await settled(s))) return;
      }
      await typeInto(s, props.selection ? `[Selected: ${props.selection}] ${text}` : text);
      setAsk("");
      s.term.scrollToBottom();
    } catch (e) {
      setError(clean(e));
    } finally {
      setBusy(false);
    }
  }

  async function change(changes: Partial<AgentSettings>) {
    try {
      setSettings(await api.rpc("settings.set", { changes }));
    } catch (e) {
      setError(clean(e));
    }
  }

  const activeSession = sessions.find((x) => x.id === active);
  const target = activeSession && activeSession.exited === undefined ? activeSession.agent.name : null;
  const fallback = agents.find((a) => a.id === settings?.default_agent && a.ready)?.name ?? agents.find((a) => a.ready)?.name;
  return (
    <div className={`dock ${sessions.length ? "open" : ""}`}>
      <div className="dock-bar">
        {sessions.map((s) => (
          <span key={s.id} className={`tab ${s.id === active ? "on" : ""} ${s.exited !== undefined ? "exited" : ""}`} onClick={() => setActive(s.id)}>
            {s.agent.name}
            <button className="x" title="Close" onClick={(e) => { e.stopPropagation(); close(s); }}>×</button>
          </span>
        ))}
        <span className="spacer" />
        {agents.filter((a) => a.ready).map((a) =>
          a.ready ? (
            <span key={a.id} className="agent-start">
              {a.can_resume && (
                <button onClick={() => void start(a, true)} title={`Continue your last ${a.name} conversation in this house`}>↻ {a.name}</button>
              )}
              <button onClick={() => void start(a, false)} title={`Start a new ${a.name} conversation in this house's folder${a.note ? ` (${a.note})` : ""}`}>
                + {a.can_resume ? "new" : a.name}
                {a.note && <small> ({a.note})</small>}
              </button>
            </span>
          ) : (
            <button key={a.id} disabled title={`${a.name}: ${a.note}`}>+ {a.name} <small>({a.note})</small></button>
          ),
        )}
        <button className={`gear ${showSettings ? "on" : ""}`} title="Agent settings for this house" onClick={() => setShowSettings(!showSettings)}>⚙</button>
      </div>
      {showSettings && settings && (
        <div className="dock-settings">
          <label>
            Ask box uses{" "}
            <select value={settings.default_agent} onChange={(e) => void change({ default_agent: e.target.value })}>
              {agents.map((a) => <option key={a.id} value={a.id} disabled={!a.ready}>{a.name}{a.ready ? "" : ` (${a.note})`}</option>)}
            </select>{" "}
            when no agent is open
          </label>
          {agents.some((a) => !a.ready) && (
            <p className="muted">Also supported once installed: {agents.filter((a) => !a.ready).map((a) => a.name).join(", ")} (untested).</p>
          )}
          <label>
            <input type="checkbox" checked={settings.preapprove_tools} onChange={(e) => void change({ preapprove_tools: e.target.checked })} />
            Let agents use the Torins tools without asking (every change is undoable). Applies to agents started from now on.
          </label>
        </div>
      )}
      {error && <div className="dock-error">{error}</div>}
      {!sessions.length && (
        <p className="dock-empty">
          Select something, then ask below, e.g. <i>“paint this wall sage green”</i> or <i>“add an oak desk here”</i>. Torins starts your own agent
          (your login, model and settings) in this house's folder{settings?.preapprove_tools === false ? "" : "; only the Torins tools are pre-approved"}.
        </p>
      )}
      <div className="terms" ref={holder} />
      <form className="ask" onSubmit={(e) => { e.preventDefault(); void send(); }}>
        {props.selection && <span className="ask-sel" title="Sent with your request">{props.selection}</span>}
        <input value={ask} onChange={(e) => setAsk(e.target.value)} disabled={busy || (!target && !fallback)}
          placeholder={target ? `Ask ${target}…` : fallback ? `Ask ${fallback}… (starts it)` : "Install Claude Code or OpenCode to ask an agent"} />
        <button type="submit" className="primary" disabled={busy || !ask.trim()}>{busy ? "Starting…" : "Ask"}</button>
      </form>
    </div>
  );
}
