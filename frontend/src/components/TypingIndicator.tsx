// TypingIndicator (story 6.1, UX-DR22): shows that the Agent is writing a reply.
// - nothing for the first second (a fast reply never flashes the dots)
// - then three dots in an Agent bubble, labelled "SevaDesk assistant"
// - after 10 s, "Still working…" too, so the Customer knows it has not stopped
// The timers start again each time `pending` turns true.
// Keep this light (NFR-6, the Chat Page loads it): plain elements, no icon sets.
import { useEffect, useState } from "react";

const DOTS_AFTER_MS = 1000;
const STILL_WORKING_AFTER_MS = 10000;

export function TypingIndicator({ pending }: { pending: boolean }) {
  // How far along we are: 0 = hidden, 1 = dots, 2 = dots + "Still working…".
  const [stage, setStage] = useState(0);

  useEffect(() => {
    if (!pending) return;
    const dots = setTimeout(() => setStage(1), DOTS_AFTER_MS);
    const slow = setTimeout(() => setStage(2), STILL_WORKING_AFTER_MS);
    return () => {
      clearTimeout(dots);
      clearTimeout(slow);
      setStage(0); // the reply came: the next wait starts from 0
    };
  }, [pending]);

  if (!pending || stage === 0) return null;
  return (
    <div role="status" aria-label="SevaDesk assistant is typing" className="mr-auto flex max-w-[85%] flex-col gap-1">
      <span className="text-xs text-muted-foreground">SevaDesk assistant</span>
      <span className="flex items-center gap-2 rounded-xl border bg-card px-4 py-3">
        <span aria-hidden="true" className="flex gap-1">
          <span className="size-1.5 animate-pulse rounded-full bg-muted-foreground" />
          <span className="size-1.5 animate-pulse rounded-full bg-muted-foreground [animation-delay:150ms]" />
          <span className="size-1.5 animate-pulse rounded-full bg-muted-foreground [animation-delay:300ms]" />
        </span>
        {stage === 2 && <span className="text-sm text-muted-foreground">Still working…</span>}
      </span>
    </div>
  );
}
