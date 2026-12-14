import { liteMessage, localeFromDocumentCookie } from "@/i18n/messages-lite";
import type { Highlight, LivePlayback, StreamSession } from "@/types/api";

/** Session title `slot:N` is the live tab. Missing mark is the first tab. */
export function sessionSlot(title: string | null | undefined): number {
  if (title?.startsWith("slot:")) {
    const index = Number(title.slice(5));
    if (Number.isInteger(index) && index >= 0) return index;
  }
  return 0;
}

/** Newest first. `slot` null keeps every broadcast (single-live accounts). */
export function sessionsForSlot(
  sessions: StreamSession[],
  slot: number | null,
): StreamSession[] {
  const scoped =
    slot == null ? sessions : sessions.filter((session) => sessionSlot(session.title) === slot);
  return [...scoped].sort((a, b) => {
    const aTime = Date.parse(a.started_at ?? a.created_at) || 0;
    const bTime = Date.parse(b.started_at ?? b.created_at) || 0;
    return bTime - aTime;
  });
}

/** On-air session, otherwise the newest broadcast. */
export function preferredSession(
  sessions: StreamSession[],
  playbackSessionId?: string | null,
): StreamSession | null {
  if (playbackSessionId) {
    const match = sessions.find((session) => session.id === playbackSessionId);
    if (match) return match;
  }
  return sessions.find((session) => session.status === "live") ?? sessions[0] ?? null;
}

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

/** Stable enough to skip a React update when a poll returns the same preview. */
export function playbackSnapshot(playback: LivePlayback): string {
  return [
    playback.status,
    playback.session_id,
    playback.preview_available,
    playback.title,
    playback.message,
    playback.public_id,
  ].join("|");
}

/** Browser fetch polls — do not use Server Actions (they block App Router navigations). */
export async function fetchLivePlayback(
  signal?: AbortSignal,
  slot?: number | null,
): Promise<LivePlayback> {
  const locale = localeFromDocumentCookie();
  try {
    const query =
      typeof slot === "number" && slot >= 0 ? `?slot=${encodeURIComponent(String(slot))}` : "";
    const res = await fetch(`/api/live/playback${query}`, {
      cache: "no-store",
      credentials: "same-origin",
      signal,
    });
    if (!res.ok) {
      return offline(
        liteMessage(locale, res.status === 401 ? "sessionExpired" : "previewUnavailable"),
      );
    }
    return (await res.json()) as LivePlayback;
  } catch {
    return offline(liteMessage(locale, "previewUnavailable"));
  }
}

export async function fetchIngestSessions(signal?: AbortSignal): Promise<StreamSession[]> {
  try {
    const res = await fetch("/api/live/sessions", {
      cache: "no-store",
      credentials: "same-origin",
      signal,
    });
    if (!res.ok) return [];
    const data = (await res.json()) as { items: StreamSession[] };
    return data.items ?? [];
  } catch {
    return [];
  }
}

export async function fetchLiveHighlights(
  sessionId: string | null,
  signal?: AbortSignal,
): Promise<Highlight[]> {
  try {
    const query = new URLSearchParams({
      limit: "50",
      sort: "date",
      order: "desc",
      summary: "1",
    });
    if (sessionId) query.set("stream_session_id", sessionId);
    const res = await fetch(`/api/live/highlights?${query}`, {
      cache: "no-store",
      credentials: "same-origin",
      signal,
    });
    if (!res.ok) return [];
    const data = (await res.json()) as { items: Highlight[] };
    return data.items ?? [];
  } catch {
    return [];
  }
}
