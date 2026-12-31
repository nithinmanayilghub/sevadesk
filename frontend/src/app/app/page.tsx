// The Dashboard (/app): Owner and Staff land here (UX-DR18). The Owner's setup checklist
// (story 3.3) on top, the Owner's link to the Ask page (story 10.1), then today at a glance
// (story 8.1, FR-28).
// This file stays a server component (it sets the page title); the parts run in the browser.
import type { Metadata } from "next";
import { AskLink } from "@/components/AskLink";
import { Dashboard } from "@/components/Dashboard";
import { SetupChecklist } from "@/components/SetupChecklist";

export const metadata: Metadata = { title: "Dashboard · SevaDesk" };

export default function Page() {
  return (
    <main className="flex flex-col gap-4 px-page-x py-6">
      <h1 className="text-2xl font-semibold tracking-tight">Dashboard</h1>
      <SetupChecklist />
      <AskLink />
      <Dashboard />
    </main>
  );
}
