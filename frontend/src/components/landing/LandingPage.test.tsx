// Tests for the landing page: it sells SevaDesk and sends people to sign up or log in.
import { render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { GITHUB_URL, LandingPage } from "./LandingPage";

// The demo links ask the backend at run time; here the demo is off (DemoLinks has its own tests).
vi.mock("@/lib/useDemoStatus", () => ({ useDemoStatus: () => ({ enabled: false, chatSlug: null }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));

test("the hero headline names what SevaDesk does", () => {
  render(<LandingPage />);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/every enquiry answered/i);
});

test("the main call to action opens sign up", () => {
  render(<LandingPage />);
  const hero = screen.getByRole("region", { name: /every enquiry answered/i });
  expect(within(hero).getByRole("link", { name: /start free/i })).toHaveAttribute("href", "/signup");
});

test("the top navigation has a log in link", () => {
  render(<LandingPage />);
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(within(nav).getByRole("link", { name: /log in/i })).toHaveAttribute("href", "/login");
});

test("every photo has alt text that says what it shows", () => {
  render(<LandingPage />);
  const photos = screen.getAllByRole("img");
  expect(photos.length).toBeGreaterThanOrEqual(5);
  for (const photo of photos) {
    expect(photo.getAttribute("alt")?.length ?? 0).toBeGreaterThan(10);
  }
});

test("the three booking steps read in order", () => {
  render(<LandingPage />);
  const steps = screen.getByRole("list", { name: "How a booking happens" });
  const items = within(steps).getAllByRole("listitem").map((item) => item.textContent);
  expect(items).toHaveLength(3);
  expect(items[0]).toMatch(/taps your chat link/i);
  expect(items[2]).toMatch(/confirm/i);
});

test("the footer has no photo credit line (the Unsplash License needs none)", () => {
  render(<LandingPage />);
  expect(screen.getByRole("contentinfo")).not.toHaveTextContent(/photos by|unsplash/i);
});

test("the customer photo shows someone messaging from home", () => {
  render(<LandingPage />);
  expect(screen.getByAltText(/at home.*phone/i)).toBeInTheDocument();
});

// Story 8.3: recruiters see how SevaDesk is built, and can read the code.
test("the How it's built strip names tests, evals and tracing", () => {
  render(<LandingPage />);
  const strip = screen.getByRole("region", { name: /built like a real product/i });
  for (const item of ["Tests", "Evals", "Tracing and AWS deploy"]) {
    expect(within(strip).getByText(item)).toBeInTheDocument();
  }
});

test("the GitHub link opens the repo in a new tab", () => {
  render(<LandingPage />);
  const link = screen.getByRole("link", { name: /view the code on github/i });
  expect(link).toHaveAttribute("href", GITHUB_URL);
  expect(link).toHaveAttribute("target", "_blank");
  expect(link.getAttribute("rel")).toContain("noopener");
  expect(link).toHaveAccessibleName(/opens in a new tab/i);
});

test("the page shows no pricing plans", () => {
  render(<LandingPage />);
  expect(document.body).not.toHaveTextContent(/pricing|per month|\/mo\b/i);
});

// Story 8.3: the hero shows what SevaDesk does at a glance (Don Norman: conceptual model).
test("the hero shows a small chat preview that ends in a booking", () => {
  render(<LandingPage />);
  const hero = screen.getByRole("region", { name: /every enquiry answered/i });
  const preview = within(hero).getByRole("figure", { name: /chat preview/i });
  expect(preview).toHaveTextContent("AC not cooling");
  expect(preview).toHaveTextContent("₹499");
  expect(preview).toHaveTextContent("Booked");
});

test("the vague tool-rack photo is gone", () => {
  render(<LandingPage />);
  for (const photo of screen.getAllByRole("img")) {
    expect(photo.getAttribute("src") ?? "").not.toMatch(/tool-rack/);
  }
});

// Story 8.3: one calm hero entrance. Headline first, then the text, then the pictures.
test("the hero headline, text and pictures enter one after another", () => {
  render(<LandingPage />);
  const hero = screen.getByRole("region", { name: /every enquiry answered/i });
  expect(screen.getByRole("heading", { level: 1 })).toHaveClass("landing-rise");
  const startRow = within(hero).getByRole("link", { name: /start free/i }).parentElement!;
  expect(startRow).toHaveClass("landing-rise", "landing-rise-2");
  const pictures = within(hero).getByRole("figure", { name: /chat preview/i }).closest(".landing-rise-3");
  expect(pictures).toHaveClass("landing-rise", "landing-rise-3");
  expect(screen.getByRole("navigation", { name: "Main" })).not.toHaveClass("landing-rise");
});

test("every main pill gives press feedback", () => {
  render(<LandingPage />);
  // The two pills (the footer's plain "Start free" text link is not a pill).
  const hero = screen.getByRole("region", { name: /every enquiry answered/i });
  expect(within(hero).getByRole("link", { name: /start free/i })).toHaveClass("landing-pill");
  expect(screen.getByRole("link", { name: /set up in 5 minutes/i })).toHaveClass("landing-pill");
});

// Story 8.3: the hero photos show home services (a split AC in a living room, a technician at
// work indoors), next to the chat preview. The old misleading photos must not come back.
test("the hero photos show home services next to the chat preview", () => {
  render(<LandingPage />);
  const hero = screen.getByRole("region", { name: /every enquiry answered/i });
  expect(within(hero).getByAltText(/living room.*air conditioner/i)).toBeInTheDocument();
  expect(within(hero).getByAltText(/technician.*wall/i)).toBeInTheDocument();
  expect(within(hero).getByRole("figure", { name: /chat preview/i })).toBeInTheDocument();
  for (const photo of screen.getAllByRole("img")) {
    expect(photo.getAttribute("src") ?? "").not.toMatch(/electricians|tool-rack|ac-technician/);
  }
});
