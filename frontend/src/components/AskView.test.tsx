// Tests for AskView (Story 10.1, FR-35 to FR-37): the Owner asks a question and reads the answer.
// The API is mocked. Every word and number of an answer comes from the backend.
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { AskView } from "./AskView";

vi.mock("@/api/client", () => ({ api: { POST: vi.fn() } }));
const POST = vi.mocked(api.POST);

type Answer = components["schemas"]["AnswerOut"];

const ANSWER: Answer = {
  answered: true,
  language: "en",
  text: "Finished jobs: 3. Value of finished jobs: ₹1,497.",
  counted: "Finished jobs · by Technician",
  parts: [
    {
      period: "Last week (23 Nov 2026 – 29 Nov 2026)",
      text: "Finished jobs: 3. Value of finished jobs: ₹1,497.",
      lines: [
        { label: "ravi@example.com", text: "2 · ₹998" },
        { label: "No Technician", text: "1 · ₹499" },
      ],
    },
  ],
  note: "The final amount can differ.",
};
const NO_AI = "We can't answer questions right now. Please try again later.";
const EXAMPLE = "How many jobs did we finish this week?";
const HINDI_EXAMPLE = "इस हफ़्ते कितने काम पूरे हुए?";

beforeEach(() => {
  POST.mockReset();
});

function answerOnce(answer: unknown) {
  POST.mockImplementationOnce((() => Promise.resolve(answer)) as never);
}

const box = () => screen.getByRole("textbox", { name: "Your question" });

async function ask(question: string) {
  fireEvent.change(box(), { target: { value: question } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  });
}

test("the first view shows six examples, in English and Hindi", () => {
  render(<AskView />);
  expect(within(screen.getByRole("list", { name: "Example questions" })).getAllByRole("button")).toHaveLength(6);
  expect(screen.getByRole("button", { name: HINDI_EXAMPLE })).toHaveAttribute("lang", "hi");
});

test("an example fills the box and does not send", () => {
  render(<AskView />);
  fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
  expect(box()).toHaveValue(EXAMPLE);
  expect(box()).toHaveFocus();
  expect(POST).not.toHaveBeenCalled();
});

test("shows the answer with what it counted, the period, the lines and the note", async () => {
  answerOnce({ data: ANSWER });
  render(<AskView />);
  await ask("Who did the most jobs last week?");

  expect(POST).toHaveBeenCalledWith("/api/v1/assistant/questions", {
    body: { question: "Who did the most jobs last week?" },
  });
  const card = within(screen.getByRole("region", { name: "Answer" }));
  // One period: its numbers are the main sentence, so they show once.
  expect(card.getAllByText(ANSWER.text)).toHaveLength(1);
  for (const text of [
    "Who did the most jobs last week?",
    "Finished jobs · by Technician",
    "Last week (23 Nov 2026 – 29 Nov 2026)",
    "ravi@example.com",
    "2 · ₹998",
    "No Technician",
    "The final amount can differ.",
  ]) {
    expect(card.getByText(text)).toBeInTheDocument();
  }
});

test("the answer keeps the asked question when the box changes", async () => {
  answerOnce({ data: ANSWER });
  render(<AskView />);
  await ask("First question");
  fireEvent.change(box(), { target: { value: "Second question" } });
  expect(within(screen.getByRole("region", { name: "Answer" })).getByText("First question")).toBeInTheDocument();
});

test("a comparison shows the difference and each period's own numbers", async () => {
  const part = (period: string, count: number) => ({ period, text: `Finished jobs: ${count}.`, lines: [] });
  answerOnce({
    data: { ...ANSWER, text: "Difference: +2.", parts: [part("This week", 3), part("Last week", 1)] },
  });
  render(<AskView />);
  await ask("Compare this week with last week");
  for (const text of ["Difference: +2.", "This week", "Finished jobs: 3.", "Last week", "Finished jobs: 1."]) {
    expect(screen.getByText(text)).toBeInTheDocument();
  }
});

test("an error keeps the typed question and shows the server's message", async () => {
  answerOnce({ error: { error: { code: "too_many_requests", message: "Too many questions." } } });
  render(<AskView />);
  await ask("How many jobs?");
  expect(screen.getByRole("alert")).toHaveTextContent("Too many questions.");
  expect(box()).toHaveValue("How many jobs?");
});

test("a bad question shows the message of the field, not the general one", async () => {
  const fields = [{ field: "question", message: "Write a question first." }];
  answerOnce({ error: { error: { code: "validation_error", message: "Some fields need fixing.", fields } } });
  render(<AskView />);
  await ask("");
  expect(screen.getByRole("alert")).toHaveTextContent("Write a question first.");
});

test("a network failure shows the fixed message", async () => {
  POST.mockImplementationOnce((() => Promise.reject(new Error("offline"))) as never);
  render(<AskView />);
  await ask("How many jobs?");
  expect(screen.getByRole("alert")).toHaveTextContent(NO_AI);
  expect(box()).toHaveValue("How many jobs?");
});

test("a second tap while waiting sends nothing", async () => {
  let finish!: (value: unknown) => void;
  POST.mockImplementationOnce((() => new Promise((resolve) => (finish = resolve))) as never);
  render(<AskView />);
  await ask("How many jobs?");
  expect(screen.getByText("Working it out…")).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  });
  expect(POST).toHaveBeenCalledTimes(1);

  await act(async () => finish({ data: ANSWER }));
  expect(screen.queryByText("Working it out…")).not.toBeInTheDocument();
  expect(screen.getByText("Finished jobs · by Technician")).toBeInTheDocument();
});

test("cannot answer shows examples in the answer's language", async () => {
  const text = "इस सवाल का जवाब नहीं मिल सकता। इनमें से कोई पूछें:";
  answerOnce({ data: { answered: false, language: "hi", text, counted: null, parts: [], note: null } });
  render(<AskView />);
  await ask("कल मौसम कैसा होगा?");
  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: HINDI_EXAMPLE })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: EXAMPLE })).not.toBeInTheDocument();
});
