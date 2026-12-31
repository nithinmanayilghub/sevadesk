"use client";
// The Dashboard's link to the Ask page (Story 10.1). Only the Owner sees it: the page's row in
// lib/pages.ts says which permission it needs.
import Link from "next/link";
import { canOpen } from "@/lib/pages";
import { usePermissions } from "@/lib/permissions";

export function AskLink() {
  if (!canOpen("/app/ask", usePermissions())) return null;
  return (
    <Link
      href="/app/ask"
      // min-h-11 = 44px: a tap target big enough for a thumb.
      className="flex min-h-11 w-full max-w-md items-center rounded-md border bg-card px-4 text-sm font-medium hover:bg-muted"
    >
      Ask about your Business
    </Link>
  );
}
