"use client";
// Ask about your Business (Stories 10.1 and 10.2, FR-35 to FR-37): one question, one answer.
// The backend writes every word and every number of the answer; this file only shows them.
// Three actions, and only one runs at a time:
// - Ask: a new question. Its answer is saved by the server.
// - Open: a tap on a Saved Answer shows it with its OLD numbers.
// - Ask again: the server counts an opened answer again, now, and saves that as a new one.
import { useEffect, useId, useRef, useState, type FormEvent, type Ref } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { formatMoment } from "@/lib/time";
import { useLoad } from "@/lib/useLoad";
import { SavedAnswers } from "./SavedAnswers";

type Answer = components["schemas"]["AnswerOut"];
type Language = Answer["language"];
type SavedList = components["schemas"]["SavedAnswersOut"];
type Saved = components["schemas"]["SavedAnswerOut"];

// The answer on screen, with the question it belongs to: the box may already hold the next question.
// saved: only for an opened answer. It has the time and the "Ask again" button.
type Shown = { question: string; answer: Answer; saved?: Saved };
const asShown = (saved: Saved): Shown => ({ question: saved.question, answer: saved.answer, saved });

// The same limit and message as the backend (assistant/schemas.py, assistant/service.py).
const MAX_QUESTION = 500;
const NO_ANSWER_NOW = "We can't answer questions right now. Please try again later.";
const GONE = "This answer is no longer saved.";

const EXAMPLES: { language: Language; text: string }[] = [
  { language: "en", text: "How many jobs did we finish this week?" },
  { language: "en", text: "What was the value of finished jobs last month?" },
  { language: "en", text: "Which Service had the most jobs last month?" },
  { language: "en", text: "Compare this month with last month" },
  { language: "hi", text: "इस हफ़्ते कितने काम पूरे हुए?" },
  { language: "hi", text: "पिछले महीने किस सर्विस के सबसे ज़्यादा काम हुए?" },
];

export function AskView() {
  const id = useId();
  const [question, setQuestion] = useState("");
  const list = useLoad<SavedList>(() => api.GET("/api/v1/assistant/saved-answers"), []);
  const [shown, setShown] = useState<Shown | null>(null);
  const [error, setError] = useState<string | null>(null); // about the question in the box
  const [problem, setProblem] = useState<string | null>(null); // about Open or Ask again
  const [busy, setBusy] = useState(false);
  // A ref, not only state: two very quick taps can both run before React re-renders, and each
  // question costs money. It also means that no late answer can replace a newer one.
  const working = useRef(false);
  const box = useRef<HTMLInputElement | null>(null);
  const card = useRef<HTMLElement | null>(null);

  // An opened answer is above the list, so a phone may not show it. The focus brings it on screen,
  // and a screen reader starts reading there.
  const openedAnswer = shown?.saved;
  useEffect(() => {
    if (openedAnswer) card.current?.focus();
  }, [openedAnswer]);

  /** Run one action, unless another one still runs. */
  async function run(action: () => Promise<void>, onNoNetwork: (message: string) => void) {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    setError(null);
    setProblem(null);
    try {
      await action();
    } catch {
      onNoNetwork(NO_ANSWER_NOW); // no network, or an answer that is not ours
    } finally {
      working.current = false;
      setBusy(false);
    }
  }

  function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async () => {
      setShown(null);
      const { data, error } = await api.POST("/api/v1/assistant/questions", { body: { question } });
      if (data) {
        setShown({ question, answer: data });
        if (data.answered) list.reload(); // a refusal is not saved
      } else setError(error.error.fields?.[0]?.message ?? error.error.message);
    }, setError);
  }

  function open(id: string) {
    void run(async () => {
      const { data, error, response } = await api.GET("/api/v1/assistant/saved-answers/{saved_answer_id}", {
        params: { path: { saved_answer_id: id } },
      });
      if (data) setShown(asShown(data));
      else if (response.status === 404) {
        setShown(null); // or the message would seem to be about another answer
        setProblem(GONE);
        list.reload();
      } else setProblem(error.error.message);
    }, setProblem);
  }

  function askAgain(id: string) {
    void run(async () => {
      const { data, error, response } = await api.POST(
        "/api/v1/assistant/saved-answers/{saved_answer_id}/ask-again",
        { params: { path: { saved_answer_id: id } } },
      );
      if (data) setShown(asShown(data));
      else setProblem(response.status === 404 ? GONE : error.error.message);
      if (data || response.status === 404) list.reload();
    }, setProblem);
  }

  // Fill the box only. Sending costs money, so the Owner taps Ask.
  function pick(text: string) {
    setQuestion(text);
    box.current?.focus();
  }

  const answer = shown?.answer;
  const nothingSaved = list.status === "ready" && list.data.answers.length === 0;
  // All examples on an empty page; after a refusal, the ones in its language.
  const examples = EXAMPLES.filter((example) =>
    answer === undefined ? nothingSaved : !answer.answered && example.language === answer.language,
  );
  return (
    <div className="flex w-full max-w-2xl flex-col gap-4">
      <form noValidate onSubmit={ask} className="flex flex-col gap-2">
        <Label htmlFor={`${id}-question`}>Your question</Label>
        <div className="flex gap-3">
          <Input
            id={`${id}-question`}
            ref={box}
            className="min-h-11"
            maxLength={MAX_QUESTION}
            autoComplete="off"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? `${id}-error` : undefined}
          />
          {/* Never `disabled`: that drops keyboard focus (story 2.6 bug). Taps are ignored while busy. */}
          <Button type="submit" aria-disabled={busy || undefined}>
            Ask
          </Button>
        </div>
        {error && (
          <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </form>

      {problem && (
        <p role="alert" className="text-sm text-destructive">
          {problem}
        </p>
      )}

      {/* aria-live: a screen reader reads out the waiting text, then the answer. */}
      <div aria-live="polite" aria-busy={busy || undefined}>
        {busy && <p className="text-muted-foreground">Working it out…</p>}
        {shown && <AnswerCard shown={shown} ref={card} busy={busy} onAskAgain={askAgain} />}
      </div>

      {examples.length > 0 && (
        <ul aria-label="Example questions" className="flex flex-col items-start gap-2">
          {examples.map(({ language, text }) => (
            <li key={text}>
              {/* A plain button, like the links on More: ui/button never wraps, and a new style name
                  would make the CSS file bigger, which the Chat Page loads too (NFR-6). */}
              <button
                type="button"
                lang={language}
                className="min-h-11 rounded-md border bg-card px-4 py-2 text-left text-sm font-medium hover:bg-muted"
                onClick={() => pick(text)}
              >
                {text}
              </button>
            </li>
          ))}
        </ul>
      )}

      <SavedAnswers saved={list} onOpen={open} />
    </div>
  );
}

type AnswerCardProps = {
  shown: Shown;
  ref: Ref<HTMLElement>;
  busy: boolean;
  onAskAgain: (id: string) => void;
};

function AnswerCard({ shown: { question, answer, saved }, ref, busy, onAskAgain }: AnswerCardProps) {
  // The AI's words when there are any, else the plain sentence. The numbers that code wrote are
  // always on the card: in a comparison, `text` is the difference, and each period has its own.
  const { words } = answer;
  const compares = answer.parts.length > 1;
  return (
    // tabIndex -1: code can move the focus here, the Tab key cannot.
    <section ref={ref} tabIndex={-1} aria-label="Answer" className="flex flex-col gap-3 rounded-lg border bg-card p-6">
      <p className="text-sm break-words text-muted-foreground">{question}</p>
      {saved && (
        <p className="text-sm text-muted-foreground">
          Asked {formatMoment(saved.asked_at, new Date(), saved.timezone)}
        </p>
      )}
      <div lang={answer.language} className="flex flex-col gap-3">
        <p className="text-lg font-semibold break-words">{words ?? answer.text}</p>
        {answer.counted && <p className="text-sm break-words text-muted-foreground">{answer.counted}</p>}
        {words && compares && <p className="text-sm">{answer.text}</p>}
        {/* The index is the key: the lists never change, and two Services can have the same name. */}
        {answer.parts.map((part, index) => (
          <div key={index} className="flex flex-col gap-1">
            <p className="text-sm font-medium">{part.period}</p>
            {/* One period without words: its numbers are already the main sentence above. */}
            {(words || compares) && <p className="text-sm">{part.text}</p>}
            {part.lines.length > 0 && (
              <dl className="flex flex-col gap-1 text-sm">
                {part.lines.map((line, lineIndex) => (
                  <div key={lineIndex} className="flex justify-between gap-3 border-t py-2">
                    {/* min-w-0 lets a long email wrap, so a 360px screen never scrolls sideways. */}
                    <dt className="min-w-0 break-words">{line.label}</dt>
                    <dd>{line.text}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        ))}
        {answer.note && <p className="text-sm text-muted-foreground">{answer.note}</p>}
      </div>
      {saved && (
        <div>
          <Button variant="outline" aria-disabled={busy || undefined} onClick={() => onAskAgain(saved.saved_answer_id)}>
            Ask again
          </Button>
        </div>
      )}
    </section>
  );
}
