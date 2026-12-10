// Tests for ChatPanel (stories 4.1, 4.2): the Customer's own chat on the Chat Page. Bubbles,
// the DPDP notice, the composer, "Not sent · Retry", the keyboard, and polling.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { ChatPanel, EXPIRED_TEXT } from "./ChatPanel";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn(), POST: vi.fn() } }));
const GET = vi.mocked(api.GET);
const POST = vi.mocked(api.POST);

type MessageOut = components["schemas"]["MessageOut"];

const DEMO_NOTICE = "This is a demo. Please do not type real personal details.";
const NOTICE =
  "We collect your name, phone, and address only to book your job. Ravi Electricals can delete them on request.";

function message(
  seq: number,
  body: string,
  extra: Partial<MessageOut> = {},
): MessageOut {
  return {
    seq,
    author_type: "customer",
    body,
    lang: "en",
    client_message_id: `id-${seq}`,
    actions: [],
    created_at: "2026-11-22T10:00:00Z",
    ...extra,
  };
}

// One poll answer, as the server sends it (story 4.2). A chat with Messages has a cursor.
function answer(
  messages: MessageOut[],
  cursor: string | null = messages.length ? "c1" : null,
  state = "agent",
) {
  return {
    data: {
      changed: true,
      messages,
      snapshot: cursor ? { conversation_state: state } : null,
      cursor,
    },
    response: new Response(null, { status: 200 }),
  } as never;
}

function loads(messages: MessageOut[]) {
  GET.mockResolvedValue(answer(messages));
}

function saves() {
  // The server answers with the Message it saved, echoing the body and client_message_id sent.
  POST.mockImplementation((async (
    _path: string,
    { body }: { body: { body: string; client_message_id: string } },
  ) => ({
    data: message(1, body.body, { client_message_id: body.client_message_id }),
    response: new Response(null, { status: 201 }),
  })) as never);
}

function fails() {
  POST.mockResolvedValue({
    data: undefined,
    error: { error: { code: "internal_error", message: "x" } },
    response: new Response(null, { status: 500 }),
  } as never);
}

const onHasMessages = vi.fn();

function panel(takingRequests = true, demo = false) {
  render(
    <ChatPanel
      slug="ravi-k7m2qx"
      businessName="Ravi Electricals"
      takingRequests={takingRequests}
      demo={demo}
      onHasMessages={onHasMessages}
    />,
  );
}

function type(text: string) {
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: text },
  });
}

beforeEach(() => {
  GET.mockReset();
  POST.mockReset();
  onHasMessages.mockReset();
});

afterEach(() => vi.unstubAllGlobals());

test("shows saved Messages: the Customer's on the right, others on the left", async () => {
  loads([
    message(1, "Fan not working"),
    message(2, "We can come today", { author_type: "user" }),
  ]);
  panel();
  const mine = await screen.findByText("Fan not working");
  expect(mine.closest("li")).toHaveClass("ml-auto");
  expect(screen.getByText("We can come today").closest("li")).toHaveClass(
    "mr-auto",
  );
  expect(GET).toHaveBeenCalledWith("/api/v1/chat/{chat_slug}/messages", {
    params: { path: { chat_slug: "ravi-k7m2qx" } },
  });
});

test("a team reply shows the Business name above the bubble; the Agent shows its label", async () => {
  // Behaviour: the Customer sees WHO wrote each reply (UX-DR7). Users have no names yet, so a
  // team reply carries the Business name.
  loads([
    message(1, "Fan not working"),
    message(2, "We can come today", { author_type: "user" }),
    message(3, "Which day suits you?", { author_type: "agent" }),
  ]);
  panel();
  const team = (await screen.findByText("We can come today")).closest("li")!;
  expect(team).toHaveTextContent(/^Ravi Electricals/);
  expect(
    screen.getByText("Which day suits you?").closest("li"),
  ).toHaveTextContent(/^SevaDesk assistant/);
  expect(screen.getByText("Fan not working").closest("li")).toHaveTextContent(
    /^Fan not working$/,
  );
});

test('marks Hindi text with lang="hi"', async () => {
  loads([message(1, "नमस्ते", { lang: "hi" }), message(2, "Hello")]);
  panel();
  expect((await screen.findByText("नमस्ते")).closest("li")).toHaveAttribute(
    "lang",
    "hi",
  );
  expect(screen.getByText("Hello").closest("li")).not.toHaveAttribute("lang");
});

test("the live region is there even before the first Message", async () => {
  loads([]);
  panel();
  await screen.findByRole("textbox", { name: "Message" });
  expect(screen.getByRole("log")).toHaveAttribute("aria-live", "polite");
});

test("shows the DPDP notice until the first Message", async () => {
  loads([]);
  saves();
  panel();
  expect(await screen.findByText(NOTICE)).toBeInTheDocument();
  expect(onHasMessages).toHaveBeenLastCalledWith(false);
  type("Fan not working");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(screen.queryByText(NOTICE)).not.toBeInTheDocument();
  expect(onHasMessages).toHaveBeenLastCalledWith(true);
  await screen.findByText("Fan not working");
});

test("no notice when the chat already has Messages", async () => {
  loads([message(1, "Fan not working")]);
  panel();
  await screen.findByText("Fan not working");
  expect(screen.queryByText(NOTICE)).not.toBeInTheDocument();
  // onHasMessages runs in a useEffect, which may run just after the text shows: wait for it.
  await vi.waitFor(() => expect(onHasMessages).toHaveBeenLastCalledWith(true));
});

test("no composer and no notice when the Business is not taking requests", async () => {
  loads([message(1, "Old question")]);
  panel(false);
  await screen.findByText("Old question");
  expect(
    screen.queryByRole("textbox", { name: "Message" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText(NOTICE)).not.toBeInTheDocument();
});

test("no composer while the chat is loading", () => {
  GET.mockReturnValue(new Promise(() => {}) as never); // never answers
  panel();
  expect(
    screen.queryByRole("textbox", { name: "Message" }),
  ).not.toBeInTheDocument();
});

test("a failed load shows a message, and Try again loads again", async () => {
  GET.mockResolvedValue({
    data: undefined,
    response: new Response(null, { status: 500 }),
  } as never);
  panel();
  expect(
    await screen.findByText("Could not load the chat."),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await vi.waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
});

test("Send posts the text with a new id, shows the bubble, and keeps focus in the box", async () => {
  loads([]);
  saves();
  panel();
  await screen.findByRole("textbox", { name: "Message" });
  type("  Fan not working  ");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Fan not working")).toBeInTheDocument();
  const [, options] = POST.mock.calls[0] as unknown as [
    string,
    { body: { body: string; client_message_id: string } },
  ];
  expect(options.body.body).toBe("Fan not working");
  expect(options.body.client_message_id).toMatch(/^[0-9a-f-]{36}$/);
  const box = screen.getByRole("textbox", { name: "Message" });
  expect(box).toHaveValue("");
  expect(box).toHaveFocus();
});

test("a failed send shows Not sent · Retry, and the text stays", async () => {
  loads([]);
  fails();
  panel();
  await screen.findByRole("textbox", { name: "Message" });
  type("Fan not working");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Not sent")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  expect(screen.getByText("Fan not working")).toBeInTheDocument();
});

test("a network failure also shows Not sent", async () => {
  loads([]);
  POST.mockRejectedValue(new TypeError("Failed to fetch"));
  panel();
  await screen.findByRole("textbox", { name: "Message" });
  type("Fan not working");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Not sent")).toBeInTheDocument();
});

test("retry sends the same client_message_id", async () => {
  loads([]);
  fails();
  panel();
  await screen.findByRole("textbox", { name: "Message" });
  type("Fan not working");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Not sent");
  saves();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await vi.waitFor(() =>
    expect(screen.queryByText("Not sent")).not.toBeInTheDocument(),
  );
  const ids = POST.mock.calls.map(
    (call) =>
      (call[1] as { body: { client_message_id: string } }).body
        .client_message_id,
  );
  expect(ids).toHaveLength(2);
  expect(ids[1]).toBe(ids[0]);
});

test("Send is disabled for an empty or spaces-only text", async () => {
  loads([]);
  panel();
  await screen.findByRole("textbox", { name: "Message" });
  expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  type("   ");
  expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
});

function stubPointer(fine: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: fine && query === "(pointer: fine)",
  }));
}

test("with a mouse, Enter sends and Shift+Enter does not", async () => {
  stubPointer(true);
  loads([]);
  saves();
  panel();
  const box = await screen.findByRole("textbox", { name: "Message" });
  type("Fan not working");
  fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
  expect(POST).not.toHaveBeenCalled();
  await act(async () => {
    fireEvent.keyDown(box, { key: "Enter" });
  });
  expect(POST).toHaveBeenCalledTimes(1);
});

test("on a touch screen, Enter makes a new line instead of sending", async () => {
  stubPointer(false);
  loads([]);
  panel();
  const box = await screen.findByRole("textbox", { name: "Message" });
  type("Fan not working");
  fireEvent.keyDown(box, { key: "Enter" });
  expect(POST).not.toHaveBeenCalled();
});

test("without matchMedia, Enter does not send", async () => {
  vi.stubGlobal("matchMedia", undefined);
  loads([]);
  panel();
  const box = await screen.findByRole("textbox", { name: "Message" });
  type("Fan not working");
  fireEvent.keyDown(box, { key: "Enter" });
  expect(POST).not.toHaveBeenCalled();
});

function failsWith(
  status: number,
  error: {
    code: string;
    message: string;
    fields?: { field: string; message: string }[];
  },
) {
  POST.mockResolvedValue({
    data: undefined,
    error: { error },
    response: new Response(null, { status }),
  } as never);
}

async function sendOne() {
  await screen.findByRole("textbox", { name: "Message" });
  type("Fan not working");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

test("a send the server refuses shows its reason, and no Retry", async () => {
  // Review finding: a 422 can never pass on retry, so "Retry" forever helped no one.
  loads([]);
  failsWith(422, {
    code: "validation_error",
    message: "Some fields need fixing.",
    fields: [
      { field: "body", message: "This message has characters we cannot save." },
    ],
  });
  panel();
  await sendOne();
  expect(
    await screen.findByText("This message has characters we cannot save."),
  ).toBeInTheDocument();
  expect(screen.getByText("Not sent")).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Retry" }),
  ).not.toBeInTheDocument();
});

test("too fast shows the reason, and Retry stays", async () => {
  loads([]);
  failsWith(429, {
    code: "too_many_messages",
    message: "You are sending messages too fast. Please wait a few minutes.",
  });
  panel();
  await sendOne();
  expect(
    await screen.findByText(
      "You are sending messages too fast. Please wait a few minutes.",
    ),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
});

test("the box takes at most 2000 characters, the server's limit", async () => {
  loads([]);
  panel();
  expect(
    await screen.findByRole("textbox", { name: "Message" }),
  ).toHaveAttribute("maxLength", "2000");
});

test("Retry is at least 44 px wide and tall, for a finger", async () => {
  loads([]);
  fails();
  panel();
  await sendOne();
  expect(await screen.findByRole("button", { name: "Retry" })).toHaveClass(
    "min-h-11",
    "min-w-11",
  );
});

// --- Polling (story 4.2). Fake timers: each test moves the clock itself. ---
describe("polling", () => {
  const PATH = "/api/v1/chat/{chat_slug}/messages";
  const failedPoll = {
    data: undefined,
    response: new Response(null, { status: 500 }),
  } as never;

  // Let time pass, inside act() so React applies the answers.
  async function wait(ms = 0) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }

  function agent(seq: number, body: string) {
    return message(seq, body, {
      author_type: "agent",
      client_message_id: null,
    });
  }

  // The client_message_id the page made for its first send.
  function firstSendId(): string {
    return (POST.mock.calls[0][1] as { body: { client_message_id: string } })
      .body.client_message_id;
  }

  async function sendNow(text: string) {
    type(text);
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await wait();
  }

  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  test("shows a new Message from a poll", async () => {
    GET.mockResolvedValueOnce(answer([message(1, "Fan not working")], "c1"));
    GET.mockResolvedValueOnce(answer([agent(2, "We can come today")], "c2"));
    panel();
    await wait();
    expect(screen.getByText("Fan not working")).toBeInTheDocument();
    await wait(5000);
    expect(GET).toHaveBeenLastCalledWith(PATH, {
      params: { path: { chat_slug: "ravi-k7m2qx" }, query: { cursor: "c1" } },
      signal: expect.any(AbortSignal),
    });
    expect(screen.getByText("We can come today")).toBeInTheDocument();
  });

  test("polled reply after own send shows below it", async () => {
    GET.mockResolvedValueOnce(answer([]));
    GET.mockImplementationOnce((async () =>
      answer(
        [
          message(1, "Fan not working", { client_message_id: firstSendId() }),
          agent(2, "We can come today"),
        ],
        "c2",
      )) as never);
    saves();
    panel();
    await wait();
    await sendNow("Fan not working");
    await wait(5000);
    const texts = screen.getAllByRole("listitem").map((li) => li.textContent);
    // The Agent's bubble carries its label above the text (UX-DR7, story 4.4).
    expect(texts).toEqual([
      "Fan not working",
      "SevaDesk assistantWe can come today",
    ]);
  });

  test("own sent Message is not shown twice when the poll returns it", async () => {
    GET.mockResolvedValueOnce(answer([]));
    GET.mockImplementation((async () =>
      answer(
        [message(1, "Fan not working", { client_message_id: firstSendId() })],
        "c1",
      )) as never);
    saves();
    panel();
    await wait();
    await sendNow("Fan not working");
    await wait(10_000);
    expect(screen.getAllByText("Fan not working")).toHaveLength(1);
  });

  test("does not poll before the chat exists", async () => {
    loads([]);
    panel();
    await wait(20_000);
    expect(GET).toHaveBeenCalledTimes(1);
  });

  test("starts polling after the first send", async () => {
    loads([]);
    saves();
    panel();
    await wait();
    await sendNow("Fan not working");
    // A reply is now pending, so the first poll comes after 1.5 s, not 5 s (story 6.1).
    await wait(1500);
    expect(GET).toHaveBeenCalledTimes(2);
  });

  test("shows the typing dots 1 s after a send (story 6.1)", async () => {
    loads([]);
    saves();
    panel();
    await wait();
    await sendNow("Fan not working");
    expect(
      screen.queryByRole("status", { name: "SevaDesk assistant is typing" }),
    ).toBeNull();
    await wait(1000);
    expect(
      screen.getByRole("status", { name: "SevaDesk assistant is typing" }),
    ).toBeInTheDocument();
  });

  test("shows Reconnecting… after 3 failed polls, then hides it", async () => {
    GET.mockResolvedValueOnce(answer([message(1, "Fan not working")]));
    GET.mockResolvedValueOnce(failedPoll)
      .mockResolvedValueOnce(failedPoll)
      .mockResolvedValueOnce(failedPoll);
    GET.mockResolvedValue(answer([message(1, "Fan not working")]));
    panel();
    await wait();
    await wait(10_000); // 2 failures
    expect(screen.getByRole("status", { name: "Connection" })).toBeEmptyDOMElement();
    await wait(5000); // 3 failures
    expect(screen.getByRole("status", { name: "Connection" })).toHaveTextContent("Reconnecting…");
    await wait(5000); // a success
    expect(screen.getByRole("status", { name: "Connection" })).toBeEmptyDOMElement();
  });
});

test("on the demo, the notice also asks for no real personal details", async () => {
  // Story 6.3: the demo is a public test site, so visitors must not type real details.
  loads([]);
  panel(true, true);
  expect(await screen.findByText(NOTICE)).toBeInTheDocument();
  expect(screen.getByText(DEMO_NOTICE)).toBeInTheDocument();
});

test("off the demo, no demo warning", async () => {
  loads([]);
  panel();
  await screen.findByText(NOTICE);
  expect(screen.queryByText(DEMO_NOTICE)).not.toBeInTheDocument();
});

describe("Service chips (story 6.4)", () => {
  const FAN = { type: "service" as const, service_id: "11111111-1111-7111-8111-111111111111", label: "Fan repair" };
  const AC = { type: "service" as const, service_id: "22222222-2222-7222-8222-222222222222", label: "AC repair" };
  const ask = (seq: number) =>
    message(seq, "Which Service do you need?", { author_type: "agent", client_message_id: null, actions: [FAN, AC] });

  test("shows Service chips under the last Agent Message", async () => {
    // Behaviour: real buttons, in a group, outside the message log (UX-DR9).
    loads([message(1, "Hi"), ask(2)]);
    panel();
    const group = await screen.findByRole("group", { name: "Quick replies" });
    expect(screen.getByRole("button", { name: "Fan repair" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "AC repair" })).toBeInTheDocument();
    expect(screen.getByRole("log")).not.toContainElement(group);
  });

  test("chips on an older Agent Message are not shown", async () => {
    loads([message(1, "Hi"), ask(2), message(3, "Fan repair")]);
    panel();
    await screen.findByText("Which Service do you need?");
    expect(screen.queryByRole("group", { name: "Quick replies" })).not.toBeInTheDocument();
  });

  test("hides chips once the Customer writes again", async () => {
    loads([message(1, "Hi"), ask(2)]);
    // The server saves the new Message as seq 3: after the Agent's question.
    POST.mockImplementation((async (
      _path: string,
      { body }: { body: { body: string; client_message_id: string } },
    ) => ({
      data: message(3, body.body, { client_message_id: body.client_message_id }),
      response: new Response(null, { status: 201 }),
    })) as never);
    panel();
    await screen.findByRole("group", { name: "Quick replies" });
    type("The fan");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("The fan");
    expect(screen.queryByRole("group", { name: "Quick replies" })).not.toBeInTheDocument();
  });

  test("hides chips after a Take over", async () => {
    // Behaviour: a person has the chat now, so the Agent's choices no longer apply.
    GET.mockResolvedValue(answer([message(1, "Hi"), ask(2)], "c1", "handoff"));
    panel();
    await screen.findByText("Which Service do you need?");
    expect(screen.queryByRole("group", { name: "Quick replies" })).not.toBeInTheDocument();
  });

  test("tapping a chip sends its label and focuses the composer", async () => {
    loads([message(1, "Hi"), ask(2)]);
    saves();
    panel();
    fireEvent.click(await screen.findByRole("button", { name: "AC repair" }));
    const [, options] = POST.mock.calls[0] as unknown as [string, { body: { body: string } }];
    expect(options.body.body).toBe("AC repair");
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveFocus();
  });
});

describe("Price chips (story 6.5)", () => {
  const ACCEPT = { type: "price" as const, quote_id: "33333333-3333-7333-8333-333333333333", label: "Accept ₹499" };
  const NO = { type: "action" as const, action: "no" as const, label: "No" };
  const priced = (seq: number) =>
    message(seq, "Please check the price below.", { author_type: "agent", client_message_id: null, actions: [ACCEPT, NO] });
  type Sent = { body: { body: string; client_message_id: string; chip?: { seq: number; index: number } } };
  const sentBody = (call = 0) => (POST.mock.calls[call] as unknown as [string, Sent])[1].body;

  test("shows Accept and No chips with the price note", async () => {
    // Behaviour: the Price is a chip built by code, with the note under it (UX-DR8).
    loads([message(1, "Hi"), priced(2)]);
    panel();
    expect(await screen.findByRole("button", { name: "Accept ₹499" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "No" })).toBeInTheDocument();
    expect(screen.getByText("Final price after inspection. Parts extra.")).toBeInTheDocument();
  });

  test("no price note under Service chips", async () => {
    const FAN = { type: "service" as const, service_id: "11111111-1111-7111-8111-111111111111", label: "Fan repair" };
    loads([message(1, "Hi"), message(2, "Which Service?", { author_type: "agent", actions: [FAN] })]);
    panel();
    await screen.findByRole("button", { name: "Fan repair" });
    expect(screen.queryByText("Final price after inspection. Parts extra.")).not.toBeInTheDocument();
  });

  test("tapping Accept sends the label and the chip seq and index", async () => {
    // Behaviour: only WHICH chip goes to the server, never the quote id (AR-13).
    loads([message(1, "Hi"), priced(2)]);
    saves();
    panel();
    fireEvent.click(await screen.findByRole("button", { name: "Accept ₹499" }));
    expect(sentBody()).toEqual({ body: "Accept ₹499", client_message_id: expect.any(String), chip: { seq: 2, index: 0 } });
  });

  test("a typed message sends no chip", async () => {
    loads([message(1, "Hi"), priced(2)]);
    saves();
    panel();
    await screen.findByRole("button", { name: "Accept ₹499" });
    type("Accept ₹499");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findAllByText("Accept ₹499");
    expect(sentBody()).not.toHaveProperty("chip");
  });
});

describe("Request sent banner (Story 6.6)", () => {
  const SENT = "Request sent ✓ Ravi Electricals will confirm soon. You'll see the update here.";

  function withBooking(bookingState: string | null, expiresAt: string | null = null) {
    GET.mockResolvedValue({
      data: {
        changed: true,
        messages: [message(1, "Today 10:00 am")],
        snapshot: {
          conversation_state: "agent",
          reply_pending: false,
          booking_state: bookingState,
          booking_expires_at: expiresAt,
        },
        cursor: "c1",
      },
      response: new Response(null, { status: 200 }),
    } as never);
  }

  test("shows the banner in a status region while a request is open", async () => {
    // Behaviour: after the tap, the Customer sees the request was sent, and a screen reader says so.
    withBooking("requested");
    panel();
    expect(await screen.findByText(SENT)).toBeInTheDocument();
    expect(screen.getByRole("status", { name: "Booking request" })).toHaveTextContent(SENT);
  });

  test("shows no banner without a request", async () => {
    withBooking(null);
    panel();
    await screen.findByText("Today 10:00 am");
    expect(screen.getByRole("status", { name: "Booking request" })).toBeEmptyDOMElement();
  });

  test("shows the expired copy when the snapshot says expired (Story 6.9)", async () => {
    // Behaviour: nobody confirmed in 12 h -> the Customer reads what to do next.
    expect(EXPIRED_TEXT).toBe("Not confirmed. Please contact the business, or send a new request below.");
    withBooking("expired");
    panel();
    expect(await screen.findByText(EXPIRED_TEXT)).toBeInTheDocument();
    expect(screen.getByRole("status", { name: "Booking request" })).toHaveTextContent(EXPIRED_TEXT);
    expect(screen.queryByText(SENT)).not.toBeInTheDocument();
  });

  test("keeps the composer usable after expiry, for a new request (Story 6.9)", async () => {
    withBooking("expired");
    panel();
    await screen.findByText(EXPIRED_TEXT);
    expect(screen.getByRole("textbox", { name: "Message" })).toBeEnabled();
  });

  describe("with fake timers", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    test("flips to the expired copy at expires_at (Story 6.9)", async () => {
      // Behaviour: the poll says "no change" (Redis only), yet the page flips by itself on time.
      vi.setSystemTime(new Date("2026-11-30T06:29:00Z"));
      withBooking("requested", "2026-11-30T06:30:00Z");
      GET.mockResolvedValueOnce({
        data: {
          changed: true,
          messages: [message(1, "Today 10:00 am")],
          snapshot: {
            conversation_state: "agent",
            reply_pending: false,
            booking_state: "requested",
            booking_expires_at: "2026-11-30T06:30:00Z",
          },
          cursor: "c1",
        },
        response: new Response(null, { status: 200 }),
      } as never);
      GET.mockResolvedValue({
        data: { changed: false, messages: [], snapshot: null, cursor: "c1" },
        response: new Response(null, { status: 200 }),
      } as never);
      panel();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.getByText(SENT)).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000);
      });

      expect(screen.getByText(EXPIRED_TEXT)).toBeInTheDocument();
      expect(screen.queryByText(SENT)).not.toBeInTheDocument();
    });

    test("flips when the page comes back after the phone slept past expires_at (Story 6.9)", async () => {
      // Behaviour: a sleeping phone pauses timers. When the Customer looks again, the page
      // checks the clock at once instead of waiting for the late timer or the hourly sweep.
      vi.setSystemTime(new Date("2026-11-30T06:29:00Z"));
      GET.mockResolvedValueOnce({
        data: {
          changed: true,
          messages: [message(1, "Today 10:00 am")],
          snapshot: {
            conversation_state: "agent",
            reply_pending: false,
            booking_state: "requested",
            booking_expires_at: "2026-11-30T06:30:00Z",
          },
          cursor: "c1",
        },
        response: new Response(null, { status: 200 }),
      } as never);
      GET.mockResolvedValue({
        data: { changed: false, messages: [], snapshot: null, cursor: "c1" },
        response: new Response(null, { status: 200 }),
      } as never);
      panel();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.getByText(SENT)).toBeInTheDocument();

      // The phone slept: the wall clock moved on, but no timer ran.
      vi.setSystemTime(new Date("2026-11-30T08:00:00Z"));
      act(() => {
        document.dispatchEvent(new Event("visibilitychange"));
      });

      expect(screen.getByText(EXPIRED_TEXT)).toBeInTheDocument();
    });
  });
});
