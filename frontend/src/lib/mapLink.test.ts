// Tests for mapLink (Story 9.1): the "Open map" address must arrive whole.
import { expect, test } from "vitest";
import { mapLink } from "./mapLink";

test("the whole address travels, also with &, #, a line break, and Hindi text", () => {
  const address = "Flat 4 & 5, #12 MG Road\nकोच्चि";
  const url = new URL(mapLink(address));
  expect(url.origin + url.pathname).toBe("https://www.google.com/maps/search/");
  expect(url.searchParams.get("api")).toBe("1");
  expect(url.searchParams.get("query")).toBe(address);
});
