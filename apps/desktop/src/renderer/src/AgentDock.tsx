// Agent terminals under the 3D view: start Claude Code / OpenCode in the project, one tab each.
import { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import type { AgentInfo } from "../../shared/ipc";

const api = window.torins;

interface Session {
  id: number;
  agent: AgentInfo;
  term: Terminal;
  fit: FitAddon;
  exited?: number;
}

const THEME = {
  background: "#16181b",
  foreground: "#e8e6e3",
  cursor: "#d0704e",
  selectionBackground: "#3a2b24",
};

export function AgentDock(props: { project: string }) {
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [active, setActive] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const holder = useRef<HTMLDivElement>(null);
  const byId = useRef(new Map<number, Session>());

  useEffect(() => {
    void api.rpc("agents.list", {}).then(setAgents, (e) => setError(String(e)));
  }, [props.project]);

  // pty output -> terminals
  useEffect(
    () =>
      api.onTerm((ev) => {
        const s = byId.current.get(ev.id);
        if (!s) return;
        if (ev.data) s.term.write(ev.data);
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
    s.term.focus();
    const ro = new ResizeObserver(refit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [active, sessions]);

  // kill everything when the project closes
  useEffect(() => () => {
    for (const s of byId.current.values()) {
      api.termKill(s.id);
      s.term.dispose();
    }
    byId.current.clear();
  }, [props.project]);

  async function start(agent: AgentInfo) {
    setError(null);
    const host = document.createElement("div");
    host.className = "term";
    holder.current!.appendChild(host);
    const term = new Terminal({ fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", fontSize: 13, theme: THEME, cursorBlink: true, allowProposedApi: false });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(host);
    try {
      fit.fit();
    } catch {
      /* ignore */
    }
    try {
      const id = await api.startAgent(agent.id, term.cols, term.rows);
      const s: Session = { id, agent, term, fit };
      byId.current.set(id, s);
      term.onData((d) => api.termWrite(id, d));
      setSessions((x) => [...x, s]);
      setActive(id);
    } catch (e) {
      term.dispose();
      host.remove();
      setError(String((e as Error).message).replace(/^Error invoking remote method '[^']+': (Error: )?/, ""));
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
        {agents.map((a) => (
          <button key={a.id} disabled={!a.ready} onClick={() => void start(a)} title={a.ready ? `Start ${a.name} in this house's folder` : `${a.name}: ${a.note}`}>
            + {a.name}
            {!a.ready && <small> ({a.note})</small>}
          </button>
        ))}
      </div>
      {error && <div className="dock-error">{error}</div>}
      {!sessions.length && (
        <p className="dock-empty">
          Start an agent and talk to your house: select something, then say <i>“paint this wall sage green”</i> or <i>“add an oak desk here”</i>.
          It uses your own login and settings; only the Torins tools are pre-approved.
        </p>
      )}
      <div className="terms" ref={holder} />
    </div>
  );
}
