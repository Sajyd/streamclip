import { NextResponse } from "next/server";

import { liteMessage } from "@/i18n/messages-lite";
import { requestLocale } from "@/i18n/request-locale";
import { api } from "@/lib/api";
import { accessTokenForMutation } from "@/lib/session";
import type { IngestResolve } from "@/types/api";

/** Client kick to boot the Streamlink spot without a Server Action navigation stall. */
export async function POST() {
  const token = await accessTokenForMutation();
  if (!token) {
    const locale = await requestLocale();
    return NextResponse.json(
      { status: "unavailable", message: liteMessage(locale, "sessionExpired") },
      { status: 401 },
    );
  }
  const result = await api<IngestResolve>("/ingest/resolve", {
    method: "POST",
    token,
    body: { new_server: false },
  });
  if (!result.ok) {
    return NextResponse.json(
      { status: "unavailable", message: result.error.message },
      { status: result.error.status || 503 },
    );
  }
  return NextResponse.json(result.data, {
    headers: { "Cache-Control": "no-store" },
  });
}
