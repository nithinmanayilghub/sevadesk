// Tests for DemoLinks: the landing page's "Try the chat" and "Demo log-in" (Story 8.3).
// Don Norman's constraints rule: a demo control shows only when it can work.
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import { landingPath } from "@/lib/pages";
import { useDemoStatus } from "@/lib/useDemoStatus";
import { DemoLinks } from "./DemoLinks";

vi.mock("@/api/client", () => ({ api: { POST: vi.fn() } }));
vi.mock("@/lib/useDemoStatus", () => ({ useDemoStatus: vi.fn() }));
const { replace } = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
const POST = vi.mocked(api.POST);
const status = vi.mocked(useDemoStatus);

beforeEach(() => {
  POST.mockReset();
  replace.mockReset();
  status.mockReturnValue({ enabled: true, chatSlug: "demo-ac-x1" });
});

test("shows Try the chat with the demo slug", () => {
  render(<DemoLinks />);
  expect(screen.getByRole("link", { name: /try the chat/i })).toHaveAttribute("href", "/c/demo-ac-x1");
  expect(screen.getByRole("button", { name: /demo log-in/i })).toBeInTheDocument();
});

test("hides both controls when the demo is not seeded", () => {
  status.mockReturnValue({ enabled: true, chatSlug: null });
  render(<DemoLinks />);
  expect(screen.queryByRole("link", { name: /try the chat/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /demo log-in/i })).not.toBeInTheDocument();
});

test("shows nothing when the demo is off", () => {
  status.mockReturnValue({ enabled: false, chatSlug: null });
  render(<DemoLinks />);
  expect(screen.queryByRole("link", { name: /try the chat/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /demo log-in/i })).not.toBeInTheDocument();
});

test("Demo log-in opens the app as the demo Owner", async () => {
  const permissions = ["use_inbox_and_bookings"];
  POST.mockResolvedValue({ data: { roles: ["owner"], permissions } } as never);
  render(<DemoLinks />);
  fireEvent.click(screen.getByRole("button", { name: /demo log-in/i }));
  expect(screen.getByRole("button", { name: "Logging in…" })).toBeDisabled(); // feedback: it is working
  await vi.waitFor(() => expect(replace).toHaveBeenCalledWith(landingPath(permissions as never)));
  expect(POST).toHaveBeenCalledWith("/api/v1/demo/login");
});

test("a refused Demo log-in shows the backend's message", async () => {
  POST.mockResolvedValue({ error: { error: { code: "too_many_attempts", message: "Too many tries." } } } as never);
  render(<DemoLinks />);
  fireEvent.click(screen.getByRole("button", { name: /demo log-in/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Too many tries.");
  expect(screen.getByRole("button", { name: /demo log-in/i })).toBeEnabled(); // the visitor can try again
  expect(replace).not.toHaveBeenCalled();
});

test("a network failure shows the general message", async () => {
  POST.mockRejectedValue(new Error("network down"));
  render(<DemoLinks />);
  fireEvent.click(screen.getByRole("button", { name: /demo log-in/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong. Please try again.");
  expect(screen.getByRole("button", { name: /demo log-in/i })).toBeEnabled();
});
