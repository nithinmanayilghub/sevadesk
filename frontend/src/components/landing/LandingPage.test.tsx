// Tests for the landing page: it sells SevaDesk and sends people to sign up or log in.
import { render, screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { LandingPage } from "./LandingPage";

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
