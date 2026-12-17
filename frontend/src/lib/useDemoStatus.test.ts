// Tests for useDemoStatus: is the demo on here, and where is its Chat Page? (Stories 8.2, 8.3)
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import { useDemoStatus } from "./useDemoStatus";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn() } }));
const GET = vi.mocked(api.GET);
// A block body on purpose: a function returned from beforeEach runs as cleanup after the test.
beforeEach(() => {
  GET.mockReset();
});

test("starts off, then reports the backend's answer", async () => {
  GET.mockResolvedValue({ data: { enabled: true, chat_slug: "demo-ac-x1" } } as never);
  const { result } = renderHook(() => useDemoStatus());
  expect(result.current).toEqual({ enabled: false, chatSlug: null });
  await waitFor(() => expect(result.current).toEqual({ enabled: true, chatSlug: "demo-ac-x1" }));
  expect(GET).toHaveBeenCalledWith("/api/v1/demo");
});

test("a missing slug becomes null", async () => {
  GET.mockResolvedValue({ data: { enabled: true } } as never);
  const { result } = renderHook(() => useDemoStatus());
  await waitFor(() => expect(result.current.enabled).toBe(true));
  expect(result.current.chatSlug).toBeNull();
});

test("stays off when the request fails", async () => {
  GET.mockRejectedValue(new Error("network down"));
  const { result } = renderHook(() => useDemoStatus());
  await waitFor(() => expect(GET).toHaveBeenCalled());
  await act(async () => {}); // let the failed request settle
  expect(result.current).toEqual({ enabled: false, chatSlug: null });
});
