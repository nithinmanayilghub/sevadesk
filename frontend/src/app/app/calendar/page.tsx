// The Calendar (/app/calendar): Technician-only Users land here (UX-DR18).
// Story 5.4: the day and week views (CalendarView). It also holds "New booking" for a Customer
// who phoned (story 5.2, FR-27), so a new job can reload the view.
// This file stays a server component (it sets the page title); CalendarView runs in the browser.
import type { Metadata } from "next";
import { CalendarView } from "@/components/CalendarView";

export const metadata: Metadata = { title: "Calendar · SevaDesk" };

export default function Page() {
  return (
    <main className="px-page-x py-6">
      <CalendarView />
    </main>
  );
}
