import { NextResponse } from "next/server";

import { api } from "@/lib/api";
import { accessTokenForMutation } from "@/lib/session";
import type { HighlightList } from "@/types/api";

/** Client poll / browse endpoint — avoids Server Actions so Links stay responsive. */
export async function GET(request: Request) {
  const token = await accessTokenForMutation();
  if (!token) {
    return NextResponse.json(
      { items: [], next_offset: null, total: 0 } satisfies HighlightList,
      { status: 401 },
    );
  }
  const { searchParams } = new URL(request.url);
  const allowed = [
    "stream_session_id",
    "q",
    "sort",
    "order",
    "limit",
    "offset",
    "summary",
  ] as const;
  const query = new URLSearchParams();
  for (const key of allowed) {
    const value = searchParams.get(key);
    if (value) query.set(key, value);
  }
  const suffix = query.size ? `?${query}` : "";
  const result = await api<HighlightList>(`/highlights${suffix}`, { token });
  if (!result.ok) {
    return NextResponse.json({ items: [], next_offset: null, total: 0 } satisfies HighlightList);
  }
  return NextResponse.json(result.data, {
    headers: { "Cache-Control": "no-store" },
  });
}
