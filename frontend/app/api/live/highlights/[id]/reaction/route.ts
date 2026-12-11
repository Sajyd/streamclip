import { NextResponse } from "next/server";

import { api } from "@/lib/api";
import { accessTokenForMutation } from "@/lib/session";

type Props = { params: Promise<{ id: string }> };

/** Save a like or dislike. Null clears it. The next analysis reads the vote. */
export async function POST(request: Request, { params }: Props) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) {
    return NextResponse.json({ error: "invalid" }, { status: 400 });
  }
  const token = await accessTokenForMutation();
  if (!token) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "invalid" }, { status: 400 });
  }
  const reaction = (body as { reaction?: unknown }).reaction;
  if (reaction !== "like" && reaction !== "dislike" && reaction !== null) {
    return NextResponse.json({ error: "invalid" }, { status: 400 });
  }
  const result = await api<{ id: string; reaction: "like" | "dislike" | null }>(
    `/highlights/${id}/reaction`,
    { method: "POST", token, body: { reaction } },
  );
  if (!result.ok) {
    return NextResponse.json(
      { error: result.error.message },
      { status: result.error.status || 400 },
    );
  }
  return NextResponse.json(result.data, {
    headers: { "Cache-Control": "no-store" },
  });
}
