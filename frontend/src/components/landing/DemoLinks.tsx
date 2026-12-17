"use client";
// The landing page's demo controls (Story 8.3, FR-31): "Try the chat" opens the demo Business's
// Chat Page, and "Demo log-in" opens the app as the demo Owner, with no password.
// A small client island: the rest of the landing page sends no JavaScript.
//
// Don Norman's rules here:
// - Constraints: both controls show only when they can work (demo on AND seeded).
// - Feedback: the button shows "Logging in…" at once; a failure shows a message beside it.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { LogIn, MessageCircle } from "lucide-react";
import { api } from "@/api/client";
import { cn } from "@/lib/utils";
import { landingPath } from "@/lib/pages";
import { useDemoStatus } from "@/lib/useDemoStatus";
import { PILL, PILL_SOLID, PILL_TILE } from "./pill";

const GENERAL_ERROR = "Something went wrong. Please try again.";

export function DemoLinks() {
  const router = useRouter();
  const { enabled, chatSlug } = useDemoStatus();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // No slug means the demo is not seeded yet, so Demo log-in would fail too: show neither.
  if (!enabled || !chatSlug) return null;

  async function logIn() {
    setBusy(true);
    setError(null);
    try {
      const { data, error: reply } = await api.POST("/api/v1/demo/login");
      if (data) {
        // The session cookie is set; open the first screen the demo Owner may use.
        router.replace(landingPath(data.permissions));
        return;
      }
      setError(reply?.error.message ?? GENERAL_ERROR); // e.g. too many tries (429)
    } catch {
      setError(GENERAL_ERROR); // network down
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-3">
        <Link href={`/c/${chatSlug}`} className={cn(PILL, PILL_SOLID)}>
          <span className={PILL_TILE}>
            <MessageCircle aria-hidden className="size-4" />
          </span>
          Try the chat
        </Link>
        <button type="button" onClick={() => void logIn()} disabled={busy} className={cn(PILL, PILL_SOLID, "disabled:opacity-60")}>
          <span className={PILL_TILE}>
            <LogIn aria-hidden className="size-4" />
          </span>
          {busy ? "Logging in…" : "Demo log-in"}
        </button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
