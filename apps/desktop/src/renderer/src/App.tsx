import { useCallback, useEffect, useRef, useState } from "react";
import type { House } from "@torins/schema";
import type { HistoryLog, ProjectInfo, Selection } from "../../shared/ipc";
import { Viewer, type Pick } from "./viewer/Viewer";
import { FIELDS, findElement, type FieldSpec } from "./model";
import { AgentDock, type DockControl } from "./AgentDock";
import { Sources } from "./Sources";
import { Markup, type MarkPick } from "./Markup";

const api = window.torins;

type Status = { text: string; tone: "ok" | "busy" | "err" };

/** "wall w3, face in Living room": the selection as sent with an Ask-box request. */
export function selectionLabel(sel: Selection | null): string | null {
  if (!sel) return null;
  const where = sel.face_room ? `, face in ${sel.room_name || sel.face_room}` : sel.room ? `, in ${sel.room_name || sel.room}` : "";
  return `${sel.kind.replace("_", " ")} ${sel.id}${where}`;
}

export function App() {
  const host = useRef<HTMLDivElement>(null);
  const viewer = useRef<Viewer | null>(null);
  const [project, setProject] = useState<ProjectInfo | null>(null);
  const [house, setHouse] = useState<House | null>(null);
  const [sel, setSel] = useState<Selection | null>(null);
  const [log, setLog] = useState<HistoryLog | null>(null);
  const [status, setStatus] = useState<Status>({ text: "Starting…", tone: "busy" });
  const [invalid, setInvalid] = useState<string | null>(null);
  const [mode, setMode] = useState<{ mode: "orbit" | "walk"; locked: boolean }>({ mode: "orbit", locked: false });
  const [cut, setCut] = useState("");
  const [roof, setRoof] = useState(true);
  const version = useRef(0);
  const [said, setSaid] = useState<string | null>(null);
  const dock = useRef<DockControl | null>(null);
  const [marking, setMarking] = useState(false);
  const [view, setView] = useState<"3d" | "sources">("3d");
  const [sourcesBump, setSourcesBump] = useState(0);
  const saidTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  // ---------------------------------------------------------------- viewer lifecycle
  useEffect(() => {
    if (!project || !host.current) return;
    const v = new Viewer(host.current, {
      select: (p: Pick | null) => {
        if (!p) {
          setSel(null);
          void api.rpc("select.clear", {}).catch(() => {});
          return;
        }
        void api.rpc("select.enrich", { selection: p }).then(setSel, () => setSel(p));
      },
      mode: (m, locked) => setMode({ mode: m, locked }),
    });
    viewer.current = v;
    window.__viewer = v;
    return () => {
      v.dispose();
      viewer.current = null;
    };
  }, [project?.root]);

  const show = useCallback(async (glb: string, model: House, frame = false) => {
    const buf = await api.readFile(glb);
    await viewer.current?.load(model, buf, frame);
  }, []);

  const refreshLog = useCallback(() => api.rpc("history.log", { limit: 30 }).then(setLog), []);

  const opened = useCallback(
    async (info: ProjectInfo) => {
      setProject(info);
      setHouse(info.model);
      setSel(null);
      setInvalid(null);
      version.current = info.version;
      setStatus({ text: `Built in ${info.ms} ms`, tone: "ok" });
      void refreshLog();
    },
    [refreshLog],
  );

  // first load once the viewer exists for this project
  useEffect(() => {
    if (project && viewer.current) void show(project.glb, project.model, true);
  }, [project?.root, show]);

  // ---------------------------------------------------------------- core notifications
  useEffect(
    () =>
      api.onNote(async (note) => {
        if (note.method === "model.changed") {
          const p = note.params as { version: number; glb: string; ms: number; message: string; changed?: string[] };
          if (p.version < version.current) return;
          version.current = p.version;
          const model = await api.rpc("model.get", {});
          setHouse(model);
          setInvalid(null);
          await show(p.glb, model);
          if (p.changed?.length) viewer.current?.flash(p.changed);
          setSourcesBump((b) => b + 1);
          setStatus({ text: `${p.message ? p.message + " · " : ""}built in ${p.ms} ms`, tone: "ok" });
          void refreshLog();
        } else if (note.method === "sources.changed") {
          setSourcesBump((b) => b + 1);
        } else if (note.method === "app.show") {
          setView("3d");
          const id = String(note.params.id);
          if (!viewer.current?.focus(id)) setStatus({ text: `An agent wanted to show ${id}, but it isn't in the view`, tone: "err" });
        } else if (note.method === "app.say") {
          setSaid(String(note.params.text));
          clearTimeout(saidTimer.current);
          saidTimer.current = setTimeout(() => setSaid(null), 12000);
        } else if (note.method === "model.invalid") {
          setInvalid(String(note.params.message));
        } else if (note.method === "build.failed" || note.method === "sidecar.exited") {
          setStatus({ text: `Core problem: ${JSON.stringify(note.params)}`, tone: "err" });
        }
      }),
    [show, refreshLog],
  );

  // ---------------------------------------------------------------- startup: --project / TORINS_PROJECT
  useEffect(() => {
    void (async () => {
      try {
        const ping = await api.rpc("ping", {});
        setStatus({ text: `Core ${ping.core} ready`, tone: "ok" });
        const p = await api.initialProject();
        if (p) await opened(await api.rpc("project.open", { path: p }));
      } catch (e) {
        setStatus({ text: String(e), tone: "err" });
      }
    })();
  }, [opened]);

  // ---------------------------------------------------------------- actions
  const guard = async (what: string, fn: () => Promise<void>) => {
    try {
      setStatus({ text: what, tone: "busy" });
      await fn();
    } catch (e) {
      setStatus({ text: String((e as Error).message ?? e).replace(/^Error invoking remote method '[^']+': (Error: )?/, ""), tone: "err" });
    }
  };

  const openProject = () =>
    guard("Opening…", async () => {
      const p = await api.openProjectDialog();
      if (p) await opened(await api.rpc("project.open", { path: p }));
    });
  const newProject = () =>
    guard("Creating…", async () => {
      const p = await api.newProjectDialog();
      if (p) await opened(await api.rpc("project.create", { path: p }));
    });
  const importModel = () =>
    guard("Importing…", async () => {
      const r = await api.importModelDialog();
      if (r) await opened(await api.rpc("project.import", { model_path: r.model, path: r.project }));
    });

  const undo = () => guard("Undoing…", async () => void (await api.rpc("history.undo", {})));
  const redo = () => guard("Redoing…", async () => void (await api.rpc("history.redo", {})));

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = (e.target as HTMLElement)?.tagName;
      if (t === "INPUT" || t === "TEXTAREA" || !project) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        void (e.shiftKey ? redo() : undo());
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
        e.preventDefault();
        void redo();
      } else if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        sendSelection();
      } else if (e.key === "Escape" && mode.mode === "orbit" && !marking) viewer.current?.clearSelection();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  // ---------------------------------------------------------------- send to agent
  const sendToAgent = async (text: string) => {
    const name = await dock.current?.insert(text);
    if (name) setStatus({ text: `Sent to ${name}: finish your request in its terminal`, tone: "ok" });
  };
  const sendSelection = () => {
    const label = selectionLabel(sel);
    if (label) void sendToAgent(`[Selected: ${label}]`);
  };
  const sendMarkup = async (png: string, marks: MarkPick[]) => {
    const r = await api.rpc("markup.save", { png_base64: png, marks });
    const els = r.elements.slice(0, 4).map((e) => `${e.kind.replace("_", " ")} ${e.id}`);
    const more = r.elements.length > 4 ? ` +${r.elements.length - 4} more` : "";
    await sendToAgent(`[Markup ${r.number}: marks on ${els.length ? els.join(", ") + more : "no element"}; get_markup(${r.number}) shows it]`);
  };

  // ---------------------------------------------------------------- live editing from the inspector
  const inflight = useRef(false);
  const queued = useRef<{ id: string; fields: Record<string, unknown> } | null>(null);
  const preview = useCallback(
    async (id: string, fields: Record<string, unknown>) => {
      queued.current = { id, fields };
      if (inflight.current) return; // latest value wins; one build at a time
      inflight.current = true;
      try {
        while (queued.current) {
          const q = queued.current;
          queued.current = null;
          const r = await api.rpc("model.preview", { element_id: q.id, fields: q.fields });
          await show(r.glb, r.model);
          setStatus({ text: `Preview built in ${r.ms} ms`, tone: "ok" });
        }
      } catch (e) {
        setStatus({ text: String((e as Error).message), tone: "err" });
      } finally {
        inflight.current = false;
      }
    },
    [show],
  );
  const commit = (id: string, fields: Record<string, unknown>) =>
    guard("Saving…", async () => {
      queued.current = null;
      const r = await api.rpc("edit.run", { tool: "update_element", args: { element_id: id, fields } });
      if (r.is_error && !r.text.startsWith("nothing changed")) throw new Error(r.text);
      if (r.is_error) setStatus({ text: "No change", tone: "ok" });
    });

  // ---------------------------------------------------------------- render
  if (!project) {
    return (
      <div className="start">
        <div className="start-card">
          <h1>Torins</h1>
          <p>Your house in 3D. Walk through it, and change it with the agent of your choice.</p>
          <div className="start-actions">
            <button className="primary" onClick={openProject}>Open a house…</button>
            <button onClick={newProject}>New house…</button>
            <button onClick={importModel}>Import house.json…</button>
          </div>
          <p className={`status ${status.tone}`}>{status.text}</p>
        </div>
      </div>
    );
  }

  const levels = (house?.levels ?? []).filter((l) => (l.rooms ?? []).length);
  return (
    <div className="app">
      <header className="bar">
        <strong className="title">{house?.name || project.name}</strong>
        <div className="group">
          <button className={view === "3d" ? "on" : ""} onClick={() => setView("3d")} title="The 3D house">3D</button>
          <button className={view === "sources" ? "on" : ""} onClick={() => { viewer.current?.stopWalk(); setMarking(false); setView("sources"); }} title="Plans and photos, with the model on top">Sources</button>
        </div>
        <div className="group">
          <button className={mode.mode === "orbit" ? "on" : ""} onClick={() => { viewer.current?.stopWalk(); viewer.current?.frameAll(); }} title="Look at the house from outside">Overview</button>
          <button className={mode.mode === "walk" ? "on" : ""} onClick={() => { setCut(""); setRoof(true); viewer.current?.startWalk(); }} title="Walk inside: WASD + mouse. Or double-click a floor.">Walk</button>
          <select value={cut} onChange={(e) => { setCut(e.target.value); if (e.target.value) setRoof(false); viewer.current?.setCut(e.target.value); }} title="Cut the house at a level">
            <option value="">All levels</option>
            {levels.map((l) => <option key={l.id} value={l.id}>{l.name || l.id}</option>)}
          </select>
          <button className={roof ? "on" : ""} onClick={() => { setRoof(!roof); viewer.current?.setRoof(!roof); }} title="Show roof and ceilings">Roof</button>
        </div>
        <div className="group">
          <button className={marking ? "on" : ""} onClick={() => { viewer.current?.stopWalk(); setMarking(!marking); }} title="Draw on the view and send it to the agent">✎ Mark up</button>
        </div>
        <div className="group">
          <button onClick={undo} disabled={!log?.can_undo} title="Undo (Ctrl+Z)">Undo</button>
          <button onClick={redo} disabled={!log?.can_redo} title="Redo (Ctrl+Shift+Z)">Redo</button>
          <button onClick={openProject} title="Open another house">Open…</button>
        </div>
      </header>
      <main className="stage">
        <div className="view-area">
        <div className="viewport" ref={host} />
        {mode.mode === "walk" && <div className="crosshair" />}
        <div className={`chip ${status.tone}`}>{status.text}</div>
        {marking && viewer.current && <Markup viewer={viewer.current} onSend={sendMarkup} onClose={() => setMarking(false)} />}
        {said && <div className="said" onClick={() => setSaid(null)} title="From your agent. Click to dismiss.">{said}</div>}
        {view === "sources" && (
          <Sources house={house} bump={sourcesBump} onSend={(t) => void sendToAgent(t)}
            onStatus={(text, tone) => setStatus({ text, tone })}
            onViewFrom={(ph) => { if (ph.camera) { setView("3d"); viewer.current?.viewFromPhoto(ph.camera); } }} />
        )}
        {invalid && <div className="banner err">house.json was changed outside Torins and is invalid, so the view shows the last good version.<br /><small>{invalid}</small></div>}
        <div className="hint">
          {mode.mode === "walk"
            ? mode.locked ? "WASD to move, mouse to look, click to select, Esc to release the mouse. Shift = faster." : "Paused: click the view to keep walking, or press Overview."
            : "Click anything to select it. Double-click a floor to walk there."}
        </div>
        </div>
        <AgentDock project={project.root} control={dock} />
      </main>
      <aside className="side">
        <section>
          <h2>Selection</h2>
          {sel && house ? (
            <>
              <Inspector house={house} sel={sel} onPreview={preview} onCommit={commit} />
              <button className="primary send" onClick={sendSelection} title="Put this into the agent's input, then finish your request there (Ctrl+Enter)">Send to agent</button>
            </>
          ) : <p className="muted">Nothing selected. Click a wall, floor, window or piece of furniture.</p>}
        </section>
        <section className="grow">
          <h2>History</h2>
          <ol className="history">
            {log?.entries.map((e) => (
              <li key={e.sha} title={new Date(e.time * 1000).toLocaleString()}>{e.message}</li>
            ))}
          </ol>
        </section>
      </aside>
    </div>
  );
}

function Inspector(props: {
  house: House;
  sel: Selection;
  onPreview: (id: string, f: Record<string, unknown>) => void;
  onCommit: (id: string, f: Record<string, unknown>) => void;
}) {
  const { house, sel } = props;
  const found = findElement(house, sel.id);
  const level = house.levels.find((l) => l.id === sel.level);
  const where = sel.face_room ? `face in ${sel.room_name || sel.face_room}` : sel.room ? `in ${sel.room_name || sel.room}` : "";
  const fields = (FIELDS[sel.kind] ?? []).filter((f) => !f.ifPresent || found?.el?.[f.key] != null);
  const el = found?.el;
  const value = (f: FieldSpec): number => {
    const v = el?.[f.key];
    if (typeof v === "number") return v;
    if (sel.kind === "wall" && f.key === "height") return level?.wall_height ?? 2.7;
    return f.key === "open_angle_deg" ? 90 : f.min;
  };
  return (
    <div className="inspector">
      <div className="kv">
        <span className="kind">{sel.kind.replace("_", " ")}</span> <b>{sel.id}</b>
        {where && <span className="muted"> · {where}</span>}
        {sel.level && <span className="muted"> · {level?.name || sel.level}</span>}
      </div>
      {typeof el?.description === "string" && <p className="muted">{el.description}</p>}
      {fields.map((f) => (
        <Slider key={`${sel.id}:${f.key}:${value(f)}`} spec={f} initial={value(f)}
          onInput={(v) => props.onPreview(sel.id, { [f.key]: v })}
          onCommit={(v) => props.onCommit(sel.id, { [f.key]: v })} />
      ))}
      {sel.kind === "stair" && <StairChecks id={sel.id} house={house} />}
      {sel.kind === "roof" && typeof el?.kind === "string" && el.kind !== "face" && <p className="muted">{el.kind} roof</p>}
      {!fields.length && el && <p className="muted">Send it to an agent to change it.</p>}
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
    <ul className="checks" title="Rules of thumb for homes (DIN 18065 / building codes)">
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
      <input type="range" min={spec.min} max={spec.max} step={spec.step} value={v}
        onChange={(e) => { const n = +e.target.value; setV(n); latest.current = n; dirty.current = true; props.onInput(n); }}
        onPointerUp={done} onKeyUp={soon} onBlur={done} />
      <output>{v.toFixed(spec.step < 1 ? 2 : 0)} {spec.unit}</output>
    </label>
  );
}
