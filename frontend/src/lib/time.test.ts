// Tests for the time and date helpers (UX-DR4): "10:00 am – 6:00 pm" and "Fri, 25 Dec".
import { describe, expect, test } from "vitest";
import {
  addDays,
  formatClockRange,
  formatDate,
  formatDuration,
  formatListTime,
  formatMoment,
  formatSlot,
  formatTime,
  formatTimeRange,
  expiresIn,
  localDate,
  toTimeInput,
} from "./time";

test("formatTime shows a 12-hour clock with lowercase am/pm", () => {
  expect(formatTime("00:00")).toBe("12:00 am");
  expect(formatTime("09:05:00")).toBe("9:05 am");
  expect(formatTime("12:00")).toBe("12:00 pm");
  expect(formatTime("18:00:00")).toBe("6:00 pm");
  expect(formatTime("23:59")).toBe("11:59 pm");
});

test("formatTimeRange joins two times with an en dash", () => {
  expect(formatTimeRange("10:00:00", "18:00:00")).toBe("10:00 am – 6:00 pm");
});

test("formatDate shows short weekday, day and month", () => {
  expect(formatDate("2026-12-25")).toBe("Fri, 25 Dec");
  expect(formatDate("2026-11-04")).toBe("Wed, 4 Nov");
});

test("toTimeInput gives the HH:MM a time box takes", () => {
  expect(toTimeInput("10:00:00")).toBe("10:00");
  expect(toTimeInput(null)).toBe("");
});

test("formatDuration shows hours and minutes, and leaves out a zero part", () => {
  expect(formatDuration(30)).toBe("30 min");
  expect(formatDuration(60)).toBe("1 h");
  expect(formatDuration(90)).toBe("1 h 30 min");
  expect(formatDuration(480)).toBe("8 h");
});

// formatListTime (story 4.3): an Inbox row's time, in the BUSINESS timezone (UX-DR4), never
// the viewer's. Fixed UTC instants, so the test means the same on any machine.
const IST = "Asia/Kolkata"; // UTC + 5:30

test("formatListTime shows the clock time for a message from today", () => {
  // 05:12 UTC = 10:42 am IST; "now" is later the same IST day.
  expect(formatListTime("2026-11-25T05:12:00Z", new Date("2026-11-25T10:00:00Z"), IST)).toBe("10:42 am");
});

test("formatListTime uses the Business timezone", () => {
  // 23:30 UTC on the 24th is already 5:00 am on the 25th in IST.
  expect(formatListTime("2026-11-24T23:30:00Z", new Date("2026-11-25T10:00:00Z"), IST)).toBe("5:00 am");
  expect(formatListTime("2026-11-24T23:30:00Z", new Date("2026-11-26T10:00:00Z"), IST)).toBe("Wed, 25 Nov");
});

test("formatListTime shows a date for an older day, and the year for an older year", () => {
  expect(formatListTime("2026-11-04T06:00:00Z", new Date("2026-11-25T10:00:00Z"), IST)).toBe("Wed, 4 Nov");
  expect(formatListTime("2025-12-04T06:00:00Z", new Date("2026-11-25T10:00:00Z"), IST)).toBe("Thu, 4 Dec 2025");
});

// formatSlot (story 5.2): a Slot start in the BUSINESS timezone, for the booking form.
describe("formatSlot", () => {
  test("shows the Business clock, not UTC", () => {
    // 04:30 UTC is 10:00 in India.
    expect(formatSlot("2026-11-30T04:30:00Z", "Asia/Kolkata")).toBe("Mon, 30 Nov, 10:00 am");
  });

  test("a late UTC time is already the next Business day", () => {
    // 19:00 UTC on Sun 29 Nov is 00:30 on Mon 30 Nov in India.
    expect(formatSlot("2026-11-29T19:00:00Z", "Asia/Kolkata")).toBe("Mon, 30 Nov, 12:30 am");
  });
});

// formatMoment (story 10.2): when a saved answer was asked.
describe("formatMoment", () => {
  const now = new Date("2026-12-02T06:00:00Z");

  test("shows the day and the time; an older year shows the year too", () => {
    expect(formatMoment("2026-11-30T05:12:00Z", now, "Asia/Kolkata")).toBe("Mon, 30 Nov, 10:42 am");
    expect(formatMoment("2025-12-04T05:12:00Z", now, "Asia/Kolkata")).toBe("Thu, 4 Dec 2025, 10:42 am");
  });

  test("the day and the year are the Business's, not UTC's", () => {
    expect(formatMoment("2026-11-29T23:30:00Z", now, "Asia/Kolkata")).toBe("Mon, 30 Nov, 5:00 am");
    // 31 Dec 2025 in UTC, but already 2026 in India.
    expect(formatMoment("2025-12-31T23:30:00Z", now, "Asia/Kolkata")).toBe("Thu, 1 Jan, 5:00 am");
  });
});

// The Calendar (story 5.4): plain dates move by whole days, and moments are read on the
// Business clock, never the viewer's.
describe("calendar helpers", () => {
  test("addDays crosses a month end and a year end", () => {
    expect(addDays("2026-11-30", 7)).toBe("2026-12-07");
    expect(addDays("2026-12-28", 7)).toBe("2027-01-04");
  });

  test("addDays goes backwards too", () => {
    expect(addDays("2026-12-01", -1)).toBe("2026-11-30");
  });

  test("localDate is the Business date of a moment", () => {
    // 18:30 UTC on Sun 29 Nov is midnight on Mon 30 Nov in India.
    expect(localDate("2026-11-29T18:30:00Z", "Asia/Kolkata")).toBe("2026-11-30");
    expect(localDate("2026-11-29T18:29:00Z", "Asia/Kolkata")).toBe("2026-11-29");
  });

  test("formatClockRange shows a job's start and end on the Business clock", () => {
    expect(formatClockRange("2026-11-30T04:30:00Z", "2026-11-30T05:30:00Z", "Asia/Kolkata")).toBe(
      "10:00 am – 11:00 am",
    );
  });
});

describe("expiresIn (Story 6.8: the Booking Request countdown)", () => {
  const now = new Date("2026-11-29T18:30:00Z");
  const later = (minutes: number) => new Date(now.getTime() + minutes * 60_000).toISOString();

  test("whole hours left", () => {
    expect(expiresIn(later(12 * 60), now)).toBe("Expires in 12 h");
  });

  test("part of an hour counts as a whole hour", () => {
    expect(expiresIn(later(11 * 60 + 10), now)).toBe("Expires in 12 h");
    expect(expiresIn(later(20), now)).toBe("Expires in 1 h");
  });

  test("at or past the end it says Expired", () => {
    expect(expiresIn(later(0), now)).toBe("Expired");
    expect(expiresIn(later(-5), now)).toBe("Expired");
  });
});
