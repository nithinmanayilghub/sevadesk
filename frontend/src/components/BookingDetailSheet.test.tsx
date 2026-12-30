// Tests for BookingDetailSheet (story 5.4, FR-27, UX-DR27): one job's details, with the Cancel and
// Complete buttons the SERVER allows (`actions`, bookings/status.py). The sheet never works out
// the rules itself: a Technician-only User simply gets no actions, so reads it only.
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import type { Permission } from "@/lib/pages";
import { PermissionsProvider } from "@/lib/permissions";
import { BookingDetailSheet } from "./BookingDetailSheet";

vi.mock("@/api/client", () => ({ api: { POST: vi.fn() } }));
const POST = vi.mocked(api.POST);

type Row = components["schemas"]["CalendarBooking"];

const JOB: Row = {
  booking_id: "b-1",
  state: "confirmed",
  actions: ["cancel", "complete"],
  starts_at: "2026-11-30T04:30:00Z", // Mon 10:00 in India
  ends_at: "2026-11-30T05:30:00Z",
  price_paise: 49900,
  service_name: "Fan repair",
  technician_email: "ravi@example.com",
  customer_name: "Asha",
  customer_phone: "+919876543210",
  progress: "not_started",
};

const TEAM: Permission[] = ["use_inbox_and_bookings", "see_own_bookings"];
const onChanged = vi.fn();
const onClose = vi.fn();

function renderSheet(booking: Row | null = JOB, permissions: Permission[] = TEAM) {
  render(
    <PermissionsProvider permissions={permissions}>
      <BookingDetailSheet booking={booking} timeZone="Asia/Kolkata" onClose={onClose} onChanged={onChanged} />
    </PermissionsProvider>,
  );
}

function answer(status: number, data?: unknown, error?: unknown) {
  return Promise.resolve({ data, error, response: new Response(null, { status }) } as never);
}

beforeEach(() => {
  POST.mockReset();
  onChanged.mockReset();
  onClose.mockReset();
});

test("shows the details", () => {
  renderSheet();
  const sheet = screen.getByRole("dialog");
  expect(sheet).toHaveTextContent("Fan repair");
  expect(sheet).toHaveTextContent("Mon, 30 Nov");
  expect(sheet).toHaveTextContent("10:00 am – 11:00 am");
  expect(sheet).toHaveTextContent("Asha");
  expect(sheet).toHaveTextContent("+919876543210");
  expect(sheet).toHaveTextContent("ravi@example.com");
  expect(sheet).toHaveTextContent("₹499");
  expect(sheet).toHaveTextContent("Confirmed");
});

test("shows how far the job is", () => {
  renderSheet({ ...JOB, progress: "started" });
  expect(screen.getByRole("dialog")).toHaveTextContent("Started");
  expect(screen.getByRole("dialog")).not.toHaveTextContent("Confirmed");
});

test("closed when no job is picked", () => {
  renderSheet(null);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

test("owner and staff see Cancel and Complete on a confirmed job", () => {
  renderSheet();
  expect(screen.getByRole("button", { name: "Cancel booking" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Mark completed" })).toBeInTheDocument();
});

test("a technician-only user sees the details read-only", () => {
  renderSheet({ ...JOB, actions: [] }, ["see_own_bookings"]); // the server sends them no actions
  expect(screen.getByRole("dialog")).toHaveTextContent("Fan repair");
  expect(screen.queryByRole("button", { name: "Cancel booking" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Mark completed" })).not.toBeInTheDocument();
});

test("no actions on a job that is not confirmed", () => {
  renderSheet({ ...JOB, state: "cancelled", actions: [] });
  expect(screen.queryByRole("button", { name: "Cancel booking" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Mark completed" })).not.toBeInTheDocument();
});

test("the buttons follow the server's actions, not the local permissions", () => {
  // Owner permissions, but the server allows only Complete: only Complete shows.
  renderSheet({ ...JOB, actions: ["complete"] });
  expect(screen.getByRole("button", { name: "Mark completed" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Cancel booking" })).not.toBeInTheDocument();
});

test("cancel asks to confirm, then posts and reports the new state", async () => {
  POST.mockImplementation((() => answer(200, { ...JOB, state: "cancelled", actions: [] })) as never);
  renderSheet();
  fireEvent.click(screen.getByRole("button", { name: "Cancel booking" }));
  const confirm = await screen.findByRole("alertdialog");
  expect(confirm).toHaveTextContent("Cancel this booking?");
  expect(POST).not.toHaveBeenCalled(); // nothing happens before the confirm
  fireEvent.click(screen.getByRole("button", { name: "Yes, cancel it" }));
  await vi.waitFor(() => expect(onChanged).toHaveBeenCalledWith({ booking_id: "b-1", state: "cancelled", actions: [] }));
  expect(POST).toHaveBeenCalledWith("/api/v1/bookings/{booking_id}/cancel", {
    params: { path: { booking_id: "b-1" } },
  });
});

test("the confirm buttons are big enough to tap (44px, final review)", async () => {
  renderSheet();
  fireEvent.click(screen.getByRole("button", { name: "Cancel booking" }));
  await screen.findByRole("alertdialog");
  expect(screen.getByRole("button", { name: "Keep booking" })).toHaveClass("min-h-11");
  expect(screen.getByRole("button", { name: "Yes, cancel it" })).toHaveClass("min-h-11");
});

test("complete posts at once and reports the new state", async () => {
  POST.mockImplementation((() => answer(200, { ...JOB, state: "completed", actions: [] })) as never);
  renderSheet();
  fireEvent.click(screen.getByRole("button", { name: "Mark completed" }));
  await vi.waitFor(() => expect(onChanged).toHaveBeenCalledWith({ booking_id: "b-1", state: "completed", actions: [] }));
  expect(POST).toHaveBeenCalledWith("/api/v1/bookings/{booking_id}/complete", {
    params: { path: { booking_id: "b-1" } },
  });
});

test("a 409 shows the server message and asks for a reload", async () => {
  const message = "This Booking is cancelled now, so it can't be changed. Refresh to see the latest.";
  POST.mockImplementation((() =>
    answer(409, undefined, { error: { code: "booking_state_changed", message } })) as never);
  renderSheet();
  fireEvent.click(screen.getByRole("button", { name: "Mark completed" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(onChanged).toHaveBeenCalledWith("reload");
});

test("a network error asks to try again", async () => {
  POST.mockImplementation((() => Promise.reject(new TypeError("offline"))) as never);
  renderSheet();
  fireEvent.click(screen.getByRole("button", { name: "Mark completed" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not change the booking. Try again.");
  expect(onChanged).not.toHaveBeenCalled();
});

test("a second tap while saving sends one request", () => {
  POST.mockImplementation((() => new Promise(() => {})) as never); // never answers
  renderSheet();
  fireEvent.click(screen.getByRole("button", { name: "Mark completed" }));
  fireEvent.click(screen.getByRole("button", { name: "Mark completed" }));
  expect(POST).toHaveBeenCalledTimes(1);
});

test("a requested job shows no empty button row (Story 6.8: requests are decided in the chat)", () => {
  renderSheet({ ...JOB, state: "requested", technician_email: null, actions: ["confirm", "change", "decline"] });
  expect(screen.queryByRole("button", { name: /Cancel booking|Mark completed/ })).not.toBeInTheDocument();
  expect(screen.queryByTestId("booking-actions")).not.toBeInTheDocument();
});
