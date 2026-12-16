// Tests for BookingRequestCard (Story 6.8, FR-25, UX-DR10/21): a Customer's Booking Request in the
// chat, with Confirm, Change and Decline. The SERVER decides which actions show (`actions`) and
// every rule; the card shows the request, asks what it must, and shows the server's message.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { BookingRequestCard, BookingRequestDetails } from "./BookingRequestCard";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn(), POST: vi.fn() } }));
const GET = vi.mocked(api.GET);
const POST = vi.mocked(api.POST);

type Card = components["schemas"]["BookingRequestCard"];

const NOW = new Date("2026-11-29T18:30:00Z"); // Mon 30 Nov 00:00 in India
const CARD: Card = {
  booking_id: "b-1",
  customer_id: "c-1",
  conversation_id: "chat-1",
  service_id: "s-1",
  service_name: "Fan repair",
  price_paise: 49900,
  starts_at: "2026-11-30T04:30:00Z", // Mon 10:00 in India
  ends_at: "2026-11-30T05:30:00Z",
  expires_at: "2026-11-30T06:30:00Z", // 12 h from NOW
  address: "12 MG Road, Pune",
  timezone: "Asia/Kolkata",
  actions: ["confirm", "change", "decline"],
  technicians: [{ membership_id: "t-1", email: "ravi@example.com" }],
  customer_name: "Asha",
  customer_phone: "+919876543210",
  problem: "Fan makes a noise",
};
const TWO_TECHNICIANS = [...CARD.technicians, { membership_id: "t-2", email: "sita@example.com" }];
const SLOTS = {
  timezone: "Asia/Kolkata",
  slots: [{ start: "2026-11-30T06:30:00Z", end: "2026-11-30T07:30:00Z" }],
};

function answer(status: number, data?: unknown, error?: unknown) {
  return Promise.resolve({
    data,
    error,
    response: new Response(null, { status }),
  } as never);
}

// The card's GET answers `card`; the Change sheet's Slot GET answers SLOTS.
function serve(card: Card | null = CARD) {
  GET.mockImplementation(((path: string) =>
    path === "/api/v1/bookings/slots" ? answer(200, SLOTS) : answer(200, card)) as never);
}

const cardLoads = () =>
  (GET.mock.calls as unknown[][]).filter(([path]) => String(path).endsWith("/booking-request")).length;

function renderCard() {
  render(<BookingRequestCard conversationId="chat-1" bookingState="requested" />);
}

beforeEach(() => {
  GET.mockReset();
  POST.mockReset();
  vi.useFakeTimers({ toFake: ["Date"] }); // only the clock: waitFor still runs
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
});

test("shows the request", async () => {
  serve();
  renderCard();
  const card = await screen.findByRole("region", { name: "Booking Request" });
  for (const text of ["Asha", "Fan repair", "₹499", "Mon, 30 Nov", "10:00 am – 11:00 am", "12 MG Road, Pune"]) {
    expect(card).toHaveTextContent(text);
  }
  expect(card).toHaveTextContent("Fan makes a noise");
  expect(card).toHaveTextContent("Expires in 12 h");
  expect(within(card).getByRole("link", { name: "+919876543210" })).toHaveAttribute("href", "tel:+919876543210");
  for (const name of ["Confirm", "Change", "Decline"]) {
    expect(within(card).getByRole("button", { name })).toBeInTheDocument();
  }
});

test("no open request: shows nothing", async () => {
  serve(null);
  renderCard();
  await waitFor(() => expect(cardLoads()).toBe(1));
  expect(screen.queryByRole("region", { name: "Booking Request" })).not.toBeInTheDocument();
});

test("hides actions when expired", async () => {
  serve({ ...CARD, expires_at: "2026-11-29T18:00:00Z" });
  renderCard();
  const card = await screen.findByRole("region", { name: "Booking Request" });
  expect(card).toHaveTextContent("Expired");
  expect(within(card).queryByRole("button")).not.toBeInTheDocument();
});

test("confirm with one technician posts no technician", async () => {
  serve();
  POST.mockReturnValue(answer(200, { booking_id: "b-1", state: "confirmed" }));
  renderCard();
  fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));
  await waitFor(() => expect(cardLoads()).toBe(2)); // the card loads again
  expect(POST).toHaveBeenCalledWith("/api/v1/inbox/booking-requests/{booking_id}/confirm", {
    params: { path: { booking_id: "b-1" } },
    body: { technician_membership_id: null },
  });
  expect(screen.queryByLabelText("Technician")).not.toBeInTheDocument(); // one: no question
});

test("confirm with two technicians needs a pick", async () => {
  serve({ ...CARD, technicians: TWO_TECHNICIANS });
  POST.mockReturnValue(answer(200, { booking_id: "b-1", state: "confirmed" }));
  renderCard();
  fireEvent.change(await screen.findByLabelText("Technician"), {
    target: { value: "t-2" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
  await waitFor(() => expect(POST).toHaveBeenCalled());
  expect(POST.mock.calls[0][1]).toEqual({
    params: { path: { booking_id: "b-1" } },
    body: { technician_membership_id: "t-2" },
  });
});

test("decline needs a reason", async () => {
  serve();
  POST.mockReturnValue(answer(200, { booking_id: "b-1", state: "declined" }));
  renderCard();
  fireEvent.click(await screen.findByRole("button", { name: "Decline" }));
  const dialog = await screen.findByRole("alertdialog");
  const group = within(dialog).getByRole("group", { name: "Reason" });
  expect(within(group).getAllByRole("radio")).toHaveLength(3);
  expect(within(dialog).getByLabelText("Other reason")).toBeInTheDocument();

  fireEvent.click(within(dialog).getByRole("button", { name: "Decline request" }));
  expect(await within(dialog).findByText("Pick or type a reason.")).toBeInTheDocument();
  expect(POST).not.toHaveBeenCalled();

  fireEvent.click(within(dialog).getByRole("radio", { name: "Outside our service area" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Decline request" }));
  await waitFor(() => expect(POST).toHaveBeenCalled());
  expect(POST).toHaveBeenCalledWith("/api/v1/inbox/booking-requests/{booking_id}/decline", {
    params: { path: { booking_id: "b-1" } },
    body: { reason: "Outside our service area" },
  });
});

test("decline with a typed reason posts that text", async () => {
  serve();
  POST.mockReturnValue(answer(200, { booking_id: "b-1", state: "declined" }));
  renderCard();
  fireEvent.click(await screen.findByRole("button", { name: "Decline" }));
  const dialog = await screen.findByRole("alertdialog");
  fireEvent.change(within(dialog).getByLabelText("Other reason"), {
    target: { value: "Shop closed for Diwali" },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Decline request" }));
  await waitFor(() => expect(POST).toHaveBeenCalled());
  expect(POST.mock.calls[0][1]).toMatchObject({
    body: { reason: "Shop closed for Diwali" },
  });
});

test("change posts the new time", async () => {
  serve({ ...CARD, technicians: TWO_TECHNICIANS });
  POST.mockReturnValue(answer(200, { booking_id: "b-1", state: "confirmed" }));
  renderCard();
  fireEvent.click(await screen.findByRole("button", { name: "Change" }));
  const sheet = await screen.findByRole("dialog");
  await waitFor(() =>
    expect(GET).toHaveBeenCalledWith("/api/v1/bookings/slots", {
      params: { query: { service_id: "s-1" } },
    }),
  );
  const time = within(sheet).getByLabelText("New time");
  await within(sheet).findByRole("option", { name: "Mon, 30 Nov, 12:00 pm" });
  fireEvent.change(time, { target: { value: "2026-11-30T06:30:00Z" } });
  fireEvent.change(within(sheet).getByLabelText("Technician"), {
    target: { value: "t-1" },
  });
  fireEvent.click(within(sheet).getByRole("button", { name: "Confirm new time" }));
  await waitFor(() => expect(POST).toHaveBeenCalled());
  expect(POST).toHaveBeenCalledWith("/api/v1/inbox/booking-requests/{booking_id}/change", {
    params: { path: { booking_id: "b-1" } },
    body: {
      starts_at: "2026-11-30T06:30:00Z",
      technician_membership_id: "t-1",
    },
  });
});

test("shows the server message and reloads on 409", async () => {
  serve();
  POST.mockReturnValue(
    answer(409, undefined, {
      error: { message: "This Booking is declined now." },
    }),
  );
  renderCard();
  fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("This Booking is declined now.");
  await waitFor(() => expect(cardLoads()).toBe(2));
});

test("the message stays when the reload finds no request", async () => {
  // Someone else acted first: the card goes, but the User still reads why the tap did nothing.
  serve();
  POST.mockReturnValue(
    answer(409, undefined, {
      error: { message: "This Booking is declined now." },
    }),
  );
  renderCard();
  fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));
  serve(null);
  await waitFor(() => expect(screen.queryByRole("region", { name: "Booking Request" })).not.toBeInTheDocument());
  expect(screen.getByRole("alert")).toHaveTextContent("This Booking is declined now.");
});

test("an open request shows even when the chat's newest Booking is another one (review fix)", async () => {
  // Staff booked a second job in this chat ("Book a job"): the snapshot says "confirmed", but the
  // request is still open. The card must still show, or nobody can act on it before it expires.
  serve();
  render(<BookingRequestCard conversationId="chat-1" bookingState="confirmed" />);
  expect(await screen.findByRole("region", { name: "Booking Request" })).toBeInTheDocument();
});

test("change on a turned-off Service says why (review fix)", async () => {
  // The Slot list answers 404 for a turned-off Service: say so, never an empty time list.
  GET.mockImplementation(((path: string) =>
    path === "/api/v1/bookings/slots" ? answer(404) : answer(200, CARD)) as never);
  renderCard();
  fireEvent.click(await screen.findByRole("button", { name: "Change" }));
  const sheet = await screen.findByRole("dialog");
  expect(await within(sheet).findByText("This Service is turned off. Confirm or decline instead.")).toBeInTheDocument();
  expect(within(sheet).queryByRole("button", { name: "Confirm new time" })).not.toBeInTheDocument();
});

test("Confirm has the button-action look: a pill with a hidden circle icon (DESIGN.md)", async () => {
  serve();
  renderCard();
  const confirm = await screen.findByRole("button", { name: "Confirm" });
  expect(confirm).toHaveClass("rounded-full");
  expect(confirm.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
});

// Story 8.1: the Dashboard shows several cards on one page. Each needs its own ids, or a label
// or a heading would point at another card's element.
test("two cards have different heading and Technician picker ids", () => {
  const card = { ...CARD, technicians: TWO_TECHNICIANS };
  render(
    <>
      <BookingRequestDetails card={{ ...card, booking_id: "b-1" }} onSettled={() => {}} />
      <BookingRequestDetails card={{ ...card, booking_id: "b-2" }} onSettled={() => {}} />
    </>,
  );

  const headings = screen.getAllByRole("region").map((section) => section.getAttribute("aria-labelledby"));
  expect(new Set(headings).size).toBe(2);
  const pickers = screen.getAllByLabelText("Technician").map((select) => select.id);
  expect(new Set(pickers).size).toBe(2);
});
