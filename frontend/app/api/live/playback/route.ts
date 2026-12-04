import { NextResponse } from "next/server";

import { liteMessage } from "@/i18n/messages-lite";
import { requestLocale } from "@/i18n/request-locale";
import { api } from "@/lib/api";
import { accessTokenForMutation } from "@/lib/session";
import type { LivePlayback } from "@/types/api";

function offline(message: string): LivePlayback {
  return {
    status: "offline",
    session_id: null,
    public_id: null,
    title: null,
    rtmp_url: null,
    preview_available: false,
    message,
    stream_key_hint: null,
    preview_token: null,
  };
}

/** Client poll endpoint — avoids Server Actions so navbar Links stay responsive. */
export async function GET(request: Request) {
  const token = await accessTokenForMutation();
  if (!token) {
    const locale = await requestLocale();
    return NextResponse.json(offline(liteMessage(locale, "sessionExpired")), { status: 401 });
  }
  const slotParam = new URL(request.url).searchParams.get("slot");
  const slot =
    slotParam !== null && slotParam !== "" && Number.isFinite(Number(slotParam))
      ? Number(slotParam)
      : null;
  const path =
    slot !== null && slot >= 0
      ? `/ingest/playback?slot=${encodeURIComponent(String(slot))}`
      : "/ingest/playback";
  const result = await api<LivePlayback>(path, { token });
  if (!result.ok) {
    return NextResponse.json(offline(result.error.message));
  }
  return NextResponse.json(result.data, {
    headers: { "Cache-Control": "no-store" },
  });
}
