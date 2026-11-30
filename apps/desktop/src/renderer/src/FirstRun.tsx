// First run, on Home while there is no house yet: three steps from plans on the desktop to an
// assistant building the model. 1 the plans and photos, 2 the assistant, 3 "Build my house".
import { Bot, Check, ExternalLink, FileImage, ImagePlus, Sparkles, Wand2, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { AgentInfo, ProjectInfo } from "../../shared/ipc";
import { useApp } from "./App";
import { addSources, setFirstRunDrop } from "./Drop";
import { pending } from "./Guide";
import { t } from "./strings";
import { Button, toast } from "./ui";
import { clean } from "./util";

const api = window.torins;

/** Where to get each agent the app can start. */
const GET: Record<string, string> = {
  claude: "https://claude.com/claude-code",
  opencode: "https://opencode.ai",
  codex: "https://github.com/openai/codex",
  gemini: "https://github.com/google-gemini/gemini-cli",
};

const base = (p: string) => p.split(/[\\/]/).pop() ?? p;
const stem = (p: string) => base(p).replace(/\.[^.]+$/, "");

export function FirstRun(props: { onOpened: (p: ProjectInfo) => void; onSample: () => void; onEmpty: () => void }) {
  const { app, setApp } = useApp();
  const [files, setFiles] = useState<string[]>([]);
  const [agents, setAgents] = useState<AgentInfo[] | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void api.rpc("agents.list", {}).then(setAgents, () => setAgents([]));
  }, []);
  // files dropped on the window come here while this is shown
  useEffect(() => {
    setFirstRunDrop((paths) => setFiles((f) => [...f, ...paths.filter((p) => !f.includes(p))]));
    return () => setFirstRunDrop(null);
  }, []);
  useEffect(() => {
    if (files[0] && !name) setName(stem(files[0]));
  }, [files]); // eslint-disable-line react-hooks/exhaustive-deps

  const ready = (agents ?? []).filter((a) => a.ready);
  const chosen = ready.find((a) => a.id === app.default_agent) ?? ready[0];
  const pick = async () => {
    const paths = await api.addSourcesDialog();
    if (paths?.length) setFiles((f) => [...f, ...paths.filter((p) => !f.includes(p))]);
  };

  const build = async () => {
    if (busy || !files.length) return;
    setBusy(true);
    try {
      const p = await api.library.create(name.trim() || stem(files[0]!));
      await addSources(files);
      if (chosen) {
        if (app.default_agent !== chosen.id) setApp({ default_agent: chosen.id });
        pending.ask = t("ask.build");
      }
      props.onOpened(p);
    } catch (e) {
      toast({ text: clean(e), tone: "err" });
      setBusy(false);
    }
  };

  const step1 = files.length > 0;
  const step2 = !!chosen;
  return (
    <div className="first-run" data-testid="first-run">
      <h1>{t("first.title")}</h1>
      <p className="muted lead">{t("first.lead")}</p>
      <ol className="first-steps">
        <li className={step1 ? "done" : "current"} data-testid="first-files">
          <span className="num">{step1 ? <Check aria-hidden /> : 1}</span>
          <div>
            <h2>{t("first.files")}</h2>
            <p className="muted">{t("first.files.text")}</p>
            {files.length > 0 && (
              <ul className="first-files">
                {files.map((f) => (
                  <li key={f} title={f}>
                    <FileImage aria-hidden />
                    <span>{base(f)}</span>
                    <button type="button" aria-label={t("first.files.remove")} onClick={() => setFiles((x) => x.filter((y) => y !== f))}><X aria-hidden /></button>
                  </li>
                ))}
              </ul>
            )}
            <Button icon={ImagePlus} onClick={() => void pick()} testid="first-pick">{files.length ? t("first.files.more") : t("first.files.choose")}</Button>
          </div>
        </li>
        <li className={step2 ? "done" : step1 ? "current" : ""} data-testid="first-agent">
          <span className="num">{step2 ? <Check aria-hidden /> : 2}</span>
          <div>
            <h2>{t("first.agent")}</h2>
            <p className="muted">{t("first.agent.text")}</p>
            {agents && (
              <div className="first-agents">
                {agents.map((a) => (
                  <label key={a.id} className={`first-agent ${a.ready ? "" : "missing"}`} data-testid="first-agent-option" data-agent={a.id}>
                    <input type="radio" name="agent" disabled={!a.ready} checked={chosen?.id === a.id} onChange={() => setApp({ default_agent: a.id })} />
                    <Bot aria-hidden />
                    <span className="agent-name">{a.name}</span>
                    {a.ready ? (
                      <small className="muted">{a.note ? t("dock.untested") : t("first.agent.ready")}</small>
                    ) : (
                      GET[a.id] && <a href={GET[a.id]} target="_blank" rel="noreferrer">{t("first.agent.get")} <ExternalLink aria-hidden /></a>
                    )}
                  </label>
                ))}
              </div>
            )}
            {agents && !ready.length && <p className="warn-text">{t("first.agent.none")}</p>}
          </div>
        </li>
        <li className={step1 ? "current" : ""}>
          <span className="num">3</span>
          <div>
            <h2>{t("first.build")}</h2>
            <p className="muted">{chosen ? t("first.build.text", { name: chosen.name }) : t("first.build.noAgent")}</p>
            <label className="field inline">
              <span>{t("first.name")}</span>
              <input className="input" value={name} placeholder={t("first.name.placeholder")} onChange={(e) => setName(e.target.value)} data-testid="first-name" />
            </label>
            <Button variant="primary" size="large" icon={Wand2} disabled={!step1 || busy} onClick={() => void build()} testid="first-build">
              {chosen ? t("first.build.go") : t("first.build.open")}
            </Button>
          </div>
        </li>
      </ol>
      <p className="first-other muted">
        {t("first.other")}{" "}
        <Button variant="ghost" size="small" icon={Sparkles} onClick={props.onSample} testid="sample-house">{t("home.sample")}</Button>
        <Button variant="ghost" size="small" onClick={props.onEmpty}>{t("first.empty")}</Button>
      </p>
    </div>
  );
}
