// Tests for LoginForm: labels, the request it sends, where it goes after success,
// the error messages, and the busy state.
import { fireEvent, render, screen } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import { LoginForm } from "./LoginForm";

vi.mock("@/api/client", () => ({ api: { POST: vi.fn(), GET: vi.fn() } }));
const { replace } = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
const POST = vi.mocked(api.POST);
const GET = vi.mocked(api.GET);
beforeEach(() => {
  POST.mockReset();
  replace.mockReset();
  // By default this site has the demo log-in on (GET /api/v1/demo).
  GET.mockReset();
  GET.mockResolvedValue({ data: { enabled: true } } as never);
});

function fillAndSubmit() {
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "owner@shop.in" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
}

function errorReply(code: string, message: string, fields?: { field: string; message: string }[]) {
  return { error: { error: { code, message, fields } } } as never;
}

test("every control has a text label, and there is a sign-up link", () => {
  render(<LoginForm />);
  expect(screen.getByLabelText("Email")).toHaveAttribute("type", "email");
  expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
  expect(screen.getByRole("link", { name: "Create your Business" })).toHaveAttribute("href", "/signup");
});

test("sends email and password, then goes to the landing page for the permissions", async () => {
  POST.mockResolvedValue({ data: { roles: ["technician"], permissions: ["see_own_bookings"] } } as never);
  render(<LoginForm />);
  fillAndSubmit();
  await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/app/calendar"));
  expect(POST).toHaveBeenCalledWith("/api/v1/login", {
    body: { email: "owner@shop.in", password: "correct horse battery" },
  });
});

test("shows a wrong password as a general error", async () => {
  POST.mockResolvedValue(errorReply("invalid_credentials", "Wrong email or password."));
  render(<LoginForm />);
  fillAndSubmit();
  expect(await screen.findByRole("alert")).toHaveTextContent("Wrong email or password.");
});

test("shows the lock message after too many tries", async () => {
  POST.mockResolvedValue(errorReply("too_many_attempts", "Too many tries. Please wait 15 minutes and try again."));
  render(<LoginForm />);
  fillAndSubmit();
  expect(await screen.findByRole("alert")).toHaveTextContent("Too many tries. Please wait 15 minutes and try again.");
});

test("shows a field error next to its field and focuses it", async () => {
  POST.mockResolvedValue(
    errorReply("validation_error", "Some fields need fixing.", [{ field: "password", message: "Enter your password." }]),
  );
  render(<LoginForm />);
  fillAndSubmit();
  expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
  await vi.waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Password")));
});

test("disables the button while the request runs", async () => {
  POST.mockReturnValue(new Promise(() => {}) as never); // never answers
  render(<LoginForm />);
  fillAndSubmit();
  expect(await screen.findByRole("button", { name: "Logging in…" })).toBeDisabled();
});

test("Demo log-in logs in with no password and opens the landing page", async () => {
  // Story 8.2: a visitor tries the demo at once, as the demo Owner.
  POST.mockResolvedValue({ data: { roles: ["owner", "technician"], permissions: ["use_inbox_and_bookings"] } } as never);
  render(<LoginForm />);
  fireEvent.click(await screen.findByRole("button", { name: "Demo log-in" }));
  await vi.waitFor(() => expect(replace).toHaveBeenCalled());
  expect(POST).toHaveBeenCalledWith("/api/v1/demo/login");
});

test("Demo log-in shows the backend message when it is off", async () => {
  POST.mockResolvedValue(errorReply("demo_off", "The demo log-in is off on this site."));
  render(<LoginForm />);
  fireEvent.click(await screen.findByRole("button", { name: "Demo log-in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("The demo log-in is off on this site.");
});

test("hides Demo log-in on a site where it is off", async () => {
  // One frontend image serves every site; staging must not show a button that cannot work.
  GET.mockResolvedValue({ data: { enabled: false } } as never);
  render(<LoginForm />);
  await vi.waitFor(() => expect(GET).toHaveBeenCalledWith("/api/v1/demo"));
  expect(screen.queryByRole("button", { name: "Demo log-in" })).not.toBeInTheDocument();
});

// Issue #123: before React runs, a submit would be the browser's own GET, which puts the
// password in the address bar and the server logs. So the server HTML's button is off.
test("the server HTML cannot submit before hydration", () => {
  const container = document.createElement("div"); // not on the page: we only read it
  container.innerHTML = renderToString(<LoginForm />);
  expect(container.querySelector("button[type=submit]")).toBeDisabled();
});

// Issue #123: the form is in the server HTML, so a person on a slow phone can type before
// React takes over the form (hydration). React must keep that text, not wipe it.
test("keeps text typed before hydration", async () => {
  GET.mockResolvedValue({ data: { enabled: false } } as never); // same HTML on server and client
  POST.mockResolvedValue({ data: { roles: ["owner"], permissions: [] } } as never);
  // 1. The browser shows the server HTML. React is not running yet.
  const container = document.body.appendChild(document.createElement("div"));
  container.innerHTML = renderToString(<LoginForm />);
  // 2. The person types the email. Only the browser knows this text.
  container.querySelector<HTMLInputElement>("#email")!.value = "owner@shop.in";
  // 3. React takes over the same HTML, then the person types the password and submits.
  render(<LoginForm />, { container, hydrate: true });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await vi.waitFor(() => expect(POST).toHaveBeenCalled());
  expect(POST).toHaveBeenCalledWith("/api/v1/login", {
    body: { email: "owner@shop.in", password: "correct horse battery" },
  });
});
