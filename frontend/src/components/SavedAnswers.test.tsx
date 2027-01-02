// Tests for SavedAnswers (Story 10.2): the list of answers that are kept. Code on the server wrote each line.
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import type { components } from "@/api/schema";
import type { Loaded } from "@/lib/useLoad";
import { SavedAnswers } from "./SavedAnswers";

type Saved = components["schemas"]["SavedAnswersOut"];

const SAVED: Saved = {
  timezone: "Asia/Kolkata",
  answers: [
    {
      saved_answer_id: "b",
      asked_at: "2020-11-30T05:12:00Z",
      language: "hi",
      about: "नई चैट · अब तक का कुल",
      result: "नई चैट: 4।",
    },
    {
      saved_answer_id: "a",
      asked_at: "2020-11-29T05:12:00Z",
      language: "en",
      about: "Finished jobs · All time",
      result: "Finished jobs: 3.",
    },
  ],
};

const actions = () => ({ reload: vi.fn(), replace: vi.fn(), reserve: vi.fn() });
const ready = (data: Saved): Loaded<Saved> => ({ status: "ready", data, ...actions() });

test("shows each answer with what it counted, its result and its time, in the server's order", () => {
  render(<SavedAnswers saved={ready(SAVED)} onOpen={vi.fn()} />);
  expect(screen.getByRole("heading", { name: "Saved answers" })).toBeInTheDocument();
  const [first, second] = screen.getAllByRole("button");
  expect(first).toHaveTextContent("नई चैट · अब तक का कुल");
  expect(first).toHaveTextContent("Mon, 30 Nov 2020, 10:42 am");
  expect(screen.getByText("नई चैट: 4।").closest("[lang]")).toHaveAttribute("lang", "hi");
  expect(second).toHaveTextContent("Finished jobs: 3.");
});

test("a tap opens that answer", () => {
  const onOpen = vi.fn();
  render(<SavedAnswers saved={ready(SAVED)} onOpen={onOpen} />);
  fireEvent.click(screen.getByRole("button", { name: /Finished jobs/ }));
  expect(onOpen).toHaveBeenCalledExactlyOnceWith("a");
});

test("shows skeleton rows while it loads", () => {
  render(<SavedAnswers saved={{ status: "loading", ...actions() }} onOpen={vi.fn()} />);
  expect(screen.getByLabelText("Loading")).toHaveAttribute("aria-busy", "true");
});

test("a failed load can be tried again", () => {
  const saved: Loaded<Saved> = { status: "failed", ...actions() };
  render(<SavedAnswers saved={saved} onOpen={vi.fn()} />);
  expect(screen.getByRole("alert")).toHaveTextContent("Could not load. Please try again.");
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(saved.reload).toHaveBeenCalledOnce();
});

test("an empty list shows nothing: the page shows the example questions", () => {
  const { container } = render(<SavedAnswers saved={ready({ ...SAVED, answers: [] })} onOpen={vi.fn()} />);
  expect(container).toBeEmptyDOMElement();
});
