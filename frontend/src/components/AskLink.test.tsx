// Tests for AskLink (Story 10.1): the Dashboard's link to the Ask page, for the Owner only.
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import type { Permission } from "@/lib/pages";
import { PermissionsProvider } from "@/lib/permissions";
import { AskLink } from "./AskLink";

function renderWith(permissions: Permission[]) {
  render(
    <PermissionsProvider permissions={permissions}>
      <AskLink />
    </PermissionsProvider>,
  );
}

test("AskLink shows with ask_about_business", () => {
  renderWith(["see_dashboard", "ask_about_business"]);
  expect(screen.getByRole("link", { name: "Ask about your Business" })).toHaveAttribute("href", "/app/ask");
});

test("AskLink is hidden without ask_about_business", () => {
  renderWith(["see_dashboard", "use_inbox_and_bookings"]);
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
});
