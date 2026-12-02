// The shell: starts the core, then shows either Home (all houses) or one house.
import { createContext, Fragment, useCallback, useContext, useEffect, useState } from "react";
import type { AppState, ProjectInfo } from "../../shared/ipc";
import { DropZone } from "./Drop";
import { Home } from "./Home";
import { House } from "./House";
import { resolveLanguage, setLanguage, t } from "./strings";
import { TipProvider, Toasts, toast } from "./ui";
import { clean } from "./util";

const api = window.torins;

interface AppCtx {
  app: AppState;
  /** Change what the app remembers (theme, default assistant, panel sizes ...). */
  setApp(changes: Partial<AppState>): void;
}
const Ctx = createContext<AppCtx | null>(null);
export const useApp = (): AppCtx => useContext(Ctx)!;

export function App() {
  const [app, setAppState] = useState<AppState | null>(null);
  const [project, setProject] = useState<ProjectInfo | null>(null);
  const [boot, setBoot] = useState<{ ready: boolean; error?: string }>({ ready: false });

  const setApp = useCallback((changes: Partial<AppState>) => {
    setAppState((a) => (a ? { ...a, ...changes } : a)); // at once, so dragging a panel edge is smooth
    void api.app.set(changes).catch((e) => toast({ text: clean(e), tone: "err" }));
  }, []);

  useEffect(() => {
    const theme = app?.theme ?? "system";
    if (theme === "system") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
  }, [app?.theme]);

  useEffect(() => {
    void (async () => {
      try {
        setAppState(await api.app.get());
        await api.rpc("ping", {});
        const p = await api.initialProject();
        if (p) {
          try {
            setProject(await api.library.open(p));
          } catch (e) {
            toast({ text: clean(e), tone: "err" }); // the last house is gone or broken: show Home
          }
        }
        setBoot({ ready: true });
      } catch (e) {
        setBoot({ ready: false, error: clean(e) });
      }
    })();
  }, []);

  const home = useCallback(async () => {
    try {
      await api.library.close();
    } catch (e) {
      toast({ text: clean(e), tone: "err" });
    }
    setProject(null);
  }, []);

  // Set before anything renders; the screens are rebuilt (key) when the language changes.
  const lang = resolveLanguage(app?.language);
  setLanguage(lang);

  if (!app || !boot.ready) {
    return (
      <div className="boot" data-testid="boot">
        <div className="logo" aria-hidden />
        <h1>{t("app.name")}</h1>
        <p className={boot.error ? "err" : "muted"}>{boot.error ? t("app.coreProblem", { message: boot.error }) : t("app.starting")}</p>
      </div>
    );
  }
  return (
    <Ctx.Provider value={{ app, setApp }}>
      <TipProvider>
        <Fragment key={lang}>
          {project ? <House key={project.root} project={project} onHome={() => void home()} /> : <Home onOpened={setProject} />}
          <DropZone project={project} onOpen={setProject} onHome={home} />
        </Fragment>
        <Toasts />
      </TipProvider>
    </Ctx.Provider>
  );
}
