// The Jobs page (/app/jobs, Story 9.1): a person's own jobs. Technician-only Users land here.
// This file stays a server component (it sets the page title); JobsView runs in the browser.
import type { Metadata } from "next";
import { JobsView } from "@/components/JobsView";

export const metadata: Metadata = { title: "Jobs · SevaDesk" };

export default function Page() {
  return (
    <main className="px-page-x py-6">
      <JobsView />
    </main>
  );
}
