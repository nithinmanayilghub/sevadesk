"use client";
// Ask about your Business (Story 10.1, FR-35 to FR-37): one question, one answer.
// The backend writes every word and every number of the answer; this file only shows them.
// Nothing is saved: a page reload starts empty.
import { useId, useRef, useState, type FormEvent } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

type Answer = components["schemas"]["AnswerOut"];
type Language = Answer["language"];

// The same limit and message as the backend (assistant/schemas.py, assistant/service.py).
const MAX_QUESTION = 500;
const NO_ANSWER_NOW = "We can't answer questions right now. Please try again later.";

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
  // The answer with the question it belongs to: the box may already hold the next question.
  const [result, setResult] = useState<{ question: string; answer: Answer } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // A ref, not only state: two very quick taps can both run before React re-renders, and each
  // question costs money.
  const working = useRef(false);
  const box = useRef<HTMLInputElement | null>(null);

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (working.current) return;
    working.current = true;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const { data, error } = await api.POST("/api/v1/assistant/questions", { body: { question } });
      if (data) setResult({ question, answer: data });
      else setError(error.error.fields?.[0]?.message ?? error.error.message);
    } catch {
      setError(NO_ANSWER_NOW); // no network, or an answer that is not ours
    } finally {
      working.current = false;
      setBusy(false);
    }
  }

  // Fill the box only. Sending costs money, so the Owner taps Ask.
  function pick(text: string) {
    setQuestion(text);
    box.current?.focus();
  }

  const answer = result?.answer;
  const examples = EXAMPLES.filter(
    (example) => answer === undefined || (!answer.answered && example.language === answer.language),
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

      {/* aria-live: a screen reader reads out the waiting text, then the answer. */}
      <div aria-live="polite" aria-busy={busy || undefined}>
        {busy && <p className="text-muted-foreground">Working it out…</p>}
        {result && <AnswerCard question={result.question} answer={result.answer} />}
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
    </div>
  );
}

function AnswerCard({ question, answer }: { question: string; answer: Answer }) {
  return (
    <section aria-label="Answer" className="flex flex-col gap-3 rounded-lg border bg-card p-6">
      <p className="text-sm break-words text-muted-foreground">{question}</p>
      <div lang={answer.language} className="flex flex-col gap-3">
        <p className="text-lg font-semibold break-words">{answer.text}</p>
        {answer.counted && <p className="text-sm break-words text-muted-foreground">{answer.counted}</p>}
        {/* The index is the key: the lists never change, and two Services can have the same name. */}
        {answer.parts.map((part, index) => (
          <div key={index} className="flex flex-col gap-1">
            <p className="text-sm font-medium">{part.period}</p>
            {/* One period: its numbers are already the main sentence above. */}
            {answer.parts.length > 1 && <p className="text-sm">{part.text}</p>}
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
    </section>
  );
}
