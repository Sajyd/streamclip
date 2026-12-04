import { NextResponse } from "next/server";

import { api } from "@/lib/api";
import { accessTokenForMutation } from "@/lib/session";
import type { Highlight } from "@/types/api";

type Props = { params: Promise<{ id: string }> };

/** Client poll for one highlight — keeps export status current without Server Actions. */
export async function GET(_request: Request, { params }: Props) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) {
    return NextResponse.json({ error: "invalid" }, { status: 400 });
  }
  const token = await accessTokenForMutation();
  if (!token) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  const result = await api<Highlight>(`/highlights/${id}`, { token });
  if (!result.ok) {
    return NextResponse.json({ error: result.error.message }, { status: 404 });
  }
  return NextResponse.json(result.data, {
    headers: { "Cache-Control": "no-store" },
  });
}
