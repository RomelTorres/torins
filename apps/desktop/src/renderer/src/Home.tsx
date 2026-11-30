// Home: every house as a card. Create, open, rename, duplicate, remove.
import { Copy, Ellipsis, FilePlus2, FolderOpen, FolderPlus, House as HouseIcon, Monitor, Moon, Pencil, Plus, Search, Settings, Sparkles, Sun, Trash2, TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { HouseCard, ProjectInfo } from "../../shared/ipc";
import { useApp } from "./App";
import { ago, t } from "./strings";
import { Button, Confirm, EmptyState, IconButton, Menu, Prompt, toast } from "./ui";
import { clean } from "./util";

const api = window.torins;

function meta(c: HouseCard): string {
  const bits: string[] = [];
  if (c.levels) bits.push(c.levels === 1 ? t("home.card.level") : t("home.card.levels", { n: c.levels }));
  if (c.area_m2) bits.push(`${Math.round(c.area_m2)} m²`);
  if (!c.levels && (c.pages || c.photos)) bits.push(t("home.card.sources", { n: (c.pages ?? 0) + (c.photos ?? 0) }));
  if (!bits.length) bits.push(t("home.card.empty"));
  if (c.modified) bits.push(t("home.card.changed", { ago: ago(c.modified) }));
  return bits.join(" · ");
}

export function Home(props: { onOpened: (p: ProjectInfo) => void }) {
  const { app, setApp } = useApp();
  const [cards, setCards] = useState<HouseCard[] | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [naming, setNaming] = useState(false);
  const [renaming, setRenaming] = useState<HouseCard | null>(null);
  const [trashing, setTrashing] = useState<HouseCard | null>(null);

  const refresh = useCallback(() => api.library.list().then(setCards, (e) => { setCards([]); toast({ text: clean(e), tone: "err" }); }), []);
  useEffect(() => void refresh(), [refresh, app.library_dir]);

  /** Run something that ends in an open house. */
  const open = async (what: () => Promise<ProjectInfo | null>) => {
    if (busy) return;
    setBusy(true);
    try {
      const p = await what();
      if (p) props.onOpened(p);
    } catch (e) {
      toast({ text: clean(e), tone: "err" });
      void refresh();
    } finally {
      setBusy(false);
    }
  };
  const act = async (what: () => Promise<unknown>, done?: string) => {
    try {
      await what();
      if (done) toast({ text: done, tone: "ok" });
    } catch (e) {
      toast({ text: clean(e), tone: "err" });
    }
    void refresh();
  };

  useEffect(
    () =>
      api.onMenu((cmd) => {
        if (cmd === "new") setNaming(true);
        else if (cmd === "open") void open(() => api.library.addExisting());
      }),
    [], // eslint-disable-line react-hooks/exhaustive-deps
  );

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (cards ?? []).filter((c) => !q || c.name.toLowerCase().includes(q));
  }, [cards, query]);

  const themeItems = (["system", "light", "dark"] as const).map((th) => ({
    label: t(`bar.theme.${th}`), icon: { system: Monitor, light: Sun, dark: Moon }[th], checked: app.theme === th, onSelect: () => setApp({ theme: th }),
  }));

  return (
    <div className="home" data-testid="home">
      <header className="home-bar">
        <div className="brand"><div className="logo" aria-hidden /><strong>{t("app.name")}</strong></div>
        <div className="search home-search">
          <Search aria-hidden />
          <input className="input" placeholder={t("home.search")} value={query} onChange={(e) => setQuery(e.target.value)} aria-label={t("home.search")} />
        </div>
        <span className="spacer" />
        <Button variant="primary" icon={Plus} onClick={() => setNaming(true)} testid="new-house">{t("home.new")}</Button>
        <Menu trigger={<IconButton icon={Settings} label={t("bar.settings")} testid="home-menu" />}
          items={[
            { label: t("home.addExisting"), icon: FolderOpen, onSelect: () => void open(() => api.library.addExisting()), testid: "add-existing" },
            { label: t("home.importModel"), icon: FilePlus2, onSelect: () => void open(() => api.library.importModel()) },
            { label: t("home.sample"), icon: Sparkles, onSelect: () => void open(() => api.library.create("Sample house", { sample: true })) },
            "sep",
            { label: t("home.folder"), icon: FolderPlus, onSelect: () => void api.library.chooseFolder().then((s) => s && setApp({ library_dir: s.library_dir })) },
            "sep",
            { heading: t("bar.theme") },
            ...themeItems,
          ]} />
      </header>

      <main className="home-main">
        {cards === null ? null : !cards.length ? (
          <div className="home-hero">
            <EmptyState icon={HouseIcon} title={t("home.empty.title")} text={t("home.empty.text")} testid="home-empty">
              <Button variant="primary" size="large" icon={Plus} onClick={() => setNaming(true)}>{t("home.new")}</Button>
              <Button size="large" icon={Sparkles} disabled={busy} onClick={() => void open(() => api.library.create("Sample house", { sample: true }))} testid="sample-house">{t("home.sample")}</Button>
            </EmptyState>
          </div>
        ) : (
          <>
            <h1>{t("home.title")}</h1>
            <div className="cards">
              {shown.map((c) => (
                <article key={c.path} className={`card ${c.problem ? "broken" : ""}`} data-testid="house-card" data-name={c.name}>
                  <button className="card-open" disabled={!!c.problem || busy} onClick={() => void open(() => api.library.open(c.path))} aria-label={c.name}>
                    <div className="card-thumb">
                      {c.thumb ? <img src={c.thumb} alt="" draggable={false} /> : c.problem ? <TriangleAlert aria-hidden /> : <HouseIcon aria-hidden />}
                    </div>
                  </button>
                  <div className="card-text">
                    <div className="card-name" title={c.path}>{c.name}</div>
                    <div className="card-meta" data-testid={c.problem ? "card-problem" : undefined}>{c.problem ?? meta(c)}</div>
                  </div>
                  <Menu trigger={<IconButton className="card-more" icon={Ellipsis} label={t("home.card.more", { name: c.name })} testid="card-menu" />}
                    items={[
                      ...(c.problem ? [] : [
                        { label: t("home.rename"), icon: Pencil, onSelect: () => setRenaming(c), testid: "card-rename" },
                        { label: t("home.duplicate"), icon: Copy, onSelect: () => void act(() => api.library.duplicate(c.path), t("home.duplicated", { name: c.name })), testid: "card-duplicate" },
                      ]),
                      { label: t("home.reveal"), icon: FolderOpen, onSelect: () => void api.library.reveal(c.path) },
                      "sep",
                      { label: t("home.forget"), icon: X, onSelect: () => void act(() => api.library.forget(c.path)), disabled: c.path.startsWith(app.library_dir) && !c.problem },
                      { label: t("home.trash"), icon: Trash2, danger: true, onSelect: () => setTrashing(c), testid: "card-trash" },
                    ]} />
                </article>
              ))}
              {!query && (
                <button className="card card-new" onClick={() => setNaming(true)} data-testid="new-house-card">
                  <Plus aria-hidden />
                  <span>{t("home.new")}</span>
                </button>
              )}
            </div>
            {query && !shown.length && <p className="muted home-none">{t("home.noMatch", { query })}</p>}
          </>
        )}
      </main>
      <footer className="home-foot muted" title={app.library_dir}>{t("home.folderNow", { folder: app.library_dir })}</footer>

      <Prompt open={naming} title={t("home.new.title")} label={t("home.new.label")} initial="" ok={t("home.new.ok")} testid="new-house-dialog"
        onClose={() => setNaming(false)} onOk={async (name) => { setNaming(false); await open(() => api.library.create(name)); }} />
      <Prompt open={!!renaming} title={t("home.rename.title")} label={t("home.rename.label")} initial={renaming?.name} ok={t("home.rename.ok")}
        onClose={() => setRenaming(null)} onOk={async (name) => { const c = renaming!; setRenaming(null); await act(() => api.library.rename(c.path, name)); }} />
      <Confirm open={!!trashing} title={t("home.trash.title", { name: trashing?.name ?? "" })} text={t("home.trash.text")} ok={t("home.trash.ok")} danger
        onClose={() => setTrashing(null)} onOk={() => { const c = trashing!; void act(() => api.library.trash(c.path)); }} />
    </div>
  );
}
