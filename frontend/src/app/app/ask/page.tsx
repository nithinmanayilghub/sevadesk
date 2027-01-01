// The Ask page (/app/ask, Story 10.1, FR-35): the Owner asks about their Business. Opened from the
// Dashboard. This file stays a server component (it sets the page title); AskView runs in the browser.
import type { Metadata } from "next";
import { AskView } from "@/components/AskView";

export const metadata: Metadata = { title: "Ask about your Business · SevaDesk" };

export default function Page() {
  return (
    <main className="flex flex-col gap-4 px-page-x py-6">
      <h1 className="text-2xl font-semibold tracking-tight">Ask about your Business</h1>
      <AskView />
    </main>
  );
}
