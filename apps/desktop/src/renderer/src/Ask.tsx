// Questions from the assistant (ask_user) with answers to click: the recommended answer is chosen
// already, so one click on Send accepts the assistant's picks. "Something else" takes free text.
import { MessageCircleQuestion, X } from "lucide-react";
import { useState } from "react";
import { t } from "./strings";
import { Button, IconButton, cx } from "./ui";

export interface AskSpec {
  id: string;
  questions: { question: string; options: string[]; notes?: string[]; recommended: number | null }[];
}

export function AskCard(props: { ask: AskSpec; onAnswer: (answers: (string | null)[]) => void; onDismiss: () => void }) {
  const { questions } = props.ask;
  const [pick, setPick] = useState<(number | "other" | null)[]>(() => questions.map((q) => q.recommended));
  const [other, setOther] = useState<string[]>(() => questions.map(() => ""));
  const set = (i: number, v: number | "other") => setPick((p) => p.map((x, j) => (j === i ? v : x)));
  const answers = () => pick.map((p, i) => (p === "other" ? other[i]!.trim() || null : p === null ? null : questions[i]!.options[p]!));
  return (
    <div className="ask" role="dialog" aria-label={t("ask.title")} data-testid="ask">
      <div className="ask-head">
        <MessageCircleQuestion size={18} aria-hidden />
        <b>{t("ask.title")}</b>
        <IconButton icon={X} label={t("ask.skip")} onClick={props.onDismiss} testid="ask-dismiss" />
      </div>
      {questions.map((q, i) => (
        <fieldset key={i} className="ask-q">
          <legend>{q.question}</legend>
          <div className="ask-options">
            {q.options.map((o, k) => (
              <button type="button" key={k} className={cx("ask-option", pick[i] === k && "on")} aria-pressed={pick[i] === k} title={q.notes?.[k] || undefined}
                data-testid={`ask-${i}-${k}`} onClick={() => set(i, k)}>
                {o}{q.recommended === k && <small>{t("ask.recommended")}</small>}
              </button>
            ))}
            <button type="button" className={cx("ask-option", pick[i] === "other" && "on")} aria-pressed={pick[i] === "other"}
              data-testid={`ask-${i}-other`} onClick={() => set(i, "other")}>{t("ask.other")}</button>
          </div>
          {pick[i] === "other" && (
            <input className="input" autoFocus value={other[i]} placeholder={t("ask.otherHint")} data-testid={`ask-${i}-text`}
              onChange={(e) => setOther((o) => o.map((x, j) => (j === i ? e.target.value : x)))}
              onKeyDown={(e) => { if (e.key === "Enter") props.onAnswer(answers()); }} />
          )}
        </fieldset>
      ))}
      <div className="ask-actions">
        <Button variant="ghost" onClick={props.onDismiss}>{t("ask.skip")}</Button>
        <Button variant="primary" onClick={() => props.onAnswer(answers())} testid="ask-send">{t("ask.send")}</Button>
      </div>
    </div>
  );
}
