// One house: the 3D view, drawings and sources, the selection and history, and the assistant.
import { Aperture, Box, Eye, Upload, History as HistoryIcon, Ruler, X, Check, Download, SunMedium, DraftingCompass, Footprints, House as HouseIcon, Images, Keyboard, Monitor, Moon, PanelRight, PenLine, Redo2, Rotate3d, Settings, Sun, Undo2 } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { House as Model } from "@torins/schema";
import type { HistoryLog, ProjectInfo, Selection } from "../../shared/ipc";
import { AgentDock, type DockControl } from "./AgentDock";
import { useApp } from "./App";
import { Inspector, selectionRef } from "./Inspector";
import { Markup, type MarkPick } from "./Markup";
import { Sources } from "./Sources";
import { ago, languageItems, MOD, type StringKey, t } from "./strings";
import { Button, Dialog, EmptyState, IconButton, Menu, Segmented, Splitter, toast } from "./ui";
import { clean } from "./util";
import { Viewer, type Measurement, type Pick, type ViewName } from "./viewer/Viewer";
import { Drawings } from "./Drawings";
import { SHOW_SOURCES, addSources } from "./Drop";
import { NextStepsList, RoomList, pending, suggestions, useNext } from "./Guide";
import { ParamList } from "./Params";
import { AskCard, type AskSpec } from "./Ask";

const api = window.torins;

type Status = { tone: "ok" | "busy" | "err"; text: string; detail?: string };
export type View = "3d" | "drawings" | "sources";

export function House(props: { project: ProjectInfo; onHome: () => void }) {
  const { project } = props;
  const { app, setApp } = useApp();
  const host = useRef<HTMLDivElement>(null);
  const viewer = useRef<Viewer | null>(null);
  const [house, setHouse] = useState<Model>(project.model);
  const [sel, setSel] = useState<Selection | null>(null);
  /** an earlier version shown in the 3D view (view only), from the history */
  const [past, setPast] = useState<HistoryLog["entries"][number] | null>(null);
  const [measure, setMeasure] = useState<Measurement | null | false>(false); // false: not measuring
  const pastRef = useRef(past);
  pastRef.current = past;
  const [credits, setCredits] = useState<string[]>([]);
  const assetFailShown = useRef(false);
  const [photo, setPhoto] = useState<number | null>(null); // samples so far while in photo mode
  const [blenderOk, setBlenderOk] = useState(false);
  const [rendering, setRendering] = useState<number | null>(null); // a final render's percent
  const [baked, setBaked] = useState(false); // the view shows baked lighting
  const bakeLight = () => {
    setRendering(0);
    api.rpc("render.bake", {}).catch((e) => { setRendering(null); failed(String(e)); });
  };
  useEffect(() => { void api.rpc("render.blender", {}).then((b) => setBlenderOk(!!b), () => {}); }, []);
  const finalRender = () => {
    const v = viewer.current, el = host.current;
    if (!v || !el) return;
    const k = 1920 / Math.max(el.clientWidth, 1);
    setRendering(0);
    api.rpc("render.still", { camera: v.planCamera, width: 1920, height: Math.round(el.clientHeight * k / 2) * 2, samples: 128 })
      .catch((e) => { setRendering(null); failed(String(e)); });
  };
  useEffect(() => {
    if (photo === null) return;
    const id = setInterval(() => setPhoto(viewer.current?.photoOn ? viewer.current.photoSamples : null), 500);
    return () => clearInterval(id);
  }, [photo === null]);
  const togglePhoto = () => {
    const v = viewer.current;
    if (!v) return;
    if (v.photoOn) {
      v.stopPhoto();
      setPhoto(null);
    } else {
      setPhoto(0);
      v.startPhoto().catch((e) => { v.stopPhoto(); setPhoto(null); failed(String(e)); });
    }
  };
  const savePicture = async () => {
    const b = await viewer.current?.picture();
    if (!b) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(b);
    a.download = `${house.name || "House"}.png`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  };
  const [log, setLog] = useState<HistoryLog | null>(null);
  const [status, setStatus] = useState<Status>({ tone: "ok", text: t("status.saved"), detail: t("status.built", { ms: project.ms }) });
  const [invalid, setInvalid] = useState<string | null>(null);
  const [mode, setMode] = useState<{ mode: "orbit" | "walk"; locked: boolean }>({ mode: "orbit", locked: false });
  const [cut, setCut] = useState("");
  const [roof, setRoof] = useState(true);
  const [furniture, setFurniture] = useState(true);
  const [said, setSaid] = useState<string | null>(null);
  const [ask, setAsk] = useState<AskSpec | null>(null);
  const [marking, setMarking] = useState(false);
  const [view, setView] = useState<View>("3d");
  const [sourcesBump, setSourcesBump] = useState(0);
  const [help, setHelp] = useState(false);
  const [panels, setPanels] = useState(app.panels);
  const [sideTab, setSideTab] = useState<"next" | "rooms" | "adjust" | "history">("next");
  const [drawing, setDrawing] = useState<string | null>(null);
  const [source, setSource] = useState<{ kind: "page" | "photo"; id: string } | null>(null);
  const next = useNext(sourcesBump);
  const [autoAsk] = useState(() => { const a = pending.ask; pending.ask = null; return a; });
  const version = useRef(project.version);
  const dock = useRef<DockControl | null>(null);
  const saidTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const thumbTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const saved = (detail?: string) => setStatus({ tone: "ok", text: t("status.saved"), detail });
  const failed = (e: unknown) => {
    const text = clean(e);
    setStatus({ tone: "err", text });
    toast({ text, tone: "err" });
  };

  // ---------------------------------------------------------------- viewer lifecycle
  /** Show a build; a built house (not a slider preview) uses its baked lighting when the bake is current. */
  const show = useCallback(async (glb: string, model: Model, frame = false, built = true) => {
    const bake = built ? await api.rpc("bake.current", {}).catch(() => null) : null;
    if (bake) {
      const [g, lm] = await Promise.all([api.readFile(bake.glb), api.readFile(bake.lightmap)]);
      await viewer.current?.loadBaked(model, g, lm, frame);
    } else await viewer.current?.load(model, await api.readFile(glb), frame);
    setBaked(!!bake);
  }, []);

  /** A small picture of the house for its card on Home, taken when the overview has settled. */
  const thumbSoon = useCallback(() => {
    clearTimeout(thumbTimer.current);
    thumbTimer.current = setTimeout(() => {
      const v = viewer.current;
      if (!v || v.walking || v.cutLevel || !v.showRoof) return;
      const src = v.canvas;
      if (!src.width || !src.height) return;
      const out = document.createElement("canvas");
      out.width = 480;
      out.height = 300;
      const k = Math.max(out.width / src.width, out.height / src.height); // cover
      const [w, h] = [src.width * k, src.height * k];
      out.getContext("2d")!.drawImage(src, (out.width - w) / 2, (out.height - h) / 2, w, h);
      void api.rpc("project.thumbnail", { jpeg_base64: out.toDataURL("image/jpeg", 0.82).split(",")[1]! }).catch(() => {});
    }, 1200);
  }, []);

  const [noGl, setNoGl] = useState("");
  useEffect(() => {
    if (!host.current) return;
    let v: Viewer;
    try {
      v = new Viewer(host.current, {
      select: (p: Pick | null) => {
        if (pastRef.current) return; // an earlier version is view only
        if (!p) {
          setSel(null);
          void api.rpc("select.clear", {}).catch(() => {});
          return;
        }
        void api.rpc("select.enrich", { selection: p }).then(setSel, () => setSel(p));
      },
      mode: (m, locked) => setMode({ mode: m, locked }),
      measure: (m) => setMeasure(m),
    });
    } catch (e) {
      // no WebGL (a blocklisted or missing graphics driver): say so rather than show a blank window
      setNoGl(String((e as Error)?.message ?? e));
      return;
    }
    viewer.current = v;
    window.__viewer = v;
    v.onSources = setCredits;
    void show(project.glb, project.model, true).then(thumbSoon, failed);
    void v.useAssets({
      local: (ids) => api.rpc("assets.local", { ids }),
      models: (ids) => api.rpc("assets.models", { ids }),
      sky: (id) => api.rpc("assets.sky", id ? { sky_id: id } : {}),
      read: (p) => api.readFile(p),
      compress: (dir) => api.compressMaterial(dir),
    });
    return () => {
      clearTimeout(thumbTimer.current);
      v.dispose();
      viewer.current = null;
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const refreshLog = useCallback(() => api.rpc("history.log", { limit: 40 }).then(setLog, () => {}), []);
  useEffect(() => void refreshLog(), [refreshLog]);

  // ---------------------------------------------------------------- core notifications
  useEffect(
    () =>
      api.onNote(async (note) => {
        if (note.method === "model.changed") {
          const p = note.params as { version: number; glb: string; ms: number; message: string; changed?: string[] };
          if (p.version < version.current) return;
          version.current = p.version;
          setPast(null); // the house changed: show it as it is now
          const model = await api.rpc("model.get", {});
          setHouse(model);
          setInvalid(null);
          await show(p.glb, model);
          if (p.changed?.length) viewer.current?.flash(p.changed);
          setSourcesBump((b) => b + 1);
          saved(t("status.built", { ms: p.ms }));
          void refreshLog();
          thumbSoon();
        } else if (note.method === "sources.changed") {
          setSourcesBump((b) => b + 1);
          void refreshLog();
        } else if (note.method === "render.progress") {
          const p = note.params as { pct: number; text: string };
          setRendering(p.pct);
          setStatus({ tone: "busy", text: t("render.progress", { pct: p.pct }) });
        } else if (note.method === "bake.done") {
          const p = note.params as { ok: boolean; error?: string };
          setRendering(null);
          if (p.ok) {
            const model = await api.rpc("model.get", {});
            await show(project.glb, model);
            saved(t("bake.done"));
            toast({ text: t("bake.done"), tone: "ok" });
          } else failed(p.error ?? "bake failed");
        } else if (note.method === "render.done") {
          const p = note.params as { ok: boolean; file?: string; error?: string };
          setRendering(null);
          if (p.ok && p.file) {
            saved(t("render.done"));
            toast({ text: t("render.done"), tone: "ok", ms: 15000, action: { label: t("share.reveal"), run: () => void api.library.reveal(p.file!) } });
          } else failed(p.error ?? "render failed");
        } else if (note.method === "assets.ready") {
          const p = note.params as { id: string; kind: string; ok: boolean; error?: string };
          if (p.ok) viewer.current?.assetReady(p.id, p.kind);
          else if (!assetFailShown.current) {
            assetFailShown.current = true; // once: offline, every material would say so
            toast({ text: t("assets.failed", { error: p.error ?? "" }), tone: "info" });
          }
        } else if (note.method === "app.show") {
          setView("3d");
          if (!viewer.current?.focus(String(note.params.id))) toast({ text: t("show.missing"), tone: "info" });
        } else if (note.method === "app.say") {
          setSaid(String(note.params.text));
          clearTimeout(saidTimer.current);
          saidTimer.current = setTimeout(() => setSaid(null), 12000);
        } else if (note.method === "app.ask") {
          setAsk(note.params as unknown as AskSpec);
        } else if (note.method === "app.askDone") {
          setAsk((a) => (a && a.id === note.params.id ? null : a));
        } else if (note.method === "model.invalid") {
          setInvalid(String(note.params.message));
        } else if (note.method === "build.failed" || note.method === "sidecar.exited") {
          failed(t("app.coreProblem", { message: String(note.params.message ?? note.params.code ?? "") }));
        }
      }),
    [show, refreshLog, thumbSoon], // eslint-disable-line react-hooks/exhaustive-deps
  );

  // ---------------------------------------------------------------- actions
  const guard = async (fn: () => Promise<void>) => {
    try {
      setStatus({ tone: "busy", text: t("status.working") });
      await fn();
    } catch (e) {
      failed(e);
    }
  };
  const undo = () => guard(async () => void (await api.rpc("history.undo", {})));
  const redo = () => guard(async () => void (await api.rpc("history.redo", {})));

  const go = (v: View) => {
    if (v !== "3d") {
      viewer.current?.stopWalk();
      setMarking(false);
    }
    setView(v);
  };
  const togglePanel = () => {
    const next = { ...panels, sideOpen: !panels.sideOpen };
    setPanels(next);
    setApp({ panels: next });
  };

  const sendToAgent = async (text: string) => {
    const name = await dock.current?.insert(text);
    if (name) toast({ text: t("sent.to", { name }), tone: "ok" });
  };
  const addFiles = async () => {
    const paths = await api.addSourcesDialog();
    if (!paths?.length) return;
    try {
      toast({ text: await addSources(paths), tone: "ok" });
      go("sources");
    } catch (e) {
      failed(e);
    }
  };
  const chips = suggestions({ next, sel, selRef: selectionRef(sel), view, drawing, source });
  const sendSelection = () => {
    const ref = selectionRef(sel);
    if (ref) void sendToAgent(`[Selected: ${ref}]`);
  };
  const sendMarkup = async (png: string, marks: MarkPick[]) => {
    const r = await api.rpc("markup.save", { png_base64: png, marks });
    const els = r.elements.slice(0, 4).map((e) => `${e.kind.replace("_", " ")} ${e.id}`);
    const more = r.elements.length > 4 ? ` +${r.elements.length - 4} more` : "";
    await sendToAgent(`[Markup ${r.number}: marks on ${els.length ? els.join(", ") + more : "no element"}; get_markup(${r.number}) shows it]`);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        void (e.shiftKey ? redo() : undo());
      } else if (mod && e.key.toLowerCase() === "y") {
        e.preventDefault();
        void redo();
      } else if (mod && e.key === "Enter") {
        e.preventDefault();
        sendSelection();
      } else if ((e.key === "m" || e.key === "M") && !e.ctrlKey && !e.metaKey && !e.altKey && view === "3d" && !marking && mode.mode === "orbit") {
        if (measure === false) startMeasuring();
        else stopMeasuring();
      } else if (e.key === "Escape" && measure !== false) {
        if (measure) viewer.current?.clearMeasure();
        else stopMeasuring();
      } else if (e.key === "Escape" && mode.mode === "orbit" && !marking) viewer.current?.clearSelection();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  useEffect(() =>
    api.onMenu((cmd) => {
      if (cmd === "home") props.onHome();
      else if (cmd === "undo") void undo();
      else if (cmd === "redo") void redo();
      else if (cmd === "view:3d") go("3d");
      else if (cmd === "view:drawings") go("drawings");
      else if (cmd === "view:sources") go("sources");
      else if (cmd === "panel") togglePanel();
      else if (cmd === "details") setApp({ details: !app.details });
      else if (cmd === "help") setHelp(true);
      else if (cmd === "share") void share();
    }),
  );

  // a drop or an import added sources: show them
  useEffect(() => {
    const show = () => go("sources");
    addEventListener(SHOW_SOURCES, show);
    return () => removeEventListener(SHOW_SOURCES, show);
  });

  // ---------------------------------------------------------------- measuring and views
  const startMeasuring = () => {
    setPhoto(null);
    viewer.current?.stopPhoto();
    viewer.current?.setMeasuring(true);
    setMeasure(null);
  };
  const stopMeasuring = () => {
    viewer.current?.setMeasuring(false);
    setMeasure(false);
  };
  const metres = (v: number) => `${v.toFixed(2)} m`;
  const sendMeasure = (m: Measurement) => {
    const at = (i: number) => {
      const o = m.on[i];
      const p = m.points[i]!.map((v) => v.toFixed(2)).join(", ");
      return `(${p})${o?.id ? ` on ${o.kind} ${o.id}` : ""}`;
    };
    void sendToAgent(`[Measured ${metres(m.distance ?? 0)} (across ${metres(m.horizontal ?? 0)}, up ${metres(m.vertical ?? 0)}) from ${at(0)} to ${at(1)}, model coordinates in m]`);
  };
  const VIEWS: ViewName[] = ["top", "front", "back", "left", "right"];

  // ---------------------------------------------------------------- earlier versions
  const lookAt = (e: HistoryLog["entries"][number], i: number) =>
    guard(async () => {
      if (i === 0) return backToNow();
      const r = await api.rpc("history.show", { sha: e.sha });
      setView("3d");
      viewer.current?.stopWalk();
      viewer.current?.clearSelection();
      setSel(null);
      await viewer.current?.load(r.model, await api.readFile(r.glb));
      setPast(e);
      saved();
    });
  const backToNow = async () => {
    setPast(null);
    await show(project.glb, house);
    saved();
  };
  const restorePast = () =>
    guard(async () => {
      if (!past) return;
      const r = await api.rpc("history.restore", { sha: past.sha });
      setPast(null);
      toast({ text: r.text, tone: "ok" });
      saved();
    });

  const exported = (path: string | null | undefined) => {
    if (path) toast({ text: t("drawings.exported", { path }), tone: "ok", action: { label: t("share.reveal"), run: () => void api.library.reveal(path) } });
  };
  const exportItems = [
    { heading: t("export.3d") },
    { label: t("export.glb"), onSelect: () => void guard(async () => { exported(await api.library.exportModel("glb")); saved(); }), testid: "export-glb" },
    { label: t("export.picture"), onSelect: () => { setView("3d"); void savePicture(); } },
    { heading: t("export.drawings") },
    { label: t("drawings.export.all"), onSelect: () => void guard(async () => {
      const ids = (await api.rpc("drawings.list", {})).drawings.map((d) => d.id);
      const paths = ids.length ? await api.library.exportDrawings(ids, "pdf") : null;
      exported(paths?.[0]);
      saved();
    }) },
    { heading: t("export.whole") },
    { label: t("export.zip"), onSelect: () => void share(), testid: "export-zip" },
    { label: t("export.json"), onSelect: () => void guard(async () => { exported(await api.library.exportModel("json")); saved(); }) },
  ];

  const share = async () => {
    const close = toast({ text: t("share.working"), tone: "info", ms: 600000 });
    try {
      const path = await api.library.share();
      close();
      if (path) toast({ text: t("share.done", { path }), tone: "ok", action: { label: t("share.reveal"), run: () => void api.library.reveal(path) } });
    } catch (e) {
      close();
      failed(clean(e));
    }
  };

  // ---------------------------------------------------------------- live editing from the inspector
  const inflight = useRef(false);
  type Built = { glb: string; model: Model; ms: number };
  const queued = useRef<(() => Promise<Built>) | null>(null);
  const previewWith = useCallback(
    async (build: () => Promise<Built>) => {
      queued.current = build;
      if (inflight.current) return; // latest value wins; one build at a time
      inflight.current = true;
      try {
        while (queued.current) {
          const q = queued.current;
          queued.current = null;
          const r = await q();
          await show(r.glb, r.model, false, false);
          setStatus({ tone: "busy", text: t("status.working"), detail: t("status.preview", { ms: r.ms }) });
        }
      } catch (e) {
        failed(e);
      } finally {
        inflight.current = false;
      }
    },
    [show], // eslint-disable-line react-hooks/exhaustive-deps
  );
  const preview = useCallback(
    (id: string, fields: Record<string, unknown>) => previewWith(() => api.rpc("model.preview", { element_id: id, fields })),
    [previewWith],
  );
  const previewParam = useCallback(
    (id: string, value: number) => previewWith(() => api.rpc("model.preview_param", { parameter_id: id, value })),
    [previewWith],
  );
  /** A change made in the app: announced with Undo once it is saved. */
  const changed = async () => {
    const l = await api.rpc("history.log", { limit: 40 });
    setLog(l);
    const top = l.entries[0];
    if (top) toast({ text: top.message, tone: "ok", action: { label: t("undo.action"), run: () => void undo() } });
  };
  const commit = (id: string, fields: Record<string, unknown>) =>
    guard(async () => {
      queued.current = null;
      // one group per element and field: a slider stepped on a slow machine still makes one entry
      const group = `inspector:${id}:${Object.keys(fields).sort().join(",")}`;
      const r = await api.rpc("edit.run", { tool: "update_element", args: { element_id: id, fields }, group });
      if (r.is_error && !/nothing changed/.test(r.text)) throw new Error(r.text);
      if (r.is_error) saved();
      else await changed();
    });
  const commitParam = (id: string, value: number) =>
    guard(async () => {
      queued.current = null;
      const r = await api.rpc("edit.run", { tool: "set_parameter", args: { parameter_id: id, value }, group: `param:${id}` });
      if (r.is_error && !/nothing changed/.test(r.text)) throw new Error(r.text);
      if (r.is_error) saved();
      else await changed();
    });
  const runEdits = (calls: { tool: string; args: Record<string, unknown> }[]) =>
    guard(async () => {
      let any = false;
      for (const c of calls) {
        const r = await api.rpc("edit.run", c);
        if (r.is_error && !/nothing changed/.test(r.text)) throw new Error(r.text);
        any ||= !r.is_error;
      }
      if (any) await changed();
      else saved();
      if (calls.some((c) => c.tool === "remove_element")) {
        setSel(null);
        void api.rpc("select.clear", {}).catch(() => {});
      }
    });

  // ---------------------------------------------------------------- render
  const levels = (house.levels ?? []).filter((l) => (l.rooms ?? []).length || (l.walls ?? []).length);
  const themeItems = (["system", "light", "dark"] as const).map((th) => ({
    label: t(`bar.theme.${th}`), icon: { system: Monitor, light: Sun, dark: Moon }[th], checked: app.theme === th, onSelect: () => setApp({ theme: th }),
  }));
  // The view tools drop their labels (icons and tooltips stay) when they would not fit: a narrow
  // window, many levels, or a language with long words.
  const toolsRef = useRef<HTMLDivElement>(null);
  const [compact, setCompact] = useState(false);
  const fullWidth = useRef(0);
  useLayoutEffect(() => {
    const el = toolsRef.current;
    const room = el?.parentElement;
    if (!el || !room) return;
    const check = () => {
      if (!el.classList.contains("compact")) {
        if (el.scrollWidth > el.clientWidth + 1) {
          fullWidth.current = el.scrollWidth;
          setCompact(true);
        }
      } else if (room.clientWidth - 24 >= fullWidth.current) setCompact(false);
    };
    check();
    const ro = new ResizeObserver(check);
    ro.observe(room);
    ro.observe(el); // its content changes too (levels, the bake button's progress)
    return () => ro.disconnect();
  }, [view, marking]);
  const hint: StringKey = mode.mode === "walk" ? (mode.locked ? "hint.walk" : "hint.walkPaused") : "hint.orbit";

  return (
    <div className="house" data-testid="house" data-view={view}>
      <header className="titlebar">
        <IconButton icon={HouseIcon} label={t("bar.home")} onClick={props.onHome} testid="go-home" />
        <strong className="title" data-testid="house-name">{house.name || project.name}</strong>
        <Segmented label={t("bar.view")} value={view} onChange={go}
          options={[
            { value: "3d", label: t("bar.3d"), icon: Box, tip: t("bar.3d.tip"), keys: `${MOD}+1`, testid: "view-3d" },
            { value: "drawings", label: t("bar.drawings"), icon: DraftingCompass, tip: t("bar.drawings.tip"), keys: `${MOD}+2`, testid: "view-drawings" },
            { value: "sources", label: t("bar.sources"), icon: Images, tip: t("bar.sources.tip"), keys: `${MOD}+3`, testid: "view-sources" },
          ]} />
        <span className="spacer" />
        <span className={`status ${status.tone}`} data-testid="status" data-tone={status.tone} title={status.detail}>
          {status.tone === "ok" && <Check aria-hidden />}
          <span className="status-text">{app.details && status.detail ? status.detail : status.text}</span>
        </span>
        <Menu trigger={<Button variant="ghost" icon={Upload} testid="export">{t("export.menu")}</Button>} items={exportItems} />
        <IconButton icon={Undo2} label={t("bar.undo")} keys={`${MOD}+Z`} onClick={() => void undo()} disabled={!log?.can_undo} testid="undo" />
        <IconButton icon={Redo2} label={t("bar.redo")} keys={`${MOD}+Shift+Z`} onClick={() => void redo()} disabled={!log?.can_redo} testid="redo" />
        <IconButton icon={PanelRight} label={t("bar.panel")} keys={`${MOD}+\\`} selected={panels.sideOpen} onClick={togglePanel} testid="toggle-panel" />
        <Menu trigger={<IconButton icon={Settings} label={t("bar.settings")} testid="settings" />}
          items={[
            { heading: t("bar.theme") },
            ...themeItems,
            "sep",
            ...languageItems(app.language, (language) => setApp({ language })),
            "sep",
            { label: t("bar.details"), checked: app.details, onSelect: () => setApp({ details: !app.details }), testid: "toggle-details" },
            { label: t("help.title"), icon: Keyboard, onSelect: () => setHelp(true), testid: "open-help" },
          ]} />
      </header>

      <div className="workspace">
        <div className="stage">
          <div className="view-area">
            <div className="viewport" ref={host}>
              {noGl && (
                <div className="viewport-error" role="alert">
                  <b>{t("viewer.nogl.title")}</b>
                  <p>{t("viewer.nogl.text")}</p>
                  <code>{noGl}</code>
                </div>
              )}
            </div>
            {credits.length > 0 && view === "3d" && (
              <div className="credit" data-testid="credit">{t("assets.credit", { sources: credits.join(" · ") })}</div>
            )}
            {mode.mode === "walk" && <div className="crosshair" />}
            {view === "3d" && !marking && (
              <>
                {photo === null ? <div className="hint">{t(hint)}</div> : (
                  <div className="hint photo-bar" data-testid="photo-bar" data-samples={photo}>
                    <span>{photo < 1 ? t("photo.preparing") : t("photo.samples", { n: photo })}</span>
                    <Button size="small" icon={Download} onClick={() => void savePicture()} testid="photo-save">{t("photo.save")}</Button>
                    {blenderOk && (
                      <Button size="small" onClick={finalRender} disabled={rendering !== null} tip={t("render.tip")} testid="final-render">
                        {rendering === null ? t("render.final") : t("render.progress", { pct: rendering })}
                      </Button>
                    )}
                  </div>
                )}
                <div className={`view-tools${compact ? " compact" : ""}`} data-testid="view-tools" ref={toolsRef}>
                  <Button variant="ghost" icon={Rotate3d} selected={mode.mode === "orbit"} tip={t("tools.overview.tip")} aria-label={t("tools.overview")} testid="tool-overview"
                    onClick={() => { viewer.current?.stopWalk(); viewer.current?.frameAll(); }}><span className="lbl">{t("tools.overview")}</span></Button>
                  <Button variant="ghost" icon={Footprints} selected={mode.mode === "walk"} tip={t("tools.walk.tip")} aria-label={t("tools.walk")} testid="tool-walk"
                    onClick={() => { viewer.current?.stopPhoto(); setPhoto(null); setCut(""); setRoof(true); viewer.current?.startWalk(); }}><span className="lbl">{t("tools.walk")}</span></Button>
                  {blenderOk && (
                    <Button variant="ghost" icon={SunMedium} selected={baked} disabled={rendering !== null} testid="tool-bake"
                      tip={t(baked ? "bake.tip.done" : "bake.tip")} onClick={bakeLight}>
                      <span className="lbl">{rendering !== null && photo === null ? t("render.progress", { pct: rendering }) : t("tools.bake")}</span>
                    </Button>
                  )}
                  <Button variant="ghost" icon={Aperture} selected={photo !== null} tip={t("tools.photo.tip")} aria-label={t("tools.photo")} testid="tool-photo" onClick={togglePhoto}><span className="lbl">{t("tools.photo")}</span></Button>
                  <span className="sep" />
                  {levels.length > 0 && (
                    <div className="seg flat" role="group" aria-label={t("tools.levels")}>
                      <button type="button" aria-pressed={cut === ""} title={t("tools.allLevels.tip")} data-testid="level-all"
                        onClick={() => { setCut(""); viewer.current?.setCut(""); }}>{t("tools.allLevels")}</button>
                      {levels.map((l) => (
                        <button type="button" key={l.id} aria-pressed={cut === l.id} title={t("tools.level.tip", { name: l.name || l.id })} data-testid="level" data-level={l.id}
                          onClick={() => { setCut(l.id); setRoof(false); viewer.current?.setCut(l.id); }}>{l.name || l.id}</button>
                      ))}
                    </div>
                  )}
                  <Button variant="ghost" selected={roof} tip={t("tools.roof.tip")} testid="tool-roof"
                    onClick={() => { setRoof(!roof); viewer.current?.setRoof(!roof); }}>{t("tools.roof")}</Button>
                  <Button variant="ghost" selected={furniture} tip={t("tools.furniture.tip")} testid="tool-furniture"
                    onClick={() => { setFurniture(!furniture); viewer.current?.setFurniture(!furniture); }}>{t("tools.furniture")}</Button>
                  <span className="sep" />
                  <Menu align="start" trigger={<Button variant="ghost" icon={Eye} tip={t("tools.views.tip")} aria-label={t("tools.views")} testid="tool-views"><span className="lbl">{t("tools.views")}</span></Button>}
                    items={VIEWS.map((v) => ({ label: t(`views.${v}`), onSelect: () => viewer.current?.viewFrom(v), testid: `view-${v}` }))} />
                  <Button variant="ghost" icon={Ruler} selected={measure !== false} tip={t("tools.measure.tip")} aria-label={t("tools.measure")} testid="tool-measure"
                    onClick={() => (measure === false ? startMeasuring() : stopMeasuring())}><span className="lbl">{t("tools.measure")}</span></Button>
                  <Button variant="ghost" icon={PenLine} tip={t("tools.markup.tip")} aria-label={t("tools.markup")} testid="tool-markup"
                    onClick={() => { viewer.current?.stopWalk(); setMarking(true); }}><span className="lbl">{t("tools.markup")}</span></Button>
                </div>
              </>
            )}
            {marking && viewer.current && <Markup viewer={viewer.current} onSend={sendMarkup} onClose={() => setMarking(false)} />}
            {ask && (
              <AskCard key={ask.id} ask={ask}
                onAnswer={(answers) => { void api.rpc("ask.answer", { ask_id: ask.id, answers }).catch(failed); setAsk(null); toast({ text: t("ask.sent"), tone: "ok" }); }}
                onDismiss={() => { void api.rpc("ask.answer", { ask_id: ask.id, answers: [], dismissed: true }).catch(failed); setAsk(null); }} />
            )}
            {said && <div className="said" data-testid="said" onClick={() => setSaid(null)} title={t("said.tip")}>{said}</div>}
            {view === "sources" && (
              <Sources house={house} bump={sourcesBump} onSend={(text) => void sendToAgent(text)}
                onStatus={(text, tone) => (tone === "err" ? failed(text) : tone === "busy" ? setStatus({ tone, text }) : (saved(text), toast({ text, tone: "ok" })))}
                onCurrent={setSource}
                onViewFrom={(ph) => { if (ph.camera) { setView("3d"); viewer.current?.viewFromPhoto(ph.camera); } }} />
            )}
            {view === "drawings" && (
              <Drawings bump={sourcesBump} selected={sel?.id ?? null} onCurrent={setDrawing} onPick={(id) => { if (!viewer.current?.focus(id)) failed(t("drawings.notIn3d")); }}
                onStatus={(text, tone) => (tone === "err" ? failed(text) : tone === "busy" ? setStatus({ tone, text }) : (saved(text), toast({ text, tone: "ok" })))} />
            )}
            {view === "3d" && measure !== false && (
              <div className="measure" data-testid="measure">
                <div className="measure-head">
                  <Ruler size={16} aria-hidden /> <b>{t("tools.measure")}</b>
                  <IconButton icon={X} label={t("close")} onClick={stopMeasuring} />
                </div>
                {measure?.distance !== undefined ? (
                  <>
                    <div className="measure-big" data-testid="measure-distance">{metres(measure.distance)}</div>
                    <div className="muted">{t("measure.parts", { across: metres(measure.horizontal ?? 0), up: metres(measure.vertical ?? 0) })}</div>
                    <div className="measure-actions">
                      <Button size="small" onClick={() => viewer.current?.clearMeasure()}>{t("measure.again")}</Button>
                      <Button size="small" variant="primary" onClick={() => sendMeasure(measure)}>{t("panel.send")}</Button>
                    </div>
                  </>
                ) : (
                  <p className="muted">{t(measure ? "measure.second" : "measure.first")}</p>
                )}
              </div>
            )}
            {past && (
              <div className="past" role="status" data-testid="past">
                <HistoryIcon size={18} aria-hidden />
                <div>
                  <b>{t("past.title")}</b> <span className="tag">{t("past.viewOnly")}</span>
                  <div>{past.message} · {ago(past.time)}</div>
                  <small>{t("past.text")}</small>
                </div>
                <Button onClick={() => void guard(backToNow)} testid="past-now">{t("past.now")}</Button>
                <Button variant="primary" onClick={() => void restorePast()} testid="past-restore">{t("past.restore")}</Button>
              </div>
            )}
            {invalid && (
              <div className="banner err" data-testid="invalid">
                {t("invalid.title")}{app.details && <><br /><small>{invalid}</small></>}
                <div className="banner-actions">
                  <Button size="small" onClick={() => void sendToAgent(t("invalid.ask", { problem: invalid }))} testid="invalid-ask">{t("invalid.fix")}</Button>
                </div>
              </div>
            )}
          </div>
          <AgentDock project={project.root} control={dock} height={panels.dock} chips={chips} autoAsk={autoAsk}
            onHeight={(dockH) => setPanels((p) => ({ ...p, dock: dockH }))} onHeightDone={(dockH) => setApp({ panels: { ...panels, dock: dockH } })} />
        </div>

        {panels.sideOpen && (
          <>
            <Splitter axis="v" value={panels.side} min={260} max={520} onChange={(side) => setPanels((p) => ({ ...p, side }))} onDone={(side) => setApp({ panels: { ...panels, side } })} />
            <aside className="side" style={{ width: panels.side }} data-testid="side-panel">
              <section>
                <h2>{t("panel.selection")}</h2>
                {sel ? (
                  <Inspector house={house} sel={sel} onPreview={preview} onCommit={commit} onSend={sendSelection} onEdit={runEdits} />
                ) : (
                  <p className="muted" data-testid="nothing-selected"><b>{t("panel.nothing")}.</b> {t("panel.nothing.text")}</p>
                )}
              </section>
              <section className="grow">
                <div className="side-tabs">
                  <Segmented label={t("panel.selection")} value={sideTab} onChange={setSideTab}
                    options={[
                      { value: "next", label: t("panel.next"), testid: "tab-next" },
                      { value: "rooms", label: t("panel.rooms"), testid: "tab-rooms" },
                      { value: "adjust", label: t("panel.adjust"), testid: "tab-adjust" },
                      { value: "history", label: t("panel.history"), testid: "tab-history" },
                    ]} />
                </div>
                {sideTab === "next" && next && <NextStepsList next={next} onAsk={(text) => void sendToAgent(text)} onAdd={() => void addFiles()} />}
                {sideTab === "rooms" && (
                  <RoomList house={house} selected={sel?.id ?? null} onPick={(id) => { go("3d"); if (!viewer.current?.focus(id)) failed(t("drawings.notIn3d")); }} />
                )}
                {sideTab === "adjust" && <ParamList house={house} onPreview={previewParam} onCommit={commitParam} onAsk={(text) => void sendToAgent(text)} />}
                {sideTab === "history" && (
                  <>
                    {log && log.entries.length <= 1 && <p className="muted">{t("panel.history.empty")}</p>}
                    <ol className="history" data-testid="history">
                      {log?.entries.map((e, i) => (
                        <li key={e.sha} data-detail={e.detail} aria-current={(past ? past.sha === e.sha : i === 0) || undefined}>
                          <button type="button" title={`${new Date(e.time * 1000).toLocaleString()} · ${t(i === 0 ? "past.nowTip" : "past.lookTip")}`}
                            onClick={() => void lookAt(e, i)}>
                            <span>{e.message}</span>
                            <small>{i === 0 ? t("past.current") : ago(e.time)}</small>
                          </button>
                          {app.details && e.detail && <code>{e.detail}</code>}
                        </li>
                      ))}
                    </ol>
                  </>
                )}
              </section>
            </aside>
          </>
        )}
      </div>

      <Dialog open={help} onClose={() => setHelp(false)} title={t("help.title")} wide testid="help"
        actions={<Button variant="primary" onClick={() => setHelp(false)}>{t("close")}</Button>}>
        <div className="how">
          {(["build", "look", "change", "history", "share"] as const).map((k) => (
            <section key={k}><h3>{t(`how.${k}`)}</h3><p>{t(`how.${k}.text`)}</p></section>
          ))}
        </div>
        <h3 className="how-keys">{t("bar.shortcuts")}</h3>
        <dl className="shortcuts">
          {(["select", "walkTo", "move", "measure", "release", "undo", "send", "views", "panel", "home"] as const).map((k) => (
            <div key={k}><dt>{t(`help.${k}`)}</dt><dd>{t(`help.${k}.keys`, { mod: MOD })}</dd></div>
          ))}
        </dl>
      </Dialog>
    </div>
  );
}
